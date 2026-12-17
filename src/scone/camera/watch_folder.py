"""F6 (optional stretch goal): simulated auto-ingest from a watched folder (UR1 demo).

Owner: Moniejan. See docs/FEATURES.md, section F6.

PCC saves .cine files into a folder; this source reports each file once its size and
modification time have stopped changing for ``settle_seconds``, and the UI queues it for import
(see ``scone/ui/auto_import.py``). It only reads the folder; it never moves or deletes files.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path


@dataclass
class _Seen:
    """What a file looked like at the last look, and since when it has looked that way."""

    size: int
    modified_ns: int
    since: float
    reported: bool = False


class WatchFolderSource:
    """A :class:`~scone.camera.source.CameraSource` backed by a folder.

    Call :meth:`list_completed_recordings` every few seconds. Each file is returned once. It is
    returned again only if it changes afterwards (e.g. a stalled copy that carries on).

    Only files directly inside the folder are seen, not those in its subfolders.

    Args:
        folder: Folder to watch.
        settle_seconds: A file counts as complete when it has not changed for this long.
        clock: Returns the current time in seconds (replaced in tests).
    """

    def __init__(
        self,
        folder: Path,
        settle_seconds: float = 5.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.folder = Path(folder)
        self.settle_seconds = settle_seconds
        self._clock = clock
        self._seen: dict[Path, _Seen] = {}

    @property
    def name(self) -> str:
        return f"Watch folder {self.folder}"

    def is_connected(self) -> bool:
        """True if the folder exists and can be listed."""
        try:
            next(self.folder.iterdir(), None)
        except OSError:
            return False
        return True

    def list_completed_recordings(self) -> list[Path]:
        """.cine files that have been stable for ``settle_seconds`` and were not returned before.

        Never raises: an unreachable folder gives an empty list (see :meth:`is_connected`), and
        what was already reported is remembered until the folder is back.
        """
        try:
            paths = sorted(p for p in self.folder.iterdir() if p.suffix.lower() == ".cine")
        except OSError:
            return []

        now = self._clock()
        completed: list[Path] = []
        for path in paths:
            try:
                if not path.is_file():
                    continue
                stat = path.stat()
            except OSError:  # deleted or locked since the folder was listed: look again later
                continue
            seen = self._seen.get(path)
            if seen is None or (seen.size, seen.modified_ns) != (stat.st_size, stat.st_mtime_ns):
                self._seen[path] = _Seen(stat.st_size, stat.st_mtime_ns, since=now)
                continue
            settled = now - seen.since >= self.settle_seconds
            if settled and not seen.reported and _can_open(path):
                seen.reported = True
                completed.append(path)

        for gone in set(self._seen) - set(paths):
            del self._seen[gone]
        return completed


def _can_open(path: Path) -> bool:
    """False while another program (e.g. PCC, still saving) keeps the file locked."""
    try:
        with path.open("rb"):
            return True
    except OSError:
        return False
