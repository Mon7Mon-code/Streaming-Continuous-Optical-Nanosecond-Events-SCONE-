"""F3 Catalogue repository: store, find and edit recordings in SQLite.

Owner: TBD. Covers US-06, US-07, US-08, US-09, US-11. See docs/FEATURES.md, section F3.

Implements :class:`scone.interfaces.Catalogue`. Use only the standard-library ``sqlite3``
module and parameterised queries (never build SQL with f-strings from user input).
"""

from __future__ import annotations

import dataclasses
import math
import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from scone.catalogue.schema import (
    CAMERA_COLUMNS,
    EXPERIMENT_COLUMNS,
    RECORDING_COLUMNS,
    create_schema,
)
from scone.errors import CatalogueError, DuplicateRecordingError, RecordNotFoundError, SconeError
from scone.fields import SEARCHABLE_NUMERIC_FIELDS
from scone.models import ExperimentMetadata, Recording, RecordingStatus, SearchQuery

#: Every column of the recordings table, in the order used for INSERT and SELECT.
_ALL_COLUMNS = RECORDING_COLUMNS + CAMERA_COLUMNS + EXPERIMENT_COLUMNS

# These SQL strings are built once from the fixed column names in schema.py (never from user
# input). Every value is passed separately as a "?" parameter.
_INSERT_RECORDING_SQL = (
    f"INSERT INTO recordings ({', '.join(_ALL_COLUMNS)}) "
    f"VALUES ({', '.join('?' for _ in _ALL_COLUMNS)})"
)
_SELECT_RECORDING_SQL = f"SELECT {', '.join(_ALL_COLUMNS)} FROM recordings WHERE recording_id = ?"
_INSERT_TAG_SQL = "INSERT INTO tags (recording_id, position, tag) VALUES (?, ?, ?)"

#: The only columns update_experiment() may change (US-11). The ID, checksum, paths, import
#: time, file size and camera settings are deliberately not in this list.
_EDITABLE_COLUMNS = EXPERIMENT_COLUMNS + ("status", "updated_at_utc")
_UPDATE_DETAILS_SQL = (
    f"UPDATE recordings SET {', '.join(f'{name} = ?' for name in _EDITABLE_COLUMNS)} "
    "WHERE recording_id = ?"
)

#: distinct_values(): one fixed query per supported field, so the field name itself never
#: becomes part of the SQL. NULL and empty values are left out; ORDER BY compares text by
#: code point, the same order as Python's sorted() in the fake.
_DISTINCT_VALUES_SQL = {
    "operator": (
        "SELECT DISTINCT operator FROM recordings "
        "WHERE operator IS NOT NULL AND operator <> '' ORDER BY operator"
    ),
    "sample_type": (
        "SELECT DISTINCT sample_type FROM recordings "
        "WHERE sample_type IS NOT NULL AND sample_type <> '' ORDER BY sample_type"
    ),
    "tags": "SELECT DISTINCT tag FROM tags WHERE tag <> '' ORDER BY tag",
}


#: Recording columns searched by SearchQuery.text (tags are searched separately).
_TEXT_SEARCH_COLUMNS = ("recording_id", "original_filename", "operator", "sample_type", "notes")

# "This recording has a tag matching {condition}". EXISTS (not a JOIN) means a recording with
# several matching tags is still returned only once.
_HAS_TAG = "EXISTS (SELECT 1 FROM tags WHERE tags.recording_id = recordings.recording_id AND {})"


def _scone_lower(value: object) -> object:
    """SQL function ``scone_lower``: Python's ``str.lower`` (SQLite's LOWER() is ASCII-only).

    Registered on the connection by :meth:`CatalogueRepository.initialise`, so "émilie" matches
    "ÉMILIE" exactly as it does in the fake catalogue. NULL stays NULL.
    """
    return value.lower() if isinstance(value, str) else value


def _search_conditions(query: SearchQuery) -> tuple[list[str], list[object]]:
    """Turn a SearchQuery into SQL conditions (joined with AND) and their parameters.

    Each condition is a fixed string written here; every user value goes into the parameter
    list and reaches SQLite as a "?" placeholder, so search text can never change the SQL.
    Range fields are checked against SEARCHABLE_NUMERIC_FIELDS before any SQL is built.
    """
    conditions: list[str] = []
    parameters: list[object] = []

    if query.text:
        # instr() has no wildcards, so "%" and "_" in the search text match literally.
        needle = query.text.lower()
        matches = [f"instr(scone_lower({column}), ?) > 0" for column in _TEXT_SEARCH_COLUMNS]
        matches.append(_HAS_TAG.format("instr(scone_lower(tags.tag), ?) > 0"))
        conditions.append("(" + " OR ".join(matches) + ")")
        parameters.extend([needle] * len(matches))
    if query.operator:
        conditions.append("scone_lower(operator) = ?")
        parameters.append(query.operator.lower())
    if query.sample_type:
        conditions.append("scone_lower(sample_type) = ?")
        parameters.append(query.sample_type.lower())
    for tag in query.tags:
        # Exact and case-sensitive, like the fake; one condition per tag means ALL must match.
        conditions.append(_HAS_TAG.format("tags.tag = ?"))
        parameters.append(tag)
    if query.date_from is not None:
        conditions.append("experiment_date >= ?")
        parameters.append(query.date_from.isoformat())
    if query.date_to is not None:
        conditions.append("experiment_date <= ?")
        parameters.append(query.date_to.isoformat())
    if query.status is not None:
        conditions.append("status = ?")
        # RecordingStatus(...) also accepts the plain string a UI widget may hand back.
        parameters.append(RecordingStatus(query.status).value)
    for numeric_range in query.ranges:
        # Whitelist first: only a name listed in fields.py (each one a column of the
        # recordings table) is ever written into the SQL. The bounds are "?" parameters.
        if numeric_range.field not in SEARCHABLE_NUMERIC_FIELDS:
            raise ValueError(f"Cannot search on {numeric_range.field!r}")
        # NumericRange accepts NaN, but SQLite would store it as NULL and match nothing.
        for bound in (numeric_range.minimum, numeric_range.maximum):
            if bound is not None and math.isnan(bound):
                raise ValueError(f"{numeric_range.field}: a range bound cannot be NaN")
        column = numeric_range.field
        # An unknown value (NULL) never matches a range, even an open-ended one (as in the fake).
        conditions.append(f"{column} IS NOT NULL")
        # "is not None", not truthiness: 0 is a real bound (0 kPa is a real pressure).
        if numeric_range.minimum is not None:
            conditions.append(f"{column} >= ?")
            parameters.append(numeric_range.minimum)
        if numeric_range.maximum is not None:
            conditions.append(f"{column} <= ?")
            parameters.append(numeric_range.maximum)
    return conditions, parameters


def _recording_to_row(recording: Recording) -> tuple[object, ...]:
    """Flatten a Recording into column values, in ``_ALL_COLUMNS`` order.

    Uses the shared ``Recording.to_dict`` so the database stores exactly what the sidecar
    stores: ISO-8601 text for datetimes and dates, the status value, None for unknown values.
    """
    data = recording.to_dict()
    camera = data["camera"]
    experiment = data["experiment"]
    return (
        tuple(data[name] for name in RECORDING_COLUMNS)
        + tuple(camera[name] for name in CAMERA_COLUMNS)
        + tuple(experiment[name] for name in EXPERIMENT_COLUMNS)
    )


def _read_recording(connection: sqlite3.Connection, recording_id: str) -> Recording | None:
    """Load one recording and its tags (in their original order), or None if there is none."""
    row = connection.execute(_SELECT_RECORDING_SQL, (recording_id,)).fetchone()
    if row is None:
        return None
    values = dict(zip(_ALL_COLUMNS, row, strict=True))
    tags = [
        tag
        for (tag,) in connection.execute(
            "SELECT tag FROM tags WHERE recording_id = ? ORDER BY position", (recording_id,)
        )
    ]
    data = {name: values[name] for name in RECORDING_COLUMNS}
    data["camera"] = {name: values[name] for name in CAMERA_COLUMNS}
    data["experiment"] = {name: values[name] for name in EXPERIMENT_COLUMNS}
    data["experiment"]["tags"] = tags
    return Recording.from_dict(data)


def _insert_tags(connection: sqlite3.Connection, recording: Recording) -> None:
    """Insert a recording's tags with their position, so their order is kept."""
    connection.executemany(
        _INSERT_TAG_SQL,
        [
            (recording.recording_id, position, tag)
            for position, tag in enumerate(recording.experiment.tags)
        ],
    )


def _not_found_error(recording_id: str) -> RecordNotFoundError:
    return RecordNotFoundError(
        f"Recording {recording_id} could not be found in the library.", detail=recording_id
    )


@contextmanager
def _write_transaction(connection: sqlite3.Connection) -> Iterator[None]:
    """Run a block as one transaction: commit if it succeeds, roll back on ANY error.

    BEGIN IMMEDIATE takes SQLite's write lock at the start, so checks made inside the block
    (e.g. "is this checksum already stored?") stay true until the commit, even if another
    SCONE program uses the same database file. Callers hold the repository lock throughout.
    """
    connection.execute("BEGIN IMMEDIATE")
    try:
        yield
        connection.commit()
    except BaseException:
        connection.rollback()
        raise


class CatalogueRepository:
    """The SQLite catalogue.

    Threading: the UI calls the catalogue from background worker threads (``ui/workers.py``),
    so the one connection is opened with ``check_same_thread=False`` and every operation,
    including whole transactions, runs while holding ``self._lock``. It is a re-entrant lock
    (``RLock``), so a method that holds it may call another method that takes it again on the
    same thread without deadlocking. There is only one lock, so lock ordering cannot deadlock.

    Args:
        db_path: The database file (usually ``<library root>/scone.db``). The constructor only
            stores the path; :meth:`initialise` opens the database.
    """

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self._connection: sqlite3.Connection | None = None
        self._lock = threading.RLock()

    def initialise(self) -> None:
        """Open (creating if needed) the database and its schema.

        The library folder itself is never created here: starting SCONE must not create files
        (see tests/test_app_launch.py). A missing folder gives a CatalogueError instead.

        Errors:
            CatalogueError with a plain-language message if the file cannot be opened or was
            written by a newer SCONE version.
        """
        with self._lock:
            opened_here = self._connection is None
            connection = self._connection
            try:
                if connection is None:
                    if not self.db_path.parent.is_dir():
                        raise CatalogueError(
                            f"The library folder {self.db_path.parent} does not exist. "
                            "Check the library location in the SCONE settings, or create "
                            "the folder, then start SCONE again."
                        )
                    connection = sqlite3.connect(self.db_path, check_same_thread=False)
                    connection.execute("PRAGMA foreign_keys = ON")
                    connection.create_function("scone_lower", 1, _scone_lower, deterministic=True)
                create_schema(connection)
            except (sqlite3.Error, SconeError) as error:
                # Never keep a half-initialised connection: close it so a later call starts
                # cleanly and no file handle is left open.
                if opened_here and connection is not None:
                    connection.close()
                if isinstance(error, SconeError):
                    raise
                raise CatalogueError(
                    f"The library database {self.db_path} could not be opened. It may be "
                    "damaged, in use by another program, or not a SCONE database.",
                    detail=f"{type(error).__name__}: {error}",
                ) from error
            self._connection = connection

    @contextmanager
    def _open_connection(self, action: str) -> Iterator[sqlite3.Connection]:
        """Hold the lock and yield the open connection for one whole operation.

        Args:
            action: What the caller is doing, for the error message, e.g. "save the recording".

        Errors:
            CatalogueError if :meth:`initialise` has not succeeded, or for any sqlite3 error.
            SconeError subclasses raised inside the block (e.g. RecordNotFoundError) pass
            through unchanged.
        """
        with self._lock:
            if self._connection is None:
                raise CatalogueError(
                    f"The library database is not open, so SCONE could not {action}. "
                    "Check the library location and restart SCONE."
                )
            try:
                yield self._connection
            except sqlite3.Error as error:
                raise CatalogueError(
                    f"The library database could not {action}.",
                    detail=f"{type(error).__name__}: {error}",
                ) from error

    def add(self, recording: Recording) -> None:
        """Insert a new recording (all metadata and tags) in one transaction.

        Errors:
            DuplicateRecordingError(existing_id) if the ID or the SHA-256 already exists;
            CatalogueError for any other database failure (nothing is half-written).

        Acceptance criteria:
            the record can be read back with :meth:`get` exactly equal to what was added.
        """
        with self._open_connection("save the recording") as connection:
            with _write_transaction(connection):
                # Same order as the fake: a checksum match names the recording already stored.
                existing = connection.execute(
                    "SELECT recording_id FROM recordings WHERE sha256 = ?", (recording.sha256,)
                ).fetchone()
                if existing is not None:
                    raise DuplicateRecordingError(existing[0])
                same_id = connection.execute(
                    "SELECT 1 FROM recordings WHERE recording_id = ?", (recording.recording_id,)
                ).fetchone()
                if same_id is not None:
                    raise DuplicateRecordingError(recording.recording_id)

                # A plain INSERT never replaces a row; the PRIMARY KEY and UNIQUE constraints
                # are the final guard.
                connection.execute(_INSERT_RECORDING_SQL, _recording_to_row(recording))
                _insert_tags(connection, recording)

    def get(self, recording_id: str) -> Recording:
        """Return one recording.

        Errors:
            RecordNotFoundError if there is no such ID.
        """
        with self._open_connection("read the recording") as connection:
            recording = _read_recording(connection, recording_id)
        if recording is None:
            raise _not_found_error(recording_id)
        return recording

    def find_by_checksum(self, sha256: str) -> Recording | None:
        """Return the recording with this SHA-256, or None (used for duplicate detection)."""
        with self._open_connection("check for duplicate recordings") as connection:
            row = connection.execute(
                "SELECT recording_id FROM recordings WHERE sha256 = ?", (sha256,)
            ).fetchone()
            if row is None:
                return None
            return _read_recording(connection, row[0])

    def search(self, query: SearchQuery) -> list[Recording]:
        """Return recordings matching every filter in ``query``, newest import first.

        Must support: free text, operator, sample type, tags (all must match), experiment date
        range, status and numeric ranges on any key of
        ``scone.fields.SEARCHABLE_NUMERIC_FIELDS`` (inclusive bounds, either may be None).
        Respect ``query.limit``.

        Matching rules (from the SearchQuery docstring): ``text`` is a case-insensitive
        substring of the ID, original file name, operator, sample type, notes or a tag, each
        field checked on its own; ``operator`` and ``sample_type`` are exact, case-insensitive;
        tags are exact and case-sensitive. Equal import times are ordered by ID, newest first.

        Known differences from FakeCatalogue (the fake is left unchanged on purpose):

        * the fake joins all text fields into one string, so a query such as "Aline SonoVue"
          can match across two fields there, but not here;
        * a negative ``limit`` makes the fake drop results; here it is an error.

        Errors:
            ValueError if a NumericRange names a field that is not searchable or has a NaN
            bound, or if ``query.limit`` is negative (SearchQuery does not define it, and
            SQLite would treat it as "no limit").
        """
        if query.limit < 0:
            raise ValueError(f"Search limit must be 0 or more, got {query.limit}")
        conditions, parameters = _search_conditions(query)
        where = f"WHERE {' AND '.join(conditions)}" if conditions else ""
        sql = (
            f"SELECT recording_id FROM recordings {where} "
            "ORDER BY imported_at_utc DESC, recording_id DESC LIMIT ?"
        )
        with self._open_connection("search the library") as connection:
            found_ids = [row[0] for row in connection.execute(sql, [*parameters, query.limit])]
            # Same reconstruction as get(), under the same lock, so results are identical.
            return [_read_recording(connection, recording_id) for recording_id in found_ids]

    def update_experiment(
        self,
        recording_id: str,
        experiment: ExperimentMetadata,
        status: RecordingStatus,
        updated_at_utc: datetime,
    ) -> Recording:
        """Replace the experiment details (and tags) of one recording (US-11).

        Only experiment fields, ``status`` and ``updated_at_utc`` change. Camera metadata,
        checksum, library path and the file itself are never touched.

        Returns:
            The updated recording.

        Errors:
            RecordNotFoundError; CatalogueError. ValueError if ``updated_at_utc`` has no
            timezone (the same check Recording makes); nothing is changed.
        """
        with self._open_connection("save the experiment details") as connection:
            with _write_transaction(connection):
                current = _read_recording(connection, recording_id)
                if current is None:
                    raise _not_found_error(recording_id)
                # Build the new record first, exactly as the fake does: replace() re-runs
                # Recording's own checks (e.g. timezone-aware times) before anything is written.
                updated = dataclasses.replace(
                    current, experiment=experiment, status=status, updated_at_utc=updated_at_utc
                )
                values = dict(zip(_ALL_COLUMNS, _recording_to_row(updated), strict=True))
                connection.execute(
                    _UPDATE_DETAILS_SQL,
                    [*(values[name] for name in _EDITABLE_COLUMNS), recording_id],
                )
                connection.execute("DELETE FROM tags WHERE recording_id = ?", (recording_id,))
                _insert_tags(connection, updated)
                # Read back BEFORE the commit: if the stored row could not be turned back into
                # a Recording, the whole update is rolled back instead of being saved.
                stored = _read_recording(connection, recording_id)
        return stored

    def distinct_values(self, field_name: str) -> list[str]:
        """Sorted distinct non-empty values of a text field, for autocomplete.

        Supported ``field_name`` values: "operator", "sample_type", "tags".

        Errors:
            ValueError for any other field name (checked before the database is used).
        """
        sql = _DISTINCT_VALUES_SQL.get(field_name)
        if sql is None:
            raise ValueError(f"No autocomplete for {field_name!r}")
        with self._open_connection("list the known values") as connection:
            return [value for (value,) in connection.execute(sql)]

    def close(self) -> None:
        """Close the database connection. Safe to call more than once."""
        with self._lock:
            if self._connection is not None:
                self._connection.close()
                self._connection = None
