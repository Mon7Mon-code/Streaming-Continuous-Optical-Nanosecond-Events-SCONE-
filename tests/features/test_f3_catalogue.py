"""F3 Catalogue database and search: acceptance tests.

Owner: TBD. Remove the skip mark from each test as you make it pass. All tests use a temporary
database file; ``make_recording`` comes from tests/conftest.py.
"""

from __future__ import annotations

import dataclasses
import math
import sqlite3
import threading
from datetime import UTC, date, datetime

import pytest

from scone.catalogue.repository import CatalogueRepository
from scone.catalogue.schema import (
    CAMERA_COLUMNS,
    EXPERIMENT_COLUMNS,
    RECORDING_COLUMNS,
    SCHEMA_VERSION,
)
from scone.errors import CatalogueError, DuplicateRecordingError, RecordNotFoundError
from scone.fakes import FakeCatalogue
from scone.fields import SEARCHABLE_NUMERIC_FIELDS
from scone.models import (
    CameraMetadata,
    ExperimentMetadata,
    NumericRange,
    Recording,
    RecordingStatus,
    SearchQuery,
)

SKIP = "F3 not implemented"


@pytest.fixture
def repo(tmp_path):
    repository = CatalogueRepository(tmp_path / "scone.db")
    repository.initialise()
    yield repository
    repository.close()


def test_added_recording_reads_back_identically(repo, make_recording):
    recording = make_recording()
    repo.add(recording)
    assert repo.get(recording.recording_id) == recording


def test_data_survives_reopening_the_database(tmp_path, make_recording):
    first = CatalogueRepository(tmp_path / "scone.db")
    first.initialise()
    first.add(make_recording())
    first.close()
    second = CatalogueRepository(tmp_path / "scone.db")
    second.initialise()
    assert second.get("SCN-20261201-143205-0001") == make_recording()
    second.close()


def test_initialise_twice_is_safe(repo):
    repo.initialise()


def test_duplicate_checksum_is_refused(repo, make_recording):
    repo.add(make_recording())
    with pytest.raises(DuplicateRecordingError) as info:
        repo.add(make_recording(recording_id="SCN-20261201-143205-0002"))
    assert info.value.existing_id == "SCN-20261201-143205-0001"


def test_duplicate_id_is_refused(repo, make_recording):
    repo.add(make_recording())
    with pytest.raises(DuplicateRecordingError):
        repo.add(make_recording(sha256="b" * 64))


def test_find_by_checksum(repo, make_recording):
    repo.add(make_recording())
    assert repo.find_by_checksum("a" * 64).recording_id == "SCN-20261201-143205-0001"
    assert repo.find_by_checksum("f" * 64) is None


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


def test_empty_query_returns_all_newest_first(repo, three):
    assert ids(repo.search(SearchQuery())) == ["0003", "0002", "0001"]


def test_search_by_operator_is_case_insensitive(repo, three):
    assert ids(repo.search(SearchQuery(operator="aline"))) == ["0003", "0001"]


def test_search_by_free_text(repo, three):
    assert ids(repo.search(SearchQuery(text="CHRIS"))) == ["0002"]


def test_search_requires_all_tags(repo, three):
    assert ids(repo.search(SearchQuery(tags=("good run", "repeat")))) == ["0003"]


def test_search_by_numeric_range_inclusive(repo, three):
    query = SearchQuery(ranges=(NumericRange("pressure_kpa", minimum=100, maximum=400),))
    assert ids(repo.search(query)) == ["0002", "0001"]


def test_search_by_camera_setting(repo, three):
    query = SearchQuery(ranges=(NumericRange("frame_rate_fps", minimum=100_000),))
    assert len(repo.search(query)) == 3


def test_search_by_date_range(repo, three):
    query = SearchQuery(date_from=date(2026, 2, 1), date_to=date(2026, 2, 28))
    assert ids(repo.search(query)) == ["0003", "0001"]


def test_search_by_status(repo, three):
    query = SearchQuery(status=RecordingStatus.DETAILS_INCOMPLETE)
    assert ids(repo.search(query)) == ["0003"]


def test_search_by_status_accepts_the_plain_string(repo, three):
    # A Qt combo box hands a StrEnum back as a plain str; that must not crash the search.
    query = SearchQuery(status="details_incomplete")
    assert ids(repo.search(query)) == ["0003"]


def test_unknown_numeric_field_is_rejected(repo, three):
    with pytest.raises(ValueError):
        repo.search(SearchQuery(ranges=(NumericRange("temperature", 0, 1),)))


def test_search_text_is_not_sql_injection(repo, three):
    assert repo.search(SearchQuery(text="'; DROP TABLE recordings; --")) == []
    assert len(repo.search(SearchQuery())) == 3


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


def test_distinct_values_for_autocomplete(repo, three):
    assert repo.distinct_values("operator") == ["Aline", "Chris"]
    assert repo.distinct_values("tags") == ["good run", "repeat"]
    with pytest.raises(ValueError):
        repo.distinct_values("sha256")


def test_unopenable_database_gives_catalogue_error(tmp_path):
    folder_not_file = tmp_path / "db_is_a_folder"
    folder_not_file.mkdir()
    with pytest.raises(CatalogueError):
        CatalogueRepository(folder_not_file).initialise()


# ------------------------------------------------------------------ Stage 1: added tests
# Schema, versioning, connection management and thread safety (reliability, US-10).


def test_fresh_database_has_schema_version_and_no_wal(tmp_path):
    db_path = tmp_path / "scone.db"
    repository = CatalogueRepository(db_path)
    repository.initialise()
    repository.close()

    connection = sqlite3.connect(db_path)
    try:
        tables = {
            row[0]
            for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        assert {"recordings", "tags"} <= tables
        assert connection.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
        assert connection.execute("PRAGMA journal_mode").fetchone()[0].lower() != "wal"
    finally:
        connection.close()


def test_database_from_newer_scone_is_refused_and_left_unchanged(tmp_path):
    db_path = tmp_path / "scone.db"
    connection = sqlite3.connect(db_path)
    connection.execute(f"PRAGMA user_version = {SCHEMA_VERSION + 1}")
    connection.close()

    with pytest.raises(CatalogueError) as info:
        CatalogueRepository(db_path).initialise()
    assert "newer version" in info.value.user_message

    connection = sqlite3.connect(db_path)
    try:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION + 1
        assert connection.execute("SELECT count(*) FROM sqlite_master").fetchone()[0] == 0
    finally:
        connection.close()


def test_file_that_is_not_a_database_gives_catalogue_error(tmp_path):
    db_path = tmp_path / "scone.db"
    db_path.write_text("this is not an SQLite database", encoding="utf-8")
    with pytest.raises(CatalogueError):
        CatalogueRepository(db_path).initialise()


def test_missing_library_folder_gives_catalogue_error_and_creates_nothing(tmp_path):
    library_root = tmp_path / "missing-library"
    with pytest.raises(CatalogueError) as info:
        CatalogueRepository(library_root / "scone.db").initialise()
    assert "does not exist" in info.value.user_message
    assert not library_root.exists()


def test_failed_initialise_leaves_no_open_connection(tmp_path):
    db_path = tmp_path / "scone.db"
    db_path.write_text("not a database", encoding="utf-8")
    repository = CatalogueRepository(db_path)
    with pytest.raises(CatalogueError):
        repository.initialise()
    assert repository._connection is None
    # After the problem is fixed, the same repository opens cleanly.
    db_path.unlink()
    repository.initialise()
    repository.close()


def test_close_twice_is_safe(tmp_path):
    repository = CatalogueRepository(tmp_path / "scone.db")
    repository.initialise()
    repository.close()
    repository.close()


def test_schema_columns_match_the_shared_models():
    # Fails when models.py changes (e.g. the experiment fields Chris confirms), as a reminder
    # to update the schema and increase SCHEMA_VERSION.
    nested = {"camera", "experiment"}
    assert RECORDING_COLUMNS == tuple(
        f.name for f in dataclasses.fields(Recording) if f.name not in nested
    )
    assert CAMERA_COLUMNS == tuple(f.name for f in dataclasses.fields(CameraMetadata))
    assert EXPERIMENT_COLUMNS == tuple(
        f.name for f in dataclasses.fields(ExperimentMetadata) if f.name != "tags"
    )


def test_repository_opened_on_one_thread_works_on_another(tmp_path):
    # The UI opens the catalogue on the main thread and uses it from QThreadPool workers.
    repository = CatalogueRepository(tmp_path / "scone.db")
    repository.initialise()
    errors: list[BaseException] = []
    finished: list[bool] = []

    def work() -> None:
        try:
            repository.initialise()  # runs SQL on the connection created by the main thread
            finished.append(True)
        except BaseException as error:  # captured so the main thread can report it
            errors.append(error)

    workers = [threading.Thread(target=work) for _ in range(4)]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join(timeout=10)

    assert not any(worker.is_alive() for worker in workers), "a worker thread hung (deadlock?)"
    assert errors == []
    assert finished == [True] * 4
    repository.close()


# ------------------------------------------------------------------ Stage 2: added tests
# Round-trip fidelity, atomic writes and duplicate safety (US-07, US-09, NFR-01, NFR-02).


def test_round_trip_keeps_none_values_non_ascii_text_paths_and_tag_order(repo, make_recording):
    recording = make_recording(
        source_path="C:\\Lab data\\Émilie\\run 01.cine",
        status=RecordingStatus.DETAILS_INCOMPLETE,
        camera=CameraMetadata(),  # every camera value unknown (None)
        experiment=ExperimentMetadata(
            operator="Émilie Müller",
            sample_type="微泡 lipid",
            notes="",
            tags=("zeta", "alpha", "mu"),  # deliberately not alphabetical
        ),
    )
    repo.add(recording)
    assert repo.get(recording.recording_id) == recording
    assert repo.find_by_checksum(recording.sha256) == recording


def test_failed_add_rolls_back_and_writes_nothing(tmp_path, make_recording):
    # A None tag passes model construction and to_dict, then breaks the tags table's NOT NULL
    # rule. The tags are inserted AFTER the recording row, so this checks the rollback.
    db_path = tmp_path / "scone.db"
    repository = CatalogueRepository(db_path)
    repository.initialise()
    broken = make_recording(experiment=ExperimentMetadata(tags=("good run", None)))

    with pytest.raises(CatalogueError) as info:
        repository.add(broken)
    assert "tags.tag" in info.value.detail  # the failure came from the tags insert
    with pytest.raises(RecordNotFoundError):
        repository.get(broken.recording_id)
    assert repository.find_by_checksum(broken.sha256) is None
    repository.add(make_recording())  # the repository is still usable afterwards
    repository.close()

    connection = sqlite3.connect(db_path)
    try:
        assert connection.execute("SELECT count(*) FROM recordings").fetchone()[0] == 1
        assert connection.execute("SELECT count(*) FROM tags").fetchone()[0] == 1
    finally:
        connection.close()


def test_simultaneous_adds_of_the_same_file_store_it_once(repo, make_recording):
    # Two worker threads import the same file (same checksum) at the same moment.
    candidates = [
        make_recording(recording_id="SCN-20261201-143205-0001"),
        make_recording(recording_id="SCN-20261201-143205-0002"),
    ]
    start = threading.Barrier(len(candidates))
    outcomes: list[object] = []

    def work(recording) -> None:
        try:
            start.wait(timeout=5)
            repo.add(recording)
            outcomes.append("stored")
        except BaseException as error:  # captured so the main thread can check it
            outcomes.append(error)

    workers = [threading.Thread(target=work, args=(r,)) for r in candidates]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join(timeout=10)

    assert not any(worker.is_alive() for worker in workers), "a worker thread hung (deadlock?)"
    assert outcomes.count("stored") == 1
    duplicates = [o for o in outcomes if isinstance(o, DuplicateRecordingError)]
    assert len(duplicates) == 1
    stored_id = repo.find_by_checksum("a" * 64).recording_id
    assert duplicates[0].existing_id == stored_id


def test_using_the_repository_before_initialise_gives_catalogue_error(tmp_path):
    repository = CatalogueRepository(tmp_path / "scone.db")
    with pytest.raises(CatalogueError) as info:
        repository.get("SCN-20261201-143205-0001")
    assert not isinstance(info.value, RecordNotFoundError)
    assert "not open" in info.value.user_message


# ------------------------------------------------------------------ Stage 3: added tests
# Search rules from the SearchQuery docstring (US-08, UR2) and injection/wildcard safety.


@pytest.fixture
def described(repo, make_recording):
    recording = make_recording(
        original_filename="bubble_run.cine",
        experiment=ExperimentMetadata(
            operator="Aline",
            sample_type="Definity",
            notes="cavitation seen",
            tags=("inertial",),
        ),
    )
    repo.add(recording)
    return recording


@pytest.mark.parametrize(
    "text, found",
    [
        ("143205-0001", True),  # recording ID
        ("BUBBLE_RUN", True),  # original file name
        ("ALINE", True),  # operator
        ("definity", True),  # sample type
        ("Cavitation", True),  # notes
        ("INERTIAL", True),  # tag
        ("Phantom", False),  # camera model: not a text-search field
        ("Aline Definity", False),  # spans two fields: each field is matched on its own
    ],
)
def test_free_text_matches_each_listed_field_only(repo, described, text, found):
    assert repo.search(SearchQuery(text=text)) == ([described] if found else [])


def test_operator_and_sample_type_are_exact_not_substring(repo, described):
    assert repo.search(SearchQuery(sample_type="DEFINITY")) == [described]
    assert repo.search(SearchQuery(sample_type="Defin")) == []
    assert repo.search(SearchQuery(operator="Alin")) == []


def test_non_ascii_text_is_case_insensitive(repo, make_recording):
    recording = make_recording(experiment=ExperimentMetadata(operator="ÉMILIE Müller"))
    repo.add(recording)
    assert repo.search(SearchQuery(operator="émilie müller")) == [recording]  # exact match
    assert repo.search(SearchQuery(operator="émilie")) == []  # operator is not a substring
    assert repo.search(SearchQuery(text="émilie")) == [recording]  # free text is


def test_wildcard_characters_match_literally(repo, make_recording):
    plain = make_recording(experiment=ExperimentMetadata(notes="ordinary run"))
    repo.add(plain)
    assert repo.search(SearchQuery(text="%")) == []
    assert repo.search(SearchQuery(text="_")) == []  # "run01.cine" has no underscore
    percent = make_recording(
        recording_id="SCN-20261201-143205-0002",
        sha256="b" * 64,
        experiment=ExperimentMetadata(notes="100% done"),
    )
    repo.add(percent)
    assert repo.search(SearchQuery(text="%")) == [percent]


def test_recording_with_several_matching_tags_is_returned_once(repo, make_recording):
    recording = make_recording(experiment=ExperimentMetadata(tags=("run 1", "run 2")))
    repo.add(recording)
    assert repo.search(SearchQuery(text="run 1")) == [recording]
    assert repo.search(SearchQuery(text="run")) == [recording]


def test_filters_are_combined_with_and(repo, three):
    query = SearchQuery(
        operator="aline",
        status=RecordingStatus.DETAILS_INCOMPLETE,
        date_from=date(2026, 2, 1),
        date_to=date(2026, 2, 28),
    )
    assert ids(repo.search(query)) == ["0003"]
    impossible = SearchQuery(operator="chris", status=RecordingStatus.DETAILS_INCOMPLETE)
    assert repo.search(impossible) == []


def test_search_results_equal_the_stored_recordings(repo, three):
    assert repo.search(SearchQuery()) == list(reversed(three))


def test_limit_returns_the_newest_and_rejects_negative_values(repo, three):
    assert ids(repo.search(SearchQuery(limit=2))) == ["0003", "0002"]
    assert repo.search(SearchQuery(limit=0)) == []
    with pytest.raises(ValueError):
        repo.search(SearchQuery(limit=-1))


def test_equal_import_times_are_ordered_by_id(repo, make_recording):
    for number in ("0001", "0003", "0002"):
        repo.add(make_recording(recording_id=f"SCN-20261201-143205-{number}", sha256=number * 16))
    assert ids(repo.search(SearchQuery())) == ["0003", "0002", "0001"]


# ------------------------------------------------------------------ Stage 4: added tests
# Numeric ranges (US-08): every searchable field, inclusive bounds, NULL/zero, AND, whitelist.


def _stored_value(recording, field_name):
    """Where SEARCHABLE_NUMERIC_FIELDS says each field lives (experiment, camera, recording)."""
    for source in (recording.experiment, recording.camera, recording):
        if hasattr(source, field_name):
            return getattr(source, field_name)
    raise AssertionError(field_name)


def test_every_searchable_numeric_field_is_a_catalogue_column():
    columns = set(RECORDING_COLUMNS + CAMERA_COLUMNS + EXPERIMENT_COLUMNS)
    assert set(SEARCHABLE_NUMERIC_FIELDS) <= columns


@pytest.mark.parametrize("field_name", sorted(SEARCHABLE_NUMERIC_FIELDS))
def test_each_searchable_field_has_inclusive_bounds(repo, make_recording, field_name):
    recording = make_recording()
    repo.add(recording)
    value = _stored_value(recording, field_name)
    assert value is not None

    def search(**bounds):
        return repo.search(SearchQuery(ranges=(NumericRange(field_name, **bounds),)))

    assert search(minimum=value, maximum=value) == [recording]  # both bounds inclusive
    assert search(minimum=value) == [recording]  # minimum only
    assert search(maximum=value) == [recording]  # maximum only
    assert search(minimum=value + 1) == []
    assert search(maximum=value - 1) == []


def test_zero_is_a_real_bound_and_unknown_values_never_match(repo, make_recording):
    zero = make_recording(experiment=ExperimentMetadata(pressure_kpa=0.0))
    unknown = make_recording(
        recording_id="SCN-20261201-143205-0002",
        sha256="b" * 64,
        experiment=ExperimentMetadata(pressure_kpa=None),
    )
    positive = make_recording(
        recording_id="SCN-20261201-143205-0003",
        sha256="c" * 64,
        experiment=ExperimentMetadata(pressure_kpa=50.0),
    )
    for recording in (zero, unknown, positive):
        repo.add(recording)

    def search(**bounds):
        return repo.search(SearchQuery(ranges=(NumericRange("pressure_kpa", **bounds),)))

    assert search(maximum=0) == [zero]  # a 0 bound is applied, not ignored
    assert search(minimum=0) == [positive, zero]
    assert search(minimum=0, maximum=0) == [zero]
    assert search() == [positive, zero]  # no bounds: "has a known value", as in the fake


def test_ranges_combine_with_each_other_and_with_other_filters(repo, three):
    at_least_100_kpa = NumericRange("pressure_kpa", minimum=100)
    fast_camera = NumericRange("frame_rate_fps", minimum=100_000)
    query = SearchQuery(operator="aline", ranges=(at_least_100_kpa, fast_camera))
    assert ids(repo.search(query)) == ["0001"]

    same_field_twice = (at_least_100_kpa, NumericRange("pressure_kpa", maximum=200))
    assert ids(repo.search(SearchQuery(ranges=same_field_twice))) == ["0001"]

    impossible = (at_least_100_kpa, NumericRange("pressure_kpa", maximum=50))
    assert repo.search(SearchQuery(ranges=impossible)) == []


def test_ranges_keep_newest_first_order_and_limit(repo, three):
    query = SearchQuery(ranges=(NumericRange("pressure_kpa", minimum=0),), limit=1)
    assert ids(repo.search(query)) == ["0002"]


@pytest.mark.parametrize(
    "field_name",
    [
        "storage_bits_per_pixel",  # a real column, but not listed as searchable
        "sha256",
        "pressure_kpa IS NOT NULL OR 1=1 --",
        "pressure_kpa; DROP TABLE recordings; --",
    ],
)
def test_range_fields_outside_the_whitelist_are_rejected_before_any_sql(
    tmp_path, repo, three, field_name
):
    query = SearchQuery(ranges=(NumericRange(field_name, 0, 1),))
    with pytest.raises(ValueError):
        repo.search(query)
    assert len(repo.search(SearchQuery())) == 3  # nothing was changed
    with pytest.raises(ValueError):  # checked even before the database is opened
        CatalogueRepository(tmp_path / "never-opened.db").search(query)


@pytest.mark.parametrize(
    "bounds",
    [
        {"minimum": math.nan},
        {"maximum": math.nan},
        {"minimum": math.nan, "maximum": 400},
        {"minimum": 100, "maximum": math.nan},
    ],
)
def test_nan_range_bounds_are_rejected(tmp_path, repo, three, bounds):
    query = SearchQuery(ranges=(NumericRange("pressure_kpa", **bounds),))
    with pytest.raises(ValueError, match="NaN"):
        repo.search(query)
    with pytest.raises(ValueError, match="NaN"):  # checked even before the database is opened
        CatalogueRepository(tmp_path / "never-opened.db").search(query)


# ------------------------------------------------------------------ Stage 5: added tests
# Editing details (US-11) and autocomplete values (US-02): atomicity, immutability, security.

LATER = datetime(2026, 12, 5, tzinfo=UTC)


def test_failed_update_rolls_back_and_keeps_the_original(repo, make_recording):
    # A None tag passes replace() and to_dict, then breaks the tags table's NOT NULL rule.
    # The tag insert runs AFTER the row UPDATE and the old tags' DELETE, so this tests rollback.
    original = make_recording()
    repo.add(original)
    broken = ExperimentMetadata(operator="Someone Else", tags=("ok", None))

    with pytest.raises(CatalogueError) as info:
        repo.update_experiment(original.recording_id, broken, RecordingStatus.STORED, LATER)
    assert "tags.tag" in info.value.detail  # the failure came from the tag insert
    assert repo.get(original.recording_id) == original  # details, status, time and tags intact


def test_update_preserves_recording_information_and_other_records(repo, three, make_recording):
    target, *others = three[2], three[0], three[1]
    new_details = ExperimentMetadata(operator="Polina", pressure_kpa=250.0, tags=("fixed",))
    updated = repo.update_experiment(
        target.recording_id, new_details, RecordingStatus.STORED, LATER
    )

    assert (updated.experiment, updated.status, updated.updated_at_utc) == (
        new_details,
        RecordingStatus.STORED,
        LATER,
    )
    # Everything else (ID, file name, paths, size, checksum, import time, camera) is unchanged.
    restored = dataclasses.replace(
        updated,
        experiment=target.experiment,
        status=target.status,
        updated_at_utc=target.updated_at_utc,
    )
    assert restored == target
    assert repo.get(target.recording_id) == updated
    for other in others:
        assert repo.get(other.recording_id) == other
    assert repo.search(SearchQuery(status=RecordingStatus.DETAILS_INCOMPLETE)) == []


def test_update_replaces_tags_and_keeps_their_order(repo, make_recording):
    original = make_recording(experiment=ExperimentMetadata(tags=("a", "b", "c")))
    repo.add(original)
    new_details = ExperimentMetadata(tags=("c", "x", "a"))
    repo.update_experiment(
        original.recording_id, new_details, RecordingStatus.DETAILS_INCOMPLETE, LATER
    )

    assert repo.get(original.recording_id).experiment.tags == ("c", "x", "a")
    assert repo.search(SearchQuery(tags=("b",))) == []  # old tag really gone
    assert repo.distinct_values("tags") == ["a", "c", "x"]


def test_update_of_unknown_id_raises_not_found_and_creates_nothing(repo, complete_experiment):
    with pytest.raises(RecordNotFoundError):
        repo.update_experiment(
            "SCN-20000101-000000-dead", complete_experiment, RecordingStatus.STORED, LATER
        )
    assert repo.search(SearchQuery()) == []


def test_update_with_a_time_without_timezone_is_rejected_and_changes_nothing(
    repo, make_recording, incomplete_experiment
):
    original = make_recording()
    repo.add(original)
    naive = datetime(2026, 12, 5)  # no tzinfo: would make the stored record unreadable
    with pytest.raises(ValueError):
        repo.update_experiment(
            original.recording_id, incomplete_experiment, RecordingStatus.STORED, naive
        )
    assert repo.get(original.recording_id) == original


def test_distinct_values_match_the_fake_catalogue(repo, make_recording):
    # F5 is built against the fake, so autocomplete must give the same lists.
    details = [
        ExperimentMetadata(operator="Aline", sample_type="SonoVue", tags=("good run",)),
        ExperimentMetadata(operator="aline", sample_type="sonovue", tags=("repeat", "good run")),
        ExperimentMetadata(operator="Zoë", sample_type="Definity", tags=("Zoë's",)),
        ExperimentMetadata(operator="Émilie", sample_type=None, tags=()),
        ExperimentMetadata(operator=None, sample_type="", tags=("ab", "Ab")),
        ExperimentMetadata(operator="", sample_type="SonoVue", tags=("good run",)),
    ]
    fake = FakeCatalogue()
    for number, experiment in enumerate(details, start=1):
        recording = make_recording(
            recording_id=f"SCN-20261201-143205-{number:04d}",
            sha256=f"{number:064d}",
            experiment=experiment,
        )
        repo.add(recording)
        fake.add(recording)

    for field_name in ("operator", "sample_type", "tags"):
        assert repo.distinct_values(field_name) == fake.distinct_values(field_name), field_name
    assert repo.distinct_values("operator") == ["Aline", "Zoë", "aline", "Émilie"]


def test_distinct_values_leave_out_empty_tags(repo, make_recording):
    # Documented difference: the spec says "non-empty"; the fake would list "".
    repo.add(make_recording(experiment=ExperimentMetadata(tags=("", "good run"))))
    assert repo.distinct_values("tags") == ["good run"]


@pytest.mark.parametrize(
    "field_name",
    ["notes", "sha256", "", "Operator", "operator; DROP TABLE recordings; --"],
)
def test_distinct_values_reject_unsupported_names_even_when_empty(tmp_path, repo, field_name):
    with pytest.raises(ValueError):
        repo.distinct_values(field_name)  # repo is empty, unlike the fake this still raises
    with pytest.raises(ValueError):  # checked even before the database is opened
        CatalogueRepository(tmp_path / "never-opened.db").distinct_values(field_name)
    assert repo.search(SearchQuery()) == []  # the table still exists and works
