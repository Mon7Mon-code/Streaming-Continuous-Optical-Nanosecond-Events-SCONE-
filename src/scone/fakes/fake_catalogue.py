"""Fake for F3 (catalogue). Owned by the F3 owner.

A dictionary instead of SQLite, with a straightforward search so the Library tab can be built
before the real catalogue exists.
"""

from __future__ import annotations

import dataclasses
import math
from datetime import datetime

from scone.errors import CatalogueError, DuplicateRecordingError, RecordNotFoundError
from scone.fields import SEARCHABLE_NUMERIC_FIELDS
from scone.models import ExperimentMetadata, Recording, RecordingStatus, SearchQuery


def _numeric_value(recording: Recording, field_name: str) -> float | None:
    for source in (recording.experiment, recording.camera, recording):
        if hasattr(source, field_name):
            return getattr(source, field_name)
    return None


def _matches(recording: Recording, query: SearchQuery) -> bool:
    exp = recording.experiment
    if query.text:
        haystack = " ".join(
            [
                recording.recording_id,
                recording.original_filename,
                exp.operator or "",
                exp.sample_type or "",
                exp.notes,
                " ".join(exp.tags),
            ]
        ).lower()
        if query.text.lower() not in haystack:
            return False
    if query.operator and (exp.operator or "").lower() != query.operator.lower():
        return False
    if query.sample_type and (exp.sample_type or "").lower() != query.sample_type.lower():
        return False
    if any(tag not in exp.tags for tag in query.tags):
        return False
    if query.date_from and (exp.experiment_date is None or exp.experiment_date < query.date_from):
        return False
    if query.date_to and (exp.experiment_date is None or exp.experiment_date > query.date_to):
        return False
    if query.status and recording.status != query.status:
        return False
    for numeric_range in query.ranges:
        if numeric_range.field not in SEARCHABLE_NUMERIC_FIELDS:
            raise ValueError(f"Cannot search on {numeric_range.field!r}")
        value = _numeric_value(recording, numeric_range.field)
        if value is None:
            return False
        if numeric_range.minimum is not None and value < numeric_range.minimum:
            return False
        if numeric_range.maximum is not None and value > numeric_range.maximum:
            return False
    return True


class FakeCatalogue:
    """In-memory catalogue.

    Args:
        fail_on_add: If True, :meth:`add` raises CatalogueError (to test recovery paths).
    """

    def __init__(self, fail_on_add: bool = False) -> None:
        self.records: dict[str, Recording] = {}
        self.fail_on_add = fail_on_add
        self.initialised = False
        self.closed = False

    def initialise(self) -> None:
        self.initialised = True

    def add(self, recording: Recording) -> None:
        if self.fail_on_add:
            raise CatalogueError(detail="fake database failure")
        existing = self.find_by_checksum(recording.sha256)
        if existing is not None:
            raise DuplicateRecordingError(existing.recording_id)
        if recording.recording_id in self.records:
            raise DuplicateRecordingError(recording.recording_id)
        self.records[recording.recording_id] = recording

    def get(self, recording_id: str) -> Recording:
        try:
            return self.records[recording_id]
        except KeyError:
            raise RecordNotFoundError(detail=recording_id) from None

    def find_by_checksum(self, sha256: str) -> Recording | None:
        for recording in self.records.values():
            if recording.sha256 == sha256:
                return recording
        return None

    def search(self, query: SearchQuery) -> list[Recording]:
        # Same rule as the real catalogue: a NaN bound is an error, not "match everything".
        for numeric_range in query.ranges:
            for bound in (numeric_range.minimum, numeric_range.maximum):
                if bound is not None and math.isnan(bound):
                    raise ValueError(f"{numeric_range.field}: a range bound cannot be NaN")
        found = [r for r in self.records.values() if _matches(r, query)]
        found.sort(key=lambda r: r.imported_at_utc, reverse=True)
        return found[: query.limit]

    def update_experiment(
        self,
        recording_id: str,
        experiment: ExperimentMetadata,
        status: RecordingStatus,
        updated_at_utc: datetime,
    ) -> Recording:
        current = self.get(recording_id)
        updated = dataclasses.replace(
            current, experiment=experiment, status=status, updated_at_utc=updated_at_utc
        )
        self.records[recording_id] = updated
        return updated

    def distinct_values(self, field_name: str) -> list[str]:
        values: set[str] = set()
        for recording in self.records.values():
            exp = recording.experiment
            if field_name == "tags":
                values.update(exp.tags)
            elif field_name in ("operator", "sample_type"):
                value = getattr(exp, field_name)
                if value:
                    values.add(value)
            else:
                raise ValueError(f"No autocomplete for {field_name!r}")
        return sorted(values)

    def close(self) -> None:
        self.closed = True
