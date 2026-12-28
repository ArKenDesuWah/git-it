"""Tests for streaming ANSI escape parsing and styled QPlainTextEdit rendering."""

from __future__ import annotations

import codecs
import sys
from pathlib import Path
from typing import Any

from PySide6.QtGui import QColor, QFont, QTextCursor
from PySide6.QtWidgets import QPlainTextEdit

from gitit.desktop.ansi_console import (
    ANSI_DARK_PALETTE,
    AnsiStreamParser,
    append_ansi_spans,
    xterm_256_to_hex,
)
from gitit.desktop.scripts_env_view import ScriptsEnvView
from gitit.theme import TWILIGHT_FORGE


def _char_format_at(viewer: QPlainTextEdit, substring: str, *, start: int = 0):
    plain = viewer.toPlainText()
    idx = plain.index(substring, start)
    cursor = viewer.textCursor()
    cursor.setPosition(idx)
    cursor.setPosition(idx + 1, QTextCursor.MoveMode.KeepAnchor)
    return cursor.charFormat()


def test_vite_sgr_output_renders_colors_and_strips_escape_codes(qtbot: Any) -> None:
    viewer = QPlainTextEdit()
    qtbot.addWidget(viewer)
    parser = AnsiStreamParser()

    sample = (
        "  \x1b[32m\x1b[1mVITE\x1b[22m v6.4.6\x1b[39m  "
        "\x1b[2mready in \x1b[0m\x1b[1m306\x1b[22m\x1b[2m\x1b[0m ms\x1b[22m\n\n"
        "  \x1b[32m➜\x1b[39m  \x1b[1mLocal\x1b[22m:   "
        "\x1b[36mhttp://localhost:\x1b[1m4174\x1b[22m/\x1b[39m\n"
        "\x1b[2m  \x1b[32m➜\x1b[39m  \x1b[1mNetwork\x1b[22m\x1b[2m: use "
        "\x1b[22m\x1b[1m--host\x1b[22m\x1b[2m to expose\x1b[22m\n"
    )
    append_ansi_spans(viewer, parser.feed(sample), tokens=TWILIGHT_FORGE)

    plain = viewer.toPlainText()
    assert "\x1b" not in plain
    assert "[32m" not in plain
    assert "[1m" not in plain
    assert "VITE v6.4.6  ready in 306 ms" in plain
    assert "➜  Local:   http://localhost:4174/" in plain
    assert "➜  Network: use --host to expose" in plain

    vite_fmt = _char_format_at(viewer, "VITE")
    assert vite_fmt.foreground().color() == QColor(ANSI_DARK_PALETTE[2])
    assert vite_fmt.fontWeight() == QFont.Weight.Bold

    ver_fmt = _char_format_at(viewer, "v6.4.6")
    assert ver_fmt.foreground().color() == QColor(ANSI_DARK_PALETTE[2])
    assert ver_fmt.fontWeight() == QFont.Weight.Normal

    url_fmt = _char_format_at(viewer, "http://localhost")
    assert url_fmt.foreground().color() == QColor(ANSI_DARK_PALETTE[6])

    net_fmt = _char_format_at(viewer, ": use ")
    assert net_fmt.foreground().color() == QColor(TWILIGHT_FORGE.text_muted)


def test_streaming_split_escape_and_utf8_chunks(qtbot: Any) -> None:
    viewer = QPlainTextEdit()
    qtbot.addWidget(viewer)
    parser = AnsiStreamParser()
    decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")

    raw = "\x1b[32m➜\x1b[39m ok\n".encode()
    # Split mid-escape and mid-UTF-8 arrow
    chunks = [raw[:3], raw[3:7], raw[7:9], raw[9:]]
    for chunk in chunks:
        text = decoder.decode(chunk, final=False)
        append_ansi_spans(viewer, parser.feed(text), tokens=TWILIGHT_FORGE)
    tail = decoder.decode(b"", final=True)
    if tail:
        append_ansi_spans(viewer, parser.feed(tail), tokens=TWILIGHT_FORGE)
    append_ansi_spans(viewer, parser.flush(), tokens=TWILIGHT_FORGE)

    assert viewer.toPlainText() == "➜ ok\n"
    assert _char_format_at(viewer, "➜").foreground().color() == QColor(ANSI_DARK_PALETTE[2])


def test_non_sgr_csi_osc_truecolor_256_and_carriage_return(qtbot: Any) -> None:
    viewer = QPlainTextEdit()
    qtbot.addWidget(viewer)
    parser = AnsiStreamParser()

    payload = (
        "\x1b]0;Dev Server\x07"
        "\x1b[?25l"
        "\x1b[38;5;208morange\x1b[39m "
        "\x1b[38;2;10;20;30mrgb\x1b[0m\r\n"
        "loading 10%\r\x1b[2Kloading 100%\n"
        "\x1b]8;;https://example.com\x1b\\docs\x1b]8;;\x1b\\"
    )
    append_ansi_spans(viewer, parser.feed(payload), tokens=TWILIGHT_FORGE)

    plain = viewer.toPlainText()
    assert "\x1b" not in plain
    assert "Dev Server" not in plain
    assert "orange rgb" in plain
    assert "loading 10%" not in plain
    assert "loading 100%" in plain
    assert "docs" in plain
    assert _char_format_at(viewer, "orange").foreground().color() == QColor(xterm_256_to_hex(208))
    assert _char_format_at(viewer, "rgb").foreground().color() == QColor("#0a141e")


def test_scripts_env_view_renders_live_ansi_subprocess_output(
    qtbot: Any,
    tmp_path: Path,
) -> None:
    view = ScriptsEnvView(tokens=TWILIGHT_FORGE)
    qtbot.addWidget(view)
    view.set_project(tmp_path)

    script = (
        "import sys; sys.stdout.write('\\x1b[32m\\x1b[1mREADY\\x1b[22m v1.0\\x1b[39m\\n'); "
        "sys.stdout.flush()"
    )
    assert view.run_command_inline([sys.executable, "-c", script]) is True
    qtbot.waitUntil(lambda: "READY v1.0" in view.console_viewer.toPlainText(), timeout=5000)
    qtbot.waitUntil(lambda: not view.is_process_running, timeout=5000)

    plain = view.console_viewer.toPlainText()
    body_start = plain.index("\n\n") + 2
    output_body = plain[body_start:]
    assert "\x1b" not in output_body
    assert "[32m" not in output_body
    assert "READY v1.0" in output_body
    ready_fmt = _char_format_at(view.console_viewer, "READY", start=body_start)
    assert ready_fmt.foreground().color() == QColor(ANSI_DARK_PALETTE[2])
    assert ready_fmt.fontWeight() == QFont.Weight.Bold
    ver_fmt = _char_format_at(view.console_viewer, "v1.0", start=body_start)
    assert ver_fmt.foreground().color() == QColor(ANSI_DARK_PALETTE[2])
    assert ver_fmt.fontWeight() == QFont.Weight.Normal
    view.shutdown()


def test_scripts_env_view_isolates_console_and_processes_per_project(
    qtbot: Any,
    tmp_path: Path,
) -> None:
    proj_a = tmp_path / "proj_a"
    proj_b = tmp_path / "proj_b"
    proj_a.mkdir()
    proj_b.mkdir()

    view = ScriptsEnvView(tokens=TWILIGHT_FORGE)
    qtbot.addWidget(view)

    view.set_project(proj_a)
    alpha_script = "import time; print('ALPHA_STARTED', flush=True); time.sleep(30)"
    assert view.run_command_inline([sys.executable, "-c", alpha_script]) is True
    qtbot.waitUntil(lambda: "ALPHA_STARTED" in view.console_viewer.toPlainText(), timeout=5000)
    assert view.is_process_running is True

    # Switching to proj_b reveals a clean isolated console and allows concurrent execution
    view.set_project(proj_b)
    assert view.console_viewer.toPlainText() == ""
    assert view.is_process_running is False
    assert view.is_project_running(proj_a) is True
    assert view.stop_btn.isEnabled() is False

    assert view.run_command_inline([sys.executable, "-c", "print('BETA_DONE')"]) is True
    qtbot.waitUntil(lambda: "BETA_DONE" in view.console_viewer.toPlainText(), timeout=5000)
    qtbot.waitUntil(lambda: not view.is_process_running, timeout=5000)
    assert "ALPHA_STARTED" not in view.console_viewer.toPlainText()

    # Switching back to proj_a restores its live output buffer and running process
    view.set_project(proj_a)
    assert "ALPHA_STARTED" in view.console_viewer.toPlainText()
    assert "BETA_DONE" not in view.console_viewer.toPlainText()
    assert view.is_process_running is True
    assert view.stop_btn.isEnabled() is True

    view.shutdown()
    assert view.is_project_running(proj_a) is False
    assert view.is_project_running(proj_b) is False


def test_running_live_output_alerts_and_close_confirmation(
    qtbot: Any,
    tmp_path: Path,
) -> None:
    from gitit.desktop.main_window import DevManagerWindow
    from gitit.workspace import (
        AppearanceConfig,
        RootScanMode,
        WorkspaceConfig,
        WorkspaceRoot,
        normalize_project_key,
    )

    root_dir = tmp_path / "workspace"
    proj_dir = root_dir / "demo-server"
    proj_dir.mkdir(parents=True)
    (proj_dir / ".git").mkdir()

    cfg = WorkspaceConfig(
        roots=(WorkspaceRoot(id="r1", path=str(root_dir), mode=RootScanMode.FLAT, max_depth=1),),
        appearance=AppearanceConfig(refresh_on_focus=False, sync_portfolio_on_startup=False),
    )
    cfg_path = tmp_path / "workspace.json"
    decisions: list[bool] = [False, True]
    prompted_sessions: list[list[str]] = []

    def _fake_confirm(sessions: Any) -> bool:
        prompted_sessions.append([s.project_name for s in sessions])
        return decisions.pop(0)

    window = DevManagerWindow(
        config=cfg,
        config_path=cfg_path,
        confirm_close_running=_fake_confirm,
    )
    qtbot.addWidget(window)
    window.show()

    proj_key = normalize_project_key(proj_dir)
    assert window.select_project_by_path(proj_dir) is True
    assert window.running_alert_btn.isVisible() is False
    assert window.tabs.tabText(window._scripts_tab_index) == "Scripts && Env"
    assert window.scripts_env_view._console_card.property("running") == "false"

    window.tabs.setCurrentWidget(window.scripts_env_view)
    cmd = [sys.executable, "-c", "import time; print('SRV_UP', flush=True); time.sleep(30)"]
    assert window.scripts_env_view.run_command_inline(cmd) is True
    qtbot.waitUntil(
        lambda: "SRV_UP" in window.scripts_env_view.console_viewer.toPlainText(),
        timeout=5000,
    )

    assert window.running_alert_btn.isVisible() is True
    assert "demo-server" in window.running_alert_btn.text()
    assert window.tabs.tabText(window._scripts_tab_index) == "● Scripts && Env"
    assert window.scripts_env_view._console_card.property("running") == "true"

    # Navigating back to Library keeps the top-bar alert visible and jumpable
    window.show_library_home()
    assert window.is_library_visible is True
    assert window.running_alert_btn.isVisible() is True
    window._jump_to_running_console(proj_key)
    assert window.is_library_visible is False
    assert window.tabs.currentWidget() is window.scripts_env_view

    # First close attempt cancelled -> process stays running and window stays visible
    assert window.close() is False
    assert prompted_sessions == [["demo-server"]]
    assert window.isVisible() is True
    assert window.scripts_env_view.is_process_running is True

    # Second close attempt confirmed -> closes cleanly and terminates process
    assert window.close() is True
    assert prompted_sessions == [["demo-server"], ["demo-server"]]
    assert window.scripts_env_view.is_project_running(proj_dir) is False


def test_console_completion_footer_interactive_prompt_history_and_stdin(
    qtbot: Any,
    tmp_path: Path,
) -> None:
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    from gitit.desktop.scripts_env_view import _resolve_interactive_command

    resolved_ps1 = _resolve_interactive_command(
        r".\scripts\demo.ps1 -Bump 1.0.1",
        tmp_path,
    )
    assert resolved_ps1[1:4] == ["-NoProfile", "-File", r".\scripts\demo.ps1"]
    assert resolved_ps1[-2:] == ["-Bump", "1.0.1"]

    view = ScriptsEnvView(tokens=TWILIGHT_FORGE)
    qtbot.addWidget(view)
    view.set_project(tmp_path)
    assert view._prompt_badge.property("state") == "idle"

    # 1. Run a quick command through the interactive prompt bar
    first_cmd = f'{sys.executable} -c "print(123)"'
    view.command_input.setText(first_cmd)
    assert view.submit_console_input() is True
    assert view.command_input.text() == ""
    qtbot.waitUntil(lambda: not view.is_process_running, timeout=5000)

    out = view.console_viewer.toPlainText()
    assert "123" in out
    assert "✓ 完成 (Exit 0" in out
    assert view._prompt_badge.property("state") == "done"
    assert "完成" in view._prompt_badge.text()

    # Up arrow recalls previous command
    QTest.keyClick(view.command_input, Qt.Key.Key_Up)
    assert view.command_input.text() == first_cmd

    # 2. Send stdin to a currently running process
    echo_script = (
        "import sys; print('WAIT_INPUT', flush=True); "
        "line = sys.stdin.readline().strip(); print(f'ECHO:{line}', flush=True)"
    )
    assert view.run_command_inline([sys.executable, "-c", echo_script]) is True
    qtbot.waitUntil(lambda: "WAIT_INPUT" in view.console_viewer.toPlainText(), timeout=5000)
    assert view._prompt_badge.property("state") == "running"
    view.command_input.setText("hello-stdin")
    assert view.submit_console_input() is True
    qtbot.waitUntil(lambda: "ECHO:hello-stdin" in view.console_viewer.toPlainText(), timeout=5000)
    qtbot.waitUntil(lambda: not view.is_process_running, timeout=5000)
    assert "✓ 完成 (Exit 0" in view.console_viewer.toPlainText()

    # 3. Failing command displays clear error footer and prompt badge
    assert view.run_command_inline([sys.executable, "-c", "import sys; sys.exit(2)"]) is True
    qtbot.waitUntil(lambda: not view.is_process_running, timeout=5000)
    assert view._prompt_badge.property("state") == "error"
    assert "✕ 已結束 (Exit 2" in view.console_viewer.toPlainText()
    view.shutdown()


def test_smart_console_decoder_handles_utf8_and_cp950_cmd_errors() -> None:
    from gitit.desktop.scripts_env_view import _SmartConsoleDecoder

    dec = _SmartConsoleDecoder(fallback_encoding="cp950")
    utf8_raw = "➜ ok\n".encode()
    # Split mid-UTF-8 character across chunks
    out_utf8 = dec.decode(utf8_raw[:2]) + dec.decode(utf8_raw[2:]) + dec.decode(b"", final=True)
    assert out_utf8 == "➜ ok\n"

    # Traditional Chinese Windows cmd.exe CP950 error line decodes cleanly without replacement chars
    cp950_err = "'tsc' 不是內部或外部命令、可執行的程式或批次檔。\r\n"
    out_cp950 = dec.decode(cp950_err.encode("cp950"), final=True)
    assert "\ufffd" not in out_cp950
    assert out_cp950 == cp950_err

    # Mixed UTF-8 line + CP950 line in the same read chunk
    mixed = "✓ build start\n".encode() + cp950_err.encode("cp950")
    out_mixed = dec.decode(mixed, final=True)
    assert "✓ build start\n" in out_mixed
    assert cp950_err in out_mixed
    assert "\ufffd" not in out_mixed


def test_stop_and_shutdown_terminate_child_process_tree_and_free_port(
    qtbot: Any,
    tmp_path: Path,
) -> None:
    import re
    import socket

    child_code = (
        "import socket, time; "
        "s = socket.socket(); s.bind(('127.0.0.1', 0)); s.listen(1); "
        "print(f'PORT:{s.getsockname()[1]}', flush=True); "
        "time.sleep(60)"
    )
    parent_code = (
        f"import subprocess, sys; p = subprocess.Popen([sys.executable, '-c', {child_code!r}]); "
        "p.wait()"
    )

    view = ScriptsEnvView(tokens=TWILIGHT_FORGE)
    qtbot.addWidget(view)
    view.set_project(tmp_path)
    assert view.run_command_inline([sys.executable, "-c", parent_code]) is True
    qtbot.waitUntil(
        lambda: re.search(r"PORT:(\d+)", view.console_viewer.toPlainText()) is not None,
        timeout=5000,
    )
    match = re.search(r"PORT:(\d+)", view.console_viewer.toPlainText())
    assert match is not None
    port = int(match.group(1))

    # Child listener is reachable while parent process tree is running
    with socket.create_connection(("127.0.0.1", port), timeout=1.0):
        pass

    # Stopping kills parent AND descendant child, releasing the TCP port immediately
    view.stop_running_process()
    assert view.is_process_running is False

    def _port_closed() -> bool:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.25):
                return False
        except OSError:
            return True

    qtbot.waitUntil(_port_closed, timeout=3000)
    view.shutdown()


def test_live_output_auto_detects_ansi_dev_url_and_clears(
    qtbot: Any,
    tmp_path: Path,
) -> None:
    opened_urls: list[str] = []
    view = ScriptsEnvView(
        tokens=TWILIGHT_FORGE,
        url_opener=opened_urls.append,
    )
    qtbot.addWidget(view)
    view.set_project(tmp_path)
    assert view.open_url_btn.isHidden() is True
    assert view.detected_urls == ()

    vite_code = (
        "import sys; "
        "sys.stdout.write('\\x1b[32m➜\\x1b[39m  \\x1b[1mLocal\\x1b[22m:   "
        "\\x1b[36mhttp://localhost:\\x1b[1m4176\\x1b[22m/\\x1b[39m\\n'); "
        "sys.stdout.flush()"
    )
    assert view.run_command_inline([sys.executable, "-c", vite_code]) is True
    qtbot.waitUntil(lambda: len(view.detected_urls) == 1, timeout=5000)
    qtbot.waitUntil(lambda: not view.is_process_running, timeout=5000)

    assert view.detected_urls == (("http://localhost:4176/", 4176),)
    assert view.open_url_btn.isHidden() is False
    assert view.open_url_btn.text() == "🌐 :4176"

    view.open_url_btn.click()
    assert opened_urls == ["http://localhost:4176/"]

    view._clear_console()
    assert view.detected_urls == ()
    assert view.open_url_btn.isHidden() is True
    view.shutdown()
