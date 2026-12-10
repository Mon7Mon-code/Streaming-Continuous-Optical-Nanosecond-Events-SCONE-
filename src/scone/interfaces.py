"""Interfaces (Protocols) between the services and the five features.

FROZEN after the skeleton commit.

The services in ``scone.services`` only ever talk to these Protocols, never to a concrete
class. That is what lets each feature be developed against a fake (``scone.fakes``) and
swapped for the real implementation when it lands. ``tests/test_fakes_contract.py`` checks
that the real classes and the fakes both match these method names and parameters.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import datetime
from pathlib import Path
from typing import Protocol, runtime_checkable

from scone.models import (
    CameraMetadata,
    ExperimentMetadata,
    FrameTiming,
    Recording,
    RecordingStatus,
    SearchQuery,
    StoredFile,
    ValidationResult,
)
from scone.progress import CancelToken, ProgressCallback

#: Look up a checksum in the catalogue: returns the existing recording ID, or None.
ChecksumLookup = Callable[[str], str | None]

#: Make a new unique recording ID from the current UTC time.
IdFactory = Callable[[datetime], str]


@runtime_checkable
class Validator(Protocol):
    """F1: decide whether a file may be imported."""

    def validate(
        self,
        path: Path,
        find_by_checksum: ChecksumLookup,
        progress: ProgressCallback | None = None,
        cancel: CancelToken | None = None,
    ) -> ValidationResult: ...


@runtime_checkable
class MetadataExtractor(Protocol):
    """F2: read camera settings (and optionally per-frame times) from a .cine file."""

    def extract(self, path: Path) -> CameraMetadata: ...

    def extract_frame_timing(self, path: Path) -> FrameTiming | None: ...


@runtime_checkable
class LibraryStorage(Protocol):
    """F4: the folder of stored recordings and their sidecar files."""

    def ensure_free_space(self, required_bytes: int) -> None: ...

    def store(
        self,
        source: Path,
        recording_id: str,
        imported_at_utc: datetime,
        expected_sha256: str,
        progress: ProgressCallback | None = None,
        cancel: CancelToken | None = None,
    ) -> StoredFile: ...

    def write_sidecar(
        self, recording: Recording, frame_timing: FrameTiming | None = None
    ) -> Path: ...

    def read_frame_timing(self, recording: Recording) -> FrameTiming | None: ...

    def absolute_path(self, library_path: str) -> Path: ...


@runtime_checkable
class Exporter(Protocol):
    """F4: make NEW copies of recordings and metadata outside the library."""

    def export_recording(
        self,
        recording: Recording,
        destination_dir: Path,
        progress: ProgressCallback | None = None,
        cancel: CancelToken | None = None,
    ) -> Path: ...

    def export_csv(self, recordings: Sequence[Recording], csv_path: Path) -> Path: ...


@runtime_checkable
class Catalogue(Protocol):
    """F3: the searchable SQLite record of every stored recording."""

    def initialise(self) -> None: ...

    def add(self, recording: Recording) -> None: ...

    def get(self, recording_id: str) -> Recording: ...

    def find_by_checksum(self, sha256: str) -> Recording | None: ...

    def search(self, query: SearchQuery) -> list[Recording]: ...

    def update_experiment(
        self,
        recording_id: str,
        experiment: ExperimentMetadata,
        status: RecordingStatus,
        updated_at_utc: datetime,
    ) -> Recording: ...

    def distinct_values(self, field_name: str) -> list[str]: ...

    def close(self) -> None: ...
