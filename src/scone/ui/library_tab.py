"""F5 Library tab: table, search and filters, detail panel, edit, export.

Owner: TBD. Covers UR4, US-08, US-09, US-11, NFR-05. See docs/FEATURES.md, section F5.

The constructor signature is used by main_window.py and must not change.
"""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget

from scone.models import Recording, SearchQuery
from scone.services import RecordService
from scone.ui.workers import WorkerRunner

StatusReporter = Callable[[str, bool | None], None]


class LibraryTab(QWidget):
    """Browse and manage stored recordings.

    Intended layout: search box + filter panel (operator, sample, tags, date range, numeric
    ranges, status) on top; a results table (ID, local import time, date, operator, sample,
    pressure, frequency, frame rate, resolution, status) with DETAILS_INCOMPLETE rows clearly
    flagged; a detail panel with all metadata, "Edit details", "Export...", "Export results
    as CSV...", "Open containing folder" and "Copy path" buttons.

    Show times in LOCAL time (models store UTC): ``dt.astimezone()``.

    Args:
        record_service: Search/edit/export; call it through ``workers.start``.
        workers: Background runner.
        show_status: Writes to the main window's status bar.
    """

    def __init__(
        self,
        record_service: RecordService,
        workers: WorkerRunner,
        show_status: StatusReporter,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.record_service = record_service
        self.workers = workers
        self.show_status = show_status
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Library: coming in F5."))

    def refresh(self) -> None:
        """Re-run the current search (e.g. after an import)."""
        raise NotImplementedError("F5: owner TBD")

    def apply_search(self, query: SearchQuery) -> None:
        """Run ``query`` in the background and fill the table."""
        raise NotImplementedError("F5: owner TBD")

    def show_details(self, recording: Recording) -> None:
        """Fill the detail panel for one recording."""
        raise NotImplementedError("F5: owner TBD")

    def edit_details(self, recording: Recording) -> None:
        """Open an ExperimentForm pre-filled with the recording's details; save with
        RecordService.update_details. Image data is never modified."""
        raise NotImplementedError("F5: owner TBD")

    def export_selected(self) -> None:
        """Ask for a destination folder (the user stays in control) and export a new copy."""
        raise NotImplementedError("F5: owner TBD")
