"""Tests for safe list-argument external tool launchers."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from gitit.platform.launcher import (
    expand_command_template,
    open_file_in_editor,
    open_in_cmd,
    open_in_editor,
    open_in_explorer,
    open_in_pwsh,
    open_in_terminal,
    reveal_in_explorer,
    run_command_in_terminal,
)
from gitit.workspace import TerminalProfile, ToolsConfig


def test_expand_command_template_replaces_or_appends_path(tmp_path: Path) -> None:
    assert expand_command_template(("code", "{path}"), tmp_path) == ["code", str(tmp_path)]
    assert expand_command_template(("code",), tmp_path) == ["code", str(tmp_path)]


def test_open_in_editor_resolves_executable_and_uses_list_args(tmp_path: Path) -> None:
    calls: list[tuple[list[str], dict[str, Any]]] = []

    def fake_popen(cmd: list[str], **kwargs: Any) -> object:
        calls.append((cmd, kwargs))
        return object()

    res = open_in_editor(
        tmp_path,
        ToolsConfig(editor_command=("code", "{path}")),
        popen=fake_popen,
        which=lambda exe: r"C:\Tools\code.cmd" if exe == "code" else None,
    )
    assert res.ok is True
    assert calls[0][0] == [r"C:\Tools\code.cmd", str(tmp_path)]
    assert "shell" not in calls[0][1]


def test_open_in_terminal_falls_back_when_primary_missing(tmp_path: Path) -> None:
    launched: list[list[str]] = []

    def fake_popen(cmd: list[str], **_kwargs: Any) -> object:
        if cmd[0] == "wt":
            raise FileNotFoundError("wt")
        launched.append(cmd)
        return object()

    res = open_in_terminal(
        tmp_path,
        ToolsConfig(
            terminal_command=("wt", "-d", "{path}"),
            terminal_fallback=("pwsh", "-WorkingDirectory", "{path}"),
        ),
        popen=fake_popen,
        which=lambda _exe: None,
    )
    assert res.ok is True
    assert launched == [["pwsh", "-WorkingDirectory", str(tmp_path)]]


def test_open_in_explorer_missing_dir_fails_safely(tmp_path: Path) -> None:
    missing = tmp_path / "missing"
    res = open_in_explorer(missing)
    assert res.ok is False
    assert res.error is not None


def test_open_in_cmd_does_not_append_path_arg_and_uses_cwd(tmp_path: Path) -> None:
    calls: list[tuple[list[str], dict[str, Any]]] = []

    def fake_popen(cmd: list[str], **kwargs: Any) -> object:
        calls.append((cmd, kwargs))
        return object()

    res = open_in_cmd(tmp_path, ToolsConfig(), popen=fake_popen, which=lambda _exe: None)
    assert res.ok is True
    assert calls[0][0] == ["cmd.exe", "/k"]
    assert calls[0][1]["cwd"] == tmp_path


def test_open_in_pwsh_falls_back_to_windows_powershell(tmp_path: Path) -> None:
    launched: list[list[str]] = []

    def fake_popen(cmd: list[str], **_kwargs: Any) -> object:
        if cmd[0] == "pwsh":
            raise FileNotFoundError("pwsh")
        launched.append(cmd)
        return object()

    res = open_in_pwsh(tmp_path, ToolsConfig(), popen=fake_popen, which=lambda _exe: None)
    assert res.ok is True
    assert launched == [["powershell.exe", "-NoExit"]]


def test_open_in_terminal_dispatches_explicit_and_default_profiles(tmp_path: Path) -> None:
    launched: list[list[str]] = []

    def fake_popen(cmd: list[str], **_kwargs: Any) -> object:
        launched.append(cmd)
        return object()

    cfg = ToolsConfig(default_terminal=TerminalProfile.CMD)
    assert open_in_terminal(tmp_path, cfg, popen=fake_popen, which=lambda _e: None).ok is True
    assert (
        open_in_terminal(
            tmp_path, cfg, profile=TerminalProfile.WT, popen=fake_popen, which=lambda _e: None
        ).ok
        is True
    )
    assert launched[0] == ["cmd.exe", "/k"]
    assert launched[1] == ["wt", "-d", str(tmp_path)]


def test_run_command_in_terminal_and_file_helpers(tmp_path: Path) -> None:
    launched: list[list[str]] = []

    def fake_popen(cmd: list[str], **_kwargs: Any) -> object:
        launched.append(cmd)
        return object()

    res_cmd = run_command_in_terminal(
        tmp_path,
        ["uv", "run", "pytest"],
        profile=TerminalProfile.CMD,
        popen=fake_popen,
        which=lambda _e: None,
    )
    assert res_cmd.ok is True
    assert launched[0][:2] == ["cmd.exe", "/k"]
    assert "uv run pytest" in launched[0][2]

    sample_file = tmp_path / "demo.py"
    sample_file.write_text("print(1)\n", encoding="utf-8")
    assert open_file_in_editor(sample_file, popen=fake_popen, which=lambda _e: None).ok is True
    assert launched[1] == ["code", str(sample_file)]
    assert reveal_in_explorer(sample_file, popen=fake_popen, platform="win32").ok is True
    assert launched[2] == ["explorer", "/select,", str(sample_file)]
