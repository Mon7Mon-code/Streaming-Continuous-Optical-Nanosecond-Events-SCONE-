"""The experiment field-spec table: ONE place that defines every experiment field.

FROZEN after the skeleton commit, except for the planned change below.

When Chris confirms the final list of fields and units, update ``EXPERIMENT_FIELDS`` (and the
matching attributes of ``scone.models.ExperimentMetadata``) in a single reviewed pull request.
The UI form (F5), validation and search all read this table, so nothing else should need to
change. ``tests/test_fields.py`` checks that the table and the model stay in step.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from scone.models import ExperimentMetadata, IssueCode, IssueSeverity, ValidationIssue


class FieldKind(StrEnum):
    """What sort of input widget and value a field needs."""

    DATE = "date"  # datetime.date
    TEXT = "text"  # short str
    LONG_TEXT = "long_text"  # multi-line str
    NUMBER = "number"  # float
    TAGS = "tags"  # tuple[str, ...]


@dataclass(frozen=True)
class FieldSpec:
    """Definition of one experiment field.

    Attributes:
        name: Attribute name on :class:`~scone.models.ExperimentMetadata`.
        label: Plain-language label for the form.
        kind: Value type / widget type.
        unit: Unit shown next to the input, or ``None``.
        required: If True, the record is DETAILS_INCOMPLETE until this field is filled.
        minimum: Smallest allowed value (numbers only, inclusive).
        maximum: Largest allowed value (numbers only, inclusive).
        help: Tooltip text.
    """

    name: str
    label: str
    kind: FieldKind
    unit: str | None = None
    required: bool = False
    minimum: float | None = None
    maximum: float | None = None
    help: str = ""


#: Every experiment field, in form order. Units and ranges are PROVISIONAL (not yet confirmed
#: by Chris).
EXPERIMENT_FIELDS: tuple[FieldSpec, ...] = (
    FieldSpec(
        name="experiment_date",
        label="Experiment date",
        kind=FieldKind.DATE,
        required=True,
        help="The day the recording was made.",
    ),
    FieldSpec(
        name="operator",
        label="Operator",
        kind=FieldKind.TEXT,
        required=True,
        help="Who ran the experiment.",
    ),
    FieldSpec(
        name="sample_type",
        label="Sample / microbubble type",
        kind=FieldKind.TEXT,
        required=True,
        help="For example SonoVue, Definity or an in-house lipid formulation.",
    ),
    FieldSpec(
        name="pressure_kpa",
        label="Acoustic pressure (PNP)",
        kind=FieldKind.NUMBER,
        unit="kPa",
        required=True,
        minimum=0.0,
        maximum=10_000.0,
        help="Peak-negative pressure. Unit provisional until confirmed by Chris.",
    ),
    FieldSpec(
        name="frequency_mhz",
        label="Ultrasound frequency",
        kind=FieldKind.NUMBER,
        unit="MHz",
        required=True,
        minimum=0.01,
        maximum=50.0,
        help="Centre frequency of the driving pulse. Unit provisional.",
    ),
    FieldSpec(
        name="pulse_length_cycles",
        label="Pulse length",
        kind=FieldKind.NUMBER,
        unit="cycles",
        required=True,
        minimum=1.0,
        maximum=1_000_000.0,
        help="Number of acoustic cycles in the pulse. Unit provisional.",
    ),
    FieldSpec(
        name="notes",
        label="Notes",
        kind=FieldKind.LONG_TEXT,
        help="Anything else worth remembering about this run.",
    ),
    FieldSpec(
        name="tags",
        label="Tags",
        kind=FieldKind.TAGS,
        help='Free-form labels, e.g. "good run", "repeat".',
    ),
)

#: Numeric fields that SearchQuery.ranges may filter on: name -> (label, unit).
#: Experiment fields live on Recording.experiment, camera fields on Recording.camera, and
#: file_size_bytes on Recording itself.
SEARCHABLE_NUMERIC_FIELDS: dict[str, tuple[str, str | None]] = {
    "pressure_kpa": ("Acoustic pressure (PNP)", "kPa"),
    "frequency_mhz": ("Ultrasound frequency", "MHz"),
    "pulse_length_cycles": ("Pulse length", "cycles"),
    "frame_rate_fps": ("Frame rate", "fps"),
    "exposure_us": ("Exposure", "µs"),
    "width_px": ("Width", "px"),
    "height_px": ("Height", "px"),
    "bit_depth": ("Bit depth", "bits"),
    "frames_saved": ("Frames saved", None),
    "frames_recorded": ("Frames recorded", None),
    "file_size_bytes": ("File size", "bytes"),
}


def get_field_spec(name: str) -> FieldSpec:
    """Return the spec for ``name``. Raises KeyError if there is no such field."""
    for spec in EXPERIMENT_FIELDS:
        if spec.name == name:
            return spec
    raise KeyError(name)


def required_field_names() -> list[str]:
    """Names of the fields that must be filled for a record to be complete."""
    return [spec.name for spec in EXPERIMENT_FIELDS if spec.required]


def _is_empty(value: object) -> bool:
    if value is None:
        return True
    if isinstance(value, str) and value.strip() == "":
        return True
    return isinstance(value, tuple) and len(value) == 0


def validate_experiment(experiment: ExperimentMetadata) -> list[ValidationIssue]:
    """Check experiment details against :data:`EXPERIMENT_FIELDS`.

    Returns:
        A list of issues (empty if everything is filled in and in range):

        * a missing required field gives a WARNING with code MISSING_DETAILS. The record can
          still be saved, but with status DETAILS_INCOMPLETE;
        * a number outside its allowed range, or of the wrong type, gives an ERROR with code
          INVALID_DETAILS. The record must not be saved until it is fixed.
    """
    issues: list[ValidationIssue] = []
    for spec in EXPERIMENT_FIELDS:
        value = getattr(experiment, spec.name)

        if _is_empty(value):
            if spec.required:
                issues.append(
                    ValidationIssue(
                        code=IssueCode.MISSING_DETAILS,
                        message=f"{spec.label} is missing.",
                        severity=IssueSeverity.WARNING,
                        detail=spec.name,
                    )
                )
            continue

        if spec.kind == FieldKind.NUMBER:
            is_number = isinstance(value, int | float) and not isinstance(value, bool)
            if not is_number:
                issues.append(
                    ValidationIssue(
                        code=IssueCode.INVALID_DETAILS,
                        message=f"{spec.label} must be a number.",
                        detail=spec.name,
                    )
                )
                continue
            unit = f" {spec.unit}" if spec.unit else ""
            too_low = spec.minimum is not None and value < spec.minimum
            too_high = spec.maximum is not None and value > spec.maximum
            if too_low or too_high:
                issues.append(
                    ValidationIssue(
                        code=IssueCode.INVALID_DETAILS,
                        message=(
                            f"{spec.label} must be between {spec.minimum:g} and "
                            f"{spec.maximum:g}{unit} (you entered {value:g}{unit})."
                        ),
                        detail=spec.name,
                    )
                )
    return issues


def is_complete(experiment: ExperimentMetadata) -> bool:
    """True when every required field is filled and every value is valid."""
    return len(validate_experiment(experiment)) == 0
