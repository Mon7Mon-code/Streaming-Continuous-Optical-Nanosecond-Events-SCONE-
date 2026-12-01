"""F4 The library folder: verified copies plus JSON sidecars.

Owner: TBD. Covers US-07, US-09, NFR-01, NFR-02, NFR-06. See docs/FEATURES.md, section F4.

Implements :class:`scone.interfaces.LibraryStorage`.

Layout (relative to the library root)::

    YYYY/YYYY-MM-DD/<ID>__<original file name>.cine
    YYYY/YYYY-MM-DD/<ID>.json        (sidecar: scone.models.build_sidecar)

where the date is the UTC import date.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from scone.models import FrameTiming, Recording, StoredFile
from scone.progress import CancelToken, ProgressCallback

#: Suffix of the temporary file written during a copy. It is renamed only after verification.
PART_SUFFIX = ".part"


class LibraryStore:
    """The library folder on disk.

    Args:
        root: Library root folder. The constructor only stores it; create the folder lazily
            in :meth:`store`.
    """

    def __init__(self, root: Path) -> None:
        self.root = root

    def destination_for(
        self, recording_id: str, original_filename: str, imported_at_utc: datetime
    ) -> str:
        """Return the library path (relative, forward slashes) where a recording will be stored.

        Example: ``"2026/2026-12-01/SCN-20261201-143205-7f3a__30359.cine"``.
        Characters not allowed in Windows file names are replaced with "_".
        """
        raise NotImplementedError("F4: owner TBD")

    def ensure_free_space(self, required_bytes: int) -> None:
        """Check that the library drive has room for a file of ``required_bytes``.

        Use ``shutil.disk_usage`` on the root (or its nearest existing parent). Keep a safety
        margin (e.g. 1 GB).

        Errors:
            InsufficientSpaceError with a message such as
            "The library drive is full: 12.0 GB needed, 3.1 GB free."
        """
        raise NotImplementedError("F4: owner TBD")

    def store(
        self,
        source: Path,
        recording_id: str,
        imported_at_utc: datetime,
        expected_sha256: str,
        progress: ProgressCallback | None = None,
        cancel: CancelToken | None = None,
    ) -> StoredFile:
        """Copy ``source`` into the library, verified, without ever overwriting anything.

        Steps:

        1. Work out the destination with :meth:`destination_for`. If it already exists, raise
           StorageError (never overwrite).
        2. Copy in chunks to ``<destination>.part``, computing SHA-256 while copying, reporting
           progress and honouring ``cancel``.
        3. Flush and fsync, then compare the hash with ``expected_sha256``. On mismatch, delete
           the .part file and raise IntegrityError.
        4. Rename .part to the final name (fail if the target now exists).
        5. Re-hash the final copy with ``sha256_file`` and compare again (decision Q17).
           On mismatch raise IntegrityError and leave the file for inspection.

        On ANY failure or cancellation the .part file is removed and nothing is reported as
        stored. The source file is opened read-only and never modified or deleted.

        Returns:
            StoredFile(library_path, sha256, size_bytes).

        Errors:
            StorageError, IntegrityError, InsufficientSpaceError, OperationCancelledError.
        """
        raise NotImplementedError("F4: owner TBD")

    def write_sidecar(self, recording: Recording, frame_timing: FrameTiming | None = None) -> Path:
        """Write (or replace) ``<ID>.json`` next to the stored file.

        Content: ``scone.models.build_sidecar(recording, frame_timing)`` as indented UTF-8 JSON.
        Write to a temporary file and ``os.replace`` it so a crash never leaves half a sidecar.
        Replacing the sidecar (after an edit) is allowed; replacing a recording is not.

        Returns:
            Absolute path of the sidecar.

        Errors:
            StorageError.
        """
        raise NotImplementedError("F4: owner TBD")

    def read_frame_timing(self, recording: Recording) -> FrameTiming | None:
        """Return the frame timing saved in the recording's sidecar, or None if there is none.

        Errors:
            StorageError if the sidecar exists but cannot be read.
        """
        raise NotImplementedError("F4: owner TBD")

    def absolute_path(self, library_path: str) -> Path:
        """Turn a library path (relative) into an absolute path under the root.

        Errors:
            StorageError if the path would point outside the library root (e.g. "../x").
        """
        raise NotImplementedError("F4: owner TBD")
