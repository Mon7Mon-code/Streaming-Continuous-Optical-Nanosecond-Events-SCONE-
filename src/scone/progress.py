"""Progress reporting and cancellation for long operations (hashing, copying, exporting).

FROZEN after the skeleton commit.

Long-running functions take two optional arguments::

    def do_work(..., progress: ProgressCallback | None = None, cancel: CancelToken | None = None)

They call ``report(progress, done, total, message)`` now and then, and
``check_cancelled(cancel)`` between chunks. The UI passes real objects; tests may pass None.
"""

from __future__ import annotations

import threading
from collections.abc import Callable

from scone.errors import OperationCancelledError

#: ``progress(done, total, message)``. ``done`` and ``total`` are in any unit (usually bytes);
#: ``total`` may be 0 if unknown. ``message`` says what is happening, e.g. "Copying 30359.cine".
ProgressCallback = Callable[[int, int, str], None]


class CancelToken:
    """A flag the UI sets to ask a background operation to stop. Safe to use across threads."""

    def __init__(self) -> None:
        self._event = threading.Event()

    def cancel(self) -> None:
        """Ask the operation to stop at the next convenient point."""
        self._event.set()

    @property
    def is_cancelled(self) -> bool:
        return self._event.is_set()


def report(progress: ProgressCallback | None, done: int, total: int, message: str) -> None:
    """Call ``progress`` if one was given; do nothing otherwise."""
    if progress is not None:
        progress(done, total, message)


def check_cancelled(cancel: CancelToken | None) -> None:
    """Raise :class:`~scone.errors.OperationCancelledError` if the user cancelled."""
    if cancel is not None and cancel.is_cancelled:
        raise OperationCancelledError()
