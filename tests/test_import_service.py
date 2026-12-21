"""Orchestration tests: the import pipeline, run entirely against fakes."""

from __future__ import annotations

import dataclasses
from pathlib import Path

from scone.errors import CatalogueError, StorageError
from scone.fakes import (
    FakeCatalogue,
    FakeLibraryStorage,
    FakeMetadataExtractor,
    FakeValidator,
    SequentialIdFactory,
)
from scone.models import (
    RECORDING_ID_PATTERN,
    IssueCode,
    IssueSeverity,
    RecordingStatus,
    ValidationIssue,
)
from scone.progress import CancelToken
from scone.services import ImportService

from .conftest import FIXED_NOW, fixed_clock


def build_service(root: Path = Path("library"), **parts) -> ImportService:
    """An ImportService made of fakes; override any part by keyword."""
    defaults = dict(
        validator=FakeValidator(),
        extractor=FakeMetadataExtractor(),
        storage=FakeLibraryStorage(root),
        catalogue=FakeCatalogue(),
        id_factory=SequentialIdFactory(),
        clock=fixed_clock,
    )
    defaults.update(parts)
    return ImportService(**defaults)


# ---------------------------------------------------------------------------- happy paths


def test_valid_file_with_complete_details_is_stored_and_catalogued(
    import_service, fake_storage, fake_catalogue, make_cine_file, complete_experiment
):
    outcome = import_service.import_file(make_cine_file(), complete_experiment)

    assert outcome.success, outcome.message
    recording = outcome.recording
    assert recording.status == RecordingStatus.STORED
    assert fake_catalogue.get(recording.recording_id) == recording
    assert recording.recording_id in fake_storage.sidecars
    assert recording.library_path in fake_storage.stored
    assert recording.recording_id in outcome.message


def test_recording_id_and_times_come_from_the_utc_clock(
    import_service, make_cine_file, complete_experiment
):
    recording = import_service.import_file(make_cine_file(), complete_experiment).recording
    assert RECORDING_ID_PATTERN.match(recording.recording_id)
    assert recording.recording_id.startswith("SCN-20261201-143205-")
    assert recording.imported_at_utc == FIXED_NOW == recording.updated_at_utc


def test_missing_details_are_saved_as_details_incomplete(
    import_service, make_cine_file, incomplete_experiment
):
    outcome = import_service.import_file(make_cine_file(), incomplete_experiment)
    assert outcome.success
    assert outcome.recording.status == RecordingStatus.DETAILS_INCOMPLETE
    assert "missing" in outcome.message
    assert any(i.code == IssueCode.MISSING_DETAILS for i in outcome.issues)


def test_frame_timing_goes_to_the_sidecar_only(
    import_service, fake_storage, make_cine_file, complete_experiment
):
    recording = import_service.import_file(make_cine_file(), complete_experiment).recording
    assert "frame_timing" in fake_storage.sidecars[recording.recording_id]
    assert not hasattr(recording, "frame_timing")


def test_timestamp_failure_is_only_a_warning(tmp_path, make_cine_file, complete_experiment):
    service = build_service(extractor=FakeMetadataExtractor(timing_fails=True), root=tmp_path)
    outcome = service.import_file(make_cine_file(), complete_experiment)
    assert outcome.success
    warning = next(i for i in outcome.issues if i.code == IssueCode.TIMESTAMPS_UNAVAILABLE)
    assert warning.severity == IssueSeverity.WARNING


def test_progress_is_reported(import_service, make_cine_file, complete_experiment):
    messages: list[str] = []
    import_service.import_file(
        make_cine_file(), complete_experiment, progress=lambda d, t, m: messages.append(m)
    )
    assert any("Checking" in m for m in messages)
    assert any("imported as" in m for m in messages)


# ---------------------------------------------------------------- checks fail: nothing saved


def test_failed_check_saves_nothing(tmp_path, make_cine_file, complete_experiment):
    path = make_cine_file("truncated.cine")
    issue = ValidationIssue(IssueCode.INCOMPLETE, "This file is incomplete.")
    storage = FakeLibraryStorage(tmp_path)
    catalogue = FakeCatalogue()
    service = build_service(
        validator=FakeValidator({"truncated.cine": [issue]}), storage=storage, catalogue=catalogue
    )

    preview = service.prepare(path)
    assert not preview.can_import
    assert preview.camera is None

    outcome = service.commit(preview, complete_experiment)
    assert not outcome.success
    assert "incomplete" in outcome.message
    assert storage.stored == {} and storage.sidecars == {} and catalogue.records == {}


def test_unsupported_extension_is_rejected_in_plain_language(import_service, make_cine_file):
    outcome = import_service.prepare(make_cine_file("notes.txt"))
    assert not outcome.can_import
    assert outcome.issues[0].code == IssueCode.UNSUPPORTED_FORMAT


def test_metadata_failure_saves_nothing(tmp_path, make_cine_file, complete_experiment):
    storage = FakeLibraryStorage(tmp_path)
    service = build_service(
        extractor=FakeMetadataExtractor(fail_for={"run01.cine"}), storage=storage
    )
    outcome = service.import_file(make_cine_file(), complete_experiment)
    assert not outcome.success
    assert any(i.code == IssueCode.METADATA_ERROR for i in outcome.issues)
    assert storage.stored == {}


def test_invalid_details_save_nothing(
    import_service, fake_storage, make_cine_file, complete_experiment
):
    bad = dataclasses.replace(complete_experiment, pressure_kpa=-5.0)
    outcome = import_service.import_file(make_cine_file(), bad)
    assert not outcome.success
    assert "pressure" in outcome.message.lower()
    assert fake_storage.stored == {}


def test_duplicate_is_refused_and_names_existing_id(
    import_service, fake_catalogue, make_cine_file, complete_experiment
):
    path = make_cine_file()
    first = import_service.import_file(path, complete_experiment)
    second = import_service.import_file(path, complete_experiment)
    assert first.success and not second.success
    assert first.recording.recording_id in second.message
    assert len(fake_catalogue.records) == 1


def test_same_file_twice_in_one_queue_is_stored_once(
    import_service, fake_catalogue, make_cine_file, complete_experiment
):
    path = make_cine_file()
    previews = [import_service.prepare(path), import_service.prepare(path)]
    outcomes = import_service.commit_queue([(p, complete_experiment) for p in previews])
    assert [o.success for o in outcomes] == [True, False]
    assert any(i.code == IssueCode.DUPLICATE for i in outcomes[1].issues)
    assert len(fake_catalogue.records) == 1


def test_not_enough_space_saves_nothing(tmp_path, make_cine_file, complete_experiment):
    storage = FakeLibraryStorage(tmp_path, free_bytes=10)
    service = build_service(storage=storage)
    outcome = service.import_file(make_cine_file(size=1024), complete_experiment)
    assert not outcome.success
    assert any(i.code == IssueCode.NO_SPACE for i in outcome.issues)
    assert storage.stored == {}


def test_copy_failure_is_never_reported_as_success(tmp_path, make_cine_file, complete_experiment):
    catalogue = FakeCatalogue()
    service = build_service(
        storage=FakeLibraryStorage(tmp_path, fail_on_store=True), catalogue=catalogue
    )
    outcome = service.import_file(make_cine_file(), complete_experiment)
    assert not outcome.success
    assert outcome.recording is None
    assert catalogue.records == {}


# ------------------------------------------------- failures after the copy keep recovery info


def test_catalogue_failure_after_copy_keeps_recovery_information(
    tmp_path, make_cine_file, complete_experiment
):
    storage = FakeLibraryStorage(tmp_path)
    service = build_service(storage=storage, catalogue=FakeCatalogue(fail_on_add=True))
    outcome = service.import_file(make_cine_file(), complete_experiment)

    assert not outcome.success
    assert "NOT complete" in outcome.message
    assert outcome.issues[-1].code == IssueCode.CATALOGUE
    assert outcome.recovery_path is not None
    assert str(outcome.recovery_path) in outcome.message
    (sidecar,) = storage.sidecars.values()
    assert sidecar["status"] == RecordingStatus.FAILED.value


def test_sidecar_failure_is_not_success(tmp_path, make_cine_file, complete_experiment):
    catalogue = FakeCatalogue()
    service = build_service(
        storage=FakeLibraryStorage(tmp_path, fail_on_sidecar=True), catalogue=catalogue
    )
    outcome = service.import_file(make_cine_file(), complete_experiment)
    assert not outcome.success
    assert catalogue.records == {}
    assert outcome.issues[-1].code == IssueCode.STORAGE


class UnreadableCatalogue(FakeCatalogue):
    """The duplicate lookup fails after ``works_for`` successful calls (database trouble)."""

    def __init__(self, works_for: int = 0) -> None:
        super().__init__()
        self.works_for = works_for

    def find_by_checksum(self, sha256):
        if self.works_for <= 0:
            raise CatalogueError("The library database could not be read.")
        self.works_for -= 1
        return super().find_by_checksum(sha256)


def test_database_error_while_checking_is_a_catalogue_issue(tmp_path, make_cine_file):
    service = build_service(root=tmp_path, catalogue=UnreadableCatalogue())
    preview = service.prepare(make_cine_file())
    assert not preview.can_import
    assert [i.code for i in preview.issues] == [IssueCode.CATALOGUE]


def test_database_error_in_duplicate_recheck_is_a_catalogue_issue(
    tmp_path, make_cine_file, complete_experiment
):
    service = build_service(root=tmp_path, catalogue=UnreadableCatalogue(works_for=1))
    preview = service.prepare(make_cine_file())
    assert preview.can_import
    outcome = service.commit(preview, complete_experiment)
    assert not outcome.success
    assert outcome.issues[-1].code == IssueCode.CATALOGUE


class ExplodingValidator(FakeValidator):
    def validate(self, *args, **kwargs):
        raise RuntimeError("bug in F1")


def test_unexpected_bug_is_reported_not_raised(tmp_path, make_cine_file, complete_experiment):
    service = build_service(validator=ExplodingValidator(), root=tmp_path)
    outcome = service.import_file(make_cine_file(), complete_experiment)
    assert not outcome.success
    assert outcome.issues[0].code == IssueCode.UNEXPECTED


class UnimplementedValidator(FakeValidator):
    def validate(self, *args, **kwargs):
        raise NotImplementedError("F1: owner TBD")


def test_unimplemented_feature_gives_clear_message(tmp_path, make_cine_file):
    preview = build_service(validator=UnimplementedValidator(), root=tmp_path).prepare(
        make_cine_file()
    )
    assert "not implemented yet" in preview.issues[0].message


class FailingStorage(FakeLibraryStorage):
    def store(self, *args, **kwargs):
        raise StorageError("The library drive was disconnected.")


def test_storage_error_message_reaches_the_user(tmp_path, make_cine_file, complete_experiment):
    service = build_service(storage=FailingStorage(tmp_path))
    outcome = service.import_file(make_cine_file(), complete_experiment)
    assert "disconnected" in outcome.message


# ------------------------------------------------------------------------------ the queue


def test_queue_continues_after_a_failure(tmp_path, make_cine_file, complete_experiment):
    bad = ValidationIssue(IssueCode.INCOMPLETE, "This file is incomplete.")
    service = build_service(validator=FakeValidator({"b.cine": [bad]}), root=tmp_path)
    paths = [
        make_cine_file("a.cine"),
        make_cine_file("b.cine", 2048),
        make_cine_file("c.cine", 4096),
    ]
    items = [(service.prepare(p), complete_experiment) for p in paths]

    outcomes = service.commit_queue(items)
    assert [o.success for o in outcomes] == [True, False, True]


def test_cancelled_queue_imports_nothing_more(import_service, make_cine_file, complete_experiment):
    cancel = CancelToken()
    cancel.cancel()
    preview = import_service.prepare(make_cine_file())
    outcomes = import_service.commit_queue([(preview, complete_experiment)], cancel=cancel)
    assert not outcomes[0].success
    assert outcomes[0].issues[-1].code == IssueCode.CANCELLED


def test_queue_progress_names_file_position(import_service, make_cine_file, complete_experiment):
    messages: list[str] = []
    previews = [import_service.prepare(make_cine_file(f"{n}.cine", 100 + n)) for n in range(2)]
    import_service.commit_queue(
        [(p, complete_experiment) for p in previews], progress=lambda d, t, m: messages.append(m)
    )
    assert any(m.startswith("File 2 of 2") for m in messages)


def test_cancel_during_prepare_is_reported(import_service, make_cine_file):
    cancel = CancelToken()
    cancel.cancel()
    preview = import_service.prepare(make_cine_file(), cancel=cancel)
    assert not preview.can_import
    assert preview.issues[0].code == IssueCode.CANCELLED
