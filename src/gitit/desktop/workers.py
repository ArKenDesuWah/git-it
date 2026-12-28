"""Background QThreadPool runner with safe Python-reference retention and generation tracking."""

from __future__ import annotations

import contextlib
from collections.abc import Callable
from typing import Any

import shiboken6
from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal


class _TaskSignals(QObject):
    finished = Signal(object)
    failed = Signal(object)
    done = Signal(object)


def _safe_emit(signals: _TaskSignals, attr: str, value: Any) -> None:
    """Emit a signal from a worker thread without crashing if the QObject was already deleted."""
    if not shiboken6.isValid(signals):
        return
    with contextlib.suppress(RuntimeError):
        getattr(signals, attr).emit(value)


class _FunctionTask(QRunnable):
    def __init__(self, fn: Callable[[], Any]) -> None:
        super().__init__()
        self.setAutoDelete(False)
        self._fn = fn
        self._cancelled = False
        self.signals = _TaskSignals()

    def cancel(self) -> None:
        self._cancelled = True

    def run(self) -> None:
        if self._cancelled:
            _safe_emit(self.signals, "done", self)
            return
        try:
            result = self._fn()
        except Exception as exc:
            if not self._cancelled:
                _safe_emit(self.signals, "failed", exc)
        else:
            if not self._cancelled:
                _safe_emit(self.signals, "finished", result)
        finally:
            _safe_emit(self.signals, "done", self)


class TaskRunner(QObject):
    """Submits blocking Git/IO tasks to QThreadPool without freezing the UI thread."""

    def __init__(self, parent: QObject | None = None, *, max_threads: int = 4) -> None:
        super().__init__(parent)
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(max(1, max_threads))
        self._active: set[_FunctionTask] = set()
        self._shutting_down = False

    def submit(
        self,
        fn: Callable[[], Any],
        *,
        on_success: Callable[[Any], None] | None = None,
        on_error: Callable[[Exception], None] | None = None,
    ) -> None:
        """Schedule `fn` on the worker pool and invoke callbacks on the Qt UI thread."""
        if self._shutting_down:
            return
        task = _FunctionTask(fn)
        self._active.add(task)

        if on_success is not None:
            task.signals.finished.connect(on_success)
        if on_error is not None:
            task.signals.failed.connect(on_error)
        task.signals.done.connect(self._release)
        self._pool.start(task)

    def cancel_all(self) -> None:
        """Cancel queued/running task callbacks and drop pending queued tasks."""
        for task in list(self._active):
            task.cancel()
        self._pool.clear()

    def shutdown(self, timeout_ms: int = 2000) -> bool:
        """Stop accepting new tasks, cancel callbacks, and optionally wait for running workers."""
        self._shutting_down = True
        self.cancel_all()
        if timeout_ms > 0:
            return self._pool.waitForDone(timeout_ms)
        return True

    def wait_for_done(self, timeout_ms: int = 5000) -> bool:
        """Wait for all queued tasks to finish (useful during shutdown or tests)."""
        return self._pool.waitForDone(timeout_ms)

    def _release(self, task: object) -> None:
        if isinstance(task, _FunctionTask):
            self._active.discard(task)
            if shiboken6.isValid(task.signals):
                with contextlib.suppress(RuntimeError):
                    task.signals.deleteLater()
