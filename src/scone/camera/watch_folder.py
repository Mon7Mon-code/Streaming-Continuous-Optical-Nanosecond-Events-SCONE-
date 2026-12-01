"""F6 (optional stretch goal): simulated auto-ingest from a watched folder (UR1 demo).

Owner: TBD -- whoever finishes their feature first. See docs/FEATURES.md, section F6.

Idea: PCC saves .cine files into a folder; this source reports each file once its size has
stopped changing for ``settle_seconds``, and the UI queues it for import. It only reads the
folder; it never moves or deletes files.
"""

from __future__ import annotations

from pathlib import Path


class WatchFolderSource:
    """A :class:`~scone.camera.source.CameraSource` backed by a folder.

    Args:
        folder: Folder to watch.
        settle_seconds: A file counts as complete when its size has not changed for this long.
    """

    def __init__(self, folder: Path, settle_seconds: float = 5.0) -> None:
        self.folder = folder
        self.settle_seconds = settle_seconds

    @property
    def name(self) -> str:
        return f"Watch folder {self.folder}"

    def is_connected(self) -> bool:
        """True if the folder exists and can be listed."""
        raise NotImplementedError("F6 (stretch): owner TBD")

    def list_completed_recordings(self) -> list[Path]:
        """.cine files in the folder whose size has been stable for ``settle_seconds``."""
        raise NotImplementedError("F6 (stretch): owner TBD")
