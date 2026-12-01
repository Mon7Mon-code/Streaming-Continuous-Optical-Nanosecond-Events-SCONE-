"""F5 Import tab: choose files, see camera settings, enter details, import with progress.

Owner: TBD. Covers UR4, US-02, US-10, NFR-05. See docs/FEATURES.md, section F5.

The constructor signature is used by main_window.py and must not change.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget

from scone.services import ImportOutcome, ImportPreview, ImportService
from scone.ui.workers import WorkerRunner

#: ``show_status(message, ok)`` -- see MainWindow.show_status.
StatusReporter = Callable[[str, bool | None], None]


class ImportTab(QWidget):
    """Import workflow.

    Intended layout: "Add files..." button (QFileDialog, .cine filter) -> a queue list showing
    each file's check result; selecting a file shows its camera settings (read-only) and an
    ExperimentForm; "Import all" runs ImportService.commit_queue in a Worker with a progress
    bar and a Cancel button; results list shows a green/red line per file.

    Args:
        import_service: Runs prepare/commit; ALWAYS call it through ``workers.start``.
        workers: Background runner (never block the UI thread).
        show_status: Writes to the main window's status bar.
    """

    def __init__(
        self,
        import_service: ImportService,
        workers: WorkerRunner,
        show_status: StatusReporter,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.import_service = import_service
        self.workers = workers
        self.show_status = show_status
        # Placeholder until F5 lands -- keeps the app launchable.
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Import: coming in F5."))

    def add_files(self, paths: list[Path]) -> None:
        """Add files to the queue and start ``prepare`` for each in the background.

        Acceptance criteria: each file shows "Checking..." then its result; a failed check
        shows the plain-language reason and the file cannot be imported; camera settings
        fill in automatically for valid files.
        """
        raise NotImplementedError("F5: owner TBD")

    def show_preview(self, preview: ImportPreview) -> None:
        """Display one file's check result and camera settings, and enable its form."""
        raise NotImplementedError("F5: owner TBD")

    def start_queue(self) -> None:
        """Import every valid queued file with its experiment details (commit_queue in a Worker).

        Acceptance criteria: progress bar and current-file message update live; Cancel stops
        after the current chunk; the UI never freezes.
        """
        raise NotImplementedError("F5: owner TBD")

    def show_outcomes(self, outcomes: list[ImportOutcome]) -> None:
        """Show success (green) or failure (red) per file; never show a failure as success.

        Incomplete-details imports are flagged so the user knows to complete them.
        """
        raise NotImplementedError("F5: owner TBD")
