"""F5 Experiment details form, generated from ``scone.fields.EXPERIMENT_FIELDS``.

Owner: TBD. Covers US-02, US-11. See docs/FEATURES.md, section F5.

Build one input per FieldSpec (QDateEdit for DATE, QLineEdit with autocomplete for TEXT,
QDoubleSpinBox with the spec's unit and range for NUMBER, QPlainTextEdit for LONG_TEXT, a tag
editor for TAGS). Do NOT hard-code field names: when Chris confirms the final fields, only
fields.py should change.
"""

from __future__ import annotations

from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget

from scone.models import CameraMetadata, ExperimentMetadata, ValidationIssue


class ExperimentForm(QWidget):
    """Validated form for experiment details, with a read-only camera settings panel."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Experiment form: coming in F5."))

    def set_camera(self, camera: CameraMetadata | None) -> None:
        """Show camera settings read from the file (read-only; None clears the panel)."""
        raise NotImplementedError("F5: owner TBD")

    def set_experiment(self, experiment: ExperimentMetadata) -> None:
        """Fill the inputs (for editing, or to pre-fill operator/sample from the last import)."""
        raise NotImplementedError("F5: owner TBD")

    def get_experiment(self) -> ExperimentMetadata:
        """Return what the user typed. Empty inputs become None (never 0 or "")."""
        raise NotImplementedError("F5: owner TBD")

    def validation_issues(self) -> list[ValidationIssue]:
        """``scone.fields.validate_experiment(self.get_experiment())``, also highlighting the
        offending inputs: missing required fields in amber, invalid values in red."""
        raise NotImplementedError("F5: owner TBD")
