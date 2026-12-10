"""Where new recordings come from. A Protocol stub only: camera control is out of MVP scope.

Future work (UR1, US-01, US-03, US-04) can implement this Protocol for a real Phantom camera
(via the Windows-only Phantom SDK) or for a watched folder (see ``watch_folder.py``).

Safety (NFR-03): this interface deliberately has NO methods that change camera state, delete
camera memory or trigger a recording. Any such method needs an explicitly approved workflow.
"""

from __future__ import annotations

from pathlib import Path
from typing import Protocol, runtime_checkable


@runtime_checkable
class CameraSource(Protocol):
    """A read-only source of completed recordings."""

    @property
    def name(self) -> str:
        """Human-readable name, e.g. "Phantom TMX 6410 (serial 30359)" or "Watch folder D:/in"."""
        ...

    def is_connected(self) -> bool:
        """True if the source is reachable right now (US-01: show connection status)."""
        ...

    def list_completed_recordings(self) -> list[Path]:
        """Files that are completely written and ready to import (US-03).

        Must never return a file that is still being written.
        """
        ...
