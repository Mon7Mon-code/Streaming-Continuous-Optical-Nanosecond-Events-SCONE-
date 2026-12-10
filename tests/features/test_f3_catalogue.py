"""F3 Catalogue database and search: acceptance tests.

Owner: TBD. Remove the skip mark from each test as you make it pass. All tests use a temporary
database file; ``make_recording`` comes from tests/conftest.py.
"""

from __future__ import annotations

import dataclasses
from datetime import UTC, date, datetime

import pytest

from scone.catalogue.repository import CatalogueRepository
from scone.errors import CatalogueError, DuplicateRecordingError, RecordNotFoundError
from scone.models import NumericRange, RecordingStatus, SearchQuery

SKIP = "F3 not implemented"


@pytest.fixture
def repo(tmp_path):
    repository = CatalogueRepository(tmp_path / "scone.db")
    repository.initialise()
    yield repository
    repository.close()


@pytest.mark.skip(reason=SKIP)
def test_added_recording_reads_back_identically(repo, make_recording):
    recording = make_recording()
    repo.add(recording)
    assert repo.get(recording.recording_id) == recording


@pytest.mark.skip(reason=SKIP)
def test_data_survives_reopening_the_database(tmp_path, make_recording):
    first = CatalogueRepository(tmp_path / "scone.db")
    first.initialise()
    first.add(make_recording())
    first.close()
    second = CatalogueRepository(tmp_path / "scone.db")
    second.initialise()
    assert second.get("SCN-20261201-143205-0001") == make_recording()
    second.close()


@pytest.mark.skip(reason=SKIP)
def test_initialise_twice_is_safe(repo):
    repo.initialise()


@pytest.mark.skip(reason=SKIP)
def test_duplicate_checksum_is_refused(repo, make_recording):
    repo.add(make_recording())
    with pytest.raises(DuplicateRecordingError) as info:
        repo.add(make_recording(recording_id="SCN-20261201-143205-0002"))
    assert info.value.existing_id == "SCN-20261201-143205-0001"


@pytest.mark.skip(reason=SKIP)
def test_duplicate_id_is_refused(repo, make_recording):
    repo.add(make_recording())
    with pytest.raises(DuplicateRecordingError):
        repo.add(make_recording(sha256="b" * 64))


@pytest.mark.skip(reason=SKIP)
def test_find_by_checksum(repo, make_recording):
    repo.add(make_recording())
    assert repo.find_by_checksum("a" * 64).recording_id == "SCN-20261201-143205-0001"
    assert repo.find_by_checksum("f" * 64) is None


@pytest.mark.skip(reason=SKIP)
def test_unknown_id_raises_not_found(repo):
    with pytest.raises(RecordNotFoundError):
        repo.get("SCN-20000101-000000-dead")


@pytest.fixture
def three(repo, make_recording, complete_experiment):
    def exp(**changes):
        return dataclasses.replace(complete_experiment, **changes)

    records = [
        make_recording(
            recording_id="SCN-20261201-100000-0001",
            sha256="1" * 64,
            imported_at_utc=datetime(2026, 12, 1, 10, tzinfo=UTC),
            experiment=exp(operator="Aline", pressure_kpa=100.0, tags=("good run",)),
        ),
        make_recording(
            recording_id="SCN-20261202-100000-0002",
            sha256="2" * 64,
            imported_at_utc=datetime(2026, 12, 2, 10, tzinfo=UTC),
            experiment=exp(operator="Chris", pressure_kpa=400.0, experiment_date=date(2026, 3, 1)),
        ),
        make_recording(
            recording_id="SCN-20261203-100000-0003",
            sha256="3" * 64,
            imported_at_utc=datetime(2026, 12, 3, 10, tzinfo=UTC),
            status=RecordingStatus.DETAILS_INCOMPLETE,
            experiment=exp(operator="Aline", pressure_kpa=None, tags=("repeat", "good run")),
        ),
    ]
    for record in records:
        repo.add(record)
    return records


def ids(results):
    return [r.recording_id[-4:] for r in results]


@pytest.mark.skip(reason=SKIP)
def test_empty_query_returns_all_newest_first(repo, three):
    assert ids(repo.search(SearchQuery())) == ["0003", "0002", "0001"]


@pytest.mark.skip(reason=SKIP)
def test_search_by_operator_is_case_insensitive(repo, three):
    assert ids(repo.search(SearchQuery(operator="aline"))) == ["0003", "0001"]


@pytest.mark.skip(reason=SKIP)
def test_search_by_free_text(repo, three):
    assert ids(repo.search(SearchQuery(text="CHRIS"))) == ["0002"]


@pytest.mark.skip(reason=SKIP)
def test_search_requires_all_tags(repo, three):
    assert ids(repo.search(SearchQuery(tags=("good run", "repeat")))) == ["0003"]


@pytest.mark.skip(reason=SKIP)
def test_search_by_numeric_range_inclusive(repo, three):
    query = SearchQuery(ranges=(NumericRange("pressure_kpa", minimum=100, maximum=400),))
    assert ids(repo.search(query)) == ["0002", "0001"]


@pytest.mark.skip(reason=SKIP)
def test_search_by_camera_setting(repo, three):
    query = SearchQuery(ranges=(NumericRange("frame_rate_fps", minimum=100_000),))
    assert len(repo.search(query)) == 3


@pytest.mark.skip(reason=SKIP)
def test_search_by_date_range(repo, three):
    query = SearchQuery(date_from=date(2026, 2, 1), date_to=date(2026, 2, 28))
    assert ids(repo.search(query)) == ["0003", "0001"]


@pytest.mark.skip(reason=SKIP)
def test_search_by_status(repo, three):
    query = SearchQuery(status=RecordingStatus.DETAILS_INCOMPLETE)
    assert ids(repo.search(query)) == ["0003"]


@pytest.mark.skip(reason=SKIP)
def test_unknown_numeric_field_is_rejected(repo, three):
    with pytest.raises(ValueError):
        repo.search(SearchQuery(ranges=(NumericRange("temperature", 0, 1),)))


@pytest.mark.skip(reason=SKIP)
def test_search_text_is_not_sql_injection(repo, three):
    assert repo.search(SearchQuery(text="'; DROP TABLE recordings; --")) == []
    assert len(repo.search(SearchQuery())) == 3


@pytest.mark.skip(reason=SKIP)
def test_update_experiment_changes_only_details(repo, make_recording, incomplete_experiment):
    original = make_recording()
    repo.add(original)
    later = datetime(2026, 12, 5, tzinfo=UTC)
    updated = repo.update_experiment(
        original.recording_id, incomplete_experiment, RecordingStatus.DETAILS_INCOMPLETE, later
    )
    assert updated.experiment == incomplete_experiment
    assert updated.updated_at_utc == later
    assert (updated.sha256, updated.camera, updated.library_path) == (
        original.sha256,
        original.camera,
        original.library_path,
    )
    assert repo.get(original.recording_id) == updated


@pytest.mark.skip(reason=SKIP)
def test_distinct_values_for_autocomplete(repo, three):
    assert repo.distinct_values("operator") == ["Aline", "Chris"]
    assert repo.distinct_values("tags") == ["good run", "repeat"]
    with pytest.raises(ValueError):
        repo.distinct_values("sha256")


@pytest.mark.skip(reason=SKIP)
def test_unopenable_database_gives_catalogue_error(tmp_path):
    folder_not_file = tmp_path / "db_is_a_folder"
    folder_not_file.mkdir()
    with pytest.raises(CatalogueError):
        CatalogueRepository(folder_not_file).initialise()
