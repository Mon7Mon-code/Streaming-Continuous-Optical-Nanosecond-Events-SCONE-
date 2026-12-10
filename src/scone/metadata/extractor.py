"""F2 Camera metadata extraction: a cinereader adapter (US-05).

Owner: Ryan. See docs/FEATURES.md, section F2, and README.md in this folder.

Implements :class:`scone.interfaces.MetadataExtractor`.

What was verified on 2026-12-01 (cinereader 1.4.3, Python 3.11, files another_test30359.cine
and 30359.cine, read-only):

* Public functions: ``read_metadata(cine_path)``, ``read_timestamps(metadata, cine_path)``,
  ``read_time_from_trigger(metadata, cine_path)``, ``read(cine_path, start=0, count=-1)``,
  ``read_image``, ``read_image_range``. NOTE: ``read_timestamps`` takes the METADATA object
  first, then the path.
* ``read_metadata`` reads only the headers (about 17 ms and about 32 kB peak memory for an
  83 MB file). It never reads pixel data. Use it.
* NEVER call ``read``, ``read_image`` or ``read_image_range`` here: they load frames into
  memory (a full recording can be tens of GB).
* ``import cinereader`` also imports numba, which is slow (about 1 s). Import it inside the
  methods, not at module level, so the app starts quickly.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from scone.errors import MetadataExtractionError
from scone.models import CameraMetadata, FrameTiming

#: How each CameraMetadata field maps to a cinereader 1.4.3 MetaData attribute.
#: "VERIFIED" = attribute exists and gave the expected value on both lab files.
CINEREADER_FIELD_MAP: dict[str, tuple[str, str]] = {
    # CameraMetadata field: (cinereader attribute, verification note)
    "frame_rate_fps": ("FrameRate", "VERIFIED: 180000.0 on both files"),
    "exposure_us": ("ExposureTime", "VERIFIED: ShutterNs/1000 -> 0.2 and 0.4 (microseconds)"),
    "width_px": ("ImWidth", "VERIFIED: 256 and 512"),
    "height_px": ("ImHeight", "VERIFIED: 256 and 384"),
    "bit_depth": ("RealBPP", "VERIFIED: 12"),
    "storage_bits_per_pixel": ("biBitCount", "VERIFIED: 16"),
    "frames_saved": ("ImageCount", "VERIFIED: 254 and 213"),
    "frames_recorded": ("TotalImageCount", "VERIFIED: 331753 and 191844"),
    "first_frame_number": ("FirstImageNo", "VERIFIED: 279293 and 55217"),
    "post_trigger_frames": ("PostTrigger", "VERIFIED: 327600 and 187200"),
    "trigger_time_utc": (
        "TriggerTime",
        "VERIFIED: uint64; seconds since 1970 UTC = value >> 32, "
        "fraction = (value & 0xFFFFFFFF) / 2**32. TriggerTime_displ is the same as UTC text, "
        "e.g. '2026-02-06 18:15:19.519872'",
    ),
    "camera_serial": ("Serial", "VERIFIED: int 30359 -> store as text '30359'"),
    "camera_model": ("CameraModel", "VERIFIED: 'Phantom TMX 6410'"),
    "software_version": ("SoftwareVersion", "VERIFIED: int 806 / 804 -> store as text"),
    "description": (
        "(none)",
        "NOT AVAILABLE: cinereader 1.4.3 skips the description field. Leave as None.",
    ),
}


class CineMetadataExtractor:
    """Reads camera settings from a .cine file without loading frames."""

    def extract(self, path: Path) -> CameraMetadata:
        """Read the camera settings of one file.

        Use ``cinereader.read_metadata(str(path))`` and map attributes with
        :data:`CINEREADER_FIELD_MAP`. A missing attribute becomes ``None`` (use
        ``getattr(md, name, None)``); never invent a value. Convert TriggerTime to a
        timezone-aware UTC datetime.

        Args:
            path: A file that F1 has already validated.

        Returns:
            CameraMetadata with every field that could be read.

        Errors:
            MetadataExtractionError (plain-language message, technical detail in ``detail``)
            if the file cannot be parsed at all. Do not let cinereader exceptions escape.

        Acceptance criteria:
            the known values of both lab files are returned (see
            tests/integration/test_sample_cine.py); missing attributes become None;
            frame data is never loaded; the file is never modified.
        """
        import cinereader

        try:
            md = cinereader.read_metadata(str(path))
            return _camera_metadata_from(md)
        except Exception as error:
            raise MetadataExtractionError(detail=f"{path.name}: {error!r}") from error

    def extract_frame_timing(self, path: Path) -> FrameTiming | None:
        """Read per-frame times relative to the trigger (stored in the sidecar only).

        VERIFIED cheap: ``read_timestamps`` reads only the tagged time block (about 10 ms and
        under 100 kB for 213-254 frames; memory grows with frame COUNT, not frame size).

        Suggested approach: ``md = cinereader.read_metadata(p)``;
        ``times = cinereader.read_time_from_trigger(md, p)`` (microseconds, one per saved
        frame); frame numbers are ``md.FirstImageNo + i``.

        Known cinereader 1.4.3 limitations, and how they are handled:

        * the times are built from seconds-within-the-minute, so they are off by a whole
          number of minutes if frames and trigger fall in different minutes. Corrected here
          with :func:`_correct_minute_wrap`;
        * if the file has no time block (tag 1002), ``read_timestamps`` raises
          UnboundLocalError. Returned as None.

        Returns:
            FrameTiming, or None if the file has no usable timestamps.

        Errors:
            MetadataExtractionError for unexpected failures. The import service turns this into
            a warning and continues without timestamps.
        """
        import cinereader

        try:
            md = cinereader.read_metadata(str(path))
            try:
                times = cinereader.read_time_from_trigger(md, str(path))
            except UnboundLocalError:
                return None  # no time block (tag 1002) in this file
            first = int(md.FirstImageNo)
            frame_numbers = tuple(first + i for i in range(len(times)))
            times_us = _correct_minute_wrap(
                frame_numbers, [float(t) for t in times], _as_float(getattr(md, "FrameRate", None))
            )
            return FrameTiming(frame_numbers=frame_numbers, time_from_trigger_us=tuple(times_us))
        except Exception as error:
            raise MetadataExtractionError(
                user_message="The frame times could not be read from this file.",
                detail=f"{path.name}: {error!r}",
            ) from error


def _camera_metadata_from(md: Any) -> CameraMetadata:
    """Map a cinereader MetaData object to CameraMetadata (see CINEREADER_FIELD_MAP)."""

    def attr(field: str) -> Any:
        return getattr(md, CINEREADER_FIELD_MAP[field][0], None)

    return CameraMetadata(
        frame_rate_fps=_as_float(attr("frame_rate_fps")),
        exposure_us=_as_float(attr("exposure_us")),
        width_px=_as_int(attr("width_px")),
        height_px=_as_int(attr("height_px")),
        bit_depth=_as_int(attr("bit_depth")),
        storage_bits_per_pixel=_as_int(attr("storage_bits_per_pixel")),
        frames_saved=_as_int(attr("frames_saved")),
        frames_recorded=_as_int(attr("frames_recorded")),
        first_frame_number=_as_int(attr("first_frame_number")),
        post_trigger_frames=_as_int(attr("post_trigger_frames")),
        trigger_time_utc=_decode_trigger_time(attr("trigger_time_utc")),
        camera_serial=_as_text(attr("camera_serial")),
        camera_model=_as_text(attr("camera_model")),
        software_version=_as_text(attr("software_version")),
        description=None,
    )


_MINUTE_US = 60_000_000.0


def _correct_minute_wrap(
    frame_numbers: tuple[int, ...], times_us: list[float], frame_rate_fps: float | None
) -> list[float]:
    """Undo cinereader's whole-minute errors in times from the trigger.

    cinereader subtracts the trigger's seconds-within-the-minute from each frame's
    seconds-within-the-minute, so a frame in a different minute from the trigger is off by
    an exact multiple of 60 s. The frame number tells us roughly when the frame should be
    (frame_number / frame_rate after the trigger), so we add back the whole number of
    minutes closest to the difference. This is correct as long as the camera clock and the
    frame counter agree to within 30 s. Without a usable frame rate the times are returned
    unchanged.
    """
    if not frame_rate_fps or frame_rate_fps <= 0:
        return times_us
    corrected = []
    for number, time_us in zip(frame_numbers, times_us, strict=True):
        expected_us = number / frame_rate_fps * 1e6
        minutes = round((expected_us - time_us) / _MINUTE_US)
        corrected.append(time_us + minutes * _MINUTE_US)
    return corrected


def _as_int(value: Any) -> int | None:
    return None if value is None else int(value)


def _as_float(value: Any) -> float | None:
    return None if value is None else float(value)


def _as_text(value: Any) -> str | None:
    """Return the value as stripped text; an unknown or empty value becomes None."""
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _decode_trigger_time(value: Any) -> datetime | None:
    """Decode a Phantom TIME64 value to timezone-aware UTC.

    The high 32 bits are whole seconds since 1970 (UTC); the low 32 bits are a binary
    fraction of a second. A missing or zero value means "unknown" and gives None.
    Do not use ``TriggerTime_displ``: cinereader 1.4.3 drops leading zeros from its
    microseconds (36.057993 s is shown as "36.57993").
    """
    if not value:
        return None
    raw = int(value)
    seconds = (raw >> 32) + (raw & 0xFFFFFFFF) / 2**32
    return datetime.fromtimestamp(seconds, tz=UTC)
