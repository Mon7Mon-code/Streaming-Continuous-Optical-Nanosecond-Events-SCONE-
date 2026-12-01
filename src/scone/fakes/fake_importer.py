"""Fakes for F1 (validator and ID factory). Owned by the F1 owner."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from pathlib import Path

from scone.interfaces import ChecksumLookup
from scone.models import IssueCode, ValidationIssue, ValidationResult
from scone.progress import CancelToken, ProgressCallback, check_cancelled, report


class FakeValidator:
    """Accepts any existing ``.cine`` file without reading its contents.

    The "checksum" is a SHA-256 of the file NAME and size, so two different files with the
    same name and size count as duplicates. Good enough for tests and UI work; the real F1
    hashes the contents.

    Args:
        issues_by_name: Force issues for particular file names, e.g.
            ``{"truncated.cine": [ValidationIssue(IssueCode.INCOMPLETE, "...")]}``.
    """

    def __init__(self, issues_by_name: dict[str, list[ValidationIssue]] | None = None) -> None:
        self.issues_by_name = issues_by_name or {}
        self.calls: list[Path] = []

    def validate(
        self,
        path: Path,
        find_by_checksum: ChecksumLookup,
        progress: ProgressCallback | None = None,
        cancel: CancelToken | None = None,
    ) -> ValidationResult:
        self.calls.append(path)
        check_cancelled(cancel)
        if path.name in self.issues_by_name:
            return ValidationResult(path=path, issues=tuple(self.issues_by_name[path.name]))
        if path.suffix.lower() != ".cine":
            issue = ValidationIssue(
                IssueCode.UNSUPPORTED_FORMAT,
                "This file type is not supported. SCONE can import Phantom .cine files only.",
            )
            return ValidationResult(path=path, issues=(issue,))
        if not path.is_file():
            issue = ValidationIssue(IssueCode.UNREADABLE, f"The file {path.name} does not exist.")
            return ValidationResult(path=path, issues=(issue,))

        size = path.stat().st_size
        report(progress, size, size, f"Checking {path.name}")
        sha256 = hashlib.sha256(f"{path.name}:{size}".encode()).hexdigest()
        existing_id = find_by_checksum(sha256)
        if existing_id is not None:
            issue = ValidationIssue(
                IssueCode.DUPLICATE, f"This recording is already in the library as {existing_id}."
            )
            return ValidationResult(path=path, issues=(issue,), sha256=sha256, actual_size=size)
        return ValidationResult(path=path, sha256=sha256, expected_size=size, actual_size=size)


class SequentialIdFactory:
    """Makes predictable IDs ``SCN-<UTC date>-<UTC time>-0001``, ``...-0002``, ..."""

    def __init__(self) -> None:
        self.counter = 0

    def __call__(self, now_utc: datetime) -> str:
        self.counter += 1
        stamp = now_utc.astimezone(UTC).strftime("%Y%m%d-%H%M%S")
        return f"SCN-{stamp}-{self.counter:04x}"
