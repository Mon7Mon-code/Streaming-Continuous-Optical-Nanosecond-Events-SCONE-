"""F5 Import tab: choose files, see camera settings, enter details, import with progress.

Owner: Polina. Covers UR4, US-02, US-10, NFR-05. See docs/FEATURES.md, section F5.

The constructor signature is used by main_window.py and must not change.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from scone.models import CameraMetadata, IssueSeverity
from scone.services import ImportOutcome, ImportPreview, ImportService
from scone.ui.workers import WorkerRunner

#: ``show_status(message, ok)`` -- see MainWindow.show_status.
StatusReporter = Callable[[str, bool | None], None]

#: Text shown for a camera setting the file does not contain.
UNKNOWN = "unknown"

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


def format_camera(camera: CameraMetadata) -> dict[str, str]:
    """Turn camera settings into readable text, one entry per row of the camera panel.

    Unknown values (``None``) are shown as "unknown", never as 0.
    """

    def known(value: object, text: str) -> str:
        return UNKNOWN if value is None else text

    model = " ".join(
        part
        for part in (
            camera.camera_model,
            camera.camera_serial and f"(serial {camera.camera_serial})",
        )
        if part
    )
    if camera.width_px is not None and camera.height_px is not None:
        resolution = f"{camera.width_px} × {camera.height_px} px"
    else:
        resolution = UNKNOWN
    bit_depth = known(camera.bit_depth, f"{camera.bit_depth}-bit")
    if camera.bit_depth is not None and camera.storage_bits_per_pixel is not None:
        bit_depth += f" (stored in {camera.storage_bits_per_pixel}-bit)"
    trigger = known(
        camera.trigger_time_utc,
        camera.trigger_time_utc.astimezone().strftime("%Y-%m-%d %H:%M:%S")
        if camera.trigger_time_utc
        else "",
    )
    return {
        "camera": model or UNKNOWN,
        "frame_rate": known(camera.frame_rate_fps, f"{camera.frame_rate_fps or 0:,.0f} fps"),
        "exposure": known(camera.exposure_us, f"{camera.exposure_us or 0:g} µs"),
        "resolution": resolution,
        "bit_depth": bit_depth,
        "frames_saved": known(camera.frames_saved, f"{camera.frames_saved or 0:,}"),
        "frames_recorded": known(camera.frames_recorded, f"{camera.frames_recorded or 0:,}"),
        "trigger_time": trigger,
    }


#: Row labels of the camera panel, in display order (keys match ``format_camera``).
CAMERA_ROWS: tuple[tuple[str, str], ...] = (
    ("camera", "Camera"),
    ("frame_rate", "Frame rate"),
    ("exposure", "Exposure"),
    ("resolution", "Resolution"),
    ("bit_depth", "Bit depth"),
    ("frames_saved", "Frames saved"),
    ("frames_recorded", "Frames recorded"),
    ("trigger_time", "Trigger time (local)"),
)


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

        # Right side: what we know about the selected file.
        self.check_label = QLabel("Add files to start.")
        self.check_label.setWordWrap(True)
        self.camera_labels: dict[str, QLabel] = {}
        camera_box = QGroupBox("Camera settings (read from the file)")
        camera_layout = QFormLayout(camera_box)
        for key, title in CAMERA_ROWS:
            label = QLabel("")
            label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            self.camera_labels[key] = label
            camera_layout.addRow(f"{title}:", label)
        self.frame_rate_label = self.camera_labels["frame_rate"]

        details_layout = QVBoxLayout()
        details_layout.addWidget(self.check_label)
        details_layout.addWidget(camera_box)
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
        for label in self.camera_labels.values():
            label.setText("")

    def show_preview(self, preview: ImportPreview) -> None:
        """Display one file's check result and camera settings, and enable its form."""
        name = preview.path.name
        warnings = [i.message for i in preview.issues if i.severity == IssueSeverity.WARNING]
        if preview.can_import:
            text = f"{name} passed every check."
            colour = OK_COLOUR
        else:
            text = f"{name} cannot be imported. {_first_error(preview)}"
            colour = ERROR_COLOUR
        if warnings:
            text += "\nNote: " + " ".join(warnings)
        self.check_label.setText(text)
        self.check_label.setStyleSheet(f"color: {colour.name()};")

        values = format_camera(preview.camera) if preview.camera is not None else {}
        for key, label in self.camera_labels.items():
            label.setText(values.get(key, ""))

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
