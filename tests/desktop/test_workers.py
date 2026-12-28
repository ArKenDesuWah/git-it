"""Regression tests for TaskRunner safe signal emission and shutdown cancellation."""

from __future__ import annotations

import threading
from typing import Any

import shiboken6

from gitit.desktop.workers import TaskRunner, _FunctionTask


def test_function_task_ignores_deleted_signals_without_runtime_error() -> None:
    task = _FunctionTask(lambda: 42)
    shiboken6.delete(task.signals)
    # Must not raise RuntimeError: Signal source has been deleted
    task.run()


def test_function_task_ignores_deleted_signals_on_exception() -> None:
    def _boom() -> None:
        raise ValueError("boom")

    task = _FunctionTask(_boom)
    shiboken6.delete(task.signals)
    task.run()


def test_task_runner_shutdown_cancels_callbacks_and_rejects_new_tasks(qtbot: Any) -> None:
    runner = TaskRunner(max_threads=1)
    started = threading.Event()
    release = threading.Event()
    called: list[str] = []

    def _slow() -> str:
        started.set()
        release.wait(timeout=2.0)
        return "ok"

    runner.submit(
        _slow,
        on_success=lambda val: called.append(f"ok:{val}"),
        on_error=lambda exc: called.append(f"err:{exc}"),
    )
    assert started.wait(timeout=2.0)

    # Shutdown while task is in flight — must return immediately and suppress callbacks
    assert runner.shutdown(timeout_ms=0) is True
    runner.submit(lambda: "late", on_success=lambda val: called.append(f"late:{val}"))
    release.set()
    assert runner.wait_for_done(2000) is True
    qtbot.wait(50)
    assert called == []
