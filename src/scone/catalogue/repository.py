"""F3 Catalogue repository: store, find and edit recordings in SQLite.

Owner: TBD. Covers US-06, US-07, US-08, US-09, US-11. See docs/FEATURES.md, section F3.

Implements :class:`scone.interfaces.Catalogue`. Use only the standard-library ``sqlite3``
module and parameterised queries (never build SQL with f-strings from user input).
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from scone.models import ExperimentMetadata, Recording, RecordingStatus, SearchQuery


class CatalogueRepository:
    """The SQLite catalogue.

    Args:
        db_path: The database file (usually ``<library root>/scone.db``). The constructor only
            stores the path; :meth:`initialise` opens the database.
    """

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path

    def initialise(self) -> None:
        """Open (creating if needed) the database and its schema.

        Errors:
            CatalogueError with a plain-language message if the file cannot be opened or was
            written by a newer SCONE version.
        """
        raise NotImplementedError("F3: owner TBD")

    def add(self, recording: Recording) -> None:
        """Insert a new recording (all metadata and tags) in one transaction.

        Errors:
            DuplicateRecordingError(existing_id) if the ID or the SHA-256 already exists;
            CatalogueError for any other database failure (nothing is half-written).

        Acceptance criteria:
            the record can be read back with :meth:`get` exactly equal to what was added.
        """
        raise NotImplementedError("F3: owner TBD")

    def get(self, recording_id: str) -> Recording:
        """Return one recording.

        Errors:
            RecordNotFoundError if there is no such ID.
        """
        raise NotImplementedError("F3: owner TBD")

    def find_by_checksum(self, sha256: str) -> Recording | None:
        """Return the recording with this SHA-256, or None (used for duplicate detection)."""
        raise NotImplementedError("F3: owner TBD")

    def search(self, query: SearchQuery) -> list[Recording]:
        """Return recordings matching every filter in ``query``, newest import first.

        Must support: free text, operator, sample type, tags (all must match), experiment date
        range, status and numeric ranges on any key of
        ``scone.fields.SEARCHABLE_NUMERIC_FIELDS`` (inclusive bounds, either may be None).
        Respect ``query.limit``.

        Errors:
            ValueError if a NumericRange names a field that is not searchable.
        """
        raise NotImplementedError("F3: owner TBD")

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
            RecordNotFoundError; CatalogueError.
        """
        raise NotImplementedError("F3: owner TBD")

    def distinct_values(self, field_name: str) -> list[str]:
        """Sorted distinct non-empty values of a text field, for autocomplete.

        Supported ``field_name`` values: "operator", "sample_type", "tags".

        Errors:
            ValueError for any other field name.
        """
        raise NotImplementedError("F3: owner TBD")

    def close(self) -> None:
        """Close the database connection. Safe to call more than once."""
        raise NotImplementedError("F3: owner TBD")
