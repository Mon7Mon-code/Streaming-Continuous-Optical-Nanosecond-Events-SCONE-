"""Browse, edit and export stored recordings (US-08, US-09, US-11, UR3).

FROZEN after the skeleton commit (shared orchestration). The Library tab (F5) talks only to
this service; it wires F3 (catalogue) and F4 (library + exporter) together.

Unlike ImportService, these methods RAISE ``SconeError`` subclasses on failure; the UI worker
helper shows their ``user_message``.
"""

from __future__ import annotations

from pathlib import Path

from scone.errors import InvalidDetailsError, StorageError
from scone.fields import validate_experiment
from scone.interfaces import Catalogue, Exporter, LibraryStorage
from scone.models import (
    ExperimentMetadata,
    IssueSeverity,
    Recording,
    RecordingStatus,
    SearchQuery,
)
from scone.progress import CancelToken, ProgressCallback
from scone.services.import_service import Clock, utc_now


class RecordService:
    """Operations on recordings that are already in the library.

    Args:
        catalogue: F3.
        storage: F4 library store.
        exporter: F4 exporter.
        clock: Returns the current UTC time.
    """

    def __init__(
        self,
        catalogue: Catalogue,
        storage: LibraryStorage,
        exporter: Exporter,
        clock: Clock = utc_now,
    ) -> None:
        self.catalogue = catalogue
        self.storage = storage
        self.exporter = exporter
        self.clock = clock

    def search(self, query: SearchQuery) -> list[Recording]:
        """Recordings matching ``query`` (see :class:`~scone.models.SearchQuery`)."""
        return self.catalogue.search(query)

    def get(self, recording_id: str) -> Recording:
        """One recording. Raises RecordNotFoundError."""
        return self.catalogue.get(recording_id)

    def distinct_values(self, field_name: str) -> list[str]:
        """Known operators / sample types / tags, for autocomplete in forms."""
        return self.catalogue.distinct_values(field_name)

    def absolute_path(self, recording: Recording) -> Path:
        """Where the stored .cine file is, for "Open folder" / "Copy path" (US-09)."""
        return self.storage.absolute_path(recording.library_path)

    def update_details(self, recording_id: str, experiment: ExperimentMetadata) -> Recording:
        """Correct the experiment details of a stored recording (US-11).

        The image file is never touched. Status becomes STORED or DETAILS_INCOMPLETE depending
        on whether all required fields are now filled; ``updated_at_utc`` is set to now; the
        sidecar is rewritten (keeping its per-frame timestamps).

        Raises:
            InvalidDetailsError: a value is out of range (nothing is changed).
            RecordNotFoundError, CatalogueError: from the catalogue.
            StorageError: the database was updated but the sidecar could not be rewritten.
        """
        issues = validate_experiment(experiment)
        invalid = [i for i in issues if i.severity == IssueSeverity.ERROR]
        if invalid:
            raise InvalidDetailsError(" ".join(issue.message for issue in invalid))

        status = RecordingStatus.DETAILS_INCOMPLETE if issues else RecordingStatus.STORED
        updated = self.catalogue.update_experiment(recording_id, experiment, status, self.clock())

        try:
            frame_timing = self.storage.read_frame_timing(updated)
            self.storage.write_sidecar(updated, frame_timing)
        except Exception as error:
            raise StorageError(
                f"The details of {recording_id} were saved in the database, but its metadata "
                "file in the library could not be updated. Try saving again.",
                detail=f"{type(error).__name__}: {error}",
            ) from error
        return updated

    def export(
        self,
        recording_id: str,
        destination_dir: Path,
        progress: ProgressCallback | None = None,
        cancel: CancelToken | None = None,
    ) -> Path:
        """Export a NEW copy of a recording plus its JSON metadata. Returns the .cine copy path."""
        recording = self.catalogue.get(recording_id)
        return self.exporter.export_recording(recording, destination_dir, progress, cancel)

    def export_search_csv(self, query: SearchQuery, csv_path: Path) -> Path:
        """Export the results of a search as CSV. Returns the CSV path."""
        return self.exporter.export_csv(self.catalogue.search(query), csv_path)
