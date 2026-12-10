"""Orchestration tests: editing, searching and exporting stored recordings (fakes only)."""

from __future__ import annotations

import dataclasses
import json
from datetime import UTC, datetime

import pytest

from scone.errors import InvalidDetailsError, RecordNotFoundError, StorageError
from scone.models import FrameTiming, RecordingStatus, SearchQuery

from .conftest import FIXED_NOW


@pytest.fixture
def stored(make_recording, fake_catalogue, fake_storage, incomplete_experiment):
    """A recording already in the (fake) library, with details incomplete and frame timing."""
    recording = make_recording(
        status=RecordingStatus.DETAILS_INCOMPLETE,
        experiment=incomplete_experiment,
        imported_at_utc=datetime(2026, 11, 30, 9, 0, tzinfo=UTC),
        updated_at_utc=datetime(2026, 11, 30, 9, 0, tzinfo=UTC),
    )
    fake_catalogue.add(recording)
    timing = FrameTiming(frame_numbers=(1, 2), time_from_trigger_us=(5.5, 11.0))
    fake_storage.write_sidecar(recording, timing)
    return recording


def test_completing_details_marks_record_stored_and_sets_updated_at(
    record_service, stored, complete_experiment
):
    updated = record_service.update_details(stored.recording_id, complete_experiment)
    assert updated.status == RecordingStatus.STORED
    assert updated.experiment == complete_experiment
    assert updated.updated_at_utc == FIXED_NOW
    assert updated.imported_at_utc == stored.imported_at_utc


def test_editing_never_touches_image_data_or_checksum(
    record_service, stored, complete_experiment, fake_storage
):
    updated = record_service.update_details(stored.recording_id, complete_experiment)
    assert updated.sha256 == stored.sha256
    assert updated.library_path == stored.library_path
    assert updated.camera == stored.camera
    assert fake_storage.stored == {}  # store() was never called


def test_editing_rewrites_sidecar_and_keeps_frame_timing(
    record_service, stored, complete_experiment, fake_storage
):
    record_service.update_details(stored.recording_id, complete_experiment)
    sidecar = fake_storage.sidecars[stored.recording_id]
    assert sidecar["status"] == RecordingStatus.STORED.value
    assert sidecar["experiment"]["operator"] == complete_experiment.operator
    assert sidecar["frame_timing"]["frame_numbers"] == [1, 2]


def test_clearing_a_required_field_makes_record_incomplete_again(
    record_service, stored, complete_experiment
):
    record_service.update_details(stored.recording_id, complete_experiment)
    cleared = dataclasses.replace(complete_experiment, sample_type=None)
    assert (
        record_service.update_details(stored.recording_id, cleared).status
        == RecordingStatus.DETAILS_INCOMPLETE
    )


def test_invalid_values_are_refused_and_nothing_changes(
    record_service, stored, complete_experiment, fake_catalogue
):
    bad = dataclasses.replace(complete_experiment, frequency_mhz=999.0)
    with pytest.raises(InvalidDetailsError) as info:
        record_service.update_details(stored.recording_id, bad)
    assert "frequency" in info.value.user_message.lower()
    assert fake_catalogue.get(stored.recording_id) == stored


def test_unknown_recording_raises_not_found(record_service, complete_experiment):
    with pytest.raises(RecordNotFoundError):
        record_service.update_details("SCN-20000101-000000-dead", complete_experiment)


def test_sidecar_failure_after_db_update_is_reported(
    record_service, stored, complete_experiment, fake_storage
):
    fake_storage.fail_on_sidecar = True
    with pytest.raises(StorageError) as info:
        record_service.update_details(stored.recording_id, complete_experiment)
    assert "database" in info.value.user_message


def test_search_and_distinct_values_pass_through(record_service, stored):
    assert record_service.search(SearchQuery(text="run01")) == [stored]
    assert record_service.search(SearchQuery(operator="nobody")) == []
    assert record_service.distinct_values("operator") == ["Test Operator"]


def test_export_creates_new_copy_and_self_describing_json(record_service, stored, tmp_path):
    destination = tmp_path / "export"
    cine_copy = record_service.export(stored.recording_id, destination)
    assert cine_copy.exists()
    metadata = json.loads((destination / f"{stored.recording_id}.json").read_text("utf-8"))
    assert metadata["recording_id"] == stored.recording_id
    assert metadata["sha256"] == stored.sha256
    assert metadata["library_path"] == stored.library_path


def test_export_search_results_as_csv(record_service, stored, tmp_path):
    csv_path = record_service.export_search_csv(SearchQuery(), tmp_path / "results.csv")
    assert stored.recording_id in csv_path.read_text("utf-8")


def test_absolute_path_is_under_library_root(record_service, stored, library_root):
    path = record_service.absolute_path(stored)
    assert path.is_relative_to(library_root)
    assert path.name.endswith("run01.cine")
