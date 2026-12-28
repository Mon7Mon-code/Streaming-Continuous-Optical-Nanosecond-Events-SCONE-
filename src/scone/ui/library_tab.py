"""F5 Library tab: table, search and filters, detail panel, edit, export.

Owner: Polina. Covers UR4, US-08, US-09, US-11, NFR-05. See docs/FEATURES.md, section F5.

The constructor signature is used by main_window.py and must not change.
"""

from __future__ import annotations

import math
import sys
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QModelIndex, QProcess, Qt, QTimer, QUrl
from PySide6.QtGui import (
    QBrush,
    QColor,
    QDesktopServices,
    QGuiApplication,
    QKeySequence,
    QPainter,
    QPalette,
    QShortcut,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from scone.errors import SconeError
from scone.fields import EXPERIMENT_FIELDS, SEARCHABLE_NUMERIC_FIELDS, FieldKind
from scone.models import (
    ExperimentMetadata,
    IssueSeverity,
    NumericRange,
    Recording,
    RecordingStatus,
    SearchQuery,
)
from scone.services import RecordService
from scone.ui.experiment_form import (
    ACCENT,
    CAMERA_ROWS,
    STATUS_ICONS,
    ExperimentForm,
    OptionalDateEdit,
    format_camera,
    make_primary,
    with_status_icons,
)
from scone.ui.workers import Worker, WorkerRunner

StatusReporter = Callable[[str, bool | None], None]

#: Background of rows whose experiment details are incomplete (same amber as the form).
INCOMPLETE_COLOUR = QColor("#fff4d6")
INCOMPLETE_TEXT = "⚠ Details missing"
COMPLETE_TEXT = "Complete"

#: Item data role where the first cell of each row keeps the recording ID.
ID_ROLE = Qt.ItemDataRole.UserRole

#: Wait this long after the last keystroke before searching (milliseconds).
SEARCH_DELAY_MS = 300

#: Choices of the "Status" filter: label -> status (None = any).
STATUS_CHOICES: tuple[tuple[str, RecordingStatus | None], ...] = (
    ("Any", None),
    ("Complete", RecordingStatus.STORED),
    ("Details missing", RecordingStatus.DETAILS_INCOMPLETE),
)


def _experiment_column(spec) -> tuple[str, Callable[[Recording], object]]:
    """A table column for one experiment field, built from its FieldSpec."""
    heading = f"{spec.label} ({spec.unit})" if spec.unit else spec.label

    def value_of(recording: Recording) -> object:
        value = getattr(recording.experiment, spec.name)
        if spec.kind == FieldKind.NUMBER:
            return value  # stays a number so it sorts as one
        return format_experiment_value(spec.kind, value, spec.unit)

    return heading, value_of


#: Table columns: (heading, function giving the cell value). Numbers stay numbers so that
#: clicking a heading sorts them as numbers (see SortableItem). The experiment columns come
#: from ``EXPERIMENT_FIELDS`` (long notes are left out of the table), so when the fields
#: change in fields.py the table follows.
COLUMNS: tuple[tuple[str, Callable[[Recording], object]], ...] = (
    ("ID", lambda r: r.recording_id),
    (
        "Status",
        lambda r: (
            INCOMPLETE_TEXT if r.status == RecordingStatus.DETAILS_INCOMPLETE else COMPLETE_TEXT
        ),
    ),
    ("File", lambda r: r.original_filename),
    ("Imported (local)", lambda r: r.imported_at_utc.astimezone().strftime("%Y-%m-%d %H:%M")),
    *(_experiment_column(spec) for spec in EXPERIMENT_FIELDS if spec.kind != FieldKind.LONG_TEXT),
    ("Frame rate (fps)", lambda r: r.camera.frame_rate_fps),
    (
        "Resolution",
        lambda r: (
            f"{r.camera.width_px} × {r.camera.height_px}"
            if r.camera.width_px is not None and r.camera.height_px is not None
            else ""
        ),
    ),
)

#: Columns used by the code (indexes into COLUMNS).
STATUS_COLUMN = 1
IMPORTED_COLUMN = 3

#: Item data role holding the value a cell is sorted by.
SORT_ROLE = Qt.ItemDataRole.UserRole + 1


class SortableItem(QTableWidgetItem):
    """A table cell that shows readable text but sorts by its real value (180,000 > 9)."""

    def __lt__(self, other: QTableWidgetItem) -> bool:
        mine, theirs = self.data(SORT_ROLE), other.data(SORT_ROLE)
        if mine is None or theirs is None:  # empty cells go first
            return mine is None and theirs is not None
        try:
            return mine < theirs
        except TypeError:
            return str(mine) < str(theirs)


def _display(value: object) -> str:
    """Text for a cell: numbers with thousands separators, unknown values empty."""
    if value is None:
        return ""
    if isinstance(value, float):
        return f"{value:,.0f}" if value.is_integer() else f"{value:,g}"
    return str(value)


#: Rows of the "Recording" section of the detail panel: key -> label.
RECORDING_ROWS: tuple[tuple[str, str], ...] = (
    ("recording_id", "ID"),
    ("status", "Status"),
    ("original_filename", "Original file"),
    ("imported", "Imported (local)"),
    ("updated", "Details last edited"),
    ("size", "Size"),
    ("sha256", "SHA-256 checksum"),
    ("location", "Stored at"),
)

#: Shown in the detail panel for a required experiment detail that is empty.
MISSING_TEXT = "⚠ missing"


def format_size(size: int) -> str:
    """83773468 -> "83.8 MB (83,773,468 bytes)"."""
    value = float(size)
    for unit in ("bytes", "kB", "MB", "GB", "TB"):
        if value < 1000 or unit == "TB":
            break
        value /= 1000
    if unit == "bytes":
        return f"{size:,} bytes"
    return f"{value:.1f} {unit} ({size:,} bytes)"


def format_experiment_value(kind: FieldKind, value: object, unit: str | None) -> str:
    """One experiment detail as text, or "" when it is empty."""
    if value is None or value == "" or value == ():
        return ""
    if kind == FieldKind.DATE:
        return value.isoformat()
    if kind == FieldKind.NUMBER:
        return f"{value:g} {unit}" if unit else f"{value:g}"
    if kind == FieldKind.TAGS:
        return ", ".join(value)
    return str(value)


def _split_checksum(sha256: str) -> str:
    """Show a 64-character checksum on two lines so it fits the window."""
    return f"{sha256[:32]}\n{sha256[32:]}" if len(sha256) > 32 else sha256


def _local(when) -> str:
    return when.astimezone().strftime("%Y-%m-%d %H:%M:%S")


def _parse_bound(text: str) -> float | None:
    """Empty -> None; "1,5" or "1.5" -> 1.5. Raises ValueError for anything else, including
    "nan" and "inf" (float() accepts them, but they are not usable range limits)."""
    text = text.strip()
    if not text:
        return None
    value = float(text.replace(",", "."))
    if not math.isfinite(value):
        raise ValueError(f"{text!r} is not a finite number")
    return value


def ask_export_folder(parent: QWidget) -> Path | None:
    """Ask where to put an exported copy. None if the user cancels."""
    folder = QFileDialog.getExistingDirectory(parent, "Choose a folder for the exported copy")
    return Path(folder) if folder else None


def ask_csv_path(parent: QWidget, suggested: Path) -> Path | None:
    """Ask where to save the CSV. None if the user cancels."""
    name, _filter = QFileDialog.getSaveFileName(
        parent,
        "Save the list as CSV",
        str(suggested),
        "CSV files (*.csv)",
        options=QFileDialog.Option.DontConfirmOverwrite,  # SCONE never overwrites files
    )
    if not name:
        return None
    path = Path(name)
    return path if path.suffix.lower() == ".csv" else path.with_suffix(".csv")


def unused_name(folder: Path, stem: str, suffix: str) -> Path:
    """``folder/stem.suffix``, or ``stem-2``, ``stem-3``... if that name is already taken."""
    candidate = folder / f"{stem}{suffix}"
    number = 2
    while candidate.exists():
        candidate = folder / f"{stem}-{number}{suffix}"
        number += 1
    return candidate


def show_problem(parent: QWidget, title: str, text: str) -> QMessageBox:
    """Pop up a warning the user cannot miss. It does not block the app (``open``, not
    ``exec``), so background work keeps running."""
    box = QMessageBox(QMessageBox.Icon.Warning, title, text, QMessageBox.StandardButton.Ok, parent)
    box.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    box.open()
    return box


def show_done(parent: QWidget, title: str, text: str, folder: Path) -> QMessageBox:
    """Pop up a success message with a "Show in folder" button. Does not block the app."""
    box = QMessageBox(
        QMessageBox.Icon.Information, title, text, QMessageBox.StandardButton.Ok, parent
    )
    show_button = box.addButton("Show in folder", QMessageBox.ButtonRole.ActionRole)
    show_button.setToolTip(f"Open {folder} in File Explorer.")
    show_button.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder))))
    box.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    box.open()
    return box


#: Text of the copy button (it briefly says "✓ Copied" after a click).
COPY_BUTTON_TEXT = "Copy file location"


def confirm_discard(parent: QWidget) -> bool:
    """Ask before throwing away edits that were not saved. True = discard them."""
    answer = QMessageBox.question(
        parent,
        "Discard changes?",
        "You changed the experiment details but did not save them. Discard the changes?",
        QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel,
        QMessageBox.StandardButton.Cancel,
    )
    return answer == QMessageBox.StandardButton.Discard


class HintTableWidget(QTableWidget):
    """A table that shows a grey hint in its middle while it has no rows.

    A selected row can be unselected by pressing Esc, by clicking the empty space
    below the rows, or by Ctrl+clicking it.
    """

    def __init__(self, rows: int, columns: int, hint: str, parent: QWidget | None = None) -> None:
        super().__init__(rows, columns, parent)
        self.hint = hint

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt method name
        super().paintEvent(event)
        if self.rowCount() == 0:
            painter = QPainter(self.viewport())
            painter.setPen(QColor("#8a8f98"))
            painter.drawText(
                self.viewport().rect(),
                Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap,
                self.hint,
            )
            painter.end()

    def clear_choice(self) -> None:
        self.clearSelection()
        self.setCurrentIndex(QModelIndex())

    def mousePressEvent(self, event) -> None:  # noqa: N802 - Qt method name
        if not self.indexAt(event.position().toPoint()).isValid():
            self.clear_choice()
            return
        super().mousePressEvent(event)

    def keyPressEvent(self, event) -> None:  # noqa: N802 - Qt method name
        if event.key() == Qt.Key.Key_Escape and self.selectedItems():
            self.clear_choice()
            return
        super().keyPressEvent(event)


SELECTED_TEXT_COLOUR = QColor("white")


class WholeRowSelectionDelegate(QStyledItemDelegate):
    """Paints the selected row in the accent colour across every cell.

    Without this, Windows draws the selection very faintly, and the amber
    "details missing" colour hides it completely, so only the focused cell
    looked selected.
    """

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index) -> None:
        if not option.state & QStyle.StateFlag.State_Selected:
            super().paint(painter, option, index)
            return
        painter.save()
        painter.fillRect(option.rect, QColor(ACCENT))
        painter.restore()
        plain = QStyleOptionViewItem(option)
        self.initStyleOption(plain, index)
        plain.state &= ~(QStyle.StateFlag.State_Selected | QStyle.StateFlag.State_HasFocus)
        plain.backgroundBrush = QBrush(Qt.BrushStyle.NoBrush)
        plain.palette.setColor(QPalette.ColorRole.Text, SELECTED_TEXT_COLOUR)
        plain.palette.setColor(QPalette.ColorRole.WindowText, SELECTED_TEXT_COLOUR)
        widget = option.widget
        style = widget.style() if widget is not None else QApplication.style()
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, plain, painter, widget)


class RecordingDetailsDialog(QDialog):
    """A separate window with everything known about one recording.

    It is not modal: the user can keep searching while it is open, and opening another
    recording reuses the same window.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Recording details")
        self._fit_to_screen(parent)
        self.title = QLabel("")
        self.title.setWordWrap(True)
        self.title.setStyleSheet("font-weight: bold;")
        #: One read-only label per row, e.g. "recording_id", "camera.frame_rate",
        #: "experiment.operator".
        self.detail_labels: dict[str, QLabel] = {}

        def section(title: str, rows: list[tuple[str, str]]) -> QGroupBox:
            box = QGroupBox(title)
            form = QFormLayout(box)
            for key, label_text in rows:
                label = QLabel("")
                label.setWordWrap(True)
                label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
                self.detail_labels[key] = label
                form.addRow(f"{label_text}:", label)
            return box

        experiment_rows = [(f"experiment.{s.name}", s.label) for s in EXPERIMENT_FIELDS]
        camera_rows = [(f"camera.{key}", label) for key, label in CAMERA_ROWS]

        self.copy_path_button = QPushButton(COPY_BUTTON_TEXT)
        self.copy_path_button.setToolTip(
            "Copies where this recording's .cine file is stored in the library, so you can "
            "paste it into MATLAB, Python or an email."
        )
        self.open_folder_button = QPushButton("Show file in folder")
        self.open_folder_button.setToolTip(
            "Opens the library folder that holds this recording's .cine file and its .json "
            "details file, in File Explorer."
        )
        close_button = QPushButton("Close")
        close_button.setToolTip("Close this window.")
        close_button.clicked.connect(self.close)
        self.edit_button = make_primary(QPushButton("Edit details"))
        self.edit_button.setToolTip(
            "Change or complete the experiment details. The video file itself is never changed."
        )
        self.save_button = make_primary(QPushButton("Save changes"))
        self.save_button.setToolTip("Save the experiment details. The video file is never changed.")
        self.cancel_edit_button = QPushButton("Cancel editing")
        self.cancel_edit_button.setToolTip("Go back without saving your changes.")
        self.save_button.hide()
        self.cancel_edit_button.hide()
        buttons = QHBoxLayout()
        buttons.addWidget(self.copy_path_button)
        buttons.addWidget(self.open_folder_button)
        self.export_button = QPushButton("Export copy…")
        self.export_button.setToolTip(
            "Saves a copy of this recording's .cine file and its .json details in a folder you "
            "choose, e.g. to share it. The library copy stays where it is."
        )
        self.cancel_export_button = QPushButton("Cancel export")
        self.cancel_export_button.setToolTip("Stop the export.")
        self.cancel_export_button.hide()
        buttons.addWidget(self.export_button)
        buttons.addWidget(self.cancel_export_button)
        buttons.addStretch(1)
        buttons.addWidget(self.edit_button)
        buttons.addWidget(self.save_button)
        buttons.addWidget(self.cancel_edit_button)
        buttons.addWidget(close_button)
        self.message_label = QLabel("")
        self.message_label.setWordWrap(True)
        #: The details as they were when editing started (None when not editing).
        self._original: ExperimentMetadata | None = None

        content = QWidget()
        content_layout = QVBoxLayout(content)
        self.experiment_box = section("Experiment details", experiment_rows)
        content_layout.addWidget(self.experiment_box)
        # Editing: the same details as a form (hidden until "Edit details" is pressed).
        self.form = ExperimentForm()
        self.form.set_camera_visible(False)
        self.form.missing_hint = (
            "You can still save; the record stays marked as incomplete until they are filled in."
        )
        self.form.hide()
        content_layout.addWidget(self.form)
        content_layout.addWidget(section("Recording", list(RECORDING_ROWS)))
        content_layout.addWidget(section("Camera settings", camera_rows))
        content_layout.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(content)

        layout = QVBoxLayout(self)
        # Title and buttons stay at the top, outside the scrolling part, so they are
        # always visible however small the screen is.
        layout.addWidget(self.title)
        layout.addLayout(buttons)
        layout.addWidget(self.message_label)
        layout.addWidget(scroll, 1)

    def _fit_to_screen(self, parent: QWidget | None) -> None:
        """Open at a comfortable size, but never taller or wider than the screen."""
        screen = (
            parent.screen() if parent is not None else None
        ) or QGuiApplication.primaryScreen()
        width, height = 620, 760
        if screen is not None:
            available = screen.availableGeometry()
            width = min(width, int(available.width() * 0.9))
            height = min(height, int(available.height() * 0.85))
        self.resize(width, height)

    @property
    def editing(self) -> bool:
        return self._original is not None

    def has_unsaved_changes(self) -> bool:
        return self.editing and self.form.get_experiment() != self._original

    def start_editing(self, experiment: ExperimentMetadata) -> None:
        """Swap the read-only experiment details for a form pre-filled with them."""
        self._original = experiment
        self.form.set_experiment(experiment)
        self.form.setEnabled(True)
        self.experiment_box.hide()
        self.form.show()
        self.edit_button.hide()
        self.save_button.show()
        self.save_button.setEnabled(True)
        self.cancel_edit_button.show()
        self.show_message("Change the details, then press Save changes.", None)

    def stop_editing(self) -> None:
        """Back to the read-only view (unsaved changes are dropped)."""
        self._original = None
        self.form.hide()
        self.experiment_box.show()
        self.save_button.hide()
        self.cancel_edit_button.hide()
        self.edit_button.show()

    def flash_copied(self) -> None:
        """Show "✓ Copied" on the copy button for two seconds."""
        button = self.copy_path_button
        button.setText("✓ Copied")
        QTimer.singleShot(2000, lambda: button.setText(COPY_BUTTON_TEXT))

    def show_message(self, text: str, ok: bool | None) -> None:
        colour = {True: "#1b7a1b", False: "#b00020", None: ""}[ok]
        self.message_label.setStyleSheet(f"color: {colour};" if colour else "")
        icon = STATUS_ICONS[ok]
        if text and icon and not text.startswith(icon):
            text = f"{icon} {text}"
        self.message_label.setText(text)

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt method name
        """Closing the window while editing asks before losing changes."""
        if self.has_unsaved_changes() and not confirm_discard(self):
            event.ignore()
            return
        self.stop_editing()
        self.show_message("", None)
        super().closeEvent(event)

    def fill(self, recording: Recording, stored_path: Path | None) -> None:
        """Show ``recording``. ``stored_path`` is where its .cine is (None if unknown)."""
        self.setWindowTitle(f"Recording {recording.recording_id}")
        incomplete = recording.status == RecordingStatus.DETAILS_INCOMPLETE
        if incomplete:
            self.title.setText(f"{recording.recording_id}: some experiment details are missing.")
            self.title.setStyleSheet("font-weight: bold; color: #8a6100;")
        else:
            self.title.setText(recording.recording_id)
            self.title.setStyleSheet("font-weight: bold;")

        texts: dict[str, str] = {}
        for spec in EXPERIMENT_FIELDS:
            value = getattr(recording.experiment, spec.name)
            text = format_experiment_value(spec.kind, value, spec.unit)
            texts[f"experiment.{spec.name}"] = text or (MISSING_TEXT if spec.required else "")
        texts.update(
            {
                "recording_id": recording.recording_id,
                "status": INCOMPLETE_TEXT if incomplete else COMPLETE_TEXT,
                "original_filename": recording.original_filename,
                "imported": _local(recording.imported_at_utc),
                "updated": _local(recording.updated_at_utc),
                "size": format_size(recording.file_size_bytes),
                "sha256": _split_checksum(recording.sha256),
                "location": str(stored_path) if stored_path is not None else recording.library_path,
            }
        )
        for key, text in format_camera(recording.camera).items():
            texts[f"camera.{key}"] = text

        for key, label in self.detail_labels.items():
            text = texts.get(key, "")
            label.setText(text)
            label.setStyleSheet("color: #8a6100;" if text == MISSING_TEXT else "")
        self.copy_path_button.setEnabled(stored_path is not None)
        self.open_folder_button.setEnabled(stored_path is not None)


class LibraryTab(QWidget):
    """Browse and manage stored recordings.

    Intended layout: search box + filter panel (operator, sample, tags, date range, numeric
    ranges, status) on top; a results table (ID, local import time, date, operator, sample,
    pressure, frequency, frame rate, resolution, status) with DETAILS_INCOMPLETE rows clearly
    flagged; a detail panel with all metadata, "Edit details", "Export...", "Export results
    as CSV...", "Show file in folder" and "Copy file location" buttons.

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
        self.show_status = with_status_icons(show_status)

        #: The recordings shown in the table, by ID.
        self.recordings: dict[str, Recording] = {}
        #: The last search that ran (refresh() runs it again).
        self.current_query = SearchQuery()
        #: Counts searches, so an old, slow result never replaces a newer one.
        self._search_number = 0

        # Search box and filters. Every change searches again after a short pause.
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(SEARCH_DELAY_MS)
        self._timer.timeout.connect(self._search_from_filters)

        self.search_box = QLineEdit()
        self.search_box.setPlaceholderText("Search ID, file name, operator, sample, notes or tags…")
        self.search_box.setClearButtonEnabled(True)
        self.operator_combo = self._choice_combo()
        self.sample_combo = self._choice_combo()
        self.tags_edit = QLineEdit()
        self.tags_edit.setPlaceholderText("e.g. good run, repeat")
        self.date_from = OptionalDateEdit("Any")
        self.date_to = OptionalDateEdit("Any")
        self.status_combo = QComboBox()
        for label, status in STATUS_CHOICES:
            self.status_combo.addItem(label, status)
        self.range_field = QComboBox()
        self.range_field.addItem("(choose a value)", None)
        for name, (label, unit) in SEARCHABLE_NUMERIC_FIELDS.items():
            self.range_field.addItem(f"{label} ({unit})" if unit else label, name)
        self.range_min = QLineEdit()
        self.range_min.setPlaceholderText("min")
        self.range_max = QLineEdit()
        self.range_max.setPlaceholderText("max")
        self.clear_button = QPushButton("Clear filters")
        self.clear_button.clicked.connect(self.clear_filters)

        for edit in (self.search_box, self.tags_edit, self.range_min, self.range_max):
            edit.textChanged.connect(self._schedule_search)
        for combo in (self.operator_combo, self.sample_combo):
            combo.currentTextChanged.connect(self._schedule_search)
        for combo in (self.status_combo, self.range_field):
            combo.currentIndexChanged.connect(self._schedule_search)
        for date_edit in (self.date_from, self.date_to):
            date_edit.dateChanged.connect(self._schedule_search)

        filters = QGroupBox("Filters")
        self.filters_box = filters
        grid = QFormLayout(filters)
        grid.addRow(
            "Operator:", self._row(self.operator_combo, QLabel("Sample:"), self.sample_combo)
        )
        grid.addRow(
            "Experiment date:",
            self._row(
                self.date_from, QLabel("to"), self.date_to, QLabel("Status:"), self.status_combo
            ),
        )
        grid.addRow("Tags:", self.tags_edit)
        grid.addRow(
            "Value range:",
            self._row(self.range_field, self.range_min, QLabel("to"), self.range_max),
        )

        # Results table.
        self.table = HintTableWidget(
            0,
            len(COLUMNS),
            "No recordings to show.\nImport some on the Import tab, or press “Clear filters”.",
        )
        self.table.setHorizontalHeaderLabels([heading for heading, _ in COLUMNS])
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setItemDelegate(WholeRowSelectionDelegate(self.table))
        self.table.setAlternatingRowColors(False)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setSortingEnabled(True)
        self.table.sortByColumn(IMPORTED_COLUMN, Qt.SortOrder.DescendingOrder)
        self.count_label = QLabel("")

        top = QHBoxLayout()
        top.addWidget(self.search_box, 1)
        top.addWidget(self.clear_button)
        self.filters_button = QPushButton("Hide filters")
        self.filters_button.setCheckable(True)
        self.filters_button.setToolTip("Hide or show the filters to give the table more room.")
        self.filters_button.toggled.connect(self.set_filters_hidden)
        top.addWidget(self.filters_button)

        # Double-click (or Enter) on a row opens its details in a separate window.
        self.table.cellDoubleClicked.connect(lambda _row, _column: self.open_selected())
        self.table.itemSelectionChanged.connect(self._update_buttons)
        self.details_button = QPushButton("Show details…")
        self.details_button.setToolTip("Open everything about the selected recording.")
        self.details_button.clicked.connect(self.open_selected)
        open_shortcut = QShortcut(QKeySequence(Qt.Key.Key_Return), self.table)
        open_shortcut.setContext(Qt.ShortcutContext.WidgetShortcut)
        open_shortcut.activated.connect(self.open_selected)

        #: The pop-up details window (made the first time it is needed, then reused).
        self.details_dialog: RecordingDetailsDialog | None = None
        #: The recording shown in the details window.
        self.shown_recording: Recording | None = None
        #: Recordings to select when the next search results arrive (see reveal).
        self._reveal_ids: list[str] = []
        #: The running export of a recording, so it can be cancelled (None when idle).
        self._export_worker: Worker | None = None

        above_table = QHBoxLayout()
        above_table.addWidget(self.count_label, 1)
        above_table.addWidget(QLabel("Double-click a recording to see all its details."))
        above_table.addWidget(self.details_button)
        self.export_csv_button = QPushButton("Export list as CSV…")
        self.export_csv_button.setToolTip(
            "Saves the recordings shown in the table (with your current search and filters) "
            "as a CSV file that opens in Excel, MATLAB or Python."
        )
        self.export_csv_button.clicked.connect(self.export_csv)
        above_table.addWidget(self.export_csv_button)

        layout = QVBoxLayout(self)
        layout.addLayout(top)
        layout.addWidget(filters)
        layout.addLayout(above_table)
        layout.addWidget(self.table, 1)
        self._update_buttons()

    # ----------------------------------------------------------------------------------
    # Building widgets
    # ----------------------------------------------------------------------------------

    @staticmethod
    def _choice_combo() -> QComboBox:
        """An editable drop-down of known values; empty means "any"."""
        combo = QComboBox()
        combo.setEditable(True)
        combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        combo.lineEdit().setPlaceholderText("Any")
        combo.setMinimumWidth(180)
        return combo

    @staticmethod
    def _row(*widgets: QWidget) -> QWidget:
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        for widget in widgets:
            layout.addWidget(widget)
        layout.addStretch(1)
        return row

    # ----------------------------------------------------------------------------------
    # Searching
    # ----------------------------------------------------------------------------------

    def showEvent(self, event) -> None:  # noqa: N802 - Qt method name
        """Every time the tab is opened, show the latest recordings (e.g. after an import)."""
        super().showEvent(event)
        self.refresh()
        self._load_choices()

    def _schedule_search(self, *_args) -> None:
        self._timer.start()

    def _load_choices(self) -> None:
        """Fill the operator and sample drop-downs with the values already in the library."""
        for name, combo in (("operator", self.operator_combo), ("sample_type", self.sample_combo)):
            self.workers.start(
                lambda _progress, _cancel, n=name: self.record_service.distinct_values(n),
                on_finished=lambda values, c=combo: self._set_choices(c, values),
            )

    @staticmethod
    def _set_choices(combo: QComboBox, values: list[str]) -> None:
        text = combo.currentText()
        combo.blockSignals(True)
        combo.clear()
        combo.addItem("")
        combo.addItems(values)
        combo.setCurrentText(text)
        combo.blockSignals(False)

    def build_query(self) -> SearchQuery:
        """Turn the search box and filters into a SearchQuery.

        Raises:
            ValueError: with a plain-language message if a filter is not valid.
        """
        tags = tuple(t.strip() for t in self.tags_edit.text().split(",") if t.strip())
        ranges: tuple[NumericRange, ...] = ()
        field = self.range_field.currentData()
        if field is not None:
            label = self.range_field.currentText()
            try:
                minimum = _parse_bound(self.range_min.text())
                maximum = _parse_bound(self.range_max.text())
            except ValueError:
                raise ValueError(f"{label}: the range limits must be numbers.") from None
            if minimum is not None and maximum is not None and minimum > maximum:
                raise ValueError(f"{label}: the minimum is larger than the maximum.")
            if minimum is not None or maximum is not None:
                ranges = (NumericRange(field, minimum, maximum),)
        date_from, date_to = self.date_from.value(), self.date_to.value()
        if date_from is not None and date_to is not None and date_from > date_to:
            raise ValueError("The 'from' date is after the 'to' date.")
        # Qt hands a StrEnum item's data back as a plain str ("stored"), so turn it back
        # into a RecordingStatus; the real catalogue needs the enum.
        status_data = self.status_combo.currentData()
        status = RecordingStatus(status_data) if status_data is not None else None
        return SearchQuery(
            text=self.search_box.text().strip() or None,
            operator=self.operator_combo.currentText().strip() or None,
            sample_type=self.sample_combo.currentText().strip() or None,
            tags=tags,
            date_from=date_from,
            date_to=date_to,
            status=status,
            ranges=ranges,
        )

    def _search_from_filters(self) -> None:
        try:
            query = self.build_query()
        except ValueError as error:
            self.show_status(str(error), False)
            return
        self.apply_search(query)

    def clear_filters(self) -> None:
        """Reset the search box and every filter, then show everything."""
        for widget in (self.search_box, self.tags_edit, self.range_min, self.range_max):
            widget.clear()
        for combo in (self.operator_combo, self.sample_combo):
            combo.setCurrentText("")
        self.status_combo.setCurrentIndex(0)
        self.range_field.setCurrentIndex(0)
        self.date_from.set_value(None)
        self.date_to.set_value(None)
        self._timer.stop()
        self.apply_search(SearchQuery())

    def set_filters_hidden(self, hidden: bool) -> None:
        """Hide the filters panel (they keep working while hidden)."""
        self.filters_box.setVisible(not hidden)
        self.filters_button.setText("Show filters" if hidden else "Hide filters")
        if self.filters_button.isChecked() != hidden:
            self.filters_button.setChecked(hidden)

    def reveal(self, recording_ids: list[str]) -> None:
        """Show every recording (filters cleared) and select the first of ``recording_ids``."""
        self._reveal_ids = list(recording_ids)
        self.clear_filters()

    def refresh(self) -> None:
        """Re-run the current search (e.g. after an import)."""
        self.apply_search(self.current_query)

    def apply_search(self, query: SearchQuery) -> None:
        """Run ``query`` in the background and fill the table."""
        self.current_query = query
        self._search_number += 1
        number = self._search_number
        self.show_status("Searching the library…", None)
        self.workers.start(
            lambda _progress, _cancel: self.record_service.search(query),
            on_finished=lambda found: self._show_results(number, found),
            on_failed=lambda message: self._search_failed(number, message),
        )

    def _search_failed(self, number: int, message: str) -> None:
        if number == self._search_number:
            self.show_status(f"The search failed. {message}", False)

    def _show_results(self, number: int, found: list[Recording]) -> None:
        if number != self._search_number:  # a newer search has started since
            return
        selected = self.selected_recording()
        self.recordings = {r.recording_id: r for r in found}

        self.table.setSortingEnabled(False)  # fill first, then sort once
        self.table.setRowCount(len(found))
        for row, recording in enumerate(found):
            incomplete = recording.status == RecordingStatus.DETAILS_INCOMPLETE
            for column, (_heading, value_of) in enumerate(COLUMNS):
                value = value_of(recording)
                item = SortableItem(_display(value))
                item.setData(SORT_ROLE, value)
                if column == 0:
                    item.setData(ID_ROLE, recording.recording_id)
                if incomplete:
                    item.setBackground(QBrush(INCOMPLETE_COLOUR))
                    item.setToolTip(
                        "Some experiment details are missing. Select it to complete them."
                    )
                self.table.setItem(row, column, item)
        self.table.setSortingEnabled(True)
        revealed = [i for i in self._reveal_ids if i in self.recordings]
        if revealed:
            self._reveal_ids = []
            self.select(revealed[0])
            self.table.scrollToItem(self.table.currentItem())
        elif selected is not None:
            self.select(selected.recording_id)

        incomplete_count = sum(r.status == RecordingStatus.DETAILS_INCOMPLETE for r in found)
        text = f"{len(found)} recording{'s' if len(found) != 1 else ''} found"
        if incomplete_count:
            text += f", {incomplete_count} with details missing (highlighted)"
        self.count_label.setText(text + ".")
        self.show_status(f"Library: {text}.", None)

    # ----------------------------------------------------------------------------------
    # Selection
    # ----------------------------------------------------------------------------------

    def row_recording(self, row: int) -> Recording | None:
        """The recording shown in table row ``row`` (after any sorting)."""
        item = self.table.item(row, 0)
        return None if item is None else self.recordings.get(item.data(ID_ROLE))

    def selected_recording(self) -> Recording | None:
        rows = self.table.selectionModel().selectedRows()
        return self.row_recording(rows[0].row()) if rows else None

    def select(self, recording_id: str) -> None:
        for row in range(self.table.rowCount()):
            recording = self.row_recording(row)
            if recording is not None and recording.recording_id == recording_id:
                self.table.selectRow(row)
                return

    # ----------------------------------------------------------------------------------
    # Details window
    # ----------------------------------------------------------------------------------

    def _update_buttons(self) -> None:
        self.details_button.setEnabled(self.selected_recording() is not None)

    def open_selected(self) -> None:
        """Open the details window for the selected recording."""
        recording = self.selected_recording()
        if recording is None:
            self.show_status("Select a recording first.", None)
            return
        self.show_details(recording)

    def _stored_path(self, recording: Recording) -> Path | None:
        """Absolute path of the stored .cine (a quick path calculation, no disk access)."""
        try:
            return self.record_service.absolute_path(recording)
        except SconeError as error:
            self.show_status(error.user_message, False)
        except Exception as error:  # never crash the window over a path
            self.show_status(f"The file location could not be worked out ({error}).", False)
        return None

    def show_details(self, recording: Recording) -> None:
        """Fill the details window for one recording and bring it to the front."""
        dialog = self.details_dialog
        if dialog is None:
            dialog = self.details_dialog = RecordingDetailsDialog(self)
            dialog.copy_path_button.clicked.connect(self.copy_path)
            dialog.open_folder_button.clicked.connect(self.open_folder)
            dialog.export_button.clicked.connect(self.export_selected)
            dialog.cancel_export_button.clicked.connect(self.cancel_export)
            dialog.edit_button.clicked.connect(
                lambda: self.shown_recording and self.edit_details(self.shown_recording)
            )
            dialog.save_button.clicked.connect(self.save_edits)
            dialog.cancel_edit_button.clicked.connect(self.cancel_edit)
        switching = (
            self.shown_recording is not None
            and self.shown_recording.recording_id != recording.recording_id
        )
        if switching and dialog.editing:
            if dialog.has_unsaved_changes() and not confirm_discard(dialog):
                return
            dialog.stop_editing()
        if switching:
            dialog.show_message("", None)
        self.shown_recording = recording
        dialog.fill(recording, self._stored_path(recording))
        self.details_dialog.show()
        self.details_dialog.raise_()
        self.details_dialog.activateWindow()

    def _tell(self, text: str, ok: bool | None) -> None:
        """Show a message in the status bar and, if it is open, in the details window."""
        self.show_status(text, ok)
        if self.details_dialog is not None and self.details_dialog.isVisible():
            self.details_dialog.show_message(text, ok)

    def copy_path(self) -> None:
        """Copy the selected recording's stored file path to the clipboard."""
        recording = self.shown_recording
        path = self._stored_path(recording) if recording is not None else None
        if path is None:
            return
        QGuiApplication.clipboard().setText(str(path))
        self._tell(f"Copied to the clipboard: {path}", True)
        if self.details_dialog is not None:
            self.details_dialog.flash_copied()

    def open_folder(self) -> None:
        """Show the selected recording's .cine file in File Explorer (Finder on a Mac)."""
        recording = self.shown_recording
        path = self._stored_path(recording) if recording is not None else None
        if path is None:
            return
        folder = path.parent
        if not folder.is_dir():
            self._tell(
                f"The folder {folder} does not exist on this computer, so it cannot be shown. "
                "If the library is on a shared drive, check that it is connected. (When SCONE "
                "runs with --fake-backend, nothing is saved to disk, so there is no folder.)",
                False,
            )
            return
        if sys.platform == "win32" and path.is_file():
            # Opens Explorer with the .cine file selected.
            opened = QProcess.startDetached("explorer.exe", ["/select,", str(path)])
            opened = opened[0] if isinstance(opened, tuple) else opened
        else:
            opened = QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))
        if opened:
            self._tell(f"Opened {folder}", True)
        else:
            self._tell(f"The folder {folder} could not be opened.", False)

    # ----------------------------------------------------------------------------------
    # Editing and exporting
    # ----------------------------------------------------------------------------------

    def edit_details(self, recording: Recording) -> None:
        """Open an ExperimentForm pre-filled with the recording's details; save with
        RecordService.update_details. Image data is never modified."""
        self.show_details(recording)
        if (
            self.shown_recording is None
            or self.shown_recording.recording_id != recording.recording_id
        ):
            return  # the user chose to keep editing another recording
        dialog = self.details_dialog
        dialog.start_editing(recording.experiment)
        # Suggest operators and samples already in the library while typing.
        for name in ("operator", "sample_type"):
            self.workers.start(
                lambda _progress, _cancel, n=name: self.record_service.distinct_values(n),
                on_finished=lambda values, n=name: dialog.form.set_suggestions(n, values),
            )

    def cancel_edit(self) -> None:
        """Stop editing without saving."""
        dialog = self.details_dialog
        if dialog is None or not dialog.editing:
            return
        if dialog.has_unsaved_changes() and not confirm_discard(dialog):
            return
        dialog.stop_editing()
        dialog.show_message("Nothing was changed.", None)

    def save_edits(self) -> None:
        """Save the edited experiment details in the background (the video is not touched)."""
        dialog = self.details_dialog
        recording = self.shown_recording
        if dialog is None or recording is None or not dialog.editing:
            return
        experiment = dialog.form.get_experiment()
        errors = [i for i in dialog.form.validation_issues() if i.severity == IssueSeverity.ERROR]
        if errors:
            dialog.show_message(f"Please fix: {errors[0].message}", False)
            self.show_status(f"Not saved. {errors[0].message}", False)
            return
        if not dialog.has_unsaved_changes():
            dialog.stop_editing()
            dialog.show_message("Nothing was changed.", None)
            return
        recording_id = recording.recording_id
        dialog.save_button.setEnabled(False)
        dialog.form.setEnabled(False)
        dialog.show_message("Saving…", None)
        self.show_status(f"Saving the details of {recording_id}…", None)
        self.workers.start(
            lambda _progress, _cancel: self.record_service.update_details(recording_id, experiment),
            on_finished=self._on_saved,
            on_failed=lambda message: self._on_save_failed(recording_id, message),
        )

    def _on_saved(self, updated: Recording) -> None:
        self.recordings[updated.recording_id] = updated
        dialog = self.details_dialog
        if dialog is not None and self.shown_recording is not None:
            if self.shown_recording.recording_id == updated.recording_id:
                dialog.stop_editing()
                self.shown_recording = updated
                dialog.fill(updated, self._stored_path(updated))
        if updated.status == RecordingStatus.DETAILS_INCOMPLETE:
            message = (
                f"Saved the details of {updated.recording_id}. Some required details are still "
                "missing (marked ⚠)."
            )
        else:
            message = f"Saved the details of {updated.recording_id}. The record is complete."
        if dialog is not None:
            dialog.show_message(message, True)
        self.show_status(message, True)
        self.refresh()
        self._load_choices()  # an edit may add a new operator or sample name

    def _on_save_failed(self, recording_id: str, message: str) -> None:
        dialog = self.details_dialog
        if dialog is not None and dialog.editing:
            dialog.save_button.setEnabled(True)
            dialog.form.setEnabled(True)
            dialog.show_message(f"Not saved. {message}", False)
        self.show_status(f"The details of {recording_id} were not saved. {message}", False)

    def export_selected(self) -> None:
        """Ask for a destination folder (the user stays in control) and export a new copy."""
        if self._export_worker is not None:
            self._tell("An export is already running. Please wait or cancel it.", None)
            return
        recording = self.shown_recording or self.selected_recording()
        if recording is None:
            self.show_status("Select a recording to export first.", None)
            return
        parent = self.details_dialog if self.details_dialog is not None else self
        folder = ask_export_folder(parent)
        if folder is None:
            return  # the user changed their mind
        recording_id = recording.recording_id
        self._set_exporting(True)
        self._tell(f"Exporting {recording_id} to {folder}…", None)
        self._export_worker = self.workers.start(
            lambda progress, cancel: self.record_service.export(
                recording_id, folder, progress, cancel
            ),
            on_finished=lambda cine_copy: self._on_exported(recording_id, cine_copy),
            on_failed=lambda message: self._on_export_ended(
                f"{recording_id} was not exported. {message} If you exported it to this folder "
                "before, choose another folder: SCONE never overwrites files.",
                False,
            ),
            on_progress=self._on_export_progress,
            on_cancelled=lambda: self._on_export_ended(
                f"Export of {recording_id} cancelled.", False
            ),
        )

    def cancel_export(self) -> None:
        """Stop the running export."""
        if self._export_worker is not None:
            self._export_worker.cancel()
            self._tell("Cancelling the export…", None)

    def _set_exporting(self, exporting: bool) -> None:
        dialog = self.details_dialog
        if dialog is not None:
            dialog.export_button.setVisible(not exporting)
            dialog.cancel_export_button.setVisible(exporting)
        if not exporting:
            self._export_worker = None

    def _on_export_progress(self, done: int, total: int, message: str) -> None:
        percent = f" ({done * 100 // total}%)" if total > 0 else ""
        self._tell(f"{message}{percent}", None)

    def _on_exported(self, recording_id: str, cine_copy: Path) -> None:
        cine_copy = Path(cine_copy)
        json_copy = cine_copy.with_name(f"{recording_id}.json")
        self._on_export_ended(
            f"Exported {recording_id}: {cine_copy} and its details file {json_copy.name}.", True
        )
        parent = self.details_dialog if self.details_dialog is not None else self
        show_done(
            parent,
            "Export finished",
            f"✓ {recording_id} was exported to:\n{cine_copy.parent}\n\n"
            f"Files: {cine_copy.name} and {json_copy.name}",
            cine_copy.parent,
        )

    def _on_export_ended(self, message: str, ok: bool) -> None:
        self._set_exporting(False)
        self._tell(message, ok)
        if not ok:
            parent = self.details_dialog if self.details_dialog is not None else self
            show_problem(parent, "Export not finished", message)

    def export_csv(self) -> None:
        """Save the recordings matching the current search as a CSV file."""
        # Suggest a name that is not taken yet, so saving twice on one day just works.
        suggested = unused_name(Path.home(), f"scone-recordings-{datetime.now():%Y-%m-%d}", ".csv")
        path = ask_csv_path(self, suggested)
        if path is None:
            return
        query = self.current_query
        self.export_csv_button.setEnabled(False)
        self.show_status(f"Saving the list to {path}…", None)
        self.workers.start(
            lambda _progress, _cancel: self.record_service.export_search_csv(query, path),
            on_finished=lambda saved: self._on_csv_saved(Path(saved)),
            on_failed=lambda message: self._on_csv_done(
                f"The list was not saved. {message}", False
            ),
        )

    def _on_csv_saved(self, saved: Path) -> None:
        count = len(self.recordings)
        self._on_csv_done(f"Saved {count} recording(s) to {saved}.", True)
        show_done(
            self,
            "List saved",
            f"✓ {count} recording(s) saved to:\n{saved}",
            saved.parent,
        )

    def _on_csv_done(self, message: str, ok: bool) -> None:
        self.export_csv_button.setEnabled(True)
        self.show_status(message, ok)
        if not ok:
            show_problem(self, "List not saved", message)
