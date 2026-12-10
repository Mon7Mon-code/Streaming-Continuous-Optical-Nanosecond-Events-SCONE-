"""F4 Chunked SHA-256 checksums (NFR-01, NFR-06).

Owner: TBD. See docs/FEATURES.md, section F4. F1 also calls :func:`sha256_file`.
"""

from __future__ import annotations

from pathlib import Path

from scone.progress import CancelToken, ProgressCallback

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
    raise NotImplementedError("F4: owner TBD")
