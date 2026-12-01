"""Fake for F2 (metadata extractor). Owned by the F2 owner."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from scone.errors import MetadataExtractionError
from scone.models import CameraMetadata, FrameTiming

#: Camera settings of the lab file 30359.cine (values verified with cinereader 1.4.3).
SAMPLE_CAMERA_30359 = CameraMetadata(
    frame_rate_fps=180_000.0,
    exposure_us=0.4,
    width_px=512,
    height_px=384,
    bit_depth=12,
    storage_bits_per_pixel=16,
    frames_saved=213,
    frames_recorded=191_844,
    first_frame_number=55_217,
    post_trigger_frames=187_200,
    trigger_time_utc=datetime(2026, 2, 6, 18, 15, 19, 519872, tzinfo=UTC),
    camera_serial="30359",
    camera_model="Phantom TMX 6410",
    software_version="804",
    description=None,
)


class FakeMetadataExtractor:
    """Returns the same camera settings for every file, without opening it.

    Args:
        camera: What :meth:`extract` returns (default: the 30359.cine values).
        fail_for: File names for which :meth:`extract` raises MetadataExtractionError.
        timing_fails: If True, :meth:`extract_frame_timing` raises (to test the warning path).
    """

    def __init__(
        self,
        camera: CameraMetadata = SAMPLE_CAMERA_30359,
        fail_for: set[str] | None = None,
        timing_fails: bool = False,
    ) -> None:
        self.camera = camera
        self.fail_for = fail_for or set()
        self.timing_fails = timing_fails

    def extract(self, path: Path) -> CameraMetadata:
        if path.name in self.fail_for:
            raise MetadataExtractionError(detail=f"fake failure for {path.name}")
        return self.camera

    def extract_frame_timing(self, path: Path) -> FrameTiming | None:
        if self.timing_fails:
            raise MetadataExtractionError(detail="fake timing failure")
        first = self.camera.first_frame_number or 0
        count = min(self.camera.frames_saved or 0, 5)
        rate = self.camera.frame_rate_fps or 1.0
        frame_numbers = tuple(first + i for i in range(count))
        times_us = tuple(n * 1e6 / rate for n in frame_numbers)
        return FrameTiming(frame_numbers=frame_numbers, time_from_trigger_us=times_us)
