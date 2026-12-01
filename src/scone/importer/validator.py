"""F1 Import and validation: decide whether a file may be imported.

Owner: TBD. Covers US-06, US-10, NFR-02. See docs/FEATURES.md, section F1.

Implements :class:`scone.interfaces.Validator`.
"""

from __future__ import annotations

from pathlib import Path

from scone.interfaces import ChecksumLookup
from scone.models import ValidationResult
from scone.progress import CancelToken, ProgressCallback

#: File extensions SCONE accepts (lower case).
SUPPORTED_EXTENSIONS: tuple[str, ...] = (".cine",)


class CineValidator:
    """Checks a .cine file before import. Never modifies the file.

    Completeness rule (VERIFIED by stdlib header parsing of both lab sample files; exact match):

        expected_size = last_image_offset + annotation_size + biSizeImage

    where ``last_image_offset`` is the last int64 in the image-offset table that starts at
    ``OffImageOffsets`` (header byte 32, uint32) and has ``ImageCount`` entries,
    ``annotation_size`` is the uint32 stored at that offset (8 in the lab files), and
    ``biSizeImage`` comes from the BITMAPINFOHEADER at ``OffImageHeader``.
    ``cinereader.read_metadata`` already returns ``OffImageOffsets``, ``ImageCount`` and
    ``biSizeImage``.
    """

    def validate(
        self,
        path: Path,
        find_by_checksum: ChecksumLookup,
        progress: ProgressCallback | None = None,
        cancel: CancelToken | None = None,
    ) -> ValidationResult:
        """Check one file and return every problem found.

        Checks, in order (stop at the first ERROR that makes later checks meaningless):

        1. Supported format: the extension is in :data:`SUPPORTED_EXTENSIONS` and the file
           starts with the magic bytes ``b"CI"``. Otherwise issue UNSUPPORTED_FORMAT.
        2. Opens: the file exists, can be read and the header parses. Otherwise UNREADABLE.
        3. Complete: actual size == expected size from the header (exact match, see the class
           docstring). Otherwise INCOMPLETE, with a message such as "This file is incomplete:
           it is 1.2 MB shorter than its header says. It may not have finished downloading."
           Fill ``expected_size`` and ``actual_size`` in the result.
        4. Checksum: SHA-256 of the whole file, streamed in chunks
           (use ``scone.storage.integrity.sha256_file``), reporting progress and honouring
           ``cancel``. Put it in ``ValidationResult.sha256``.
        5. Duplicate: ``find_by_checksum(sha256)`` returns an existing ID -> DUPLICATE with the
           message "This recording is already in the library as <ID>."

        Args:
            path: File chosen by the user.
            find_by_checksum: Returns the ID of a stored recording with that SHA-256, or None.
            progress: Optional progress callback (bytes hashed / total bytes).
            cancel: Optional cancel token; raise OperationCancelledError if cancelled.

        Returns:
            A ValidationResult. ``result.ok`` is True only if every check passed, and then
            ``result.sha256`` is set.

        Errors:
            Must NOT raise for a bad file: every problem becomes a ValidationIssue with a
            plain-language message. Only OperationCancelledError may propagate.

        Acceptance criteria:
            valid file -> ok; wrong extension or wrong magic -> UNSUPPORTED_FORMAT;
            missing/locked/corrupt header -> UNREADABLE; truncated -> INCOMPLETE;
            already stored -> DUPLICATE naming the existing ID; the file is never modified.
        """
        raise NotImplementedError("F1: owner TBD")
