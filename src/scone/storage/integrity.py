"""F4 Chunked SHA-256 checksums (NFR-01, NFR-06).

Owner: Josh Leong. See docs/FEATURES.md, section F4, and ``src/scone/storage/README.md``.
F1 also calls :func:`sha256_file`.

How it works
------------
A SHA-256 is a 64-character "fingerprint" of every byte in a file. Change one byte and the
fingerprint changes completely, so two files with the same SHA-256 are, in practice, identical.
SCONE uses it to spot duplicate imports (F1) and to prove a copy is perfect (F4).

Recordings can be over 100 GB, far more than fits in memory, so we never read a whole file.
Instead we read a fixed-size chunk, feed it to ``hashlib``'s running SHA-256, throw the chunk
away and read the next one. Memory use is therefore one chunk (8 MiB), whatever the file size.

Between chunks we:

* check the :class:`~scone.progress.CancelToken`, so the user's Cancel button works quickly;
* call the progress callback, so the UI can show a progress bar instead of looking frozen.

This module also holds :func:`copy_with_sha256`, which does the same chunked read but also
writes each chunk to a new file. One pass over the data gives both the copy and its
fingerprint. :mod:`scone.storage.library` (store) and :mod:`scone.storage.export` use it.
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path

from scone.errors import UnreadableFileError
from scone.progress import CancelToken, ProgressCallback, check_cancelled, report

#: Read files in 8 MiB chunks: never load a whole recording into memory.
CHUNK_SIZE_BYTES = 8 * 1024 * 1024


def sha256_file(
    path: Path,
    chunk_size: int = CHUNK_SIZE_BYTES,
    progress: ProgressCallback | None = None,
    cancel: CancelToken | None = None,
) -> str:
    """Return the lower-case hex SHA-256 of a file, reading it in chunks.

    Calls ``progress(bytes_done, total_bytes, "Checking <name>")`` after each chunk and
    ``check_cancelled(cancel)`` before each chunk.

    Errors:
        UnreadableFileError if the file cannot be read; OperationCancelledError if cancelled.

    Acceptance criteria:
        matches ``hashlib.sha256(data).hexdigest()``; memory use does not grow with file size;
        the file is opened read-only.
    """
    _require_positive(chunk_size)
    path = Path(path)
    message = f"Checking {path.name}"
    hasher = hashlib.sha256()
    done = 0

    try:
        # "rb" = read-only, binary. We can never modify the file through this handle.
        with path.open("rb") as source:
            # Ask the open file for its size (rather than path.stat()) so the total matches
            # exactly the file we are reading.
            total = os.fstat(source.fileno()).st_size
            while True:
                # Check BEFORE each read: if the user cancelled, stop without more disk work.
                check_cancelled(cancel)
                chunk = source.read(chunk_size)
                if not chunk:  # empty bytes = end of file
                    break
                hasher.update(chunk)  # fold this chunk into the running fingerprint
                done += len(chunk)
                report(progress, done, total, message)
    except OSError as error:
        # Missing file, no permission, file locked by PCC, disk error part-way through, ...
        raise UnreadableFileError(detail=f"{path}: {error}") from error

    if done == 0:
        # An empty file never enters the loop body, so tell the UI we finished anyway.
        report(progress, 0, 0, message)
    return hasher.hexdigest()


def copy_with_sha256(
    source_path: Path,
    destination_path: Path,
    chunk_size: int = CHUNK_SIZE_BYTES,
    progress: ProgressCallback | None = None,
    cancel: CancelToken | None = None,
    message: str | None = None,
) -> tuple[str, int]:
    """Copy a file in chunks and compute the SHA-256 of what was written, in one pass.

    Internal to F4: used by ``LibraryStore.store`` and ``Exporter.export_recording``.

    Guarantees:

    * The source is opened read-only and never modified.
    * The destination must NOT already exist (opened with mode ``"xb"``), so this function can
      never overwrite anything, even if another program creates the file at the same moment.
    * Data is flushed and ``fsync``-ed before returning, so it is really on disk, not just in
      the operating system's memory, when the caller verifies it.
    * On ANY failure or cancellation the partial destination file is deleted before the error
      is raised. Callers never see half a copy.

    Args:
        source_path: File to copy.
        destination_path: New file to create. Its folder must already exist.
        chunk_size: Bytes per read.
        progress: Called with ``(bytes_done, total_bytes, message)`` after each chunk.
        cancel: Checked before each chunk.
        message: Progress text; defaults to ``"Copying <source name>"``.

    Returns:
        ``(sha256_hex, bytes_copied)``.

    Errors:
        UnreadableFileError if the SOURCE cannot be read; OperationCancelledError if cancelled.
        Problems with the DESTINATION (already exists, disk full, no permission) are raised as
        the original ``OSError`` (e.g. ``FileExistsError``), so the caller can turn them into
        the right plain-language error (StorageError for the library, ExportError for exports).
    """
    _require_positive(chunk_size)
    source_path = Path(source_path)
    destination_path = Path(destination_path)
    message = message or f"Copying {source_path.name}"
    hasher = hashlib.sha256()
    done = 0

    # Open the source first: if it is missing we fail before creating anything.
    try:
        source = source_path.open("rb")
    except OSError as error:
        raise UnreadableFileError(detail=f"{source_path}: {error}") from error

    with source:
        total = os.fstat(source.fileno()).st_size
        # "xb" = create a NEW file for binary writing; raises FileExistsError if it exists.
        # Nothing has been created yet if this line fails, so there is nothing to clean up.
        destination = destination_path.open("xb")
        try:
            with destination:
                while True:
                    check_cancelled(cancel)
                    try:
                        chunk = source.read(chunk_size)
                    except OSError as error:
                        raise UnreadableFileError(detail=f"{source_path}: {error}") from error
                    if not chunk:
                        break
                    destination.write(chunk)  # may raise OSError (e.g. disk full)
                    hasher.update(chunk)
                    done += len(chunk)
                    report(progress, done, total, message)
                # Push Python's buffer to the OS, then ask the OS to write it to the disk.
                destination.flush()
                os.fsync(destination.fileno())
        except BaseException:
            # BaseException (not just Exception) so even Ctrl+C or a thread shutdown removes
            # the partial file. We created it with "xb", so it is ours to delete.
            destination_path.unlink(missing_ok=True)
            raise

    if done == 0:
        report(progress, 0, 0, message)
    return hasher.hexdigest(), done


def _require_positive(chunk_size: int) -> None:
    """Reject a zero/negative chunk size: ``read(0)`` would loop forever, ``read(-1)`` would
    load the whole file into memory. This is a programming error, not a user error."""
    if chunk_size <= 0:
        raise ValueError(f"chunk_size must be positive, got {chunk_size}")
