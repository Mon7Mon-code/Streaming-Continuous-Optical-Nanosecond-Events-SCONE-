"""Optional integration tests against REAL lab recordings. Skipped unless configured.

Set ``SCONE_SAMPLE_CINE`` to one or more .cine paths separated by the OS path separator
(";" on Windows, ":" elsewhere), for example in PowerShell::

    $env:SCONE_SAMPLE_CINE = "C:\\data\\another_test30359.cine;C:\\data\\30359.cine"
    pytest tests/integration -v

The files are only READ (never copied into the repo, never modified). Known values are
checked for files with these names; any other file gets the generic checks only.
Tests that call a feature which has not landed yet are skipped, not failed.
"""

from __future__ import annotations

import os
from datetime import UTC, datetime
from pathlib import Path

import pytest

ENV_VAR = "SCONE_SAMPLE_CINE"

#: Values confirmed by the team and by cinereader 1.4.3 (read-only) on 2026-12-01.
KNOWN = {
    "another_test30359.cine": dict(
        frame_rate_fps=180_000.0,
        exposure_us=0.2,  # 200 ns
        width_px=256,
        height_px=256,
        bit_depth=12,
        frames_saved=254,
        frames_recorded=331_753,
        camera_serial="30359",
        file_size_bytes=33_312_228,
    ),
    "30359.cine": dict(
        frame_rate_fps=180_000.0,
        exposure_us=0.4,  # 400 ns; cinereader computes ShutterNs / 1000
        width_px=512,
        height_px=384,
        bit_depth=12,
        storage_bits_per_pixel=16,
        frames_saved=213,
        frames_recorded=191_844,
        camera_serial="30359",
        camera_model="Phantom TMX 6410",
        trigger_time_utc=datetime(2026, 2, 6, 18, 15, 19, tzinfo=UTC),
        file_size_bytes=83_773_468,
    ),
}


def sample_paths() -> list[Path]:
    value = os.environ.get(ENV_VAR, "")
    return [Path(part) for part in value.split(os.pathsep) if part.strip()]


pytestmark = pytest.mark.skipif(not sample_paths(), reason=f"{ENV_VAR} not set")

PATHS = sample_paths() or [Path("unset.cine")]


def _call_feature(function, *args):
    try:
        return function(*args)
    except NotImplementedError as error:
        pytest.skip(f"feature not implemented yet: {error}")


@pytest.mark.parametrize("path", PATHS, ids=lambda p: p.name)
def test_sample_file_exists_and_is_cine(path: Path):
    assert path.is_file(), f"{ENV_VAR} points to a missing file: {path}"
    with path.open("rb") as handle:
        assert handle.read(2) == b"CI"
    expected = KNOWN.get(path.name, {}).get("file_size_bytes")
    if expected is not None:
        assert path.stat().st_size == expected


@pytest.mark.parametrize("path", PATHS, ids=lambda p: p.name)
def test_cinereader_still_exposes_the_verified_attributes(path: Path):
    """Guards the F2 field map against a cinereader upgrade renaming things."""
    import cinereader

    metadata = cinereader.read_metadata(str(path))
    for name in (
        "FrameRate",
        "ExposureTime",
        "ImWidth",
        "ImHeight",
        "RealBPP",
        "biBitCount",
        "TotalImageCount",
        "ImageCount",
        "FirstImageNo",
        "PostTrigger",
        "TriggerTime",
        "TriggerTime_displ",
        "Serial",
        "CameraModel",
        "SoftwareVersion",
        "OffImageOffsets",
        "biSizeImage",
    ):
        assert hasattr(metadata, name), name


@pytest.mark.parametrize("path", PATHS, ids=lambda p: p.name)
def test_extractor_returns_known_values(path: Path):
    from scone.metadata.extractor import CineMetadataExtractor

    camera = _call_feature(CineMetadataExtractor().extract, path)
    for field_name, expected in KNOWN.get(path.name, {}).items():
        if field_name == "file_size_bytes":
            continue
        actual = getattr(camera, field_name)
        if field_name == "trigger_time_utc":
            actual = actual.replace(microsecond=0)
        assert actual == expected, field_name


@pytest.mark.parametrize("path", PATHS, ids=lambda p: p.name)
def test_extractor_frame_timing_has_one_entry_per_saved_frame(path: Path):
    from scone.metadata.extractor import CineMetadataExtractor

    timing = _call_feature(CineMetadataExtractor().extract_frame_timing, path)
    if timing is not None and path.name in KNOWN:
        assert len(timing.frame_numbers) == KNOWN[path.name]["frames_saved"]


@pytest.mark.parametrize("path", PATHS, ids=lambda p: p.name)
def test_validator_accepts_complete_file_without_modifying_it(path: Path):
    from scone.importer.validator import CineValidator

    before = (path.stat().st_size, path.stat().st_mtime_ns)
    result = _call_feature(CineValidator().validate, path, lambda sha: None)
    assert result.ok, result.issues
    assert result.expected_size == result.actual_size == path.stat().st_size
    assert (path.stat().st_size, path.stat().st_mtime_ns) == before


def test_known_files_differ():
    """Both lab files have different sizes and frame counts, so fields must vary."""
    a, b = KNOWN["another_test30359.cine"], KNOWN["30359.cine"]
    assert a["frames_saved"] != b["frames_saved"]
    assert a["file_size_bytes"] != b["file_size_bytes"]
