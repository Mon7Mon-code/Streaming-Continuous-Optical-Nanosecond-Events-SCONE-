"""The main window: Import and Library tabs plus a status bar.

FROZEN after the skeleton commit. F5 builds the contents of the tabs in import_tab.py,
library_tab.py and experiment_form.py; this file only assembles them.
"""

from __future__ import annotations

from PySide6.QtWidgets import QLabel, QMainWindow, QTabWidget

from scone import __version__
from scone.config import AppConfig
from scone.services import ImportService, RecordService
from scone.ui.import_tab import ImportTab
from scone.ui.library_tab import LibraryTab
from scone.ui.workers import WorkerRunner

_STATUS_COLOURS = {True: "#1b7a1b", False: "#b00020", None: ""}


class MainWindow(QMainWindow):
    """Top-level window.

    Args:
        config: Resolved settings (library root and database path are shown in the status bar).
        import_service: Passed to the Import tab.
        record_service: Passed to the Library tab.
        backend_label: Shown in the status bar, e.g. "fake back end" during UI development.
    """

    def __init__(
        self,
        config: AppConfig,
        import_service: ImportService,
        record_service: RecordService,
        backend_label: str = "",
    ) -> None:
        super().__init__()
        self.config = config
        self.workers = WorkerRunner()
        self.setWindowTitle(f"SCONE {__version__}")
        self.resize(1100, 720)

        self.tabs = QTabWidget()
        self.import_tab = ImportTab(import_service, self.workers, self.show_status)
        self.library_tab = LibraryTab(record_service, self.workers, self.show_status)
        self.tabs.addTab(self.import_tab, "Import")
        self.tabs.addTab(self.library_tab, "Library")
        self.setCentralWidget(self.tabs)

        # Status bar: current operation on the left, where the library is on the right (NFR-05).
        self.status_label = QLabel("Ready.")
        self.statusBar().addWidget(self.status_label, 1)
        location = f"Library: {config.library_root}"
        if backend_label:
            location = f"{location}   [{backend_label}]"
        self.library_label = QLabel(location)
        self.statusBar().addPermanentWidget(self.library_label)

    def show_status(self, message: str, ok: bool | None = None) -> None:
        """Show what the app is doing or what just happened.

        Args:
            message: Plain-language sentence.
            ok: True = succeeded (green), False = failed (red), None = neutral / in progress.
        """
        colour = _STATUS_COLOURS[ok]
        self.status_label.setStyleSheet(f"color: {colour};" if colour else "")
        self.status_label.setText(message)

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt method name
        """Let background work finish before the window closes."""
        self.workers.wait_for_done(5_000)
        super().closeEvent(event)
