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
    proj = tmp_path / "scribe"
    proj.mkdir()
    assert expand_command_template(("code", "{path}"), proj) == ["code", str(proj)]
    assert expand_command_template(("code",), proj) == ["code", str(proj)]
    assert expand_command_template(
        ("wt", "--title", "🐙 {name}", "-d", "{path}"),
        proj,
    ) == ["wt", "--title", "🐙 scribe", "-d", str(proj)]
    assert expand_command_template(
        ("wt", "--title", "{title}", "-d", "{path}"),
        proj,
        title="custom-tab",
    ) == ["wt", "--title", "custom-tab", "-d", str(proj)]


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
    assert launched == [
        [
            "pwsh",
            "-WorkingDirectory",
            str(tmp_path),
            "-Command",
            f"$Host.UI.RawUI.WindowTitle = '{tmp_path.name}'",
        ]
    ]


def test_open_in_explorer_missing_dir_fails_safely(tmp_path: Path) -> None:
    missing = tmp_path / "missing"
    res = open_in_explorer(missing)
    assert res.ok is False
    assert res.error is not None


def test_open_in_cmd_does_not_append_path_arg_and_uses_cwd(tmp_path: Path) -> None:
    proj = tmp_path / "scribe"
    proj.mkdir()
    calls: list[tuple[list[str], dict[str, Any]]] = []

    def fake_popen(cmd: list[str], **kwargs: Any) -> object:
        calls.append((cmd, kwargs))
        return object()

    res = open_in_cmd(proj, ToolsConfig(), popen=fake_popen, which=lambda _exe: None)
    assert res.ok is True
    assert calls[0][0] == ["cmd.exe", "/k", "title scribe"]
    assert calls[0][1]["cwd"] == proj


def test_open_in_pwsh_falls_back_to_windows_powershell(tmp_path: Path) -> None:
    proj = tmp_path / "team's-app"
    proj.mkdir()
    launched: list[list[str]] = []

    def fake_popen(cmd: list[str], **_kwargs: Any) -> object:
        if cmd[0] == "pwsh":
            raise FileNotFoundError("pwsh")
        launched.append(cmd)
        return object()

    res = open_in_pwsh(proj, ToolsConfig(), popen=fake_popen, which=lambda _exe: None)
    assert res.ok is True
    assert launched == [
        [
            "powershell.exe",
            "-NoExit",
            "-Command",
            "$Host.UI.RawUI.WindowTitle = 'team''s-app'",
        ]
    ]


def test_open_in_terminal_dispatches_explicit_and_default_profiles(tmp_path: Path) -> None:
    proj = tmp_path / "scribe"
    proj.mkdir()
    launched: list[list[str]] = []

    def fake_popen(cmd: list[str], **_kwargs: Any) -> object:
        launched.append(cmd)
        return object()

    cfg = ToolsConfig(default_terminal=TerminalProfile.CMD)
    assert open_in_terminal(proj, cfg, popen=fake_popen, which=lambda _e: None).ok is True
    assert (
        open_in_terminal(
            proj, cfg, profile=TerminalProfile.WT, popen=fake_popen, which=lambda _e: None
        ).ok
        is True
    )
    # Custom wt template with explicit --title is respected verbatim
    custom_cfg = ToolsConfig(
        terminal_command=("wt", "new-tab", "--title", "Custom {name}", "-d", "{path}")
    )
    assert (
        open_in_terminal(
            proj, custom_cfg, profile=TerminalProfile.WT, popen=fake_popen, which=lambda _e: None
        ).ok
        is True
    )
    assert launched[0] == ["cmd.exe", "/k", "title scribe"]
    assert launched[1] == [
        "wt",
        "--title",
        "scribe",
        "--suppressApplicationTitle",
        "-d",
        str(proj),
    ]
    assert launched[2] == ["wt", "new-tab", "--title", "Custom scribe", "-d", str(proj)]


def test_run_command_in_terminal_and_file_helpers(tmp_path: Path) -> None:
    proj = tmp_path / "scribe"
    proj.mkdir()
    launched: list[list[str]] = []

    def fake_popen(cmd: list[str], **_kwargs: Any) -> object:
        launched.append(cmd)
        return object()

    res_cmd = run_command_in_terminal(
        proj,
        ["uv", "run", "pytest"],
        profile=TerminalProfile.CMD,
        popen=fake_popen,
        which=lambda _e: None,
    )
    assert res_cmd.ok is True
    assert launched[0][:2] == ["cmd.exe", "/k"]
    assert launched[0][2].startswith("title scribe: uv run && ")
    assert "uv run pytest" in launched[0][2]

    res_wt = run_command_in_terminal(
        proj,
        ["uv", "run", "scribe", "--dev"],
        profile=TerminalProfile.WT,
        popen=fake_popen,
        which=lambda _e: None,
    )
    assert res_wt.ok is True
    assert launched[1][:5] == [
        "wt",
        "--title",
        "scribe: uv run",
        "--suppressApplicationTitle",
        "-d",
    ]

    sample_file = proj / "demo.py"
    sample_file.write_text("print(1)\n", encoding="utf-8")
    assert open_file_in_editor(sample_file, popen=fake_popen, which=lambda _e: None).ok is True
    assert launched[2] == ["code", str(sample_file)]
    assert reveal_in_explorer(sample_file, popen=fake_popen, platform="win32").ok is True
    assert launched[3] == ["explorer", "/select,", str(sample_file)]


def test_launcher_strips_foreign_virtual_env_when_spawning_other_project(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    gitit_venv = tmp_path / "gitit" / ".venv"
    scribe = tmp_path / "scribe"
    (gitit_venv / "Scripts").mkdir(parents=True)
    scribe.mkdir()
    monkeypatch.setenv("VIRTUAL_ENV", str(gitit_venv))

    captured_kwargs: list[dict[str, Any]] = []

    def fake_popen(_cmd: list[str], **kwargs: Any) -> object:
        captured_kwargs.append(kwargs)
        return object()

    res = run_command_in_terminal(
        scribe,
        ["uv", "run", "scribe", "--dev"],
        profile=TerminalProfile.WT,
        popen=fake_popen,
        which=lambda _e: None,
    )
    assert res.ok is True
    assert "env" in captured_kwargs[0]
    assert "VIRTUAL_ENV" not in captured_kwargs[0]["env"]
