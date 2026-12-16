"""Safe list-argument external tool launchers (VS Code, WT/CMD/PowerShell, Explorer)."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from gitit.workspace import TerminalProfile, ToolsConfig


@dataclass(frozen=True)
class LaunchResult:
    """Outcome of launching an external developer tool."""

    ok: bool
    command: tuple[str, ...] = ()
    error: str | None = None


def expand_command_template(
    template: Sequence[str],
    target_dir: Path,
    *,
    append_path_if_missing: bool = True,
) -> list[str]:
    """Expand `{path}` placeholders into a concrete list-argument command."""
    target_str = str(target_dir)
    expanded: list[str] = []
    has_placeholder = False
    for token in template:
        if "{path}" in token:
            has_placeholder = True
            expanded.append(token.replace("{path}", target_str))
        else:
            expanded.append(token)
    if expanded and append_path_if_missing and not has_placeholder:
        expanded.append(target_str)
    return expanded


def _resolve_executable(
    cmd: Sequence[str],
    *,
    which: Callable[[str], str | None] = shutil.which,
) -> list[str]:
    if not cmd:
        return []
    resolved = which(cmd[0])
    if resolved:
        return [resolved, *cmd[1:]]
    return list(cmd)


def _new_console_kwargs(new_console: bool) -> dict[str, Any]:
    if new_console and sys.platform == "win32" and hasattr(subprocess, "CREATE_NEW_CONSOLE"):
        return {"creationflags": subprocess.CREATE_NEW_CONSOLE}
    return {}


def _spawn_command(
    template: Sequence[str],
    target_dir: Path,
    *,
    append_path_if_missing: bool = True,
    new_console: bool = False,
    popen: Callable[..., object] = subprocess.Popen,
    which: Callable[[str], str | None] = shutil.which,
) -> LaunchResult:
    if not target_dir.is_dir():
        return LaunchResult(ok=False, error=f"目標資料夾不存在：{target_dir}")

    expanded = expand_command_template(
        template,
        target_dir,
        append_path_if_missing=append_path_if_missing,
    )
    if not expanded:
        return LaunchResult(ok=False, error="尚未設定外部工具啟動指令。")

    cmd = _resolve_executable(expanded, which=which)
    try:
        popen(cmd, cwd=target_dir, **_new_console_kwargs(new_console))
    except FileNotFoundError:
        return LaunchResult(
            ok=False,
            command=tuple(cmd),
            error=f"找不到執行檔 '{expanded[0]}'，請確認已安裝或至 Settings 調整指令。",
        )
    except OSError as exc:
        return LaunchResult(ok=False, command=tuple(cmd), error=f"無法啟動 '{expanded[0]}'：{exc}")
    return LaunchResult(ok=True, command=tuple(cmd))


def open_in_editor(
    target_dir: Path,
    tools: ToolsConfig | None = None,
    *,
    popen: Callable[..., object] = subprocess.Popen,
    which: Callable[[str], str | None] = shutil.which,
) -> LaunchResult:
    """Open `target_dir` in the configured editor (default: VS Code)."""
    cfg = tools or ToolsConfig()
    return _spawn_command(cfg.editor_command, target_dir, popen=popen, which=which)


def open_in_cmd(
    target_dir: Path,
    tools: ToolsConfig | None = None,
    *,
    popen: Callable[..., object] = subprocess.Popen,
    which: Callable[[str], str | None] = shutil.which,
) -> LaunchResult:
    """Open a standalone Command Prompt (`cmd.exe /k`) window directly in `target_dir`."""
    cfg = tools or ToolsConfig()
    return _spawn_command(
        cfg.cmd_command,
        target_dir,
        append_path_if_missing=False,
        new_console=True,
        popen=popen,
        which=which,
    )


def open_in_pwsh(
    target_dir: Path,
    tools: ToolsConfig | None = None,
    *,
    popen: Callable[..., object] = subprocess.Popen,
    which: Callable[[str], str | None] = shutil.which,
) -> LaunchResult:
    """Open PowerShell (`pwsh`) in `target_dir`, falling back to Windows `powershell.exe`."""
    cfg = tools or ToolsConfig()
    primary = _spawn_command(
        cfg.pwsh_command,
        target_dir,
        append_path_if_missing=False,
        new_console=True,
        popen=popen,
        which=which,
    )
    if primary.ok or not cfg.pwsh_fallback:
        return primary
    fallback = _spawn_command(
        cfg.pwsh_fallback,
        target_dir,
        append_path_if_missing=False,
        new_console=True,
        popen=popen,
        which=which,
    )
    return fallback if fallback.ok else primary


def open_in_wt(
    target_dir: Path,
    tools: ToolsConfig | None = None,
    *,
    popen: Callable[..., object] = subprocess.Popen,
    which: Callable[[str], str | None] = shutil.which,
) -> LaunchResult:
    """Open Windows Terminal (`wt`) in `target_dir`, falling back safely to PowerShell."""
    cfg = tools or ToolsConfig()
    primary = _spawn_command(
        cfg.terminal_command,
        target_dir,
        append_path_if_missing=True,
        popen=popen,
        which=which,
    )
    if primary.ok:
        return primary
    if cfg.terminal_fallback:
        fallback = _spawn_command(
            cfg.terminal_fallback,
            target_dir,
            append_path_if_missing=False,
            new_console=True,
            popen=popen,
            which=which,
        )
        if fallback.ok:
            return fallback
    return open_in_pwsh(target_dir, cfg, popen=popen, which=which)


def open_in_terminal(
    target_dir: Path,
    tools: ToolsConfig | None = None,
    *,
    profile: TerminalProfile | str | None = None,
    popen: Callable[..., object] = subprocess.Popen,
    which: Callable[[str], str | None] = shutil.which,
) -> LaunchResult:
    """Open `target_dir` using the requested terminal profile (or configured default)."""
    cfg = tools or ToolsConfig()
    raw_profile = profile if profile is not None else cfg.default_terminal
    try:
        resolved = (
            raw_profile
            if isinstance(raw_profile, TerminalProfile)
            else TerminalProfile(str(raw_profile).strip().lower())
        )
    except ValueError:
        resolved = cfg.default_terminal

    if resolved == TerminalProfile.CMD:
        return open_in_cmd(target_dir, cfg, popen=popen, which=which)
    if resolved == TerminalProfile.PWSH:
        return open_in_pwsh(target_dir, cfg, popen=popen, which=which)
    return open_in_wt(target_dir, cfg, popen=popen, which=which)


def open_in_explorer(
    target_dir: Path,
    *,
    popen: Callable[..., object] = subprocess.Popen,
    platform: str | None = None,
) -> LaunchResult:
    """Open `target_dir` in the OS file manager without `shell=True`."""
    if not target_dir.is_dir():
        return LaunchResult(ok=False, error=f"目標資料夾不存在：{target_dir}")

    plat = platform or sys.platform
    if plat == "win32":
        cmd = ["explorer", str(target_dir)]
    elif plat == "darwin":
        cmd = ["open", str(target_dir)]
    else:
        cmd = ["xdg-open", str(target_dir)]

    try:
        if plat == "win32" and popen is subprocess.Popen and hasattr(os, "startfile"):
            os.startfile(str(target_dir))  # type: ignore[attr-defined]
            return LaunchResult(ok=True, command=tuple(cmd))
        popen(cmd)
    except OSError as exc:
        return LaunchResult(ok=False, command=tuple(cmd), error=f"無法開啟檔案管理員：{exc}")
    return LaunchResult(ok=True, command=tuple(cmd))
