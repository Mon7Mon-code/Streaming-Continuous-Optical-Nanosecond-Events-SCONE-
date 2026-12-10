"""F2 Camera metadata extraction: acceptance tests.

Owner: TBD. Remove the skip mark from each test as you make it pass.

Unit tests should not need a real file: monkeypatch ``cinereader.read_metadata`` to return a
simple object with the attributes you need (``types.SimpleNamespace``). The real-file checks
live in tests/integration/test_sample_cine.py.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from scone.errors import MetadataExtractionError
from scone.metadata.extractor import CineMetadataExtractor

# TriggerTime of 30359.cine as read by cinereader 1.4.3.
TRIGGER_30359 = 7603817486120015063


def fake_metadata(**overrides) -> SimpleNamespace:
    values = dict(
        FrameRate=180000.0,
        ExposureTime=0.4,
        ImWidth=512,
        ImHeight=384,
        RealBPP=12,
        biBitCount=16,
        ImageCount=213,
        TotalImageCount=191844,
        FirstImageNo=55217,
        PostTrigger=187200,
        TriggerTime=TRIGGER_30359,
        Serial=30359,
        CameraModel="Phantom TMX 6410",
        SoftwareVersion=804,
    )
    values.update(overrides)
    return SimpleNamespace(**values)


@pytest.fixture
def patched_reader(monkeypatch):
    import cinereader

    def install(metadata=None, error: Exception | None = None):
        def read_metadata(path):
            if error is not None:
                raise error
            return metadata

        monkeypatch.setattr(cinereader, "read_metadata", read_metadata)

    return install


def test_all_fields_are_mapped(patched_reader):
    patched_reader(fake_metadata())
    camera = CineMetadataExtractor().extract(Path("x.cine"))
    assert camera.frame_rate_fps == 180000.0
    assert camera.exposure_us == 0.4
    assert (camera.width_px, camera.height_px) == (512, 384)
    assert (camera.bit_depth, camera.storage_bits_per_pixel) == (12, 16)
    assert (camera.frames_saved, camera.frames_recorded) == (213, 191844)
    assert camera.first_frame_number == 55217
    assert camera.camera_serial == "30359"
    assert camera.camera_model == "Phantom TMX 6410"
    assert camera.software_version == "804"


def test_trigger_time_is_decoded_to_utc(patched_reader):
    patched_reader(fake_metadata())
    trigger = CineMetadataExtractor().extract(Path("x.cine")).trigger_time_utc
    assert trigger.tzinfo is not None
    assert trigger.replace(microsecond=0) == datetime(2026, 2, 6, 18, 15, 19, tzinfo=UTC)


@pytest.mark.parametrize("raw", [0, None])
def test_unknown_trigger_time_becomes_none(patched_reader, raw):
    patched_reader(fake_metadata(TriggerTime=raw))
    assert CineMetadataExtractor().extract(Path("x.cine")).trigger_time_utc is None


def test_malformed_value_becomes_plain_language_error(patched_reader):
    patched_reader(fake_metadata(ImWidth="not a number"))
    with pytest.raises(MetadataExtractionError) as info:
        CineMetadataExtractor().extract(Path("x.cine"))
    assert "not a number" in (info.value.detail or "")


def test_missing_attributes_become_none(patched_reader):
    metadata = fake_metadata()
    del metadata.PostTrigger
    del metadata.CameraModel
    patched_reader(metadata)
    camera = CineMetadataExtractor().extract(Path("x.cine"))
    assert camera.post_trigger_frames is None
    assert camera.camera_model is None
    assert camera.description is None


def test_reader_failure_becomes_plain_language_error(patched_reader):
    patched_reader(error=OSError("bad header"))
    with pytest.raises(MetadataExtractionError) as info:
        CineMetadataExtractor().extract(Path("x.cine"))
    assert "bad header" in (info.value.detail or "")


def test_frames_are_never_loaded(patched_reader, monkeypatch):
    import cinereader

    def forbidden(*args, **kwargs):
        raise AssertionError("frame data must not be loaded")

    for name in ("read", "read_image", "read_image_range"):
        monkeypatch.setattr(cinereader, name, forbidden)
    patched_reader(fake_metadata())
    CineMetadataExtractor().extract(Path("x.cine"))


def test_frame_timing_has_one_time_per_saved_frame(monkeypatch, patched_reader):
    import cinereader

    patched_reader(fake_metadata(ImageCount=3, FirstImageNo=10))
    monkeypatch.setattr(cinereader, "read_time_from_trigger", lambda md, path: [55.5, 61.1, 66.6])
    timing = CineMetadataExtractor().extract_frame_timing(Path("x.cine"))
    assert timing.frame_numbers == (10, 11, 12)
    assert timing.time_from_trigger_us == (55.5, 61.1, 66.6)


def test_file_without_time_block_gives_no_frame_timing(monkeypatch, patched_reader):
    import cinereader

    patched_reader(fake_metadata())

    def no_time_block(md, path):
        raise UnboundLocalError("times")  # what cinereader 1.4.3 does

    monkeypatch.setattr(cinereader, "read_time_from_trigger", no_time_block)
    assert CineMetadataExtractor().extract_frame_timing(Path("x.cine")) is None


@pytest.mark.parametrize(
    ("first_frame", "from_cinereader", "expected"),
    [
        # Trigger at hh:mm:59.9, frames 0.2 s later in the next minute: cinereader is 60 s low.
        (200, [-59_800_000.0, -59_799_000.0], [200_000.0, 201_000.0]),
        # Trigger at hh:mm:00.1, pre-trigger frames in the previous minute: 60 s high.
        (-200, [59_800_000.0, 59_801_000.0], [-200_000.0, -199_000.0]),
        # Trigger at hh:mm:00.0, recording crosses into the next minute part-way through.
        (59_999, [59_999_000.0, 0.0], [59_999_000.0, 60_000_000.0]),
    ],
)
def test_frame_times_are_corrected_across_a_minute_boundary(
    monkeypatch, patched_reader, first_frame, from_cinereader, expected
):
    import cinereader

    patched_reader(fake_metadata(FrameRate=1000.0, ImageCount=2, FirstImageNo=first_frame))
    monkeypatch.setattr(cinereader, "read_time_from_trigger", lambda md, path: from_cinereader)
    timing = CineMetadataExtractor().extract_frame_timing(Path("x.cine"))
    assert timing.time_from_trigger_us == pytest.approx(expected)


def test_frame_times_are_left_alone_without_a_frame_rate(monkeypatch, patched_reader):
    import cinereader

    patched_reader(fake_metadata(FrameRate=None, ImageCount=2, FirstImageNo=200))
    monkeypatch.setattr(cinereader, "read_time_from_trigger", lambda md, path: [-59.8e6, -59.7e6])
    timing = CineMetadataExtractor().extract_frame_timing(Path("x.cine"))
    assert timing.time_from_trigger_us == (-59.8e6, -59.7e6)


def test_frame_timing_failure_becomes_plain_language_error(monkeypatch, patched_reader):
    import cinereader

    patched_reader(fake_metadata())

    def broken_time_block(md, path):
        raise ValueError("cannot reshape array")

    monkeypatch.setattr(cinereader, "read_time_from_trigger", broken_time_block)
    with pytest.raises(MetadataExtractionError) as info:
        CineMetadataExtractor().extract_frame_timing(Path("x.cine"))
    assert "cannot reshape array" in (info.value.detail or "")
