"""Import pipeline: validate -> extract -> store (verified) -> sidecar -> catalogue.

FROZEN after the skeleton commit (shared orchestration). Features plug in through the
Protocols in ``scone.interfaces``; nothing here knows about .cine bytes, SQL or Qt.

Import happens in two steps so the UI can show camera settings before the user types the
experiment details:

1. :meth:`ImportService.prepare` checks a file and reads its camera settings. It writes nothing.
2. :meth:`ImportService.commit` stores the file and its record, given the experiment details.

Guarantees (US-10, NFR-02):

* A failure is never reported as success, and every failure has a plain-language message.
* If a check fails, nothing is saved.
* If something fails AFTER the file was copied (sidecar or database), the copy is kept,
  its sidecar is marked FAILED where possible, and ``ImportOutcome.recovery_path`` says where
  it is.
* The source file is never modified (only F1 and F4 read it, read-only).
* ``prepare``, ``commit`` and ``commit_queue`` never raise: unexpected errors are logged and
  reported as an UNEXPECTED issue, so the app never crashes.
"""

from __future__ import annotations

import dataclasses
import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from scone.errors import (
    CatalogueError,
    DuplicateRecordingError,
    InsufficientSpaceError,
    IntegrityError,
    OperationCancelledError,
    SconeError,
)
from scone.fields import validate_experiment
from scone.interfaces import Catalogue, IdFactory, LibraryStorage, MetadataExtractor, Validator
from scone.models import (
    CameraMetadata,
    ExperimentMetadata,
    FrameTiming,
    IssueCode,
    IssueSeverity,
    Recording,
    RecordingStatus,
    StoredFile,
    ValidationIssue,
    ValidationResult,
)
from scone.progress import CancelToken, ProgressCallback, check_cancelled, report

logger = logging.getLogger(__name__)

#: Returns the current time. Tests pass a fixed clock.
Clock = Callable[[], datetime]


def utc_now() -> datetime:
    """The current time, timezone-aware, in UTC."""
    return datetime.now(UTC)


@dataclass(frozen=True)
class ImportPreview:
    """Result of :meth:`ImportService.prepare` for one file.

    Attributes:
        path: The file the user chose.
        validation: F1's verdict (includes the SHA-256 when the file is valid).
        camera: Camera settings read by F2, or None if the file failed a check.
        frame_timing: Per-frame times for the sidecar, or None.
        issues: Every issue from validation and extraction, in order.
    """

    path: Path
    validation: ValidationResult
    camera: CameraMetadata | None = None
    frame_timing: FrameTiming | None = None
    issues: tuple[ValidationIssue, ...] = ()

    @property
    def can_import(self) -> bool:
        """True if the file passed every check and its camera settings were read."""
        no_errors = not any(i.severity == IssueSeverity.ERROR for i in self.issues)
        return no_errors and self.camera is not None and self.validation.sha256 is not None


@dataclass(frozen=True)
class ImportOutcome:
    """Result of importing one file. Show ``message`` to the user.

    Attributes:
        source_path: The file that was imported (or not).
        success: True only if the file was copied, verified, described and catalogued.
        message: One plain-language sentence for the status bar / results list.
        recording: The stored recording when ``success`` is True.
        issues: Every issue (errors and warnings) found on the way.
        recovery_path: When the copy succeeded but a later step failed, where the copy is.
    """

    source_path: Path
    success: bool
    message: str
    recording: Recording | None = None
    issues: tuple[ValidationIssue, ...] = ()
    recovery_path: Path | None = None


def _issue_from_error(error: SconeError) -> ValidationIssue:
    """Turn an expected error into an ERROR issue with the right code."""
    code = IssueCode.STORAGE
    if isinstance(error, OperationCancelledError):
        code = IssueCode.CANCELLED
    elif isinstance(error, DuplicateRecordingError):
        code = IssueCode.DUPLICATE
    elif isinstance(error, CatalogueError):
        code = IssueCode.CATALOGUE
    elif isinstance(error, InsufficientSpaceError):
        code = IssueCode.NO_SPACE
    elif isinstance(error, IntegrityError):
        code = IssueCode.INTEGRITY
    return ValidationIssue(code=code, message=error.user_message, detail=error.detail)


def _unexpected_issue(what: str, error: Exception) -> ValidationIssue:
    if isinstance(error, NotImplementedError):  # skeleton stage: a feature has not landed yet
        return ValidationIssue(
            code=IssueCode.UNEXPECTED,
            message=f"This step is not implemented yet ({error}). Nothing was saved.",
            detail=f"while {what}",
        )
    logger.exception("Unexpected error while %s", what)
    return ValidationIssue(
        code=IssueCode.UNEXPECTED,
        message=f"An unexpected error happened while {what}. Nothing was marked as saved.",
        detail=f"{type(error).__name__}: {error}",
    )


class ImportService:
    """Runs the import pipeline against the feature interfaces.

    Args:
        validator: F1.
        extractor: F2.
        storage: F4 library store.
        catalogue: F3.
        id_factory: Makes a recording ID from a UTC datetime (F1 ``new_recording_id``).
        clock: Returns the current UTC time (injected so tests are repeatable).
    """

    def __init__(
        self,
        validator: Validator,
        extractor: MetadataExtractor,
        storage: LibraryStorage,
        catalogue: Catalogue,
        id_factory: IdFactory,
        clock: Clock = utc_now,
    ) -> None:
        self.validator = validator
        self.extractor = extractor
        self.storage = storage
        self.catalogue = catalogue
        self.id_factory = id_factory
        self.clock = clock

    # ----------------------------------------------------------------------------------
    # Step 1: check and read camera settings (writes nothing)
    # ----------------------------------------------------------------------------------

    def _existing_id_for(self, sha256: str) -> str | None:
        existing = self.catalogue.find_by_checksum(sha256)
        return existing.recording_id if existing is not None else None

    def prepare(
        self,
        path: Path,
        progress: ProgressCallback | None = None,
        cancel: CancelToken | None = None,
    ) -> ImportPreview:
        """Check a file and read its camera settings. Nothing is written anywhere.

        Never raises (cancellation and errors become issues in the preview).
        """
        path = Path(path)
        report(progress, 0, 0, f"Checking {path.name}")
        try:
            validation = self.validator.validate(path, self._existing_id_for, progress, cancel)
        except SconeError as error:
            validation = ValidationResult(path=path, issues=(_issue_from_error(error),))
        except Exception as error:  # a bug in F1 must not crash the app
            validation = ValidationResult(
                path=path, issues=(_unexpected_issue(f"checking {path.name}", error),)
            )

        issues = list(validation.issues)
        if not validation.ok:
            return ImportPreview(path=path, validation=validation, issues=tuple(issues))

        camera: CameraMetadata | None = None
        try:
            check_cancelled(cancel)
            report(progress, 0, 0, f"Reading camera settings from {path.name}")
            camera = self.extractor.extract(path)
        except OperationCancelledError as error:
            issues.append(_issue_from_error(error))
        except SconeError as error:
            issues.append(
                ValidationIssue(IssueCode.METADATA_ERROR, error.user_message, detail=error.detail)
            )
        except Exception as error:
            issues.append(_unexpected_issue(f"reading camera settings from {path.name}", error))

        frame_timing: FrameTiming | None = None
        if camera is not None:
            frame_timing, timing_issue = self._read_frame_timing(path)
            if timing_issue is not None:
                issues.append(timing_issue)

        return ImportPreview(
            path=path,
            validation=validation,
            camera=camera,
            frame_timing=frame_timing,
            issues=tuple(issues),
        )

    def _read_frame_timing(self, path: Path) -> tuple[FrameTiming | None, ValidationIssue | None]:
        """Per-frame times are nice to have: any failure is only a WARNING."""
        try:
            return self.extractor.extract_frame_timing(path), None
        except Exception as error:  # optional data, never blocks an import
            logger.warning("Frame timestamps unavailable for %s: %s", path, error)
            return None, ValidationIssue(
                code=IssueCode.TIMESTAMPS_UNAVAILABLE,
                message="Per-frame timestamps could not be read; the recording is still saved.",
                severity=IssueSeverity.WARNING,
                detail=f"{type(error).__name__}: {error}",
            )

    # ----------------------------------------------------------------------------------
    # Step 2: store and catalogue
    # ----------------------------------------------------------------------------------

    def commit(
        self,
        preview: ImportPreview,
        experiment: ExperimentMetadata,
        progress: ProgressCallback | None = None,
        cancel: CancelToken | None = None,
    ) -> ImportOutcome:
        """Store a prepared file with its experiment details. Never raises.

        Missing required details are allowed (status DETAILS_INCOMPLETE); invalid values
        (e.g. out of range) are not, and nothing is saved.
        """
        path = preview.path
        issues = list(preview.issues)

        def failure(message: str, recovery_path: Path | None = None) -> ImportOutcome:
            return ImportOutcome(
                source_path=path,
                success=False,
                message=message,
                issues=tuple(issues),
                recovery_path=recovery_path,
            )

        # 1. Nothing is saved if the file failed its checks.
        if not preview.can_import:
            first_error = next(
                (i for i in issues if i.severity == IssueSeverity.ERROR),
                None,
            )
            reason = first_error.message if first_error else "The file has not been checked."
            return failure(f"{path.name} was not imported. {reason}")

        # 2. Nothing is saved if the experiment details contain invalid values.
        detail_issues = validate_experiment(experiment)
        issues.extend(detail_issues)
        invalid = [i for i in detail_issues if i.severity == IssueSeverity.ERROR]
        if invalid:
            return failure(f"{path.name} was not imported. {invalid[0].message}")
        status = RecordingStatus.DETAILS_INCOMPLETE if detail_issues else RecordingStatus.STORED

        sha256 = preview.validation.sha256
        camera = preview.camera
        if sha256 is None or camera is None:  # cannot happen when can_import is True
            return failure(f"{path.name} was not imported: it has not been fully checked.")

        # 3. Copy into the library (verified). Any failure here means nothing was stored.
        try:
            check_cancelled(cancel)
            # Re-check duplicates: the same file may have been imported since prepare()
            # (for example twice in one queue).
            existing_id = self._existing_id_for(sha256)
            if existing_id is not None:
                raise DuplicateRecordingError(existing_id)
            imported_at = self.clock()
            recording_id = self.id_factory(imported_at)
            size = preview.validation.actual_size
            if size is None:
                size = path.stat().st_size
            self.storage.ensure_free_space(size)
            report(progress, 0, size, f"Copying {path.name} into the library")
            stored: StoredFile = self.storage.store(
                path, recording_id, imported_at, sha256, progress, cancel
            )
        except SconeError as error:
            issues.append(_issue_from_error(error))
            return failure(f"{path.name} was not imported. {error.user_message}")
        except Exception as error:
            issues.append(_unexpected_issue(f"copying {path.name}", error))
            return failure(f"{path.name} was not imported because of an unexpected error.")

        recording = Recording(
            recording_id=recording_id,
            original_filename=path.name,
            source_path=str(path.resolve()),
            library_path=stored.library_path,
            file_size_bytes=stored.size_bytes,
            sha256=stored.sha256,
            imported_at_utc=imported_at,
            updated_at_utc=imported_at,
            status=status,
            camera=camera,
            experiment=experiment,
        )

        # 4. Sidecar, then catalogue. The copy exists now, so failures keep recovery info.
        try:
            report(progress, size, size, f"Saving details for {recording_id}")
            self.storage.write_sidecar(recording, preview.frame_timing)
            self.catalogue.add(recording)
        except Exception as error:  # includes SconeError
            if isinstance(error, SconeError):
                # By error type: F4's sidecar -> STORAGE, F3's catalogue -> CATALOGUE/DUPLICATE.
                issues.append(_issue_from_error(error))
            else:
                issues.append(_unexpected_issue(f"saving the record for {path.name}", error))
            recovery_path = self._mark_failed(recording, preview.frame_timing)
            return failure(
                f"{path.name} was copied to the library but its record could not be saved, "
                f"so the import is NOT complete. The copy is kept at {recovery_path} "
                "for recovery.",
                recovery_path=recovery_path,
            )

        if status == RecordingStatus.DETAILS_INCOMPLETE:
            message = (
                f"{path.name} imported as {recording_id}, but some experiment details are "
                "missing. Please complete them in the Library tab."
            )
        else:
            message = f"{path.name} imported as {recording_id}."
        report(progress, size, size, message)
        return ImportOutcome(
            source_path=path,
            success=True,
            message=message,
            recording=recording,
            issues=tuple(issues),
        )

    def _mark_failed(self, recording: Recording, frame_timing: FrameTiming | None) -> Path | None:
        """Best effort: rewrite the sidecar with status FAILED and return the copy's path."""
        recovery_path: Path | None = None
        try:
            recovery_path = self.storage.absolute_path(recording.library_path)
            failed = dataclasses.replace(recording, status=RecordingStatus.FAILED)
            self.storage.write_sidecar(failed, frame_timing)
        except Exception:  # we are already reporting a failure
            logger.exception("Could not mark %s as failed", recording.recording_id)
        return recovery_path

    # ----------------------------------------------------------------------------------
    # Queue of several files (decision Q34)
    # ----------------------------------------------------------------------------------

    def commit_queue(
        self,
        items: Sequence[tuple[ImportPreview, ExperimentMetadata]],
        progress: ProgressCallback | None = None,
        cancel: CancelToken | None = None,
    ) -> list[ImportOutcome]:
        """Commit several prepared files in order. One failure does not stop the others.

        If the user cancels, the file in progress and every file after it get a
        "cancelled" outcome; files already finished stay imported.

        Returns:
            One outcome per item, in the same order.
        """
        outcomes: list[ImportOutcome] = []
        total = len(items)
        for index, (preview, experiment) in enumerate(items, start=1):
            if cancel is not None and cancel.is_cancelled:
                outcomes.append(
                    ImportOutcome(
                        source_path=preview.path,
                        success=False,
                        message=f"{preview.path.name} was not imported: the queue was cancelled.",
                        issues=(_issue_from_error(OperationCancelledError()),),
                    )
                )
                continue

            def file_progress(done: int, file_total: int, message: str, _i: int = index) -> None:
                report(progress, done, file_total, f"File {_i} of {total}: {message}")

            outcomes.append(self.commit(preview, experiment, file_progress, cancel))
        return outcomes

    def import_file(
        self,
        path: Path,
        experiment: ExperimentMetadata,
        progress: ProgressCallback | None = None,
        cancel: CancelToken | None = None,
    ) -> ImportOutcome:
        """Convenience: :meth:`prepare` then :meth:`commit` for one file."""
        return self.commit(self.prepare(path, progress, cancel), experiment, progress, cancel)
