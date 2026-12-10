"""F5 Experiment details form, generated from ``scone.fields.EXPERIMENT_FIELDS``.

Owner: Polina. Covers US-02, US-11. See docs/FEATURES.md, section F5.

One input is built per FieldSpec (QDateEdit for DATE, QLineEdit with autocomplete for TEXT,
a QLineEdit with the unit next to it for NUMBER, QPlainTextEdit for LONG_TEXT, and a
comma-separated QLineEdit for TAGS). Field names are NOT hard-coded here: when Chris confirms
the final fields, only fields.py should change.
"""

from __future__ import annotations

from datetime import date

from PySide6.QtCore import QDate, QEvent, QLocale, QObject, QStringListModel, Qt, Signal
from PySide6.QtWidgets import (
    QCompleter,
    QDateEdit,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from scone.fields import EXPERIMENT_FIELDS, FieldKind, FieldSpec, validate_experiment
from scone.models import CameraMetadata, ExperimentMetadata, IssueSeverity, ValidationIssue

#: Text shown for a camera setting the file does not contain.
UNKNOWN = "unknown"

#: Background colours for inputs that need attention.
MISSING_STYLE = "background-color: #fff4d6;"  # amber: required but empty
INVALID_STYLE = "background-color: #fde2e4;"  # red: wrong value, blocks the import

#: Accent colour for the main action on each screen (a calm blue that suits a lab tool).
ACCENT = "#2f6db5"
ACCENT_HOVER = "#255a96"

#: Style for "primary" buttons: the one main action on a screen, e.g. "Import all".
PRIMARY_BUTTON_STYLE = f"""
QPushButton {{
    background-color: {ACCENT}; color: white; border: 1px solid {ACCENT_HOVER};
    border-radius: 4px; padding: 5px 14px; font-weight: bold;
}}
QPushButton:hover {{ background-color: {ACCENT_HOVER}; }}
QPushButton:pressed {{ background-color: #1d4a7c; }}
QPushButton:disabled {{ background-color: #c9d3de; color: #f4f6f8; border-color: #c9d3de; }}
"""

#: Icons put in front of status messages: success, failure (in progress gets none).
STATUS_ICONS = {True: "✓", False: "✗", None: ""}


def make_primary(button: QPushButton) -> QPushButton:
    """Highlight ``button`` as the main action on its screen."""
    button.setStyleSheet(PRIMARY_BUTTON_STYLE)
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    return button


def with_status_icons(show_status):
    """Wrap a ``show_status(message, ok)`` so each message starts with ✓ or ✗."""

    def show(message: str, ok: bool | None = None) -> None:
        icon = STATUS_ICONS[ok]
        if icon and not message.startswith(icon):
            message = f"{icon} {message}"
        show_status(message, ok)

    return show


#: The whole UI is in English, so dates and the calendar must not follow the Windows language.
ENGLISH = QLocale(QLocale.Language.English, QLocale.Country.UnitedKingdom)

#: A date edit showing this date counts as "not set" (QDateEdit cannot be truly empty).
_NO_DATE = QDate(2000, 1, 1)


class OptionalDateEdit(QDateEdit):
    """A date input that can be empty, in English, whose calendar opens on today's month.

    Args:
        empty_text: What the box shows while no date is chosen, e.g. "Not set" or "Any".
    """

    def __init__(self, empty_text: str = "Not set", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setLocale(ENGLISH)
        self.setCalendarPopup(True)
        self.calendarWidget().setLocale(ENGLISH)
        self.calendarWidget().installEventFilter(self)
        self.setDisplayFormat("yyyy-MM-dd")
        self.setMinimumDate(_NO_DATE)
        self.setSpecialValueText(empty_text)
        self.setDate(_NO_DATE)

    def value(self) -> date | None:
        """The chosen date, or None if the box is empty."""
        qdate = self.date()
        return None if qdate == _NO_DATE else date(qdate.year(), qdate.month(), qdate.day())

    def set_value(self, value: date | None) -> None:
        """Choose ``value``, or empty the box with None."""
        self.setDate(QDate(value) if value is not None else _NO_DATE)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802 - Qt name
        """When the calendar pops up for an empty box, show today's month, not year 2000.

        Only the page shown changes: the box stays empty until the user picks a day.
        """
        if (
            watched is self.calendarWidget()
            and event.type() == QEvent.Type.Show
            and self.value() is None
        ):
            today = QDate.currentDate()
            self.calendarWidget().setCurrentPage(today.year(), today.month())
        return super().eventFilter(watched, event)


def format_camera(camera: CameraMetadata) -> dict[str, str]:
    """Turn camera settings into readable text, one entry per row of the camera panel.

    Unknown values (``None``) are shown as "unknown", never as 0.
    """

    def known(value: object, text: str) -> str:
        return UNKNOWN if value is None else text

    serial = f"(serial {camera.camera_serial})" if camera.camera_serial else None
    model = " ".join(part for part in (camera.camera_model, serial) if part)
    if camera.width_px is not None and camera.height_px is not None:
        resolution = f"{camera.width_px} × {camera.height_px} px"
    else:
        resolution = UNKNOWN
    bit_depth = known(camera.bit_depth, f"{camera.bit_depth}-bit")
    if camera.bit_depth is not None and camera.storage_bits_per_pixel is not None:
        bit_depth += f" (stored in {camera.storage_bits_per_pixel}-bit)"
    if camera.trigger_time_utc is None:
        trigger = UNKNOWN
    else:
        trigger = camera.trigger_time_utc.astimezone().strftime("%Y-%m-%d %H:%M:%S")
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


def _parse_number(text: str) -> float | str | None:
    """Empty -> None; a number -> float (a decimal comma is accepted); anything else -> the
    text itself, so ``validate_experiment`` reports "must be a number" instead of losing it."""
    text = text.strip()
    if not text:
        return None
    try:
        return float(text.replace(",", "."))
    except ValueError:
        return text


def _format_number(value: float | None) -> str:
    return "" if value is None else f"{value:g}"


def _format_limit(value: float) -> str:
    """Readable range limit for placeholders: 1000000.0 -> "1,000,000", 0.01 -> "0.01"."""
    return f"{int(value):,}" if float(value).is_integer() else f"{value:g}"


class ExperimentForm(QWidget):
    """Validated form for experiment details, with a read-only camera settings panel.

    Attributes:
        inputs: One input widget per FieldSpec, keyed by ``FieldSpec.name``.
        camera_labels: One read-only label per row of the camera panel (see CAMERA_ROWS).

    Signals:
        changed: Emitted whenever the user edits any input.
    """

    changed = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setLocale(ENGLISH)
        self._loading = False  # True while set_experiment fills the inputs
        #: Shown after the list of missing required details (says what happens next).
        self.missing_hint = (
            "The file can still be imported, and you can complete the details later in "
            "the Library tab."
        )

        # Camera settings (read-only).
        self.camera_labels: dict[str, QLabel] = {}
        camera_box = QGroupBox("Camera settings (read from the file)")
        self.camera_box = camera_box
        camera_layout = QFormLayout(camera_box)
        for key, title in CAMERA_ROWS:
            label = QLabel("")
            label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            self.camera_labels[key] = label
            camera_layout.addRow(f"{title}:", label)

        # Experiment details: one row per FieldSpec.
        self.inputs: dict[str, QWidget] = {}
        self._completers: dict[str, QStringListModel] = {}
        details_box = QGroupBox("Experiment details")
        details_layout = QFormLayout(details_box)
        for spec in EXPERIMENT_FIELDS:
            widget, row = self._build_input(spec)
            widget.setToolTip(spec.help)
            self.inputs[spec.name] = widget
            label = f"{spec.label} *" if spec.required else spec.label
            details_layout.addRow(f"{label}:", row)
        hint = QLabel("* needed for a complete record.")
        hint.setStyleSheet("color: gray;")
        details_layout.addRow(hint)

        self.issues_label = QLabel("")
        self.issues_label.setWordWrap(True)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(camera_box)
        layout.addWidget(details_box)
        layout.addWidget(self.issues_label)

    # ----------------------------------------------------------------------------------
    # Building the inputs
    # ----------------------------------------------------------------------------------

    def _build_input(self, spec: FieldSpec) -> tuple[QWidget, QWidget]:
        """Return (input widget, widget to put in the form row) for one field."""
        if spec.kind == FieldKind.DATE:
            edit = OptionalDateEdit("Not set")
            edit.dateChanged.connect(self._on_edited)
            today = QPushButton("Today")
            today.setToolTip("Use today's date.")
            today.clicked.connect(lambda _checked=False, e=edit: e.setDate(QDate.currentDate()))
            return edit, self._row(edit, today)
        if spec.kind == FieldKind.LONG_TEXT:
            edit = QPlainTextEdit()
            edit.setFixedHeight(60)
            edit.textChanged.connect(self._on_edited)
            return edit, edit

        edit = QLineEdit()
        edit.textChanged.connect(self._on_edited)
        if spec.kind == FieldKind.NUMBER:
            if spec.minimum is not None and spec.maximum is not None:
                edit.setPlaceholderText(
                    f"{_format_limit(spec.minimum)} to {_format_limit(spec.maximum)}"
                )
            return edit, self._row(edit, QLabel(spec.unit or ""))
        if spec.kind == FieldKind.TAGS:
            edit.setPlaceholderText("Separate tags with commas, e.g. good run, repeat")
            return edit, edit
        # TEXT: autocomplete from earlier values (see set_suggestions).
        model = QStringListModel()
        completer = QCompleter(model, edit)
        completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        edit.setCompleter(completer)
        self._completers[spec.name] = model
        return edit, edit

    @staticmethod
    def _row(*widgets: QWidget) -> QWidget:
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        for widget in widgets:
            layout.addWidget(widget)
        layout.setStretch(0, 1)
        return row

    def changeEvent(self, event: QEvent) -> None:  # noqa: N802 - Qt method name
        """Show or hide the highlights when the form is enabled or greyed out."""
        super().changeEvent(event)
        if event.type() == QEvent.Type.EnabledChange:
            self.validation_issues()

    def _on_edited(self, *_args) -> None:
        if self._loading:
            return
        self.validation_issues()
        self.changed.emit()

    def set_suggestions(self, name: str, values: list[str]) -> None:
        """Offer ``values`` as autocomplete suggestions for a TEXT field (e.g. past operators)."""
        if name in self._completers:
            self._completers[name].setStringList(sorted(set(values), key=str.lower))

    # ----------------------------------------------------------------------------------
    # Public API
    # ----------------------------------------------------------------------------------

    def set_camera_visible(self, visible: bool) -> None:
        """Show or hide the camera settings part (hidden where they are shown elsewhere)."""
        self.camera_box.setVisible(visible)

    def set_camera(self, camera: CameraMetadata | None) -> None:
        """Show camera settings read from the file (read-only; None clears the panel)."""
        values = format_camera(camera) if camera is not None else {}
        for key, label in self.camera_labels.items():
            label.setText(values.get(key, ""))

    def set_experiment(self, experiment: ExperimentMetadata) -> None:
        """Fill the inputs (for editing, or to pre-fill operator/sample from the last import)."""
        self._loading = True
        try:
            for spec in EXPERIMENT_FIELDS:
                value = getattr(experiment, spec.name)
                widget = self.inputs[spec.name]
                if spec.kind == FieldKind.DATE:
                    widget.set_value(value)
                elif spec.kind == FieldKind.LONG_TEXT:
                    widget.setPlainText(value or "")
                elif spec.kind == FieldKind.NUMBER:
                    widget.setText(_format_number(value))
                elif spec.kind == FieldKind.TAGS:
                    widget.setText(", ".join(value or ()))
                else:
                    widget.setText(value or "")
        finally:
            self._loading = False
        self.validation_issues()

    def get_experiment(self) -> ExperimentMetadata:
        """Return what the user typed. Empty inputs become None (never 0 or "")."""
        values: dict[str, object] = {}
        for spec in EXPERIMENT_FIELDS:
            widget = self.inputs[spec.name]
            if spec.kind == FieldKind.DATE:
                values[spec.name] = widget.value()
            elif spec.kind == FieldKind.LONG_TEXT:
                values[spec.name] = widget.toPlainText().strip()
            elif spec.kind == FieldKind.NUMBER:
                values[spec.name] = _parse_number(widget.text())
            elif spec.kind == FieldKind.TAGS:
                tags = (tag.strip() for tag in widget.text().split(","))
                values[spec.name] = tuple(dict.fromkeys(tag for tag in tags if tag))
            else:
                values[spec.name] = widget.text().strip() or None
        return ExperimentMetadata(**values)

    def validation_issues(self) -> list[ValidationIssue]:
        """``scone.fields.validate_experiment(self.get_experiment())``, also highlighting the
        offending inputs: missing required fields in amber, invalid values in red."""
        issues = validate_experiment(self.get_experiment())
        if not self.isEnabled():  # greyed out (no file, or one that cannot be imported)
            for widget in self.inputs.values():
                widget.setStyleSheet("")
            self.issues_label.setText("")
            return issues
        styles = {name: "" for name in self.inputs}
        for issue in issues:
            if issue.detail in styles:
                invalid = issue.severity == IssueSeverity.ERROR
                styles[issue.detail] = INVALID_STYLE if invalid else MISSING_STYLE
        for name, style in styles.items():
            self.inputs[name].setStyleSheet(style)

        errors = [i.message for i in issues if i.severity == IssueSeverity.ERROR]
        missing = [i.message for i in issues if i.severity != IssueSeverity.ERROR]
        if errors:
            self.issues_label.setText("Please fix: " + " ".join(errors))
            self.issues_label.setStyleSheet("color: #b00020;")
        elif missing:
            self.issues_label.setText(
                "Not filled in yet: " + " ".join(missing) + " " + self.missing_hint
            )
            self.issues_label.setStyleSheet("color: #8a6100;")
        else:
            self.issues_label.setText("All details filled in.")
            self.issues_label.setStyleSheet("color: #1b7a1b;")
        return issues
