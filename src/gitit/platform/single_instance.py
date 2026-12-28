"""Single-instance lock and newline-delimited JSON IPC via QLocalServer."""

from __future__ import annotations

import getpass
import json
import re
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QObject, Signal
from PySide6.QtNetwork import QLocalServer, QLocalSocket

_PIPE_SAFE_RE = re.compile(r"[^A-Za-z0-9_-]+")
ALLOWED_IPC_COMMANDS = frozenset(
    {"focus", "open_project", "apply_theme", "run_routine", "sync_routine"}
)


def default_pipe_name(prefix: str = "gitit") -> str:
    """Return a per-user QLocalServer pipe name safe for Windows and POSIX."""
    try:
        raw_user = getpass.getuser()
    except Exception:
        raw_user = "user"
    safe_user = _PIPE_SAFE_RE.sub("-", raw_user).strip("-") or "user"
    return f"{prefix}-{safe_user}"


def send_ipc_command(
    server_name: str,
    payload: dict[str, Any],
    *,
    timeout_ms: int = 1000,
) -> bool:
    """Try sending a single JSON command to a running instance and wait for `ok\\n` ACK."""
    socket = QLocalSocket()
    socket.connectToServer(server_name)
    if not socket.waitForConnected(timeout_ms):
        socket.abort()
        return False

    try:
        encoded = (json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8")
        socket.write(encoded)
        socket.flush()
        if socket.bytesToWrite() > 0:
            socket.waitForBytesWritten(timeout_ms)
        if not socket.waitForReadyRead(timeout_ms):
            return False
        reply = bytes(socket.readAll()).decode("utf-8", errors="replace").strip()
        return reply == "ok"
    finally:
        socket.disconnectFromServer()
        socket.close()


class SingleInstanceServer(QObject):
    """Owns the `QLocalServer` lock and dispatches incoming JSON commands."""

    command_received = Signal(dict)

    def __init__(self, server_name: str | None = None, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.server_name = server_name or default_pipe_name()
        self._server: QLocalServer | None = None
        self._active_sockets: set[QLocalSocket] = set()
        self._handler: Callable[[dict[str, Any]], bool] | None = None

    def set_handler(self, handler: Callable[[dict[str, Any]], bool] | None) -> None:
        """Optional synchronous callback returning True when a command is accepted."""
        self._handler = handler

    def try_notify_existing(
        self,
        commands: list[dict[str, Any]] | None = None,
        *,
        timeout_ms: int = 800,
    ) -> bool:
        """If another instance is listening, forward commands and return True."""
        batch = commands if commands else [{"command": "focus"}]
        sent_any = False
        for payload in batch:
            if not send_ipc_command(self.server_name, payload, timeout_ms=timeout_ms):
                return sent_any
            sent_any = True
        return sent_any

    def listen(self) -> bool:
        """Acquire the named pipe using default `NoOptions` (Windows Qt 6.12 safe)."""
        if self._server is not None and self._server.isListening():
            return True

        QLocalServer.removeServer(self.server_name)
        server = QLocalServer(self)
        server.setSocketOptions(QLocalServer.SocketOption.NoOptions)
        if not server.listen(self.server_name):
            server.deleteLater()
            return False

        server.newConnection.connect(self._on_new_connection)
        self._server = server
        return True

    def close(self) -> None:
        """Close active client sockets and stop listening cleanly."""
        for sock in list(self._active_sockets):
            sock.abort()
            sock.deleteLater()
        self._active_sockets.clear()

        if self._server is not None:
            self._server.close()
            self._server.deleteLater()
            self._server = None

    def _on_new_connection(self) -> None:
        if self._server is None:
            return
        while self._server.hasPendingConnections():
            sock = self._server.nextPendingConnection()
            if sock is None:
                continue
            self._active_sockets.add(sock)
            buf = bytearray()
            sock.readyRead.connect(lambda s=sock, b=buf: self._on_ready_read(s, b))
            sock.disconnected.connect(lambda s=sock: self._cleanup_socket(s))
            if sock.bytesAvailable() > 0:
                self._on_ready_read(sock, buf)

    def _on_ready_read(self, sock: QLocalSocket, buf: bytearray) -> None:
        buf.extend(bytes(sock.readAll()))
        while b"\n" in buf:
            raw_line, _, rest = bytes(buf).partition(b"\n")
            buf[:] = rest
            clean = raw_line.decode("utf-8", errors="replace").strip()
            if not clean:
                continue
            reply = self._process_message(clean)
            sock.write((reply + "\n").encode("utf-8"))
            sock.flush()

    def _process_message(self, raw_line: str) -> str:
        try:
            payload = json.loads(raw_line)
        except json.JSONDecodeError:
            return "err:invalid-json"

        if not isinstance(payload, dict):
            return "err:invalid-payload"

        cmd = payload.get("command")
        if cmd not in ALLOWED_IPC_COMMANDS:
            return "err:unknown-command"

        if self._handler is not None:
            try:
                ok = bool(self._handler(payload))
            except Exception as exc:
                return f"err:{exc}"
            if not ok:
                return "err:rejected"

        self.command_received.emit(payload)
        return "ok"

    def _cleanup_socket(self, sock: QLocalSocket) -> None:
        self._active_sockets.discard(sock)
        sock.deleteLater()
