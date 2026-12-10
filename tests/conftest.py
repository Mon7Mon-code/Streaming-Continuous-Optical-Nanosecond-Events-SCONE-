"""Shared test fixtures. No real .cine files are ever used here (they are never committed).

Synthetic "recordings" are small byte files whose names end in .cine; they are good enough
for the fakes. Feature owners who need real header bytes should build them in their own test
helper (see docs/FEATURES.md, F1).
"""

from __future__ import annotations

import os

# Qt must run without a display in CI. Set before anything imports PySide6.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from datetime import UTC, date, datetime  # noqa: E402
from pathlib import Path  # noqa: E402

import pytest  # noqa: E402

from scone.fakes import (  # noqa: E402
    SAMPLE_CAMERA_30359,
    FakeCatalogue,
    FakeExporter,
    FakeLibraryStorage,
    FakeMetadataExtractor,
    FakeValidator,
    SequentialIdFactory,
)
from scone.models import ExperimentMetadata, Recording, RecordingStatus  # noqa: E402
from scone.services import ImportService, RecordService  # noqa: E402

#: A fixed "now" so IDs and timestamps are predictable.
FIXED_NOW = datetime(2026, 12, 1, 14, 32, 5, tzinfo=UTC)


def fixed_clock() -> datetime:
    return FIXED_NOW


@pytest.fixture
def library_root(tmp_path: Path) -> Path:
    return tmp_path / "library"


@pytest.fixture
def make_cine_file(tmp_path: Path):
    """Factory: make a small synthetic file. NOT a valid .cine -- only for fakes."""

    def _make(name: str = "run01.cine", size: int = 1024) -> Path:
        path = tmp_path / "incoming" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"CI" + bytes(size - 2))
        return path

    return _make


@pytest.fixture
def complete_experiment() -> ExperimentMetadata:
    return ExperimentMetadata(
        experiment_date=date(2026, 2, 6),
        operator="Test Operator",
        sample_type="SonoVue",
        pressure_kpa=300.0,
        frequency_mhz=1.0,
        pulse_length_cycles=10.0,
        notes="synthetic test data",
        tags=("good run",),
    )


@pytest.fixture
def incomplete_experiment() -> ExperimentMetadata:
    return ExperimentMetadata(operator="Test Operator")


@pytest.fixture
def make_recording(complete_experiment):
    """Factory: a valid Recording with overridable fields."""

    def _make(**overrides) -> Recording:
        values = dict(
            recording_id="SCN-20261201-143205-0001",
            original_filename="run01.cine",
            source_path="C:/incoming/run01.cine",
            library_path="2026/2026-12-01/SCN-20261201-143205-0001__run01.cine",
            file_size_bytes=1024,
            sha256="a" * 64,
            imported_at_utc=FIXED_NOW,
            updated_at_utc=FIXED_NOW,
            status=RecordingStatus.STORED,
            camera=SAMPLE_CAMERA_30359,
            experiment=complete_experiment,
        )
        values.update(overrides)
        return Recording(**values)

    return _make


@pytest.fixture
def fake_catalogue() -> FakeCatalogue:
    return FakeCatalogue()


@pytest.fixture
def fake_storage(library_root: Path) -> FakeLibraryStorage:
    return FakeLibraryStorage(library_root)


@pytest.fixture
def fake_extractor() -> FakeMetadataExtractor:
    return FakeMetadataExtractor()


@pytest.fixture
def fake_validator() -> FakeValidator:
    return FakeValidator()


@pytest.fixture
def import_service(fake_validator, fake_extractor, fake_storage, fake_catalogue) -> ImportService:
    return ImportService(
        validator=fake_validator,
        extractor=fake_extractor,
        storage=fake_storage,
        catalogue=fake_catalogue,
        id_factory=SequentialIdFactory(),
        clock=fixed_clock,
    )


@pytest.fixture
def record_service(fake_catalogue, fake_storage) -> RecordService:
    return RecordService(fake_catalogue, fake_storage, FakeExporter(fake_storage), fixed_clock)
