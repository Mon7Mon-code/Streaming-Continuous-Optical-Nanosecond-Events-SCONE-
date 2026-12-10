"""F4 The library folder: verified copies plus JSON sidecars.

Owner: Josh Leong. Covers US-07, US-09, NFR-01, NFR-02, NFR-06. See docs/FEATURES.md,
section F4, and ``src/scone/storage/README.md`` for the overall strategy.

Implements :class:`scone.interfaces.LibraryStorage`.

Layout (relative to the library root)::

    YYYY/YYYY-MM-DD/<ID>__<original file name>.cine
    YYYY/YYYY-MM-DD/<ID>.json        (sidecar: scone.models.build_sidecar)

where the date is the UTC import date.

Library paths
-------------
The database and sidecars store each recording's location as a *library path*: relative to
the library root and always written with forward slashes, e.g.
``"2026/2026-12-01/SCN-20261201-143205-7f3a__30359.cine"``. Keeping it relative means the
whole library folder can be moved (or opened from another PC via a shared drive) without
rewriting the database. :meth:`LibraryStore.absolute_path` is the ONE place that turns a
library path back into a real location on disk, and it refuses anything outside the root.
"""

from __future__ import annotations

import errno
import json
import os
import re
import shutil
import tempfile
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath

from scone.errors import (
    InsufficientSpaceError,
    IntegrityError,
    OperationCancelledError,
    StorageError,
    UnreadableFileError,
)
from scone.models import (
    SIDECAR_SCHEMA_VERSION,
    FrameTiming,
    Recording,
    StoredFile,
    build_sidecar,
)
from scone.progress import CancelToken, ProgressCallback, check_cancelled
from scone.storage.integrity import copy_with_sha256, sha256_file

#: Suffix of the temporary file written during a copy. It is renamed only after verification.
PART_SUFFIX = ".part"

#: Extra free space we insist on beyond the file itself, so the drive never fills right up
#: (a completely full drive can break other programs and the database).
SAFETY_MARGIN_BYTES = 1024**3  # 1 GB

#: One "GB" in messages. We use 1024**3 because that is what Windows Explorer calls a GB, so
#: our numbers match what the researcher sees when they check the drive themselves.
_BYTES_PER_GB = 1024**3

#: Characters Windows forbids in file names (< > : " / \ | ? *) plus invisible control
#: characters (codes 0-31). Replacing them keeps the library usable on the lab's Windows PCs.
_UNSAFE_FILENAME_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


class LibraryStore:
    """The library folder on disk.

    Args:
        root: Library root folder. The constructor only stores it; create the folder lazily
            in :meth:`store`.
    """

    def __init__(self, root: Path) -> None:
        self.root = root

    def destination_for(
        self, recording_id: str, original_filename: str, imported_at_utc: datetime
    ) -> str:
        """Return the library path (relative, forward slashes) where a recording will be stored.

        Example: ``"2026/2026-12-01/SCN-20261201-143205-7f3a__30359.cine"``.
        Characters not allowed in Windows file names are replaced with "_".
        """
        # The date folders use the UTC date, so every PC (whatever its time zone) files a
        # recording under the same day. SCONE's rule: every datetime is timezone-aware UTC;
        # a "naive" datetime (no time zone) would be silently guessed as local time, so we
        # treat it as a programming error instead.
        if imported_at_utc.tzinfo is None:
            raise ValueError("imported_at_utc must be timezone-aware (UTC)")
        day = imported_at_utc.astimezone(UTC)

        safe_name = _UNSAFE_FILENAME_CHARS.sub("_", original_filename)
        # PurePosixPath joins with "/" on every operating system, as library paths require.
        return str(PurePosixPath(f"{day:%Y}", f"{day:%Y-%m-%d}", f"{recording_id}__{safe_name}"))

    def ensure_free_space(self, required_bytes: int) -> None:
        """Check that the library drive has room for a file of ``required_bytes``.

        Use ``shutil.disk_usage`` on the root (or its nearest existing parent). Keep a safety
        margin (e.g. 1 GB).

        Errors:
            InsufficientSpaceError with a message such as
            "The library drive is full: 12.0 GB needed, 3.1 GB free."
        """
        if required_bytes < 0:
            raise ValueError(f"required_bytes must not be negative, got {required_bytes}")

        # The library folder may not exist yet (it is created on the first store), so ask
        # about the closest folder that does exist: it is on the same drive.
        folder = _nearest_existing_folder(self.root)
        try:
            free = shutil.disk_usage(folder).free
        except OSError as error:
            raise StorageError(
                "SCONE could not check the free space in the library folder. "
                "Check that the library drive is connected.",
                detail=f"disk_usage({folder}): {error}",
            ) from error

        needed = required_bytes + SAFETY_MARGIN_BYTES
        if needed > free:
            raise InsufficientSpaceError(
                f"The library drive is full: {_gb(needed)} needed "
                f"(including a {_gb(SAFETY_MARGIN_BYTES)} safety margin), {_gb(free)} free. "
                "Free up space or choose another library folder, then try again.",
                detail=f"root={self.root} required={required_bytes} free={free}",
            )

    def store(
        self,
        source: Path,
        recording_id: str,
        imported_at_utc: datetime,
        expected_sha256: str,
        progress: ProgressCallback | None = None,
        cancel: CancelToken | None = None,
    ) -> StoredFile:
        """Copy ``source`` into the library, verified, without ever overwriting anything.

        Steps:

        1. Work out the destination with :meth:`destination_for`. If it already exists, raise
           StorageError (never overwrite).
        2. Copy in chunks to ``<destination>.part``, computing SHA-256 while copying, reporting
           progress and honouring ``cancel``.
        3. Flush and fsync, then compare the hash with ``expected_sha256``. On mismatch, delete
           the .part file and raise IntegrityError.
        4. Rename .part to the final name (fail if the target now exists).
        5. Re-hash the final copy with ``sha256_file`` and compare again (decision Q17).
           On mismatch raise IntegrityError and leave the file for inspection.

        On ANY failure or cancellation the .part file is removed and nothing is reported as
        stored. The source file is opened read-only and never modified or deleted.

        Returns:
            StoredFile(library_path, sha256, size_bytes).

        Errors:
            StorageError, IntegrityError, InsufficientSpaceError, OperationCancelledError.
        """
        source = Path(source)
        expected = expected_sha256.lower()  # hex digests are compared in lower case

        # --- Step 1: where does it go? Refuse if something is already there. -------------
        library_path = self.destination_for(recording_id, source.name, imported_at_utc)
        final = self.absolute_path(library_path)
        part = final.with_name(final.name + PART_SUFFIX)
        if final.exists():
            raise StorageError(
                f"A recording named {final.name} is already in the library, so nothing was "
                "copied and nothing was overwritten.",
                detail=f"destination exists: {final}",
            )

        # Create the YYYY/YYYY-MM-DD folders on first use (the library is created lazily).
        # Remember which folders WE created, so a failed store can remove them again.
        created_dirs = _missing_folders(final.parent)
        try:
            final.parent.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            raise StorageError(
                "SCONE could not create a folder in the library. Check that the library drive "
                "is connected and that you have permission to write to it.",
                detail=f"mkdir {final.parent}: {error}",
            ) from error

        try:
            # --- Step 2: copy to <name>.part, hashing as we go (flushed + fsynced). -------
            # copy_with_sha256 deletes the .part itself if the copy fails or is cancelled.
            try:
                copied_sha, size = copy_with_sha256(
                    source, part, progress=progress, cancel=cancel, message=f"Copying {source.name}"
                )
            except FileExistsError as error:
                # A leftover .part from a crashed earlier attempt. It is not ours: leave it.
                raise StorageError(
                    f"An unfinished copy of {source.name} is already in the library folder, "
                    "so SCONE did not overwrite it. Please try the import again.",
                    detail=f"part file exists: {part}",
                ) from error
            except OSError as error:
                raise _copy_error(source, error) from error

            # From here on the .part file exists and belongs to us: any failure removes it.
            try:
                # --- Step 3: did we copy exactly what F1 fingerprinted? -------------------
                if copied_sha != expected:
                    raise IntegrityError(
                        f"The copy of {source.name} did not match the original, so it was "
                        "discarded and nothing was saved. The original may have changed while "
                        "it was being copied. Please try again.",
                        detail=f"expected {expected}, copied {copied_sha}",
                    )
                # Last chance to cancel before the copy becomes visible in the library.
                check_cancelled(cancel)

                # --- Step 4: rename .part -> final name, never overwriting. ---------------
                _rename_no_overwrite(part, final)
            finally:
                part.unlink(missing_ok=True)  # no-op after a successful rename

            # --- Step 5: re-read the final copy from disk and check it again. -------------
            self._verify_final_copy(final, expected, source.name, progress, cancel)
        except BaseException:
            _remove_empty_folders(created_dirs)
            raise

        return StoredFile(library_path=library_path, sha256=copied_sha, size_bytes=size)

    def _verify_final_copy(
        self,
        final: Path,
        expected: str,
        source_name: str,
        progress: ProgressCallback | None,
        cancel: CancelToken | None,
    ) -> None:
        """Step 5 of :meth:`store`: re-hash the stored copy and compare (decision Q17).

        * Cancelled: the copy is removed. It is not in the catalogue yet, so keeping it would
          leave an orphan file nobody knows about.
        * Mismatch or unreadable: the copy is KEPT for inspection (something is wrong with the
          drive) and IntegrityError is raised, so it is never reported as stored.
        """
        try:
            final_sha = sha256_file(final, progress=progress, cancel=cancel)
        except OperationCancelledError:
            final.unlink(missing_ok=True)
            raise
        except UnreadableFileError as error:
            raise IntegrityError(
                f"The copy of {source_name} could not be read back from the library to check "
                f"it, so the import was NOT completed. The copy is kept at {final} for "
                "inspection. The library drive may be faulty.",
                detail=error.detail,
            ) from error
        if final_sha != expected:
            raise IntegrityError(
                f"The copy of {source_name} changed after it was saved, so the import was NOT "
                f"completed. The copy is kept at {final} for inspection. The library drive "
                "may be faulty.",
                detail=f"expected {expected}, re-hash {final_sha}",
            )

    def write_sidecar(self, recording: Recording, frame_timing: FrameTiming | None = None) -> Path:
        """Write (or replace) ``<ID>.json`` next to the stored file.

        Content: ``scone.models.build_sidecar(recording, frame_timing)`` as indented UTF-8 JSON.
        Write to a temporary file and ``os.replace`` it so a crash never leaves half a sidecar.
        Replacing the sidecar (after an edit) is allowed; replacing a recording is not.

        Returns:
            Absolute path of the sidecar.

        Errors:
            StorageError.
        """
        sidecar = self.sidecar_path(recording)

        # Turn the recording into JSON text FIRST, before touching the disk, so a problem
        # with the data can never leave a damaged file behind.
        try:
            # ensure_ascii (the default) writes characters such as "µ" as µ. Every JSON
            # reader understands that, including older MATLAB versions whose fileread does not
            # assume UTF-8. allow_nan=False refuses NaN/Infinity, which are not valid JSON and
            # which MATLAB's jsondecode and other tools may reject.
            text = json.dumps(build_sidecar(recording, frame_timing), indent=2, allow_nan=False)
        except ValueError as error:
            raise StorageError(
                f"The details file for {recording.recording_id} could not be written because "
                "some of its values are not valid numbers.",
                detail=str(error),
            ) from error

        try:
            sidecar.parent.mkdir(parents=True, exist_ok=True)
            _write_text_atomically(sidecar, text + "\n")
        except OSError as error:
            raise StorageError(
                f"The details file for {recording.recording_id} could not be saved in the "
                "library. Check that the library drive is connected and that you have "
                "permission to write to it.",
                detail=f"{sidecar}: {error}",
            ) from error
        return sidecar

    def read_frame_timing(self, recording: Recording) -> FrameTiming | None:
        """Return the frame timing saved in the recording's sidecar, or None if there is none.

        Errors:
            StorageError if the sidecar exists but cannot be read.
        """
        sidecar = self.sidecar_path(recording)
        if not sidecar.exists():
            return None
        # Deliberately check only what we need (valid JSON, a schema version we understand and
        # the frame timing), not every field. RecordService reads the timing and then rewrites
        # the sidecar when details are edited, so a small problem elsewhere in the file must
        # not stop the user from fixing the record.
        try:
            content = json.loads(sidecar.read_text(encoding="utf-8"))
            if not isinstance(content, dict):
                raise ValueError("sidecar is not a JSON object")
            version = content.get("schema_version")
            if version != SIDECAR_SCHEMA_VERSION:
                raise ValueError(f"unsupported schema_version {version!r}")
            timing = content.get("frame_timing")
            return FrameTiming.from_dict(timing) if timing is not None else None
        except (OSError, ValueError, KeyError, TypeError) as error:
            # OSError: cannot open; ValueError: bad JSON / bad UTF-8 / wrong version / bad
            # numbers; KeyError, TypeError: frame_timing has the wrong shape.
            raise StorageError(
                f"The details file for {recording.recording_id} could not be read. It may be "
                "damaged.",
                detail=f"{sidecar}: {type(error).__name__}: {error}",
            ) from error

    def sidecar_path(self, recording: Recording) -> Path:
        """Absolute path of ``<ID>.json``, in the same folder as the recording's .cine copy.

        Errors:
            StorageError if the library path is unsafe or the ID cannot be a file name.
        """
        recording_id = recording.recording_id
        # The ID becomes a file name, so it must not contain characters that could add
        # folders ("/", "\") or that Windows forbids, and must not be "." or "..".
        if (
            not recording_id
            or recording_id in (".", "..")
            or _UNSAFE_FILENAME_CHARS.search(recording_id)
        ):
            raise StorageError(
                "This recording's ID cannot be used as a file name, so its details file "
                "could not be found. The library database may be damaged.",
                detail=f"recording_id={recording_id!r}",
            )
        return self.absolute_path(recording.library_path).with_name(f"{recording_id}.json")

    def absolute_path(self, library_path: str) -> Path:
        """Turn a library path (relative) into an absolute path under the root.

        Errors:
            StorageError if the path would point outside the library root (e.g. "../x").
        """
        # Why this matters: library paths come from the database and sidecar files. If one
        # were corrupted or edited to "../../somewhere", we must not read, export or write a
        # file outside the library.
        refused = StorageError(
            "That recording's location is not inside the library folder, so SCONE will not "
            "open it. The library database may be damaged.",
            detail=f"library_path={library_path!r} root={self.root}",
        )
        parts = PurePosixPath(library_path).parts
        # Reject: empty paths, absolute paths ("/etc/x"), Windows drives ("C:/x") and
        # backslashes (library paths always use "/"; on Windows "\" would act as a separator
        # and could sneak a ".." past us).
        if (
            not parts
            or PurePosixPath(library_path).is_absolute()
            or "\\" in library_path
            or ":" in parts[0]
        ):
            raise refused

        root = Path(os.path.abspath(self.root))
        # abspath tidies the path, resolving any ".." segments in the text.
        candidate = Path(os.path.abspath(root.joinpath(*parts)))
        # Final check: after resolving symbolic links too, is it still under the root (and
        # not the root itself)?
        real_root = root.resolve()
        real_candidate = candidate.resolve()
        if real_candidate == real_root or not real_candidate.is_relative_to(real_root):
            raise refused
        return candidate


# --------------------------------------------------------------------------------------
# Small helpers
# --------------------------------------------------------------------------------------


def _nearest_existing_folder(path: Path) -> Path:
    """Walk up from ``path`` until we reach a folder that exists (at worst the drive root)."""
    current = Path(os.path.abspath(path))
    while not current.exists() and current.parent != current:
        current = current.parent
    return current


def _gb(num_bytes: int) -> str:
    """Format a byte count for people, e.g. 12_884_901_888 -> "12.0 GB"."""
    return f"{num_bytes / _BYTES_PER_GB:.1f} GB"


def _rename_no_overwrite(part: Path, final: Path) -> None:
    """Move ``part`` to ``final``, refusing if ``final`` exists. Never overwrites.

    * Windows: ``os.rename`` already refuses to replace an existing file, atomically.
    * macOS/Linux: ``os.rename`` would silently REPLACE an existing file, so instead we
      create a hard link (a second name for the same data). ``os.link`` refuses atomically if
      the name exists. The .part name is then removed by the caller, leaving one name.
      Some network drives do not support hard links; there we fall back to checking that
      the name is free and renaming. That leaves a tiny window in which another program
      could create the same name, but recording IDs are unique so in practice it cannot
      happen.
    """
    exists_error = StorageError(
        f"A recording named {final.name} appeared in the library while copying, so the copy "
        "was discarded and nothing was overwritten.",
        detail=f"destination exists: {final}",
    )
    try:
        if os.name == "nt":
            os.rename(part, final)
            return
        try:
            os.link(part, final)
        except FileExistsError:
            raise
        except OSError:
            # Hard links not supported on this drive: check, then rename.
            if final.exists():
                raise exists_error from None
            os.rename(part, final)
    except FileExistsError as error:
        raise exists_error from error
    except OSError as error:
        raise StorageError(
            f"The copy of {part.name.removesuffix(PART_SUFFIX)} could not be moved into place "
            "in the library, so nothing was saved.",
            detail=f"rename {part} -> {final}: {error}",
        ) from error


def _copy_error(source: Path, error: OSError) -> StorageError:
    """Turn a problem WRITING the library copy into a plain-language error."""
    if error.errno == errno.ENOSPC:
        return InsufficientSpaceError(
            f"The library drive ran out of space while copying {source.name}, so nothing "
            "was saved. Free up space, then try again.",
            detail=str(error),
        )
    return StorageError(
        f"{source.name} could not be copied into the library, so nothing was saved. "
        "Check that the library drive is connected and that you have permission to write "
        "to it.",
        detail=str(error),
    )


def _missing_folders(folder: Path) -> list[Path]:
    """Folders from ``folder`` upwards that do not exist yet, deepest first."""
    missing = []
    current = folder
    while not current.exists() and current.parent != current:
        missing.append(current)
        current = current.parent
    return missing


def _remove_empty_folders(folders: list[Path]) -> None:
    """Best effort: remove folders we created, deepest first, but only while they are empty
    (``os.rmdir`` refuses non-empty folders, so this can never delete anyone's files)."""
    for folder in folders:
        try:
            folder.rmdir()
        except OSError:
            return


def _write_text_atomically(path: Path, text: str) -> None:
    """Replace ``path`` with ``text`` so that readers only ever see the old or the new file.

    1. Write to a uniquely named temporary file in the SAME folder (so the final step is a
       rename within one drive, which the operating system does in one go).
    2. flush + fsync, so the new content is really on disk.
    3. ``os.replace`` swaps it into place, replacing any old version in one step.

    If anything fails, the temporary file is deleted and the old file is left as it was. A
    crash part-way leaves at worst a stray ``.tmp`` file, never half a sidecar.
    """
    handle, temp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    temp = Path(temp_name)
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as file:
            file.write(text)
            file.flush()
            os.fsync(file.fileno())
        os.replace(temp, path)
    except BaseException:
        temp.unlink(missing_ok=True)
        raise
