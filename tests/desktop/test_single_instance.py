"""Tests for QLocalServer single-instance lock and external JSON IPC across two real processes."""

from __future__ import annotations

import subprocess
import sys
import uuid
from typing import Any

from gitit.platform.single_instance import SingleInstanceServer


def test_single_instance_ipc_roundtrip_handler_rejection_and_unknown(qtbot: Any) -> None:
    pipe_name = f"gitit-test-{uuid.uuid4().hex[:12]}"
    received: list[dict[str, Any]] = []

    server = SingleInstanceServer(server_name=pipe_name)

    def handler(payload: dict[str, Any]) -> bool:
        if payload.get("command") == "open_project" and payload.get("path") == "C:/missing":
            return False
        received.append(payload)
        return True

    server.set_handler(handler)
    assert server.listen() is True

    child_code = (
        "from PySide6.QtCore import QCoreApplication; "
        "from gitit.platform.single_instance import send_ipc_command; "
        "app = QCoreApplication([]); "
        f"pipe = {pipe_name!r}; "
        "r1 = send_ipc_command(pipe, {'command': 'focus'}, timeout_ms=3000); "
        "r2 = send_ipc_command("
        "pipe, {'command': 'open_project', 'path': 'C:/demo'}, timeout_ms=3000); "
        "r3 = send_ipc_command("
        "pipe, {'command': 'apply_theme', 'pack_path': 'C:/pack'}, timeout_ms=3000); "
        "r4 = send_ipc_command("
        "pipe, {'command': 'open_project', 'path': 'C:/missing'}, timeout_ms=3000); "
        "r5 = send_ipc_command(pipe, {'command': 'drop_table'}, timeout_ms=3000); "
        "raise SystemExit(0 if (r1 and r2 and r3 and not r4 and not r5) else 1)"
    )

    try:
        proc = subprocess.Popen([sys.executable, "-c", child_code])
        # Keep pumping Qt events until child completes all 5 IPC requests (incl. r4/r5 rejections)
        qtbot.waitUntil(lambda: proc.poll() is not None, timeout=8000)
        assert proc.returncode == 0
        assert [msg["command"] for msg in received] == ["focus", "open_project", "apply_theme"]
    finally:
        server.close()
