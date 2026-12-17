"""F5 Import tab: choose files, see camera settings, enter details, import with progress.

Owner: Polina. Covers UR4, US-02, US-10, NFR-05. See docs/FEATURES.md, section F5.

The constructor signature is used by main_window.py and must not change.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QSettings, Qt
from PySide6.QtGui import QBrush, QColor, QKeySequence, QPainter, QShortcut
from PySide6.QtWidgets import (
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QProgressBar,
    QPushButton,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from scone.fields import EXPERIMENT_FIELDS, FieldKind, validate_experiment
from scone.models import (
    ExperimentMetadata,
    IssueCode,
    IssueSeverity,
    RecordingStatus,
    ValidationIssue,
    ValidationResult,
)
from scone.services import ImportOutcome, ImportPreview, ImportService
from scone.ui.auto_import import AutoImportPanel
from scone.ui.experiment_form import ExperimentForm, make_primary, with_status_icons
from scone.ui.workers import Worker, WorkerRunner

#: ``show_status(message, ok)`` -- see MainWindow.show_status.
StatusReporter = Callable[[str, bool | None], None]

#: Colours for the queue list (same green and red as the status bar).
OK_COLOUR = QColor("#1b7a1b")
ERROR_COLOUR = QColor("#b00020")
WARNING_COLOUR = QColor("#8a6100")

#: The progress bar counts in steps of 0.1 % (file sizes are too big for a Qt int).
PROGRESS_STEPS = 1000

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


#: How many recent values per field are kept for autocomplete.
MAX_RECENT = 20


def ui_settings() -> QSettings:
    """Where the UI remembers small things between runs (an .ini file in the user's
    settings folder; never the library or the database)."""
    return QSettings(QSettings.Format.IniFormat, QSettings.Scope.UserScope, "SCONE", "scone-ui")


def remembered_details() -> ExperimentMetadata:
    """Operator, sample etc. (TEXT fields) from the last import, to pre-fill the form."""
    settings = ui_settings()
    values = {}
    for spec in EXPERIMENT_FIELDS:
        if spec.kind == FieldKind.TEXT:
            value = settings.value(f"last/{spec.name}")
            if isinstance(value, str) and value.strip():
                values[spec.name] = value
    return dataclasses.replace(ExperimentMetadata(), **values)


def recent_values(name: str) -> list[str]:
    """Recently used values of one TEXT field, newest first."""
    value = ui_settings().value(f"recent/{name}", [])
    if isinstance(value, str):  # QSettings returns a lone value as a plain string
        value = [value]
    return [v for v in value or [] if isinstance(v, str) and v.strip()]


def remember_details(experiment: ExperimentMetadata) -> None:
    """Remember the TEXT fields of a successful import for next time."""
    settings = ui_settings()
    for spec in EXPERIMENT_FIELDS:
        if spec.kind != FieldKind.TEXT:
            continue
        value = getattr(experiment, spec.name)
        if not value:
            continue
        settings.setValue(f"last/{spec.name}", value)
        recent = [value] + [v for v in recent_values(spec.name) if v.lower() != value.lower()]
        settings.setValue(f"recent/{spec.name}", recent[:MAX_RECENT])
    settings.sync()


class HintListWidget(QListWidget):
    """A list that shows a grey hint in its middle while it is empty."""

    def __init__(self, hint: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.hint = hint

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt method name
        super().paintEvent(event)
        if self.count() == 0:
            painter = QPainter(self.viewport())
            painter.setPen(QColor("#8a8f98"))
            painter.drawText(
                self.viewport().rect(),
                Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap,
                self.hint,
            )
            painter.end()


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
        self.show_status = with_status_icons(show_status)

        #: Every queued file -> its check result (None while it is still being checked).
        self.previews: dict[Path, ImportPreview | None] = {}
        #: Every queued file -> its row in the queue list.
        self._items: dict[Path, QListWidgetItem] = {}
        #: Experiment details typed for each file so far.
        self.experiments: dict[Path, ExperimentMetadata] = {}
        #: The file whose details the form shows now (None if no importable file is selected).
        self._form_path: Path | None = None
        #: Details of the file edited last, used to pre-fill the next file.
        self._last_details = remembered_details()
        #: The running import, so Cancel can stop it (None when nothing is importing).
        self._import_worker: Worker | None = None
        #: Results of the running import, kept even if the user cancels (see start_queue).
        self._queue_outcomes: list[ImportOutcome] | None = None

        # Left side: the queue of files.
        self.add_button = QPushButton("Add files…")
        self.add_button.setToolTip("Choose one or more Phantom .cine recordings to import.")
        self.add_button.clicked.connect(self._choose_files)
        self.queue_list = HintListWidget(
            "Drag .cine files or a folder here,\nor click “Add files…” above."
        )
        self.queue_list.currentItemChanged.connect(self._on_selection_changed)

        queue_box = QGroupBox("Files to import")
        self.queue_box = queue_box
        # Files (or a folder of files) can be dragged from File Explorer onto this tab.
        self.setAcceptDrops(True)
        queue_layout = QVBoxLayout(queue_box)
        self.remove_button = QPushButton("Remove from list")
        self.remove_button.setToolTip(
            "Take the selected file off this list (shortcut: Delete). The file itself is not "
            "touched."
        )
        self.remove_button.setEnabled(False)
        self.remove_button.clicked.connect(self.remove_selected)
        remove_shortcut = QShortcut(QKeySequence(Qt.Key.Key_Delete), self.queue_list)
        remove_shortcut.setContext(Qt.ShortcutContext.WidgetShortcut)
        remove_shortcut.activated.connect(self.remove_selected)
        add_row = QHBoxLayout()
        add_row.addWidget(self.add_button, 1)
        add_row.addWidget(self.remove_button)
        queue_layout.addLayout(add_row)
        self.auto_import = AutoImportPanel(self)  # F6: import everything in a watched folder
        queue_layout.addWidget(self.auto_import)
        queue_layout.addWidget(self.queue_list)

        # Importing: button, progress and Cancel.
        self.import_button = make_primary(QPushButton("Import all"))
        self.import_button.setToolTip("Copy every file that passed its checks into the library.")
        self.import_button.setEnabled(False)
        self.import_button.clicked.connect(self.start_queue)
        self.import_selected_button = QPushButton("Import selected")
        self.import_selected_button.setToolTip(
            "Copy only the file selected above into the library."
        )
        self.import_selected_button.setEnabled(False)
        self.import_selected_button.clicked.connect(self.import_selected)
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, PROGRESS_STEPS)
        self.progress_bar.setValue(0)
        self.progress_label = QLabel("")
        self.progress_label.setWordWrap(True)
        self.cancel_button = QPushButton("Cancel")
        self.cancel_button.setToolTip("Stop after the current step. Finished files stay imported.")
        self.cancel_button.setEnabled(False)
        self.cancel_button.clicked.connect(self.cancel_import)
        progress_row = QHBoxLayout()
        progress_row.addWidget(self.progress_bar, 1)
        progress_row.addWidget(self.cancel_button)
        import_row = QHBoxLayout()
        import_row.addWidget(self.import_selected_button)
        import_row.addWidget(self.import_button)
        queue_layout.addLayout(import_row)
        queue_layout.addLayout(progress_row)
        queue_layout.addWidget(self.progress_label)

        # Results: one green, amber or red line per imported file.
        self.results_list = QListWidget()
        self.results_list.setWordWrap(True)
        results_box = QGroupBox("Results")
        results_layout = QVBoxLayout(results_box)
        results_layout.addWidget(self.results_list)
        self.view_library_button = QPushButton("View in Library")
        self.view_library_button.setToolTip(
            "Open the Library tab with the files you just imported."
        )
        self.view_library_button.hide()
        self.view_library_button.clicked.connect(self.go_to_library)
        results_layout.addWidget(self.view_library_button)
        #: IDs of the recordings imported by the last import (for "View in Library").
        self.last_imported_ids: list[str] = []

        left_layout = QVBoxLayout()
        left_layout.addWidget(queue_box, 3)
        left_layout.addWidget(results_box, 2)

        # Right side: the selected file's check result, camera settings and details form.
        self.check_label = QLabel("Add files to start.")
        self.check_label.setWordWrap(True)
        self.form = ExperimentForm()
        self.form.setEnabled(False)
        self.form.changed.connect(self._save_form)
        self._load_suggestions()
        self.camera_labels = self.form.camera_labels
        self.frame_rate_label = self.camera_labels["frame_rate"]

        details_layout = QVBoxLayout()
        details_layout.addWidget(self.check_label)
        details_layout.addWidget(self.form)
        self.apply_all_button = QPushButton("Use these details for all files")
        self.apply_all_button.setToolTip(
            "Copy the details above to every other file in the list that can be imported, "
            "e.g. for several scans from one session. You can still change each file after."
        )
        self.apply_all_button.setEnabled(False)
        self.apply_all_button.clicked.connect(self.apply_details_to_all)
        apply_row = QHBoxLayout()
        apply_row.addStretch(1)
        apply_row.addWidget(self.apply_all_button)
        details_layout.addLayout(apply_row)
        details_layout.addStretch(1)

        layout = QHBoxLayout(self)
        layout.addLayout(left_layout, 1)
        layout.addLayout(details_layout, 2)

    # ----------------------------------------------------------------------------------
    # Adding and checking files
    # ----------------------------------------------------------------------------------

    @staticmethod
    def _dropped_paths(mime) -> list[Path]:
        """Local files in a drag; a dropped folder gives the .cine files directly inside it."""
        paths: list[Path] = []
        for url in mime.urls():
            if not url.isLocalFile():
                continue
            path = Path(url.toLocalFile())
            if path.is_dir():
                paths.extend(sorted(p for p in path.iterdir() if p.suffix.lower() == ".cine"))
            else:
                paths.append(path)
        return paths

    def dragEnterEvent(self, event) -> None:  # noqa: N802 - Qt method name
        if not self.importing and event.mimeData().hasUrls():
            event.acceptProposedAction()
            self.queue_box.setStyleSheet("QGroupBox { border: 2px dashed #1b7a1b; }")

    def dragLeaveEvent(self, event) -> None:  # noqa: N802 - Qt method name
        self.queue_box.setStyleSheet("")
        super().dragLeaveEvent(event)

    def dropEvent(self, event) -> None:  # noqa: N802 - Qt method name
        self.queue_box.setStyleSheet("")
        if self.importing:
            return
        paths = self._dropped_paths(event.mimeData())
        if not paths:
            self.show_status("No .cine files were found in what you dropped.", False)
            return
        event.acceptProposedAction()
        self.add_files(paths)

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
        self._update_buttons()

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
        self._update_buttons()

    def _on_prepare_failed(self, path: Path, message: str) -> None:
        """The check itself crashed (should not happen: ``prepare`` never raises)."""
        item = self._items.get(path)
        if item is None:
            return
        issue = ValidationIssue(IssueCode.UNEXPECTED, message)
        self.previews[path] = ImportPreview(
            path=path, validation=ValidationResult(path=path, issues=(issue,)), issues=(issue,)
        )
        item.setText(f"{path.name}: Cannot be imported")
        item.setForeground(QBrush(ERROR_COLOUR))
        self.show_status(f"{path.name} could not be checked. {message}", False)
        self._update_buttons()

    # ----------------------------------------------------------------------------------
    # Showing the selected file
    # ----------------------------------------------------------------------------------

    def _on_selection_changed(self, current: QListWidgetItem | None, _previous=None) -> None:
        self._save_form()
        if current is None:
            self._clear_details("Add files to start.")
        else:
            path = Path(current.data(PATH_ROLE))
            preview = self.previews.get(path)
            if preview is None:
                self._clear_details(f"Checking {path.name}…")
            else:
                self.show_preview(preview)
        self._update_buttons()

    def _clear_details(self, message: str) -> None:
        self.check_label.setText(message)
        self.check_label.setStyleSheet("")
        self.form.set_camera(None)
        self._form_path = None
        self.form.set_experiment(ExperimentMetadata())
        self.form.setEnabled(False)

    def apply_details_to_all(self) -> None:
        """Give every other importable file in the list the details shown in the form."""
        if self._form_path is None or self.importing:
            return
        self._save_form()
        details = self.experiments[self._form_path]
        others = [p.path for p in self._importable() if p.path != self._form_path]
        for path in others:
            self.experiments[path] = details
        self.show_status(
            f"Copied these details to {len(others)} other file(s). Select a file to check or "
            "change its details.",
            True,
        )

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
    # Importing
    # ----------------------------------------------------------------------------------

    @property
    def importing(self) -> bool:
        """True while an import is running."""
        return self._import_worker is not None

    def _still_checking(self) -> list[Path]:
        return [path for path, preview in self.previews.items() if preview is None]

    def _importable(self) -> list[ImportPreview]:
        """Queued files that passed their checks, in queue order."""
        return [p for p in self.previews.values() if p is not None and p.can_import]

    def _update_buttons(self) -> None:
        busy = self.importing
        self.add_button.setEnabled(not busy)
        self.remove_button.setEnabled(self.queue_list.currentItem() is not None and not busy)
        others = [p for p in self._importable() if p.path != self._form_path]
        self.apply_all_button.setEnabled(self._form_path is not None and bool(others) and not busy)
        self.queue_list.setEnabled(not busy)
        self.cancel_button.setEnabled(busy)
        ready = bool(self._importable()) and not self._still_checking()
        self.import_button.setEnabled(ready and not busy)
        selected = self._selected_preview()
        self.import_selected_button.setEnabled(
            selected is not None and selected.can_import and not busy
        )
        if self._still_checking():
            self.import_button.setToolTip("Wait until every file has been checked.")
        else:
            self.import_button.setToolTip(
                "Copy every file that passed its checks into the library."
            )

    def _selected_preview(self) -> ImportPreview | None:
        """The check result of the file selected in the queue (None while it is checked)."""
        item = self.queue_list.currentItem()
        return None if item is None else self.previews.get(Path(item.data(PATH_ROLE)))

    def _select(self, path: Path) -> None:
        item = self._items.get(path)
        if item is not None:
            self.queue_list.setCurrentItem(item)

    def start_queue(self) -> None:
        """Import every valid queued file with its experiment details (commit_queue in a Worker).

        Acceptance criteria: progress bar and current-file message update live; Cancel stops
        after the current chunk; the UI never freezes.
        """
        if self.importing:
            return
        checking = self._still_checking()
        if checking:
            self.show_status(f"Please wait: {checking[0].name} is still being checked.", None)
            return
        previews = self._importable()
        if not previews:
            self.show_status("There is nothing to import. Add .cine files first.", False)
            return
        self._start_import(previews)

    def import_selected(self) -> None:
        """Import only the file selected in the queue."""
        if self.importing:
            return
        preview = self._selected_preview()
        if preview is None:
            self.show_status("Select a file that has finished its checks first.", None)
            return
        if not preview.can_import:
            self.show_status(
                f"{preview.path.name} cannot be imported. {_first_error(preview)}", False
            )
            return
        self._start_import([preview])

    def _start_import(self, previews: list[ImportPreview]) -> None:
        """Commit ``previews`` (with their details) in one background Worker."""
        self._save_form()
        items: list[tuple[ImportPreview, ExperimentMetadata]] = []
        for preview in previews:
            details = self.experiments.get(preview.path)
            if details is None:  # never opened: same start as if the user had clicked it
                details = session_details(self._last_details)
            # Wrong values (e.g. text in a number field) would make the import fail: ask first.
            errors = [i for i in validate_experiment(details) if i.severity == IssueSeverity.ERROR]
            if errors:
                self._select(preview.path)
                self.show_status(
                    f"Please fix the details of {preview.path.name} first. {errors[0].message}",
                    False,
                )
                return
            items.append((preview, details))

        self._queue_outcomes = None

        def work(progress, cancel):
            outcomes = self.import_service.commit_queue(items, progress, cancel)
            # Kept here too: if the user cancels, the Worker reports "cancelled" without the
            # result, but files imported before the cancel must still be shown.
            self._queue_outcomes = outcomes
            return outcomes

        self.progress_bar.setValue(0)
        self.progress_label.setText("Starting…")
        self.form.setEnabled(False)
        self.show_status(f"Importing {len(items)} file(s)…", None)
        self._import_worker = self.workers.start(
            work,
            on_finished=self._on_queue_finished,
            on_failed=self._on_queue_failed,
            on_progress=self._on_progress,
            on_cancelled=self._on_queue_cancelled,
        )
        self._update_buttons()

    def cancel_import(self) -> None:
        """Ask the running import to stop after its current step."""
        if self._import_worker is None:
            return
        self._import_worker.cancel()
        self.cancel_button.setEnabled(False)
        self.progress_label.setText("Cancelling after the current step…")
        self.show_status("Cancelling the import…", None)

    def _on_progress(self, done: int, total: int, message: str) -> None:
        if total > 0:
            self.progress_bar.setRange(0, PROGRESS_STEPS)
            self.progress_bar.setValue(min(PROGRESS_STEPS, done * PROGRESS_STEPS // total))
        else:  # unknown length: show a moving "busy" bar
            self.progress_bar.setRange(0, 0)
        self.progress_label.setText(message)
        self.show_status(message, None)

    def _import_done(self) -> None:
        self._import_worker = None
        self.progress_bar.setRange(0, PROGRESS_STEPS)
        self._update_buttons()
        self._on_selection_changed(self.queue_list.currentItem())

    def _on_queue_finished(self, outcomes: list[ImportOutcome]) -> None:
        self._import_done()
        self.progress_bar.setValue(PROGRESS_STEPS)
        self.progress_label.setText("Import finished.")
        self.show_outcomes(outcomes)

    def _on_queue_cancelled(self) -> None:
        self._import_done()
        self.progress_bar.setValue(0)
        self.progress_label.setText("Import cancelled.")
        outcomes = self._queue_outcomes
        if outcomes:
            self.show_outcomes(outcomes)
            imported = sum(1 for o in outcomes if o.success)
            self.show_status(
                f"Import cancelled. {imported} of {len(outcomes)} file(s) were imported "
                "before you cancelled; the rest were not.",
                False,
            )
        else:
            self.show_status("Import cancelled. No files were imported.", False)

    def _on_queue_failed(self, message: str) -> None:
        """Should not happen (commit_queue never raises), but never hide a failure."""
        self._import_done()
        self.progress_bar.setValue(0)
        self.progress_label.setText("Import failed.")
        self.show_status(f"The import failed. {message}", False)

    def remove_selected(self) -> None:
        """Take the selected file off the queue (the file on disk is not touched)."""
        if self.importing:
            return
        item = self.queue_list.currentItem()
        if item is None:
            return
        path = Path(item.data(PATH_ROLE))
        self._remove_from_queue(path)
        self.show_status(f"{path.name} was removed from the list.", None)
        self._update_buttons()

    def _remove_from_queue(self, path: Path) -> None:
        """Take a file off the queue (after importing it, or when the user removes it)."""
        if self._form_path == path:
            self._form_path = None
        item = self._items.pop(path, None)
        if item is not None:
            self.queue_list.takeItem(self.queue_list.row(item))
        self.previews.pop(path, None)
        self.experiments.pop(path, None)

    def _load_suggestions(self) -> None:
        """Offer recently used values (e.g. operator names) while typing in the form."""
        for spec in EXPERIMENT_FIELDS:
            if spec.kind == FieldKind.TEXT:
                self.form.set_suggestions(spec.name, recent_values(spec.name))

    def go_to_library(self) -> None:
        """Switch to the Library tab and select what was just imported."""
        from scone.ui.library_tab import LibraryTab  # here to keep the two tabs independent

        tabs = self.parentWidget()
        while tabs is not None and not isinstance(tabs, QTabWidget):
            tabs = tabs.parentWidget()
        if tabs is None:
            return
        for index in range(tabs.count()):
            page = tabs.widget(index)
            if isinstance(page, LibraryTab):
                page.reveal(self.last_imported_ids)
                tabs.setCurrentWidget(page)
                return

    def show_outcomes(self, outcomes: list[ImportOutcome]) -> None:
        """Show success (green) or failure (red) per file; never show a failure as success.

        Incomplete-details imports are flagged so the user knows to complete them.
        """
        incomplete = 0
        imported_ids = [o.recording.recording_id for o in outcomes if o.success and o.recording]
        imported = [o.recording for o in outcomes if o.success and o.recording is not None]
        if imported:
            remember_details(imported[-1].experiment)
            self._load_suggestions()
        if imported_ids:
            self.last_imported_ids = imported_ids
            count = len(imported_ids)
            self.view_library_button.setText(
                "View the imported file in Library"
                if count == 1
                else f"View the {count} imported files in Library"
            )
            self.view_library_button.show()
        for outcome in outcomes:
            if not outcome.success:
                icon, colour = "✗", ERROR_COLOUR
                item = self._items.get(outcome.source_path)
                if item is not None:
                    item.setText(f"{outcome.source_path.name}: Import failed")
                    item.setForeground(QBrush(ERROR_COLOUR))
            elif (
                outcome.recording is not None
                and outcome.recording.status == RecordingStatus.DETAILS_INCOMPLETE
            ):
                icon, colour = "!", WARNING_COLOUR
                incomplete += 1
                self._remove_from_queue(outcome.source_path)
            else:
                icon, colour = "✓", OK_COLOUR
                self._remove_from_queue(outcome.source_path)
            text = outcome.message
            if outcome.recovery_path is not None and str(outcome.recovery_path) not in text:
                text += f" Recovery copy: {outcome.recovery_path}"
            result = QListWidgetItem(f"{icon} {text}")
            result.setForeground(QBrush(colour))
            result.setToolTip(text)
            self.results_list.addItem(result)
            self.results_list.scrollToItem(result)
        self._update_buttons()
        self._on_selection_changed(self.queue_list.currentItem())

        if not outcomes:
            return
        failed = [o for o in outcomes if not o.success]
        if len(outcomes) == 1:
            self.show_status(outcomes[0].message, not failed)
        elif failed:
            self.show_status(
                f"{len(outcomes) - len(failed)} of {len(outcomes)} files imported. "
                f"{len(failed)} could not be imported: see Results for the reasons.",
                False,
            )
        else:
            note = (
                f" {incomplete} still need experiment details: complete them in the Library tab."
                if incomplete
                else ""
            )
            self.show_status(f"All {len(outcomes)} files imported.{note}", True)
