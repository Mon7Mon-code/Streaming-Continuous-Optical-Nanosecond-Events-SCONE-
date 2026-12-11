"""F3 integration tests: the real SQLite catalogue behind the shared services.

ImportService and RecordService are used exactly as the app wires them (see app.py), with the
real CatalogueRepository and the other features' fakes (F1 validator, F2 extractor, F4
storage). Only temporary files are used; no lab recordings are needed.
"""

from __future__ import annotations

import dataclasses
import threading
from datetime import UTC, datetime

import pytest

from scone.app import build_real_backend
from scone.catalogue.repository import CatalogueRepository
from scone.config import AppConfig
from scone.errors import InvalidDetailsError, StorageError
from scone.fakes import (
    FakeExporter,
    FakeLibraryStorage,
    FakeMetadataExtractor,
    FakeValidator,
    SequentialIdFactory,
)
from scone.models import (
    IssueCode,
    NumericRange,
    Recording,
    RecordingStatus,
    SearchQuery,
    parse_sidecar,
)
from scone.services import ImportService, RecordService

from ..conftest import fixed_clock

#: When the details are edited (after the import at conftest.FIXED_NOW).
EDITED_AT = datetime(2026, 12, 5, 9, 30, tzinfo=UTC)


@pytest.fixture
def library(tmp_path):
    root = tmp_path / "library"
    root.mkdir()
    return root


@pytest.fixture
def catalogue(library):
    repository = CatalogueRepository(library / "scone.db")
    repository.initialise()
    yield repository
    repository.close()


@pytest.fixture
def storage(library):
    return FakeLibraryStorage(library)


@pytest.fixture
def import_service(catalogue, storage):
    return ImportService(
        validator=FakeValidator(),
        extractor=FakeMetadataExtractor(),
        storage=storage,
        catalogue=catalogue,
        id_factory=SequentialIdFactory(),
        clock=fixed_clock,
    )


@pytest.fixture
def record_service(catalogue, storage):
    return RecordService(catalogue, storage, FakeExporter(storage), clock=lambda: EDITED_AT)


@pytest.fixture
def details(complete_experiment):
    return dataclasses.replace(complete_experiment, tags=("good run", "baseline"))


def _import(import_service, path, experiment) -> Recording:
    preview = import_service.prepare(path)
    assert preview.can_import, preview.issues
    outcome = import_service.commit(preview, experiment)
    assert outcome.success, outcome.message
    return outcome.recording


def test_import_find_edit_and_reopen_workflow(
    library, catalogue, storage, import_service, record_service, make_cine_file, details
):
    # 1-2. Initialised database (fixture); prepare and commit one recording.
    source = make_cine_file("run01.cine")
    source_bytes = source.read_bytes()
    imported = _import(import_service, source, details)
    assert imported.status == RecordingStatus.STORED

    # 3. Retrieve it through RecordService: identical to what ImportService built.
    assert record_service.get(imported.recording_id) == imported

    # 4. Search by text, tags, experimental conditions and camera settings.
    queries = [
        SearchQuery(text="sonovue"),
        SearchQuery(text="RUN01"),
        SearchQuery(tags=("good run", "baseline")),
        SearchQuery(operator="test operator", sample_type="SONOVUE"),
        SearchQuery(ranges=(NumericRange("pressure_kpa", 250, 350),)),
        SearchQuery(ranges=(NumericRange("frame_rate_fps", minimum=100_000),)),
        SearchQuery(ranges=(NumericRange("file_size_bytes", maximum=imported.file_size_bytes),)),
        SearchQuery(date_from=details.experiment_date, status=RecordingStatus.STORED),
    ]
    for query in queries:
        assert record_service.search(query) == [imported], query
    assert record_service.search(SearchQuery(ranges=(NumericRange("pressure_kpa", 400),))) == []
    assert record_service.distinct_values("tags") == ["baseline", "good run"]

    # 5. Edit the details: a required field is cleared, so the status becomes incomplete.
    edited_details = dataclasses.replace(
        details, operator="Polina", pressure_kpa=None, tags=("repeat", "good run")
    )
    updated = record_service.update_details(imported.recording_id, edited_details)
    assert updated.status == RecordingStatus.DETAILS_INCOMPLETE
    assert (updated.experiment, updated.updated_at_utc) == (edited_details, EDITED_AT)

    # 6. Database and sidecar agree, and the sidecar kept its per-frame timing.
    stored = catalogue.get(imported.recording_id)
    assert stored == updated
    sidecar_recording, sidecar_timing = parse_sidecar(storage.sidecars[imported.recording_id])
    assert sidecar_recording == stored
    assert sidecar_timing is not None

    # 7. Everything that is not an experiment detail is unchanged.
    assert (
        dataclasses.replace(
            stored,
            experiment=imported.experiment,
            status=imported.status,
            updated_at_utc=imported.updated_at_utc,
        )
        == imported
    )
    assert source.read_bytes() == source_bytes  # the original file is never modified

    # 8. Importing the same file again is refused and names the existing recording.
    again = import_service.prepare(source)
    assert not again.can_import
    assert [issue.code for issue in again.issues] == [IssueCode.DUPLICATE]
    assert imported.recording_id in again.issues[0].message
    assert not import_service.commit(again, details).success
    assert len(record_service.search(SearchQuery())) == 1

    # 9. Close and reopen the database: the edited details persist.
    catalogue.close()
    reopened = CatalogueRepository(library / "scone.db")
    reopened.initialise()
    try:
        assert reopened.get(imported.recording_id) == updated
        assert reopened.search(SearchQuery(operator="polina")) == [updated]
        assert reopened.distinct_values("tags") == ["good run", "repeat"]
    finally:
        reopened.close()


def test_same_file_queued_twice_is_stored_once(
    import_service, record_service, make_cine_file, details
):
    # Both previews are made before either commit, so only the service's re-check and the
    # catalogue stand between the second commit and a duplicate.
    source = make_cine_file()
    first, second = import_service.prepare(source), import_service.prepare(source)
    outcomes = import_service.commit_queue([(first, details), (second, details)])

    assert [outcome.success for outcome in outcomes] == [True, False]
    assert IssueCode.DUPLICATE in [issue.code for issue in outcomes[1].issues]
    assert record_service.search(SearchQuery()) == [outcomes[0].recording]


def test_catalogue_unavailable_before_the_copy_means_nothing_is_copied(
    catalogue, storage, import_service, make_cine_file, details
):
    # The service re-checks duplicates before copying; with the database gone it stops there.
    preview = import_service.prepare(make_cine_file())
    catalogue.close()
    outcome = import_service.commit(preview, details)

    assert not outcome.success
    assert "not open" in outcome.message
    assert storage.stored == {}  # nothing was copied
    assert outcome.recovery_path is None


class _StorageThatLosesTheDatabase(FakeLibraryStorage):
    """Copies the file, then the database becomes unavailable (e.g. a network drive drops)."""

    def __init__(self, root, catalogue):
        super().__init__(root)
        self.catalogue = catalogue

    def store(self, *args, **kwargs):
        stored = super().store(*args, **kwargs)
        self.catalogue.close()
        return stored


def test_catalogue_failure_after_the_copy_is_reported_with_recovery_info(
    library, catalogue, make_cine_file, details
):
    storage = _StorageThatLosesTheDatabase(library, catalogue)
    service = ImportService(
        validator=FakeValidator(),
        extractor=FakeMetadataExtractor(),
        storage=storage,
        catalogue=catalogue,
        id_factory=SequentialIdFactory(),
        clock=fixed_clock,
    )
    outcome = service.commit(service.prepare(make_cine_file()), details)

    assert not outcome.success  # never reported as a success (NFR-02, US-10)
    assert "NOT complete" in outcome.message
    assert IssueCode.CATALOGUE in [issue.code for issue in outcome.issues]
    (stored,) = storage.stored.values()  # the copy exists ...
    assert outcome.recovery_path == storage.absolute_path(stored.library_path)  # ... and is named
    (sidecar,) = storage.sidecars.values()
    assert sidecar["status"] == RecordingStatus.FAILED.value  # recovery info kept

    catalogue.initialise()
    assert catalogue.search(SearchQuery()) == []  # nothing half-saved in the database


def test_recording_id_collision_is_caught_by_the_catalogue(
    catalogue, storage, import_service, make_cine_file, make_recording, details
):
    # A different recording already holds the ID the next import will get (US-06): the
    # catalogue's own check is the last guard, and the existing record is not touched.
    existing = make_recording(recording_id="SCN-20261201-143205-0001", sha256="e" * 64)
    catalogue.add(existing)
    outcome = import_service.commit(import_service.prepare(make_cine_file()), details)

    assert not outcome.success
    assert outcome.recovery_path is not None
    assert existing.recording_id in outcome.issues[-1].message
    assert catalogue.search(SearchQuery()) == [existing]


def test_invalid_edit_changes_nothing(
    import_service, record_service, catalogue, make_cine_file, details
):
    imported = _import(import_service, make_cine_file(), details)
    out_of_range = dataclasses.replace(details, pressure_kpa=-5.0)
    with pytest.raises(InvalidDetailsError):
        record_service.update_details(imported.recording_id, out_of_range)
    assert catalogue.get(imported.recording_id) == imported


def test_sidecar_failure_after_an_edit_is_reported_and_retry_succeeds(
    import_service, record_service, catalogue, storage, make_cine_file, details
):
    # Shared RecordService behaviour: the database is updated first; if the sidecar cannot
    # be rewritten the user is told to save again, and saving again brings both back in step.
    imported = _import(import_service, make_cine_file(), details)
    edited = dataclasses.replace(details, notes="bubble ruptured at frame 120")
    storage.fail_on_sidecar = True
    with pytest.raises(StorageError, match="Try saving again"):
        record_service.update_details(imported.recording_id, edited)
    assert catalogue.get(imported.recording_id).experiment == edited

    storage.fail_on_sidecar = False
    updated = record_service.update_details(imported.recording_id, edited)
    assert parse_sidecar(storage.sidecars[imported.recording_id])[0] == updated


def test_import_on_a_worker_thread_is_visible_on_the_main_thread(
    import_service, record_service, make_cine_file, details
):
    # The UI opens the catalogue on the main thread and imports on a QThreadPool thread.
    source = make_cine_file()
    results: list[object] = []

    def work() -> None:
        try:
            results.append(_import(import_service, source, details))
        except BaseException as error:  # captured so the main thread can report it
            results.append(error)

    worker = threading.Thread(target=work)
    worker.start()
    worker.join(timeout=10)
    assert not worker.is_alive()
    (result,) = results
    assert isinstance(result, Recording), result
    assert record_service.search(SearchQuery()) == [result]


def test_real_backend_opens_the_catalogue_when_the_library_folder_exists(library):
    backend = build_real_backend(AppConfig(library_root=library, db_path=library / "scone.db"))
    try:
        assert backend.startup_message is None
        assert backend.record_service.search(SearchQuery()) == []
        assert (library / "scone.db").is_file()
    finally:
        backend.record_service.catalogue.close()
