"""F6 Auto-import: import every recording that appears in a chosen folder (UR1, simulated).

Owner: Moniejan. See docs/FEATURES.md, section F6. Shown inside the Import tab (F5).

The files go through the Import tab's normal queue, so they get the same checks, progress bar,
Cancel button and results as files added by hand. Nothing in the watched folder is changed.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from scone.camera.watch_folder import WatchFolderSource
from scone.fields import EXPERIMENT_FIELDS, FieldKind
from scone.models import ExperimentMetadata, IssueCode, IssueSeverity
from scone.ui.experiment_form import ExperimentForm, make_primary

if TYPE_CHECKING:
    from scone.ui.import_tab import ImportTab

#: How often the folder is looked at.
POLL_INTERVAL_MS = 2000

START_TEXT = "Auto-import from folder…"
STOP_TEXT = "Stop auto-import"


class SessionDetailsDialog(QDialog):
    """Asks once for the experiment details that every auto-imported file will get."""

    def __init__(
        self, folder: Path, details: ExperimentMetadata, parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Auto-import from folder")
        intro = QLabel(
            f"Every .cine file in {folder}, now or later, will be imported with the details "
            "below. Leave a detail empty if it differs between files: those recordings are "
            "marked as incomplete, and you can fill it in later in the Library tab."
        )
        intro.setWordWrap(True)
        self.form = ExperimentForm()
        self.form.set_camera_visible(False)
        self.form.missing_hint = "You can complete these later in the Library tab."
        self.form.set_experiment(details)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self.start_button = make_primary(QPushButton("Start auto-import"))
        buttons.addButton(self.start_button, QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        self.form.changed.connect(self._update_start)
        self._update_start()

        layout = QVBoxLayout(self)
        layout.addWidget(intro)
        layout.addWidget(self.form)
        layout.addWidget(buttons)

    def _update_start(self) -> None:
        """Invalid values (not missing ones) would make every import fail, so block them."""
        issues = self.form.validation_issues()
        self.start_button.setEnabled(all(i.severity != IssueSeverity.ERROR for i in issues))


class AutoImportPanel(QWidget):
    """A start/stop button and a line saying which folder is being watched.

    Args:
        tab: The Import tab whose queue the files go through.
    """

    def __init__(self, tab: ImportTab) -> None:
        super().__init__(tab)
        self.tab = tab
        self.source: WatchFolderSource | None = None
        self.details = ExperimentMetadata()
        #: Finished files not yet in the queue (found while an import was running).
        self._found: list[Path] = []
        #: Files this panel queued and has not imported yet. Files added by hand are never here,
        #: so they are never imported without the user asking.
        self._waiting: set[Path] = set()
        self._polling = False
        self._connected = True

        self.button = QPushButton(START_TEXT)
        self.button.setToolTip(
            "Choose a folder: every .cine file in it, and every new one saved there, is "
            "checked and imported for you. The original files are not touched."
        )
        self.button.clicked.connect(self._on_clicked)
        self.label = QLabel("")
        self.label.setWordWrap(True)
        self.label.hide()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.button)
        layout.addWidget(self.label)

        self.timer = QTimer(self)
        self.timer.setInterval(POLL_INTERVAL_MS)
        self.timer.timeout.connect(self.tick)

    @property
    def watching(self) -> bool:
        return self.source is not None

    def _on_clicked(self) -> None:
        if self.watching:
            self.stop()
            return
        folder = QFileDialog.getExistingDirectory(self, "Choose the folder to import from")
        if not folder:
            return
        details = self._ask_details(Path(folder))
        if details is not None:
            self.start(Path(folder), details)

    def _ask_details(self, folder: Path) -> ExperimentMetadata | None:
        """Details for every file, or None if the user cancelled."""
        from scone.ui.import_tab import recent_values, session_details  # avoids a circular import

        dialog = SessionDetailsDialog(folder, session_details(self.tab._last_details), self)
        for spec in EXPERIMENT_FIELDS:
            if spec.kind == FieldKind.TEXT:
                dialog.form.set_suggestions(spec.name, recent_values(spec.name))
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return None
        return dialog.form.get_experiment()

    def start(self, folder: Path, details: ExperimentMetadata, settle_seconds: float = 5.0) -> None:
        """Watch ``folder`` and import its recordings with ``details`` until :meth:`stop`."""
        self.source = WatchFolderSource(folder, settle_seconds)
        self.details = details
        self._connected = True
        self.button.setText(STOP_TEXT)
        self.label.setText(
            f"Watching {folder}. Stop and start again if the experiment details change."
        )
        self.label.show()
        self.tab.show_status(f"Auto-import is on: watching {folder}.", None)
        self.timer.start()
        self.tick()

    def stop(self) -> None:
        """Stop watching. A running import finishes; files not imported yet stay in the list."""
        self.timer.stop()
        self.source = None
        self._found.clear()
        self._waiting.clear()
        self.button.setText(START_TEXT)
        self.label.hide()
        self.tab.show_status("Auto-import is off. New files are no longer imported.", None)

    def tick(self) -> None:
        """One step: queue what was found, import what passed its checks, look for more."""
        if self.source is None or self.tab.importing:
            return
        self._queue_found()
        self._import_checked()
        if self._polling or self.tab.importing:
            return
        source = self.source
        self._polling = True
        # In the background: a network folder can be slow to answer.
        self.tab.workers.start(
            lambda _progress, _cancel: (
                source,
                source.is_connected(),
                source.list_completed_recordings(),
            ),
            on_finished=self._on_polled,
            on_failed=self._on_poll_failed,
        )

    def _on_poll_failed(self, message: str) -> None:
        self._polling = False
        self.tab.show_status(f"The watched folder could not be read. {message}", False)

    def _on_polled(self, result: tuple[WatchFolderSource, bool, list[Path]]) -> None:
        self._polling = False
        source, connected, paths = result
        if source is not self.source:  # stopped, or another folder was chosen meanwhile
            return
        if connected != self._connected:
            self._connected = connected
            if connected:
                self.tab.show_status(f"{source.folder} is available again.", True)
            else:
                self.tab.show_status(
                    f"{source.folder} cannot be reached. Auto-import will carry on when it is "
                    "available again.",
                    False,
                )
        self._found.extend(paths)
        if not self.tab.importing:
            self._queue_found()

    def _queue_found(self) -> None:
        """Add the finished files to the Import tab's queue, which checks them."""
        paths, self._found = self._found, []
        new: list[Path] = []
        for path in paths:
            if path in self.tab.previews:
                preview = self.tab.previews[path]
                if preview is None or preview.can_import:
                    continue  # the user added it by hand: leave it to them
                self.tab._remove_from_queue(path)  # it failed, but has changed since: try again
            self.tab.experiments[path] = self.details
            self._waiting.add(path)
            new.append(path)
        if new:
            self.tab.add_files(new)

    def _import_checked(self) -> None:
        """Once every file we queued has been checked, import the good ones together."""
        self._waiting &= set(self.tab.previews)  # the user may have removed some
        previews = [self.tab.previews[path] for path in self._waiting]
        if not previews or any(preview is None for preview in previews):
            return
        # From here on a file is never retried by itself: if its import fails or is cancelled,
        # it stays in the list for the user.
        self._waiting.clear()

        duplicates = [p for p in previews if any(i.code == IssueCode.DUPLICATE for i in p.issues)]
        for preview in duplicates:
            self.tab._remove_from_queue(preview.path)
        if duplicates:
            self.tab._update_buttons()
            self.tab.show_status(
                f"Skipped {len(duplicates)} file(s) that are already in the library.", None
            )
        ready = sorted((p for p in previews if p.can_import), key=lambda p: p.path)
        if ready:
            self.tab._start_import(ready)
