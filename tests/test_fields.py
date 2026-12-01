"""Contract tests for the experiment field-spec table (scone.fields)."""

from __future__ import annotations

import dataclasses

import pytest

from scone.fields import (
    EXPERIMENT_FIELDS,
    SEARCHABLE_NUMERIC_FIELDS,
    FieldKind,
    get_field_spec,
    is_complete,
    required_field_names,
    validate_experiment,
)
from scone.models import CameraMetadata, ExperimentMetadata, IssueCode, IssueSeverity, Recording


def test_field_table_and_model_have_exactly_the_same_fields():
    model_fields = [f.name for f in dataclasses.fields(ExperimentMetadata)]
    table_fields = [spec.name for spec in EXPERIMENT_FIELDS]
    assert table_fields == model_fields


def test_required_fields_are_the_agreed_mvp_set():
    assert required_field_names() == [
        "experiment_date",
        "operator",
        "sample_type",
        "pressure_kpa",
        "frequency_mhz",
        "pulse_length_cycles",
    ]


def test_numeric_fields_have_units_and_ranges():
    for spec in EXPERIMENT_FIELDS:
        if spec.kind == FieldKind.NUMBER:
            assert spec.unit, spec.name
            assert spec.minimum is not None and spec.maximum is not None, spec.name
            assert spec.minimum < spec.maximum


def test_provisional_units():
    assert get_field_spec("pressure_kpa").unit == "kPa"
    assert get_field_spec("frequency_mhz").unit == "MHz"
    assert get_field_spec("pulse_length_cycles").unit == "cycles"


def test_unknown_field_raises_key_error():
    with pytest.raises(KeyError):
        get_field_spec("temperature")


def test_searchable_numeric_fields_exist_on_the_models():
    owners = (ExperimentMetadata, CameraMetadata, Recording)
    for name in SEARCHABLE_NUMERIC_FIELDS:
        assert any(name in {f.name for f in dataclasses.fields(m)} for m in owners), name


def test_complete_experiment_has_no_issues(complete_experiment):
    assert validate_experiment(complete_experiment) == []
    assert is_complete(complete_experiment)


def test_missing_required_fields_are_warnings_not_errors(incomplete_experiment):
    issues = validate_experiment(incomplete_experiment)
    assert issues, "missing fields must be reported"
    assert all(i.code == IssueCode.MISSING_DETAILS for i in issues)
    assert all(i.severity == IssueSeverity.WARNING for i in issues)
    assert not is_complete(incomplete_experiment)
    missing = {i.detail for i in issues}
    assert "operator" not in missing and "pressure_kpa" in missing


def test_whitespace_only_text_counts_as_missing(complete_experiment):
    blank = dataclasses.replace(complete_experiment, operator="   ")
    issues = validate_experiment(blank)
    assert [i.detail for i in issues] == ["operator"]


@pytest.mark.parametrize(
    "field_name, bad_value",
    [("pressure_kpa", -1.0), ("pressure_kpa", 20_000.0), ("frequency_mhz", 0.0)],
)
def test_out_of_range_numbers_are_errors(complete_experiment, field_name, bad_value):
    bad = dataclasses.replace(complete_experiment, **{field_name: bad_value})
    issues = validate_experiment(bad)
    assert len(issues) == 1
    assert issues[0].code == IssueCode.INVALID_DETAILS
    assert issues[0].severity == IssueSeverity.ERROR
    assert get_field_spec(field_name).label in issues[0].message


def test_zero_pressure_is_allowed_for_control_runs(complete_experiment):
    assert is_complete(dataclasses.replace(complete_experiment, pressure_kpa=0.0))


def test_non_numeric_value_is_an_error(complete_experiment):
    bad = dataclasses.replace(complete_experiment, pressure_kpa="300")  # type: ignore[arg-type]
    issues = validate_experiment(bad)
    assert issues[0].code == IssueCode.INVALID_DETAILS


def test_optional_fields_may_be_empty(complete_experiment):
    assert is_complete(dataclasses.replace(complete_experiment, notes="", tags=()))
