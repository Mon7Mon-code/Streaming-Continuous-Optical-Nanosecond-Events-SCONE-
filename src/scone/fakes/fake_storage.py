"""Fakes for F4 (library storage and exporter). Owned by the F4 owner.

FakeLibraryStorage keeps everything in memory: it does NOT copy files. FakeExporter writes
small placeholder files into the destination folder so the UI can show something.
"""

from __future__ import annotations

import csv
import json
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath

from scone.errors import ExportError, InsufficientSpaceError, StorageError
from scone.models import FrameTiming, Recording, StoredFile, build_sidecar
from scone.progress import CancelToken, ProgressCallback, check_cancelled, report
from scone.storage.export import CSV_COLUMNS, csv_row


class FakeLibraryStorage:
    """In-memory library.

    Args:
        root: Pretend library root (used only to build absolute paths).
        free_bytes: Free space to report; ``ensure_free_space`` fails above it.
        fail_on_store: If True, :meth:`store` raises StorageError.
        fail_on_sidecar: If True, :meth:`write_sidecar` raises StorageError.

    Attributes:
        stored: library_path -> StoredFile for every "copied" file.
        sidecars: recording_id -> sidecar dict (what would be written as JSON).
    """

    def __init__(
        self,
        root: Path,
        free_bytes: int = 10**15,
        fail_on_store: bool = False,
        fail_on_sidecar: bool = False,
    ) -> None:
        self.root = root
        self.free_bytes = free_bytes
        self.fail_on_store = fail_on_store
        self.fail_on_sidecar = fail_on_sidecar
        self.stored: dict[str, StoredFile] = {}
        self.sidecars: dict[str, dict] = {}

    def ensure_free_space(self, required_bytes: int) -> None:
        if required_bytes > self.free_bytes:
            raise InsufficientSpaceError(
                f"The library drive is full: {required_bytes} bytes needed, "
                f"{self.free_bytes} bytes free."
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
        check_cancelled(cancel)
        if self.fail_on_store:
            raise StorageError(detail="fake copy failure")
        day = imported_at_utc.astimezone(UTC)
        library_path = str(
            PurePosixPath(f"{day:%Y}", f"{day:%Y-%m-%d}", f"{recording_id}__{source.name}")
        )
        if library_path in self.stored:
            raise StorageError(f"{library_path} already exists; nothing was overwritten.")
        size = source.stat().st_size if source.exists() else 0
        report(progress, size, size, f"Copied {source.name}")
        stored = StoredFile(library_path=library_path, sha256=expected_sha256, size_bytes=size)
        self.stored[library_path] = stored
        return stored

    def write_sidecar(self, recording: Recording, frame_timing: FrameTiming | None = None) -> Path:
        if self.fail_on_sidecar:
            raise StorageError(detail="fake sidecar failure")
        self.sidecars[recording.recording_id] = build_sidecar(recording, frame_timing)
        return self.absolute_path(recording.library_path).with_name(
            f"{recording.recording_id}.json"
        )

    def read_frame_timing(self, recording: Recording) -> FrameTiming | None:
        sidecar = self.sidecars.get(recording.recording_id, {})
        timing = sidecar.get("frame_timing")
        return FrameTiming.from_dict(timing) if timing else None

    def absolute_path(self, library_path: str) -> Path:
        return self.root.joinpath(*PurePosixPath(library_path).parts)


class FakeExporter:
    """Writes a placeholder .cine (text, not a real recording) and the JSON sidecar.

    Attributes:
        exported: Every recording ID exported, in order.
    """

    def __init__(self, storage: FakeLibraryStorage) -> None:
        self.storage = storage
        self.exported: list[str] = []

    def export_recording(
        self,
        recording: Recording,
        destination_dir: Path,
        progress: ProgressCallback | None = None,
        cancel: CancelToken | None = None,
    ) -> Path:
        check_cancelled(cancel)
        destination_dir.mkdir(parents=True, exist_ok=True)
        cine_copy = destination_dir / f"{recording.recording_id}__{recording.original_filename}"
        json_copy = destination_dir / f"{recording.recording_id}.json"
        if cine_copy.exists() or json_copy.exists():
            raise ExportError(f"{cine_copy.name} already exists in {destination_dir}.")
        cine_copy.write_text("FAKE EXPORT - not a real recording\n", encoding="utf-8")
        timing = self.storage.read_frame_timing(recording)
        json_copy.write_text(json.dumps(build_sidecar(recording, timing), indent=2), "utf-8")
        report(progress, 1, 1, f"Exported {recording.recording_id}")
        self.exported.append(recording.recording_id)
        return cine_copy

    def export_csv(self, recordings: Sequence[Recording], csv_path: Path) -> Path:
        if csv_path.exists():
            raise ExportError(f"{csv_path.name} already exists.")
        # Same columns and formatting as the real Exporter, so the UI shows the same file.
        with csv_path.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=CSV_COLUMNS)
            writer.writeheader()
            writer.writerows(csv_row(r) for r in recordings)
        return csv_path
