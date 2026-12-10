"""Shared data models: the contract between every SCONE feature.

FROZEN after the skeleton commit. Change these classes only through a pull request that
the whole team reviews, because every feature (F1-F5) depends on them.

Conventions used everywhere in SCONE:

* Every ``datetime`` is timezone-aware and in UTC. The UI converts to local time for display.
* Unknown values are ``None``, never 0 or "" (0 kPa is a real pressure; ``None`` means "not known").
* Models are frozen dataclasses. To "change" one, make a copy with ``dataclasses.replace``.
* ``to_dict`` produces plain JSON-compatible values; ``from_dict`` reverses it exactly.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any

#: Version of the JSON written to sidecar and export files. Bump it if the layout changes.
SIDECAR_SCHEMA_VERSION = 1

#: Recording IDs look like ``SCN-20261201-143205-7f3a``:
#: "SCN", the UTC import date and time, then 4 random lowercase hex characters.
RECORDING_ID_PATTERN = re.compile(r"^SCN-\d{8}-\d{6}-[0-9a-f]{4}$")


# --------------------------------------------------------------------------------------
# Enums
# --------------------------------------------------------------------------------------


class RecordingStatus(StrEnum):
    """Where a recording is in its life cycle."""

    STORED = "stored"
    """File copied, verified and catalogued; all required experiment details present."""

    DETAILS_INCOMPLETE = "details_incomplete"
    """File copied, verified and catalogued, but some required experiment details are missing.
    The UI must flag these records clearly so someone completes them (US-11)."""

    FAILED = "failed"
    """Something went wrong after the file was copied (e.g. the database write failed).
    Only ever appears in a sidecar file, as recovery information (US-10)."""


class IssueSeverity(StrEnum):
    """How serious a :class:`ValidationIssue` is."""

    ERROR = "error"
    """Blocks the operation. Nothing is saved."""

    WARNING = "warning"
    """Shown to the user, but the operation may continue."""


class IssueCode(StrEnum):
    """Machine-readable reason for a :class:`ValidationIssue`. Each has a plain-language message."""

    UNSUPPORTED_FORMAT = "unsupported_format"  # not a .cine file
    UNREADABLE = "unreadable"  # cannot be opened, or the header is corrupt
    INCOMPLETE = "incomplete"  # file is shorter/longer than its header says (truncated copy)
    DUPLICATE = "duplicate"  # same SHA-256 as a recording already in the library
    METADATA_ERROR = "metadata_error"  # camera metadata could not be read
    TIMESTAMPS_UNAVAILABLE = "timestamps_unavailable"  # per-frame times could not be read (warning)
    MISSING_DETAILS = "missing_details"  # a required experiment field is empty (warning)
    INVALID_DETAILS = "invalid_details"  # an experiment value is out of range or the wrong type
    NO_SPACE = "no_space"  # not enough free disk space in the library
    INTEGRITY = "integrity"  # checksum mismatch after copying
    STORAGE = "storage"  # copying or writing the sidecar failed
    CATALOGUE = "catalogue"  # the database write failed
    CANCELLED = "cancelled"  # the user cancelled
    UNEXPECTED = "unexpected"  # a bug: an exception nobody anticipated


# --------------------------------------------------------------------------------------
# Small helpers for JSON conversion (kept private; use to_dict/from_dict)
# --------------------------------------------------------------------------------------


def _datetime_to_text(value: datetime | None) -> str | None:
    return None if value is None else value.isoformat()


def _text_to_datetime(value: str | None) -> datetime | None:
    return None if value is None else datetime.fromisoformat(value)


def _date_to_text(value: date | None) -> str | None:
    return None if value is None else value.isoformat()


def _text_to_date(value: str | None) -> date | None:
    return None if value is None else date.fromisoformat(value)


def _require_utc(name: str, value: datetime | None) -> None:
    """Raise ValueError if ``value`` is a naive datetime (no timezone)."""
    if value is not None and value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware (UTC), got naive datetime {value!r}")


# --------------------------------------------------------------------------------------
# Camera metadata (read automatically from the .cine file by F2)
# --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class CameraMetadata:
    """Camera settings read from a .cine header (US-05). Every field may be ``None``.

    The cinereader attribute each field comes from is listed in brackets. These were
    VERIFIED against cinereader 1.4.3 and two real lab files on 2026-12-01
    (see docs/FEATURES.md, F2) unless marked otherwise.

    Attributes:
        frame_rate_fps: Acquisition frame rate in frames per second [FrameRate].
        exposure_us: Exposure time in microseconds [ExposureTime, which cinereader computes as
            ShutterNs / 1000]. Example: 200 ns exposure -> 0.2.
        width_px: Image width in pixels [ImWidth].
        height_px: Image height in pixels [ImHeight].
        bit_depth: Real bits per pixel of the sensor data, e.g. 12 [RealBPP].
        storage_bits_per_pixel: Bits used to store each pixel in the file, e.g. 16 [biBitCount].
        frames_saved: Number of frames in this file [ImageCount].
        frames_recorded: Number of frames the camera recorded before saving [TotalImageCount].
        first_frame_number: Frame number of the first saved frame, relative to the trigger
            [FirstImageNo].
        post_trigger_frames: Frames recorded after the trigger [PostTrigger].
        trigger_time_utc: When the trigger fired, timezone-aware UTC [decoded from TriggerTime].
        camera_serial: Camera serial number as text, e.g. "30359" [Serial].
        camera_model: e.g. "Phantom TMX 6410" [CameraModel].
        software_version: Phantom software version as text, e.g. "806" [SoftwareVersion].
        description: Cine description text. cinereader 1.4.3 does NOT read it, so F2 leaves it
            ``None`` for now. In the lab files it is empty anyway.
    """

    frame_rate_fps: float | None = None
    exposure_us: float | None = None
    width_px: int | None = None
    height_px: int | None = None
    bit_depth: int | None = None
    storage_bits_per_pixel: int | None = None
    frames_saved: int | None = None
    frames_recorded: int | None = None
    first_frame_number: int | None = None
    post_trigger_frames: int | None = None
    trigger_time_utc: datetime | None = None
    camera_serial: str | None = None
    camera_model: str | None = None
    software_version: str | None = None
    description: str | None = None

    def __post_init__(self) -> None:
        _require_utc("trigger_time_utc", self.trigger_time_utc)

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-compatible dictionary."""
        return {
            "frame_rate_fps": self.frame_rate_fps,
            "exposure_us": self.exposure_us,
            "width_px": self.width_px,
            "height_px": self.height_px,
            "bit_depth": self.bit_depth,
            "storage_bits_per_pixel": self.storage_bits_per_pixel,
            "frames_saved": self.frames_saved,
            "frames_recorded": self.frames_recorded,
            "first_frame_number": self.first_frame_number,
            "post_trigger_frames": self.post_trigger_frames,
            "trigger_time_utc": _datetime_to_text(self.trigger_time_utc),
            "camera_serial": self.camera_serial,
            "camera_model": self.camera_model,
            "software_version": self.software_version,
            "description": self.description,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> CameraMetadata:
        """Inverse of :meth:`to_dict`. Missing keys become ``None``."""
        return cls(
            frame_rate_fps=data.get("frame_rate_fps"),
            exposure_us=data.get("exposure_us"),
            width_px=data.get("width_px"),
            height_px=data.get("height_px"),
            bit_depth=data.get("bit_depth"),
            storage_bits_per_pixel=data.get("storage_bits_per_pixel"),
            frames_saved=data.get("frames_saved"),
            frames_recorded=data.get("frames_recorded"),
            first_frame_number=data.get("first_frame_number"),
            post_trigger_frames=data.get("post_trigger_frames"),
            trigger_time_utc=_text_to_datetime(data.get("trigger_time_utc")),
            camera_serial=data.get("camera_serial"),
            camera_model=data.get("camera_model"),
            software_version=data.get("software_version"),
            description=data.get("description"),
        )


@dataclass(frozen=True)
class FrameTiming:
    """Per-frame times, stored ONLY in the sidecar/export JSON, never in the database.

    Attributes:
        frame_numbers: Frame number of each saved frame (FirstImageNo, FirstImageNo + 1, ...).
        time_from_trigger_us: Time of each frame relative to the trigger, in microseconds
            (from ``cinereader.read_time_from_trigger``). Same length as ``frame_numbers``.
            Known limitation of cinereader 1.4.3: it works from the seconds-within-the-minute
            of the timestamps, so values are wrong if the recording crosses a minute boundary
            relative to the trigger. See docs/FEATURES.md (F2).
    """

    frame_numbers: tuple[int, ...]
    time_from_trigger_us: tuple[float, ...]

    def __post_init__(self) -> None:
        if len(self.frame_numbers) != len(self.time_from_trigger_us):
            raise ValueError(
                "frame_numbers and time_from_trigger_us must have the same length "
                f"({len(self.frame_numbers)} != {len(self.time_from_trigger_us)})"
            )

    def to_dict(self) -> dict[str, Any]:
        return {
            "frame_numbers": list(self.frame_numbers),
            "time_from_trigger_us": list(self.time_from_trigger_us),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> FrameTiming:
        return cls(
            frame_numbers=tuple(int(n) for n in data["frame_numbers"]),
            time_from_trigger_us=tuple(float(t) for t in data["time_from_trigger_us"]),
        )


# --------------------------------------------------------------------------------------
# Experiment metadata (typed in by the researcher; F5 form, validated by scone.fields)
# --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class ExperimentMetadata:
    """Experiment details entered by the researcher (US-02).

    Units are PROVISIONAL until Chris confirms them. The single source of truth for labels,
    units, required flags and allowed ranges is ``scone.fields.EXPERIMENT_FIELDS``.

    Attributes:
        experiment_date: Date the experiment was run.
        operator: Name of the person who ran it.
        sample_type: Sample or microbubble type, e.g. "SonoVue".
        pressure_kpa: Peak-negative acoustic pressure (PNP) in kPa.
        frequency_mhz: Ultrasound centre frequency in MHz.
        pulse_length_cycles: Pulse length in acoustic cycles.
        notes: Free-text notes (optional).
        tags: Free-form labels such as "good run" or "repeat" (optional).
    """

    experiment_date: date | None = None
    operator: str | None = None
    sample_type: str | None = None
    pressure_kpa: float | None = None
    frequency_mhz: float | None = None
    pulse_length_cycles: float | None = None
    notes: str = ""
    tags: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "experiment_date": _date_to_text(self.experiment_date),
            "operator": self.operator,
            "sample_type": self.sample_type,
            "pressure_kpa": self.pressure_kpa,
            "frequency_mhz": self.frequency_mhz,
            "pulse_length_cycles": self.pulse_length_cycles,
            "notes": self.notes,
            "tags": list(self.tags),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ExperimentMetadata:
        return cls(
            experiment_date=_text_to_date(data.get("experiment_date")),
            operator=data.get("operator"),
            sample_type=data.get("sample_type"),
            pressure_kpa=data.get("pressure_kpa"),
            frequency_mhz=data.get("frequency_mhz"),
            pulse_length_cycles=data.get("pulse_length_cycles"),
            notes=data.get("notes", ""),
            tags=tuple(data.get("tags", ())),
        )


# --------------------------------------------------------------------------------------
# Recording (one row in the catalogue, one file in the library)
# --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Recording:
    """One stored recording: the library file, its checksum and all its metadata.

    Attributes:
        recording_id: Unique ID matching :data:`RECORDING_ID_PATTERN` (US-06).
        original_filename: File name as it was when imported, e.g. "30359.cine".
        source_path: Absolute path the file was imported from (for traceability only;
            SCONE never touches the source again).
        library_path: Path of the stored copy RELATIVE to the library root, always with
            forward slashes, e.g. "2026/2026-02-06/SCN-20261201-143205-7f3a__30359.cine".
        file_size_bytes: Size of the stored file in bytes.
        sha256: Lower-case hex SHA-256 of the file contents (NFR-01).
        imported_at_utc: When the import finished (UTC).
        updated_at_utc: When the experiment details were last edited (UTC). Equal to
            ``imported_at_utc`` until the first edit.
        status: See :class:`RecordingStatus`.
        camera: Camera settings read from the file.
        experiment: Experiment details entered by the researcher.
    """

    recording_id: str
    original_filename: str
    source_path: str
    library_path: str
    file_size_bytes: int
    sha256: str
    imported_at_utc: datetime
    updated_at_utc: datetime
    status: RecordingStatus
    camera: CameraMetadata = field(default_factory=CameraMetadata)
    experiment: ExperimentMetadata = field(default_factory=ExperimentMetadata)

    def __post_init__(self) -> None:
        _require_utc("imported_at_utc", self.imported_at_utc)
        _require_utc("updated_at_utc", self.updated_at_utc)

    def to_dict(self) -> dict[str, Any]:
        return {
            "recording_id": self.recording_id,
            "original_filename": self.original_filename,
            "source_path": self.source_path,
            "library_path": self.library_path,
            "file_size_bytes": self.file_size_bytes,
            "sha256": self.sha256,
            "imported_at_utc": _datetime_to_text(self.imported_at_utc),
            "updated_at_utc": _datetime_to_text(self.updated_at_utc),
            "status": self.status.value,
            "camera": self.camera.to_dict(),
            "experiment": self.experiment.to_dict(),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Recording:
        return cls(
            recording_id=data["recording_id"],
            original_filename=data["original_filename"],
            source_path=data["source_path"],
            library_path=data["library_path"],
            file_size_bytes=int(data["file_size_bytes"]),
            sha256=data["sha256"],
            imported_at_utc=datetime.fromisoformat(data["imported_at_utc"]),
            updated_at_utc=datetime.fromisoformat(data["updated_at_utc"]),
            status=RecordingStatus(data["status"]),
            camera=CameraMetadata.from_dict(data.get("camera", {})),
            experiment=ExperimentMetadata.from_dict(data.get("experiment", {})),
        )


def build_sidecar(recording: Recording, frame_timing: FrameTiming | None = None) -> dict[str, Any]:
    """Return the JSON content of a recording's sidecar / export metadata file.

    The sidecar is self-describing: it holds the unique ID, checksum and library path as
    well as all metadata, so an exported copy can be understood without the database.
    MATLAB reads it with ``jsondecode(fileread(path))``; Python with ``json.load``.
    """
    content: dict[str, Any] = {"schema_version": SIDECAR_SCHEMA_VERSION}
    content.update(recording.to_dict())
    if frame_timing is not None:
        content["frame_timing"] = frame_timing.to_dict()
    return content


def parse_sidecar(content: dict[str, Any]) -> tuple[Recording, FrameTiming | None]:
    """Inverse of :func:`build_sidecar`."""
    version = content.get("schema_version")
    if version != SIDECAR_SCHEMA_VERSION:
        raise ValueError(f"Unsupported sidecar schema_version {version!r}")
    timing_data = content.get("frame_timing")
    timing = FrameTiming.from_dict(timing_data) if timing_data is not None else None
    return Recording.from_dict(content), timing


# --------------------------------------------------------------------------------------
# Results passed between features
# --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class ValidationIssue:
    """One problem found while checking a file or the experiment details.

    Attributes:
        code: Machine-readable reason.
        message: Plain-language sentence for the user, e.g.
            "This file is incomplete: it is 1.2 MB shorter than its header says."
        severity: ERROR blocks the operation; WARNING is shown but does not block it.
        detail: Optional technical detail for logs and bug reports (not shown prominently).
    """

    code: IssueCode
    message: str
    severity: IssueSeverity = IssueSeverity.ERROR
    detail: str | None = None


@dataclass(frozen=True)
class ValidationResult:
    """Outcome of checking one file before import (F1).

    Attributes:
        path: The file that was checked.
        issues: Every problem found (empty if the file is fine).
        sha256: SHA-256 of the file, if it was computed. Always set when ``ok`` is True.
        expected_size: File size in bytes predicted from the header, if known.
        actual_size: File size in bytes on disk, if known.
    """

    path: Path
    issues: tuple[ValidationIssue, ...] = ()
    sha256: str | None = None
    expected_size: int | None = None
    actual_size: int | None = None

    @property
    def ok(self) -> bool:
        """True when there are no ERROR issues (warnings are allowed)."""
        return not any(issue.severity == IssueSeverity.ERROR for issue in self.issues)


@dataclass(frozen=True)
class StoredFile:
    """What F4 returns after a verified copy into the library.

    Attributes:
        library_path: Path relative to the library root, forward slashes.
        sha256: SHA-256 of the stored copy (verified equal to the source's).
        size_bytes: Size of the stored copy.
    """

    library_path: str
    sha256: str
    size_bytes: int


# --------------------------------------------------------------------------------------
# Search (F3)
# --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class NumericRange:
    """Inclusive range filter on one numeric field.

    ``field`` must be a key of ``scone.fields.SEARCHABLE_NUMERIC_FIELDS``, e.g. "pressure_kpa"
    or "frame_rate_fps". Either bound may be ``None`` (open-ended).
    """

    field: str
    minimum: float | None = None
    maximum: float | None = None

    def __post_init__(self) -> None:
        if self.minimum is not None and self.maximum is not None and self.minimum > self.maximum:
            raise ValueError(
                f"{self.field}: minimum {self.minimum} is above maximum {self.maximum}"
            )


@dataclass(frozen=True)
class SearchQuery:
    """Filters for browsing the catalogue (US-08). All filters are combined with AND.

    An empty ``SearchQuery()`` returns every recording (newest first, up to ``limit``).

    Attributes:
        text: Case-insensitive substring matched against ID, original file name, operator,
            sample type, notes and tags.
        operator: Exact operator name (case-insensitive).
        sample_type: Exact sample type (case-insensitive).
        tags: Recording must have ALL of these tags.
        date_from: Earliest experiment date (inclusive).
        date_to: Latest experiment date (inclusive).
        status: Only recordings with this status.
        ranges: Numeric range filters (camera settings or experiment conditions).
        limit: Maximum number of results.
    """

    text: str | None = None
    operator: str | None = None
    sample_type: str | None = None
    tags: tuple[str, ...] = ()
    date_from: date | None = None
    date_to: date | None = None
    status: RecordingStatus | None = None
    ranges: tuple[NumericRange, ...] = ()
    limit: int = 500
