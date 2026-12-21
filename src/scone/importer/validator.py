"""F1 Import and validation: decide whether a file may be imported.

Owner: Moniejan. Covers US-06, US-10, NFR-02. See docs/FEATURES.md, section F1.

Implements :class:`scone.interfaces.Validator`.
"""

from __future__ import annotations

import struct
from pathlib import Path
from typing import BinaryIO

from scone.errors import OperationCancelledError, UnreadableFileError
from scone.interfaces import ChecksumLookup
from scone.models import IssueCode, ValidationIssue, ValidationResult
from scone.progress import CancelToken, ProgressCallback, check_cancelled
from scone.storage.integrity import sha256_file

#: File extensions SCONE accepts (lower case).
SUPPORTED_EXTENSIONS: tuple[str, ...] = (".cine",)

#: First two bytes of every .cine file.
CINE_MAGIC = b"CI"

# CINEFILEHEADER (44 bytes, little-endian): Type "CI", HeaderSize u16, Compression u16,
# Version u16, FirstMovieImage i32, TotalImageCount u32, FirstImageNo i32, ImageCount u32,
# OffImageHeader u32, OffSetup u32, OffImageOffsets u32, TriggerTime u64.
_CINE_HEADER = struct.Struct("<2sHHHiIiIIIIQ")
# BITMAPINFOHEADER (40 bytes): biSizeImage is the u32 at byte 20.
_BI_SIZE_IMAGE = struct.Struct("<I")
_BI_SIZE_IMAGE_OFFSET = 20
_IMAGE_OFFSET = struct.Struct("<q")
_ANNOTATION_SIZE = struct.Struct("<I")


class _CorruptHeaderError(Exception):
    """Internal: the header cannot be parsed. Becomes an UNREADABLE issue."""


class CineValidator:
    """Checks a .cine file before import. Never modifies the file (opened read-only).

    Completeness rule (VERIFIED by stdlib header parsing of both lab sample files; exact match):

        expected_size = last_image_offset + annotation_size + biSizeImage

    where ``last_image_offset`` is the last int64 in the image-offset table that starts at
    ``OffImageOffsets`` (header byte 32, uint32) and has ``ImageCount`` entries,
    ``annotation_size`` is the uint32 stored at that offset (8 in the lab files), and
    ``biSizeImage`` comes from the BITMAPINFOHEADER at ``OffImageHeader``.

    The header is parsed with stdlib ``struct`` rather than ``cinereader.read_metadata``: it
    reads only a few bytes and works on files whose setup block is damaged. The field order and
    types match cinereader 1.4.3's own parser (VERIFIED by reading its source), as does the
    frame layout (annotation size u32, then frame data at ``offset + annotation_size``).

    UNVERIFIED:
        * Compressed files (``Compression != 0``): ``biSizeImage`` may not be the stored frame
          size, so such a file may be reported INCOMPLETE. Both lab files are uncompressed.
        * Annotation sizes other than 8 (the only value seen in lab files).
    """

    def validate(
        self,
        path: Path,
        find_by_checksum: ChecksumLookup,
        progress: ProgressCallback | None = None,
        cancel: CancelToken | None = None,
    ) -> ValidationResult:
        """Check one file and return every problem found.

        Checks, in order, stopping at the first error:

        1. Extension is in :data:`SUPPORTED_EXTENSIONS`, else UNSUPPORTED_FORMAT.
        2. The file exists and opens (else UNREADABLE), then starts with ``b"CI"`` (else
           UNSUPPORTED_FORMAT). The file must be opened before its magic bytes can be read.
        3. Header parses, else UNREADABLE.
        4. Complete: actual size == expected size, else INCOMPLETE saying by how much. If the
           file ends before its last frame starts, the expected size is unknown (``None``).
        5. SHA-256 via ``scone.storage.integrity.sha256_file`` (streamed, with progress and
           cancel), stored in ``ValidationResult.sha256``.
        6. ``find_by_checksum(sha256)`` returns an ID -> DUPLICATE naming that ID.

        Args:
            path: File chosen by the user.
            find_by_checksum: Returns the ID of a stored recording with that SHA-256, or None.
            progress: Optional progress callback (bytes hashed / total bytes).
            cancel: Optional cancel token.

        Returns:
            A ValidationResult; ``ok`` is True only if every check passed, and then ``sha256``
            is set.

        Errors:
            Never raises for a bad file: every problem becomes a ValidationIssue with a
            plain-language message. Two errors propagate:

            * OperationCancelledError, when ``cancel`` is set.
            * Any error raised by ``find_by_checksum`` (normally F3's CatalogueError when the
              library database cannot be used). It is passed on unchanged, not caught here,
              so the caller (ImportService) can report it as a database problem.
        """
        path = Path(path)
        check_cancelled(cancel)

        # 1. Supported format (extension).
        if path.suffix.lower() not in SUPPORTED_EXTENSIONS:
            return _fail(
                path,
                IssueCode.UNSUPPORTED_FORMAT,
                f"{path.name} is not a supported file type. "
                "SCONE can import Phantom .cine files only.",
            )

        # 2. Opens, has the CI magic bytes, header parses. 3. Complete.
        try:
            actual_size = path.stat().st_size
            with path.open("rb") as handle:
                magic = handle.read(len(CINE_MAGIC))
                if magic != CINE_MAGIC:
                    return _fail(
                        path,
                        IssueCode.UNSUPPORTED_FORMAT,
                        f"{path.name} has a .cine name but is not a Phantom .cine recording.",
                        actual_size=actual_size,
                    )
                expected_size = _expected_size(handle, actual_size)
        except FileNotFoundError:
            return _fail(path, IssueCode.UNREADABLE, f"The file {path.name} could not be found.")
        except IsADirectoryError:
            return _fail(path, IssueCode.UNREADABLE, f"{path.name} is a folder, not a file.")
        except PermissionError as error:
            return _fail(
                path,
                IssueCode.UNREADABLE,
                f"{path.name} could not be opened. It may be in use by another program "
                "(for example PCC), or you may not have permission to read it.",
                detail=str(error),
            )
        except OSError as error:
            return _fail(
                path,
                IssueCode.UNREADABLE,
                f"{path.name} could not be read. The drive may be disconnected.",
                detail=str(error),
            )
        except _CorruptHeaderError as error:
            return _fail(
                path,
                IssueCode.UNREADABLE,
                f"{path.name} could not be read: its header is damaged. "
                "The file may be corrupt or only partly copied.",
                detail=str(error),
                actual_size=actual_size,
            )

        if expected_size is None:
            return _fail(
                path,
                IssueCode.INCOMPLETE,
                f"This file is incomplete: it ends before its last frame starts "
                f"({_format_bytes(actual_size)} on disk). It may not have finished downloading.",
                actual_size=actual_size,
            )
        if actual_size != expected_size:
            difference = abs(expected_size - actual_size)
            if actual_size < expected_size:
                message = (
                    f"This file is incomplete: it is {_format_bytes(difference)} shorter than "
                    "its header says. It may not have finished downloading."
                )
            else:
                message = (
                    f"This file is incomplete or damaged: it is {_format_bytes(difference)} "
                    "longer than its header says."
                )
            return _fail(
                path,
                IssueCode.INCOMPLETE,
                message,
                detail=f"expected {expected_size} bytes, found {actual_size} bytes",
                expected_size=expected_size,
                actual_size=actual_size,
            )

        # 4. Checksum (streamed; reports progress, honours cancel).
        try:
            sha256 = sha256_file(path, progress=progress, cancel=cancel)
        except OperationCancelledError:
            raise
        except (UnreadableFileError, OSError) as error:
            return _fail(
                path,
                IssueCode.UNREADABLE,
                f"{path.name} could not be read to the end. It may be in use by another "
                "program, or the drive may have been disconnected.",
                detail=str(getattr(error, "detail", None) or error),
                expected_size=expected_size,
                actual_size=actual_size,
            )

        # 5. Duplicate.
        existing_id = find_by_checksum(sha256)
        if existing_id is not None:
            return _fail(
                path,
                IssueCode.DUPLICATE,
                f"This recording is already in the library as {existing_id}.",
                sha256=sha256,
                expected_size=expected_size,
                actual_size=actual_size,
            )

        return ValidationResult(
            path=path, sha256=sha256, expected_size=expected_size, actual_size=actual_size
        )


def _expected_size(handle: BinaryIO, actual_size: int) -> int | None:
    """Return the file size the header promises, or None if the file ends before its last frame.

    Reads only the header, one offset-table entry and one annotation size; never frame data.
    """
    handle.seek(0)
    header_bytes = handle.read(_CINE_HEADER.size)
    if len(header_bytes) < _CINE_HEADER.size:
        raise _CorruptHeaderError(f"file header is {len(header_bytes)} bytes, need 44")
    (
        _magic,
        _header_size,
        _compression,
        _version,
        _first_movie_image,
        _total_image_count,
        _first_image_no,
        image_count,
        off_image_header,
        _off_setup,
        off_image_offsets,
        _trigger_time,
    ) = _CINE_HEADER.unpack(header_bytes)

    if image_count == 0:
        raise _CorruptHeaderError("ImageCount is 0: the file holds no saved frames")

    bi_size_image = _read_at(handle, off_image_header + _BI_SIZE_IMAGE_OFFSET, _BI_SIZE_IMAGE)

    last_entry = off_image_offsets + (image_count - 1) * _IMAGE_OFFSET.size
    last_offset = _read_at(handle, last_entry, _IMAGE_OFFSET)
    if last_offset <= 0:
        raise _CorruptHeaderError(f"last image offset is {last_offset}")

    if last_offset + _ANNOTATION_SIZE.size > actual_size:
        return None
    annotation_size = _read_at(handle, last_offset, _ANNOTATION_SIZE)
    if annotation_size < _ANNOTATION_SIZE.size:
        # The size field counts itself, so it is at least 4. cinereader 1.4.3 refuses 0.
        raise _CorruptHeaderError(f"annotation size of last image is {annotation_size}")
    return last_offset + annotation_size + bi_size_image


def _read_at(handle: BinaryIO, offset: int, fmt: struct.Struct) -> int:
    handle.seek(offset)
    data = handle.read(fmt.size)
    if len(data) < fmt.size:
        raise _CorruptHeaderError(f"could not read {fmt.size} bytes at offset {offset}")
    return fmt.unpack(data)[0]


def _fail(
    path: Path,
    code: IssueCode,
    message: str,
    *,
    detail: str | None = None,
    sha256: str | None = None,
    expected_size: int | None = None,
    actual_size: int | None = None,
) -> ValidationResult:
    return ValidationResult(
        path=path,
        issues=(ValidationIssue(code, message, detail=detail),),
        sha256=sha256,
        expected_size=expected_size,
        actual_size=actual_size,
    )


def _format_bytes(size: int) -> str:
    """Human-readable size in decimal units, e.g. ``1.2 MB``."""
    if size < 1000:
        return f"{size} bytes" if size != 1 else "1 byte"
    value = float(size)
    for unit in ("kB", "MB", "GB", "TB"):
        value /= 1000
        if value < 1000 or unit == "TB":
            return f"{value:.1f} {unit}"
    raise AssertionError("unreachable")
