"""F5 Import tab: choose files, see camera settings, enter details, import with progress.

Owner: Polina. Covers UR4, US-02, US-10, NFR-05. See docs/FEATURES.md, section F5.

The constructor signature is used by main_window.py and must not change.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from scone.fields import EXPERIMENT_FIELDS, FieldKind
from scone.models import ExperimentMetadata, IssueSeverity
from scone.services import ImportOutcome, ImportPreview, ImportService
from scone.ui.experiment_form import ExperimentForm
from scone.ui.workers import WorkerRunner

#: ``show_status(message, ok)`` -- see MainWindow.show_status.
StatusReporter = Callable[[str, bool | None], None]

#: Colours for the queue list (same green and red as the status bar).
OK_COLOUR = QColor("#1b7a1b")
ERROR_COLOUR = QColor("#b00020")

#: Item data role where each queue row keeps its file path.
PATH_ROLE = Qt.ItemDataRole.UserRole


def _first_error(preview: ImportPreview) -> str:
    """The plain-language reason a file cannot be imported."""
    for issue in preview.issues:
        if issue.severity == IssueSeverity.ERROR:
            return issue.message
    if preview.camera is None:
        return "Its camera settings could not be read."
    return "It has not been fully checked."


#: Field kinds that are usually the same for every file of one session (date, operator,
#: sample), so a new file starts with the values typed for the previous one.
SESSION_KINDS = (FieldKind.DATE, FieldKind.TEXT)


def session_details(experiment: ExperimentMetadata) -> ExperimentMetadata:
    """Keep only the session-wide fields of ``experiment`` (see SESSION_KINDS)."""
    shared = {
        s.name: getattr(experiment, s.name) for s in EXPERIMENT_FIELDS if s.kind in SESSION_KINDS
    }
    return dataclasses.replace(ExperimentMetadata(), **shared)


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

        #: Every queued file -> its check result (None while it is still being checked).
        self.previews: dict[Path, ImportPreview | None] = {}
        #: Every queued file -> its row in the queue list.
        self._items: dict[Path, QListWidgetItem] = {}
        #: Experiment details typed for each file so far.
        self.experiments: dict[Path, ExperimentMetadata] = {}
        #: The file whose details the form shows now (None if no importable file is selected).
        self._form_path: Path | None = None
        #: Details of the file edited last, used to pre-fill the next file.
        self._last_details = ExperimentMetadata()

        # Left side: the queue of files.
        self.add_button = QPushButton("Add files…")
        self.add_button.setToolTip("Choose one or more Phantom .cine recordings to import.")
        self.add_button.clicked.connect(self._choose_files)
        self.queue_list = QListWidget()
        self.queue_list.currentItemChanged.connect(self._on_selection_changed)

        queue_box = QGroupBox("Files to import")
        queue_layout = QVBoxLayout(queue_box)
        queue_layout.addWidget(self.add_button)
        queue_layout.addWidget(self.queue_list)

        # Right side: the selected file's check result, camera settings and details form.
        self.check_label = QLabel("Add files to start.")
        self.check_label.setWordWrap(True)
        self.form = ExperimentForm()
        self.form.setEnabled(False)
        self.form.changed.connect(self._save_form)
        self.camera_labels = self.form.camera_labels
        self.frame_rate_label = self.camera_labels["frame_rate"]

        details_layout = QVBoxLayout()
        details_layout.addWidget(self.check_label)
        details_layout.addWidget(self.form)
        details_layout.addStretch(1)

        layout = QHBoxLayout(self)
        layout.addWidget(queue_box, 1)
        layout.addLayout(details_layout, 2)

    # ----------------------------------------------------------------------------------
    # Adding and checking files
    # ----------------------------------------------------------------------------------

    def _choose_files(self) -> None:
        """Open the file picker and queue whatever the user chose."""
        names, _filter = QFileDialog.getOpenFileNames(
            self,
            "Choose recordings to import",
            "",
            "Phantom recordings (*.cine);;All files (*)",
        )
        if names:
            self.add_files([Path(name) for name in names])

    def add_files(self, paths: list[Path]) -> None:
        """Add files to the queue and start ``prepare`` for each in the background.

        Acceptance criteria: each file shows "Checking..." then its result; a failed check
        shows the plain-language reason and the file cannot be imported; camera settings
        fill in automatically for valid files.
        """
        for path in paths:
            path = Path(path)
            if path in self.previews:
                self.show_status(f"{path.name} is already in the list.", None)
                continue
            self.previews[path] = None
            item = QListWidgetItem(f"{path.name}: Checking…")
            item.setData(PATH_ROLE, str(path))
            item.setToolTip(str(path))
            self.queue_list.addItem(item)
            self._items[path] = item
            self.show_status(f"Checking {path.name}…", None)
            self.workers.start(
                lambda progress, cancel, p=path: self.import_service.prepare(p, progress, cancel),
                on_finished=self._on_prepared,
                on_failed=lambda message, p=path: self._on_prepare_failed(p, message),
            )
        if self.queue_list.currentItem() is None and self.queue_list.count():
            self.queue_list.setCurrentRow(0)

    def _on_prepared(self, preview: ImportPreview) -> None:
        """A background check finished: update the file's row and the status bar."""
        path = preview.path
        item = self._items.get(path)
        if item is None:  # the file was removed from the queue meanwhile
            return
        self.previews[path] = preview
        if preview.can_import:
            item.setText(f"{path.name}: Ready to import")
            item.setForeground(QBrush(OK_COLOUR))
            self.show_status(f"{path.name} passed its checks and is ready to import.", True)
        else:
            reason = _first_error(preview)
            item.setText(f"{path.name}: Cannot be imported")
            item.setForeground(QBrush(ERROR_COLOUR))
            self.show_status(f"{path.name} cannot be imported. {reason}", False)
        if self.queue_list.currentItem() is item:
            self.show_preview(preview)

    def _on_prepare_failed(self, path: Path, message: str) -> None:
        """The check itself crashed (should not happen: ``prepare`` never raises)."""
        item = self._items.get(path)
        if item is not None:
            item.setText(f"{path.name}: Cannot be imported")
            item.setForeground(QBrush(ERROR_COLOUR))
        self.show_status(f"{path.name} could not be checked. {message}", False)

    # ----------------------------------------------------------------------------------
    # Showing the selected file
    # ----------------------------------------------------------------------------------

    def _on_selection_changed(self, current: QListWidgetItem | None, _previous=None) -> None:
        self._save_form()
        if current is None:
            self._clear_details("Add files to start.")
            return
        path = Path(current.data(PATH_ROLE))
        preview = self.previews.get(path)
        if preview is None:
            self._clear_details(f"Checking {path.name}…")
        else:
            self.show_preview(preview)

    def _clear_details(self, message: str) -> None:
        self.check_label.setText(message)
        self.check_label.setStyleSheet("")
        self.form.set_camera(None)
        self._form_path = None
        self.form.set_experiment(ExperimentMetadata())
        self.form.setEnabled(False)

    def _save_form(self) -> None:
        """Remember what the user typed for the file shown in the form."""
        if self._form_path is not None:
            details = self.form.get_experiment()
            self.experiments[self._form_path] = details
            self._last_details = details

    def show_preview(self, preview: ImportPreview) -> None:
        """Display one file's check result and camera settings, and enable its form."""
        name = preview.path.name
        warnings = [i.message for i in preview.issues if i.severity == IssueSeverity.WARNING]
        if preview.can_import:
            text = f"{name} passed every check. Fill in its experiment details below."
            colour = OK_COLOUR
        else:
            text = f"{name} cannot be imported. {_first_error(preview)}"
            colour = ERROR_COLOUR
        if warnings:
            text += "\nNote: " + " ".join(warnings)
        self.check_label.setText(text)
        self.check_label.setStyleSheet(f"color: {colour.name()};")
        self.form.set_camera(preview.camera)

        self._form_path = None  # so filling the form does not overwrite another file's details
        if preview.can_import:
            details = self.experiments.get(preview.path)
            if details is None:  # first time: start from the previous file's session details
                details = session_details(self._last_details)
                self.experiments[preview.path] = details
            self.form.set_experiment(details)
            self._form_path = preview.path
            self.form.setEnabled(True)
        else:
            self.form.set_experiment(ExperimentMetadata())
            self.form.setEnabled(False)

    # ----------------------------------------------------------------------------------
    # Importing (next piece)
    # ----------------------------------------------------------------------------------

    def start_queue(self) -> None:
        """Import every valid queued file with its experiment details (commit_queue in a Worker).

        Acceptance criteria: progress bar and current-file message update live; Cancel stops
        after the current chunk; the UI never freezes.
        """
        raise NotImplementedError("F5: coming in the next piece")

    def show_outcomes(self, outcomes: list[ImportOutcome]) -> None:
        """Show success (green) or failure (red) per file; never show a failure as success.

        Incomplete-details imports are flagged so the user knows to complete them.
        """
        raise NotImplementedError("F5: coming in the next piece")
