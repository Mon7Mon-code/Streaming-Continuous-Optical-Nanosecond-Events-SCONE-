"""Run slow work (hashing, copying, searching) off the UI thread so the window never freezes.

FROZEN after the skeleton commit.

Usage from a tab (F5)::

    self.workers.start(
        lambda progress, cancel: self.import_service.prepare(path, progress, cancel),
        on_finished=self._show_preview,         # receives the function's return value
        on_failed=self._show_error,             # receives a plain-language message
        on_progress=self._update_progress_bar,  # receives (done, total, message)
    )

The function runs on a QThreadPool thread. It receives a ``progress`` callback and a
``CancelToken``; the callbacks run back on the UI thread, so they may update widgets.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal

from scone.errors import OperationCancelledError, SconeError
from scone.progress import CancelToken, ProgressCallback

logger = logging.getLogger(__name__)

#: The work to run: ``fn(progress, cancel) -> result``.
WorkFunction = Callable[[ProgressCallback, CancelToken], Any]


class WorkerSignals(QObject):
    """Signals a Worker emits. They are delivered on the UI thread."""

    progress = Signal(int, int, str)  # done, total, message
    finished = Signal(object)  # the function's return value
    failed = Signal(str)  # plain-language error message
    cancelled = Signal()


class Worker(QRunnable):
    """Runs one :data:`WorkFunction` on a thread-pool thread.

    Exactly one of ``finished``, ``failed`` or ``cancelled`` is emitted at the end.
    """

    def __init__(self, fn: WorkFunction) -> None:
        super().__init__()
        self.fn = fn
        self.signals = WorkerSignals()
        self.cancel_token = CancelToken()

    def cancel(self) -> None:
        """Ask the work to stop (it stops at its next ``check_cancelled``)."""
        self.cancel_token.cancel()

    def _emit_progress(self, done: int, total: int, message: str) -> None:
        self.signals.progress.emit(int(done), int(total), message)

    def run(self) -> None:
        try:
            result = self.fn(self._emit_progress, self.cancel_token)
        except OperationCancelledError:
            self.signals.cancelled.emit()
            return
        except SconeError as error:
            logger.warning("Operation failed: %s (%s)", error.user_message, error.detail)
            self.signals.failed.emit(error.user_message)
            return
        except NotImplementedError as error:
            self.signals.failed.emit(f"This feature is not implemented yet ({error}).")
            return
        except Exception as error:  # a bug must not crash the app
            logger.exception("Unexpected error in background work")
            self.signals.failed.emit(f"Unexpected error: {type(error).__name__}: {error}")
            return
        if self.cancel_token.is_cancelled:
            self.signals.cancelled.emit()
        else:
            self.signals.finished.emit(result)


class WorkerRunner:
    """Starts Workers on a thread pool and keeps them alive until they finish.

    Args:
        pool: Thread pool to use (default: the global pool).
    """

    def __init__(self, pool: QThreadPool | None = None) -> None:
        self.pool = pool or QThreadPool.globalInstance()
        self._running: set[Worker] = set()

    def start(
        self,
        fn: WorkFunction,
        on_finished: Callable[[Any], None] | None = None,
        on_failed: Callable[[str], None] | None = None,
        on_progress: Callable[[int, int, str], None] | None = None,
        on_cancelled: Callable[[], None] | None = None,
    ) -> Worker:
        """Connect the callbacks, then start ``fn`` in the background. Returns the Worker
        (call ``worker.cancel()`` to stop it)."""
        worker = Worker(fn)
        worker.setAutoDelete(False)
        if on_progress is not None:
            worker.signals.progress.connect(on_progress)
        if on_finished is not None:
            worker.signals.finished.connect(on_finished)
        if on_failed is not None:
            worker.signals.failed.connect(on_failed)
        if on_cancelled is not None:
            worker.signals.cancelled.connect(on_cancelled)
        for signal in (worker.signals.finished, worker.signals.failed, worker.signals.cancelled):
            signal.connect(lambda *_args, w=worker: self._running.discard(w))
        self._running.add(worker)
        self.pool.start(worker)
        return worker

    @property
    def active_count(self) -> int:
        """Workers started and not yet finished."""
        return len(self._running)

    def wait_for_done(self, timeout_ms: int = 30_000) -> bool:
        """Block until all pool threads finish (used on exit and in tests)."""
        return self.pool.waitForDone(timeout_ms)
