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

#: Increase when the schema changes.
SCHEMA_VERSION = 1


def create_schema(connection: sqlite3.Connection) -> None:
    """Create all tables and indexes if they do not exist, and set ``PRAGMA user_version``.

    Must be safe to call on an existing database (idempotent).

    Errors:
        CatalogueError if the database is newer than SCHEMA_VERSION (written by a newer SCONE).
    """
    raise NotImplementedError("F3: owner TBD")
