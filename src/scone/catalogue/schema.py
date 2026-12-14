"""F3 SQLite schema for the catalogue.

Owner: TBD. See docs/FEATURES.md, section F3.

Design notes for the owner:

* One ``recordings`` table with one column per field of Recording, CameraMetadata and
  ExperimentMetadata (flat columns make numeric range search simple), plus a ``tags`` table
  (recording_id, tag). Per-frame timestamps are NOT stored in the database (sidecar only).
* ``recording_id`` PRIMARY KEY; ``sha256`` UNIQUE (the final guard against duplicates).
* Store datetimes as ISO-8601 UTC text and dates as ISO text so they sort correctly.
* Record ``SCHEMA_VERSION`` in ``PRAGMA user_version`` so later changes can migrate.
* The database lives in the library root and is used by one writer at a time (MVP decision);
  do not enable WAL mode, because it is unsafe on network drives.
"""

from __future__ import annotations

import sqlite3

from scone.errors import CatalogueError

#: Increase when the schema changes.
SCHEMA_VERSION = 1

#: Columns holding the top-level fields of ``Recording`` (camera and experiment excluded).
RECORDING_COLUMNS: tuple[str, ...] = (
    "recording_id",
    "original_filename",
    "source_path",
    "library_path",
    "file_size_bytes",
    "sha256",
    "imported_at_utc",
    "updated_at_utc",
    "status",
)

#: Columns holding the fields of ``CameraMetadata``, in model order.
CAMERA_COLUMNS: tuple[str, ...] = (
    "frame_rate_fps",
    "exposure_us",
    "width_px",
    "height_px",
    "bit_depth",
    "storage_bits_per_pixel",
    "frames_saved",
    "frames_recorded",
    "first_frame_number",
    "post_trigger_frames",
    "trigger_time_utc",
    "camera_serial",
    "camera_model",
    "software_version",
    "description",
)

#: Columns holding the fields of ``ExperimentMetadata`` except ``tags`` (see the tags table).
EXPERIMENT_COLUMNS: tuple[str, ...] = (
    "experiment_date",
    "operator",
    "sample_type",
    "pressure_kpa",
    "frequency_mhz",
    "pulse_length_cycles",
    "notes",
)

# Unknown values are stored as NULL (never 0 or ""), so camera and experiment columns are
# nullable. Datetimes and dates are ISO-8601 text. recording_id is NOT NULL explicitly because
# SQLite otherwise allows NULL in a non-INTEGER primary key.
_CREATE_STATEMENTS: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS recordings (
        recording_id           TEXT    NOT NULL PRIMARY KEY,
        original_filename      TEXT    NOT NULL,
        source_path            TEXT    NOT NULL,
        library_path           TEXT    NOT NULL,
        file_size_bytes        INTEGER NOT NULL,
        sha256                 TEXT    NOT NULL UNIQUE,
        imported_at_utc        TEXT    NOT NULL,
        updated_at_utc         TEXT    NOT NULL,
        status                 TEXT    NOT NULL,
        frame_rate_fps         REAL,
        exposure_us            REAL,
        width_px               INTEGER,
        height_px              INTEGER,
        bit_depth              INTEGER,
        storage_bits_per_pixel INTEGER,
        frames_saved           INTEGER,
        frames_recorded        INTEGER,
        first_frame_number     INTEGER,
        post_trigger_frames    INTEGER,
        trigger_time_utc       TEXT,
        camera_serial          TEXT,
        camera_model           TEXT,
        software_version       TEXT,
        description            TEXT,
        experiment_date        TEXT,
        operator               TEXT,
        sample_type            TEXT,
        pressure_kpa           REAL,
        frequency_mhz          REAL,
        pulse_length_cycles    REAL,
        notes                  TEXT    NOT NULL DEFAULT ''
    )
    """,
    # position keeps the tags in the order they were entered, so a recording reads back
    # exactly as it was added.
    """
    CREATE TABLE IF NOT EXISTS tags (
        recording_id TEXT    NOT NULL REFERENCES recordings (recording_id) ON DELETE CASCADE,
        position     INTEGER NOT NULL,
        tag          TEXT    NOT NULL,
        PRIMARY KEY (recording_id, position)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_recordings_imported_at ON recordings (imported_at_utc)",
    "CREATE INDEX IF NOT EXISTS idx_recordings_operator ON recordings (operator)",
    "CREATE INDEX IF NOT EXISTS idx_recordings_experiment_date ON recordings (experiment_date)",
    "CREATE INDEX IF NOT EXISTS idx_tags_tag ON tags (tag)",
)


def create_schema(connection: sqlite3.Connection) -> None:
    """Create all tables and indexes if they do not exist, and set ``PRAGMA user_version``.

    Must be safe to call on an existing database (idempotent). The version check, the tables
    and the version number are written in ONE transaction, so a database is never stamped
    with a version unless its whole schema exists.

    Errors:
        CatalogueError if the database is newer than SCHEMA_VERSION (written by a newer SCONE).
        sqlite3.Error for other database failures (the caller turns these into CatalogueError).
    """
    # BEGIN IMMEDIATE takes the write lock straight away, so no other program can change the
    # schema between our version check and our CREATE statements.
    connection.execute("BEGIN IMMEDIATE")
    try:
        found_version = connection.execute("PRAGMA user_version").fetchone()[0]
        if found_version > SCHEMA_VERSION:
            raise CatalogueError(
                "The library database was created by a newer version of SCONE. "
                "Please update SCONE before opening this library.",
                detail=f"database version {found_version}, supported up to {SCHEMA_VERSION}",
            )
        for statement in _CREATE_STATEMENTS:
            connection.execute(statement)
        # PRAGMA values cannot be bound as parameters; SCHEMA_VERSION is a constant int.
        connection.execute(f"PRAGMA user_version = {int(SCHEMA_VERSION)}")
        connection.commit()
    except BaseException:
        connection.rollback()
        raise
