"""F4 Export: NEW copies of recordings and metadata for analysis and sharing (US-09, UR3).

Owner: Josh Leong. See docs/FEATURES.md, section F4, and ``src/scone/storage/README.md``.

Implements :class:`scone.interfaces.Exporter`. Exports never modify the library.
Formats (decision Q19): the .cine file plus a JSON sidecar (readable by MATLAB ``jsondecode``
and Python ``json``) and CSV for lists of search results. No .mat files (would need scipy).

How an export works
-------------------
Exporting reuses the same safety rules as storing into the library:

* the library copy is only ever READ;
* nothing in the destination folder is ever overwritten (files are created with "x" modes);
* the exported .cine is copied in chunks with progress and Cancel, and its SHA-256 is
  computed while copying and compared with the fingerprint recorded at import, so a damaged
  library copy can never be handed out as if it were good;
* on any failure or cancellation every file this export created is removed again.
"""

from __future__ import annotations

import csv
import errno
import json
import os
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from scone.errors import (
    ExportError,
    IntegrityError,
    StorageError,
    UnreadableFileError,
)
from scone.models import (
    CameraMetadata,
    ExperimentMetadata,
    Recording,
    build_sidecar,
)
from scone.progress import CancelToken, ProgressCallback, check_cancelled
from scone.storage.integrity import copy_with_sha256
from scone.storage.library import PART_SUFFIX, LibraryStore, rename_no_overwrite

#: CSV columns, in order. The recording's own fields first, then every camera field, then
#: every experiment field, using the same names as the JSON sidecar. They are taken from the
#: models' ``to_dict`` so a field added to the shared models appears in the CSV automatically.
_RECORD_COLUMNS = [
    "recording_id",
    "original_filename",
    "source_path",
    "library_path",
    "file_size_bytes",
    "sha256",
    "imported_at_utc",
    "updated_at_utc",
    "status",
]
CSV_COLUMNS: list[str] = (
    _RECORD_COLUMNS + list(CameraMetadata().to_dict()) + list(ExperimentMetadata().to_dict())
)

#: Separator used to put a list of tags into one CSV cell, e.g. "good run;repeat".
TAG_SEPARATOR = ";"


class Exporter:
    """Copies recordings out of the library.

    Args:
        store: The library the recordings live in.
    """

    def __init__(self, store: LibraryStore) -> None:
        self.store = store

    def export_recording(
        self,
        recording: Recording,
        destination_dir: Path,
        progress: ProgressCallback | None = None,
        cancel: CancelToken | None = None,
    ) -> Path:
        """Copy one recording and its metadata into ``destination_dir``.

        Creates ``<destination_dir>/<ID>__<original name>.cine`` and ``<ID>.json``. The JSON is
        ``scone.models.build_sidecar(recording, frame_timing)`` (frame timing from
        ``store.read_frame_timing``), so it includes the unique ID, checksum and library path.
        Copy in chunks with progress, verify the SHA-256 of the copy, and never overwrite an
        existing file in the destination.

        Returns:
            Path of the exported .cine copy.

        Errors:
            ExportError (plain-language), IntegrityError, OperationCancelledError. A failed or
            cancelled export removes its partial files.
        """
        rid = recording.recording_id
        destination_dir = Path(destination_dir)

        # --- 1. Find the library copy and the sidecar details (read-only). --------------
        try:
            library_copy = self.store.absolute_path(recording.library_path)
            json_name = self.store.sidecar_path(recording).name
            frame_timing = self.store.read_frame_timing(recording)
        except StorageError as error:
            # Keep F4's plain-language explanation, but as an export error.
            raise ExportError(
                f"{rid} could not be exported. {error.user_message}", detail=error.detail
            ) from error
        if not library_copy.is_file():
            raise ExportError(
                f"{rid} could not be exported because its file is missing from the library "
                f"(expected at {library_copy}).",
                detail=f"missing: {library_copy}",
            )

        # Build the JSON text before touching the destination, so a data problem cannot
        # leave a half-finished export behind.
        try:
            json_text = json.dumps(
                build_sidecar(recording, frame_timing), indent=2, allow_nan=False
            )
        except ValueError as error:
            raise ExportError(
                f"The details of {rid} could not be exported because some of its values are "
                "not valid numbers.",
                detail=str(error),
            ) from error

        # --- 2. Check the destination folder. -------------------------------------------
        # The exported .cine keeps the library file name, i.e. "<ID>__<original name>".
        cine_copy = destination_dir / library_copy.name
        json_copy = destination_dir / json_name
        part = cine_copy.with_name(cine_copy.name + PART_SUFFIX)
        if _is_inside(destination_dir, self.store.root):
            raise ExportError(
                "Please choose a folder outside the SCONE library to export to. Exports are "
                "copies for sharing and analysis; the library itself is never changed.",
                detail=f"destination {destination_dir} is inside library {self.store.root}",
            )
        for existing in (cine_copy, json_copy):
            if existing.exists():
                raise ExportError(
                    f"{existing.name} already exists in {destination_dir}, so nothing was "
                    "exported and nothing was overwritten. Choose another folder or move the "
                    "old export first.",
                    detail=f"exists: {existing}",
                )
        try:
            destination_dir.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            raise ExportError(
                f"The export folder {destination_dir} could not be created. Check that the "
                "drive is connected and that you have permission to write to it.",
                detail=str(error),
            ) from error

        # --- 3. Copy the video to <name>.part, fingerprinting it as we go. ----------------
        try:
            copied_sha, _ = copy_with_sha256(
                library_copy, part, progress=progress, cancel=cancel, message=f"Exporting {rid}"
            )
        except UnreadableFileError as error:
            raise ExportError(
                f"The library copy of {rid} could not be read, so it was not exported. The "
                "library drive may be disconnected or faulty.",
                detail=error.detail,
            ) from error
        except FileExistsError as error:
            raise ExportError(
                f"An unfinished export of {rid} is already in {destination_dir}, so nothing "
                "was overwritten. Delete it or choose another folder, then try again.",
                detail=f"part file exists: {part}",
            ) from error
        except OSError as error:
            raise _write_error(rid, destination_dir, error) from error

        # From here on, every file we create is ours and is removed if anything fails.
        created: list[Path] = []
        try:
            # --- 4. Is the copy exactly the recording that was imported? ----------------
            if copied_sha != recording.sha256.lower():
                raise IntegrityError(
                    f"The library copy of {rid} no longer matches the fingerprint recorded "
                    "when it was imported, so it was NOT exported. The library file may be "
                    "damaged; please tell whoever looks after the library.",
                    detail=f"recorded {recording.sha256}, library copy {copied_sha}",
                )
            check_cancelled(cancel)

            # --- 5. Write the JSON ("x" = create new, never overwrite). -----------------
            try:
                with json_copy.open("x", encoding="utf-8", newline="\n") as file:
                    created.append(json_copy)
                    file.write(json_text + "\n")
                    file.flush()
                    os.fsync(file.fileno())
            except FileExistsError as error:
                raise ExportError(
                    f"{json_copy.name} appeared in {destination_dir} during the export, so "
                    "nothing was overwritten.",
                    detail=f"exists: {json_copy}",
                ) from error
            except OSError as error:
                raise _write_error(rid, destination_dir, error) from error

            # --- 6. Move the verified video into place, never overwriting. --------------
            try:
                rename_no_overwrite(part, cine_copy)
            except StorageError as error:
                raise ExportError(
                    f"{cine_copy.name} could not be saved in {destination_dir}, so the export "
                    "was not completed and nothing was overwritten.",
                    detail=error.detail,
                ) from error
        except BaseException:
            for path in created:
                path.unlink(missing_ok=True)
            raise
        finally:
            part.unlink(missing_ok=True)  # no-op after a successful move

        return cine_copy

    def export_csv(self, recordings: Sequence[Recording], csv_path: Path) -> Path:
        """Write one CSV row per recording: ID, library path, checksum, status, and every camera
        and experiment field (tags joined with ";"). UTF-8 with a header row; opens in Excel,
        MATLAB ``readtable`` and pandas ``read_csv``.

        Errors:
            ExportError if the file exists or cannot be written.
        """
        csv_path = Path(csv_path)
        rows = [_csv_row(recording) for recording in recordings]  # before touching the disk

        try:
            # "x" = create a NEW file; the operating system refuses if it already exists.
            # newline="" is what the csv module requires (it writes its own line endings).
            handle = csv_path.open("x", encoding="utf-8", newline="")
        except FileExistsError as error:
            raise ExportError(
                f"{csv_path.name} already exists, so nothing was overwritten. Choose another "
                "file name.",
                detail=f"exists: {csv_path}",
            ) from error
        except OSError as error:
            raise ExportError(
                f"{csv_path.name} could not be created. Check that the folder exists and that "
                "you have permission to write to it.",
                detail=f"{csv_path}: {error}",
            ) from error

        try:
            with handle:
                writer = csv.DictWriter(handle, fieldnames=CSV_COLUMNS)
                writer.writeheader()
                writer.writerows(rows)
                handle.flush()
                os.fsync(handle.fileno())
        except BaseException as error:
            # Never leave half a CSV that looks like a complete one.
            csv_path.unlink(missing_ok=True)
            if isinstance(error, OSError):
                raise ExportError(
                    f"{csv_path.name} could not be written completely, so it was removed. "
                    "Check that there is free space, then try again.",
                    detail=f"{csv_path}: {error}",
                ) from error
            raise
        return csv_path


# --------------------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------------------


def _csv_row(recording: Recording) -> dict[str, Any]:
    """Flatten a recording into one CSV row keyed by :data:`CSV_COLUMNS`.

    Uses the same ``to_dict`` as the JSON sidecar, so dates are ISO-8601 text exactly as in
    the JSON. Unknown values (None) become empty cells, which Excel shows as blank, pandas
    reads as NaN and MATLAB ``readtable`` reads as missing.
    """
    data = recording.to_dict()
    row: dict[str, Any] = {column: data[column] for column in _RECORD_COLUMNS}
    row.update(data["camera"])
    experiment = dict(data["experiment"])
    experiment["tags"] = TAG_SEPARATOR.join(experiment["tags"])
    row.update(experiment)
    return {column: ("" if row.get(column) is None else row[column]) for column in CSV_COLUMNS}


def _is_inside(folder: Path, root: Path) -> bool:
    """True if ``folder`` is ``root`` or anywhere below it (after resolving links)."""
    folder_real = Path(os.path.abspath(folder)).resolve()
    root_real = Path(os.path.abspath(root)).resolve()
    return folder_real == root_real or folder_real.is_relative_to(root_real)


def _write_error(rid: str, destination_dir: Path, error: OSError) -> ExportError:
    """Plain-language error for a problem writing into the export folder."""
    if error.errno == errno.ENOSPC:
        return ExportError(
            f"The export folder ran out of space while exporting {rid}, so the export was "
            "removed. Free up space or choose another folder, then try again.",
            detail=str(error),
        )
    return ExportError(
        f"{rid} could not be written to {destination_dir}. Check that the drive is connected "
        "and that you have permission to write to it.",
        detail=str(error),
    )
