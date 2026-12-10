"""F5 Library tab: table, search and filters, detail panel, edit, export.

Owner: Polina. Covers UR4, US-08, US-09, US-11, NFR-05. See docs/FEATURES.md, section F5.

The constructor signature is used by main_window.py and must not change.
"""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from scone.fields import SEARCHABLE_NUMERIC_FIELDS
from scone.models import NumericRange, Recording, RecordingStatus, SearchQuery
from scone.services import RecordService
from scone.ui.experiment_form import OptionalDateEdit
from scone.ui.workers import WorkerRunner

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


#: Table columns: (heading, function giving the cell value). Numbers stay numbers so that
#: clicking a heading sorts them as numbers (see SortableItem).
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
    (
        "Experiment date",
        lambda r: r.experiment.experiment_date.isoformat() if r.experiment.experiment_date else "",
    ),
    ("Operator", lambda r: r.experiment.operator or ""),
    ("Sample", lambda r: r.experiment.sample_type or ""),
    ("Pressure (kPa)", lambda r: r.experiment.pressure_kpa),
    ("Frequency (MHz)", lambda r: r.experiment.frequency_mhz),
    ("Frame rate (fps)", lambda r: r.camera.frame_rate_fps),
    (
        "Resolution",
        lambda r: (
            f"{r.camera.width_px} × {r.camera.height_px}"
            if r.camera.width_px is not None and r.camera.height_px is not None
            else ""
        ),
    ),
    ("Tags", lambda r: ", ".join(r.experiment.tags)),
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


def _parse_bound(text: str) -> float | None:
    """Empty -> None; "1,5" or "1.5" -> 1.5. Raises ValueError for anything else."""
    text = text.strip()
    return float(text.replace(",", ".")) if text else None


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
        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels([heading for heading, _ in COLUMNS])
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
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

        layout = QVBoxLayout(self)
        layout.addLayout(top)
        layout.addWidget(filters)
        layout.addWidget(self.count_label)
        layout.addWidget(self.table, 1)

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
        return SearchQuery(
            text=self.search_box.text().strip() or None,
            operator=self.operator_combo.currentText().strip() or None,
            sample_type=self.sample_combo.currentText().strip() or None,
            tags=tags,
            date_from=date_from,
            date_to=date_to,
            status=self.status_combo.currentData(),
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
        if selected is not None:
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
    # Next pieces
    # ----------------------------------------------------------------------------------

    def show_details(self, recording: Recording) -> None:
        """Fill the detail panel for one recording."""
        raise NotImplementedError("F5: coming in a later piece")

    def edit_details(self, recording: Recording) -> None:
        """Open an ExperimentForm pre-filled with the recording's details; save with
        RecordService.update_details. Image data is never modified."""
        raise NotImplementedError("F5: coming in a later piece")

    def export_selected(self) -> None:
        """Ask for a destination folder (the user stays in control) and export a new copy."""
        raise NotImplementedError("F5: coming in a later piece")
