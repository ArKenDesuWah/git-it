"""Background QThreadPool runner with safe Python-reference retention and generation tracking."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal


class _TaskSignals(QObject):
    finished = Signal(object)
    failed = Signal(object)
    done = Signal(object)


class _FunctionTask(QRunnable):
    def __init__(self, fn: Callable[[], Any]) -> None:
        super().__init__()
        self.setAutoDelete(False)
        self._fn = fn
        self.signals = _TaskSignals()

    def run(self) -> None:
        try:
            result = self._fn()
        except Exception as exc:
            self.signals.failed.emit(exc)
        else:
            self.signals.finished.emit(result)
        finally:
            self.signals.done.emit(self)


class TaskRunner(QObject):
    """Submits blocking Git/IO tasks to QThreadPool without freezing the UI thread."""

    def __init__(self, parent: QObject | None = None, *, max_threads: int = 4) -> None:
        super().__init__(parent)
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(max(1, max_threads))
        self._active: set[_FunctionTask] = set()

    def submit(
        self,
        fn: Callable[[], Any],
        *,
        on_success: Callable[[Any], None] | None = None,
        on_error: Callable[[Exception], None] | None = None,
    ) -> None:
        """Schedule `fn` on the worker pool and invoke callbacks on the Qt UI thread."""
        task = _FunctionTask(fn)
        self._active.add(task)

        if on_success is not None:
            task.signals.finished.connect(on_success)
        if on_error is not None:
            task.signals.failed.connect(on_error)
        task.signals.done.connect(self._release)
        self._pool.start(task)

    def wait_for_done(self, timeout_ms: int = 5000) -> bool:
        """Wait for all queued tasks to finish (useful during shutdown or tests)."""
        return self._pool.waitForDone(timeout_ms)

    def _release(self, task: object) -> None:
        if isinstance(task, _FunctionTask):
            self._active.discard(task)
            task.signals.deleteLater()
