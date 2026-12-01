"""Contract tests for scone.models: the shapes every feature relies on."""

from __future__ import annotations

import dataclasses
import json
from datetime import datetime
from pathlib import Path

import pytest

from scone.fakes import SAMPLE_CAMERA_30359
from scone.models import (
    RECORDING_ID_PATTERN,
    SIDECAR_SCHEMA_VERSION,
    CameraMetadata,
    ExperimentMetadata,
    FrameTiming,
    IssueCode,
    IssueSeverity,
    NumericRange,
    Recording,
    RecordingStatus,
    SearchQuery,
    ValidationIssue,
    ValidationResult,
    build_sidecar,
    parse_sidecar,
)


def test_recording_round_trips_through_json(make_recording):
    recording = make_recording()
    text = json.dumps(recording.to_dict())
    assert Recording.from_dict(json.loads(text)) == recording


def test_camera_metadata_with_all_fields_missing_round_trips():
    empty = CameraMetadata()
    assert all(value is None for value in empty.to_dict().values())
    assert CameraMetadata.from_dict(empty.to_dict()) == empty


def test_camera_metadata_from_partial_dict_fills_none():
    camera = CameraMetadata.from_dict({"frame_rate_fps": 180000.0})
    assert camera.frame_rate_fps == 180000.0
    assert camera.width_px is None


def test_experiment_metadata_round_trips_with_tags_as_tuple(complete_experiment):
    data = json.loads(json.dumps(complete_experiment.to_dict()))
    assert isinstance(data["tags"], list)
    restored = ExperimentMetadata.from_dict(data)
    assert restored == complete_experiment
    assert isinstance(restored.tags, tuple)


def test_naive_datetimes_are_rejected(make_recording):
    with pytest.raises(ValueError):
        make_recording(imported_at_utc=datetime(2026, 12, 1, 12, 0, 0))
    with pytest.raises(ValueError):
        CameraMetadata(trigger_time_utc=datetime(2026, 2, 6, 18, 15, 19))


def test_models_are_immutable(make_recording):
    recording = make_recording()
    with pytest.raises(dataclasses.FrozenInstanceError):
        recording.status = RecordingStatus.FAILED  # type: ignore[misc]


@pytest.mark.parametrize(
    "candidate, valid",
    [
        ("SCN-20261201-143205-7f3a", True),
        ("SCN-20261201-143205-7F3A", False),  # hex must be lower case
        ("SCN-2026121-143205-7f3a", False),
        ("scn-20261201-143205-7f3a", False),
        ("SCN-20261201-143205-7f3a.cine", False),
    ],
)
def test_recording_id_pattern(candidate, valid):
    assert bool(RECORDING_ID_PATTERN.match(candidate)) is valid


def test_sidecar_is_self_describing(make_recording):
    recording = make_recording()
    sidecar = build_sidecar(recording)
    assert sidecar["schema_version"] == SIDECAR_SCHEMA_VERSION
    assert sidecar["recording_id"] == recording.recording_id
    assert sidecar["sha256"] == recording.sha256
    assert sidecar["library_path"] == recording.library_path
    assert "frame_timing" not in sidecar
    json.dumps(sidecar)  # must be JSON-serialisable


def test_sidecar_round_trips_with_frame_timing(make_recording):
    recording = make_recording()
    timing = FrameTiming(frame_numbers=(10, 11), time_from_trigger_us=(55.5, 61.0))
    restored, restored_timing = parse_sidecar(
        json.loads(json.dumps(build_sidecar(recording, timing)))
    )
    assert restored == recording
    assert restored_timing == timing


def test_sidecar_with_unknown_schema_version_is_rejected(make_recording):
    sidecar = build_sidecar(make_recording())
    sidecar["schema_version"] = 999
    with pytest.raises(ValueError):
        parse_sidecar(sidecar)


def test_frame_timing_lengths_must_match():
    with pytest.raises(ValueError):
        FrameTiming(frame_numbers=(1, 2, 3), time_from_trigger_us=(0.0,))


def test_validation_result_ok_ignores_warnings():
    warning = ValidationIssue(IssueCode.TIMESTAMPS_UNAVAILABLE, "w", IssueSeverity.WARNING)
    error = ValidationIssue(IssueCode.INCOMPLETE, "e")
    assert ValidationResult(Path("a.cine")).ok
    assert ValidationResult(Path("a.cine"), issues=(warning,)).ok
    assert not ValidationResult(Path("a.cine"), issues=(warning, error)).ok


def test_validation_issue_defaults_to_error():
    assert ValidationIssue(IssueCode.UNREADABLE, "x").severity == IssueSeverity.ERROR


def test_numeric_range_rejects_min_above_max():
    with pytest.raises(ValueError):
        NumericRange("pressure_kpa", minimum=500, maximum=100)
    assert NumericRange("pressure_kpa", minimum=None, maximum=100).maximum == 100


def test_empty_search_query_has_no_filters():
    query = SearchQuery()
    assert query.text is None and query.tags == () and query.ranges == ()
    assert query.limit > 0


def test_status_values_are_stable_strings():
    # These strings are written to sidecars and the database: never rename them.
    assert [s.value for s in RecordingStatus] == ["stored", "details_incomplete", "failed"]


def test_sample_camera_matches_known_lab_values():
    assert SAMPLE_CAMERA_30359.frame_rate_fps == 180_000.0
    assert (SAMPLE_CAMERA_30359.width_px, SAMPLE_CAMERA_30359.height_px) == (512, 384)
    assert SAMPLE_CAMERA_30359.frames_saved == 213
    assert SAMPLE_CAMERA_30359.camera_serial == "30359"
