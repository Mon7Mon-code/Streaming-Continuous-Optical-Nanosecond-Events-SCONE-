"""F4 The library folder: verified copies plus JSON sidecars.

Owner: Josh Leong. Covers US-07, US-09, NFR-01, NFR-02, NFR-06. See docs/FEATURES.md,
section F4, and ``src/scone/storage/README.md`` for the overall strategy.

Implements :class:`scone.interfaces.LibraryStorage`.

Layout (relative to the library root)::

    YYYY/YYYY-MM-DD/<ID>__<original file name>.cine
    YYYY/YYYY-MM-DD/<ID>.json        (sidecar: scone.models.build_sidecar)

where the date is the UTC import date.

Library paths
-------------
The database and sidecars store each recording's location as a *library path*: relative to
the library root and always written with forward slashes, e.g.
``"2026/2026-12-01/SCN-20261201-143205-7f3a__30359.cine"``. Keeping it relative means the
whole library folder can be moved (or opened from another PC via a shared drive) without
rewriting the database. :meth:`LibraryStore.absolute_path` is the ONE place that turns a
library path back into a real location on disk, and it refuses anything outside the root.
"""

from __future__ import annotations

import os
import re
import shutil
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath

from scone.errors import InsufficientSpaceError, StorageError
from scone.models import FrameTiming, Recording, StoredFile
from scone.progress import CancelToken, ProgressCallback

#: Suffix of the temporary file written during a copy. It is renamed only after verification.
PART_SUFFIX = ".part"

#: Extra free space we insist on beyond the file itself, so the drive never fills right up
#: (a completely full drive can break other programs and the database).
SAFETY_MARGIN_BYTES = 1024**3  # 1 GB

#: One "GB" in messages. We use 1024**3 because that is what Windows Explorer calls a GB, so
#: our numbers match what the researcher sees when they check the drive themselves.
_BYTES_PER_GB = 1024**3

#: Characters Windows forbids in file names (< > : " / \ | ? *) plus invisible control
#: characters (codes 0-31). Replacing them keeps the library usable on the lab's Windows PCs.
_UNSAFE_FILENAME_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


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
        # The date folders use the UTC date, so every PC (whatever its time zone) files a
        # recording under the same day. SCONE's rule: every datetime is timezone-aware UTC;
        # a "naive" datetime (no time zone) would be silently guessed as local time, so we
        # treat it as a programming error instead.
        if imported_at_utc.tzinfo is None:
            raise ValueError("imported_at_utc must be timezone-aware (UTC)")
        day = imported_at_utc.astimezone(UTC)

        safe_name = _UNSAFE_FILENAME_CHARS.sub("_", original_filename)
        # PurePosixPath joins with "/" on every operating system, as library paths require.
        return str(PurePosixPath(f"{day:%Y}", f"{day:%Y-%m-%d}", f"{recording_id}__{safe_name}"))

    def ensure_free_space(self, required_bytes: int) -> None:
        """Check that the library drive has room for a file of ``required_bytes``.

        Use ``shutil.disk_usage`` on the root (or its nearest existing parent). Keep a safety
        margin (e.g. 1 GB).

        Errors:
            InsufficientSpaceError with a message such as
            "The library drive is full: 12.0 GB needed, 3.1 GB free."
        """
        if required_bytes < 0:
            raise ValueError(f"required_bytes must not be negative, got {required_bytes}")

        # The library folder may not exist yet (it is created on the first store), so ask
        # about the closest folder that does exist: it is on the same drive.
        folder = _nearest_existing_folder(self.root)
        try:
            free = shutil.disk_usage(folder).free
        except OSError as error:
            raise StorageError(
                "SCONE could not check the free space in the library folder. "
                "Check that the library drive is connected.",
                detail=f"disk_usage({folder}): {error}",
            ) from error

        needed = required_bytes + SAFETY_MARGIN_BYTES
        if needed > free:
            raise InsufficientSpaceError(
                f"The library drive is full: {_gb(needed)} needed "
                f"(including a {_gb(SAFETY_MARGIN_BYTES)} safety margin), {_gb(free)} free. "
                "Free up space or choose another library folder, then try again.",
                detail=f"root={self.root} required={required_bytes} free={free}",
            )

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
        # Why this matters: library paths come from the database and sidecar files. If one
        # were corrupted or edited to "../../somewhere", we must not read, export or write a
        # file outside the library.
        refused = StorageError(
            "That recording's location is not inside the library folder, so SCONE will not "
            "open it. The library database may be damaged.",
            detail=f"library_path={library_path!r} root={self.root}",
        )
        parts = PurePosixPath(library_path).parts
        # Reject: empty paths, absolute paths ("/etc/x"), Windows drives ("C:/x") and
        # backslashes (library paths always use "/"; on Windows "\" would act as a separator
        # and could sneak a ".." past us).
        if (
            not parts
            or PurePosixPath(library_path).is_absolute()
            or "\\" in library_path
            or ":" in parts[0]
        ):
            raise refused

        root = Path(os.path.abspath(self.root))
        # abspath tidies the path, resolving any ".." segments in the text.
        candidate = Path(os.path.abspath(root.joinpath(*parts)))
        # Final check: after resolving symbolic links too, is it still under the root (and
        # not the root itself)?
        real_root = root.resolve()
        real_candidate = candidate.resolve()
        if real_candidate == real_root or not real_candidate.is_relative_to(real_root):
            raise refused
        return candidate


# --------------------------------------------------------------------------------------
# Small helpers
# --------------------------------------------------------------------------------------


def _nearest_existing_folder(path: Path) -> Path:
    """Walk up from ``path`` until we reach a folder that exists (at worst the drive root)."""
    current = Path(os.path.abspath(path))
    while not current.exists() and current.parent != current:
        current = current.parent
    return current


def _gb(num_bytes: int) -> str:
    """Format a byte count for people, e.g. 12_884_901_888 -> "12.0 GB"."""
    return f"{num_bytes / _BYTES_PER_GB:.1f} GB"
