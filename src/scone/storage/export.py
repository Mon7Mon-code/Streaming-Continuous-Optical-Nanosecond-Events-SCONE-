"""F4 Export: NEW copies of recordings and metadata for analysis and sharing (US-09, UR3).

Owner: TBD. See docs/FEATURES.md, section F4.

Implements :class:`scone.interfaces.Exporter`. Exports never modify the library.
Formats (decision Q19): the .cine file plus a JSON sidecar (readable by MATLAB ``jsondecode``
and Python ``json``) and CSV for lists of search results. No .mat files (would need scipy).
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from scone.models import Recording
from scone.progress import CancelToken, ProgressCallback
from scone.storage.library import LibraryStore


class Exporter:
    """Copies recordings out of the library.

    Args:
        store: The library the recordings live in.
    """

    def __init__(self, store: LibraryStore) -> None:
        self.store = store

    def export_recording(
        self,
        recording: Recording,
        destination_dir: Path,
        progress: ProgressCallback | None = None,
        cancel: CancelToken | None = None,
    ) -> Path:
        """Copy one recording and its metadata into ``destination_dir``.

        Creates ``<destination_dir>/<ID>__<original name>.cine`` and ``<ID>.json``. The JSON is
        ``scone.models.build_sidecar(recording, frame_timing)`` (frame timing from
        ``store.read_frame_timing``), so it includes the unique ID, checksum and library path.
        Copy in chunks with progress, verify the SHA-256 of the copy, and never overwrite an
        existing file in the destination.

        Returns:
            Path of the exported .cine copy.

        Errors:
            ExportError (plain-language), IntegrityError, OperationCancelledError. A failed or
            cancelled export removes its partial files.
        """
        raise NotImplementedError("F4: owner TBD")

    def export_csv(self, recordings: Sequence[Recording], csv_path: Path) -> Path:
        """Write one CSV row per recording: ID, library path, checksum, status, and every camera
        and experiment field (tags joined with ";"). UTF-8 with a header row; opens in Excel,
        MATLAB ``readtable`` and pandas ``read_csv``.

        Errors:
            ExportError if the file exists or cannot be written.
        """
        raise NotImplementedError("F4: owner TBD")
