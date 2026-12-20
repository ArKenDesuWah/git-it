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

from gitit.uv_ops import build_clean_project_env
from gitit.workspace import TerminalProfile, ToolsConfig


@dataclass(frozen=True)
class LaunchResult:
    """Outcome of launching an external developer tool."""

    ok: bool
    command: tuple[str, ...] = ()
    error: str | None = None


def _clean_title(title: str | None, fallback: str) -> str:
    """Sanitize a terminal tab/window title so it never contains control chars or `;`."""
    raw = title if title is not None else fallback
    cleaned = " ".join(raw.replace(";", " ").split())
    return cleaned or fallback or "gitit"


def _sanitize_cmd_title(title: str) -> str:
    """Strip CMD metacharacters so `cmd.exe /k title ...` cannot inject commands."""
    forbidden = set('&|<>^%"\r\n')
    cleaned = "".join(ch for ch in title if ch not in forbidden).strip()
    return cleaned or "gitit"


def _escape_ps_single_quoted(text: str) -> str:
    return text.replace("'", "''")


def _apply_terminal_title(cmd: Sequence[str], title: str) -> list[str]:
    """Ensure `wt`, `cmd`, or `pwsh` launches with a readable project tab/window title."""
    args = list(cmd)
    if not args:
        return args

    exe = Path(args[0]).stem.lower()
    if exe == "wt":
        has_title_flag = any(
            tok == "-T" or tok == "--title" or tok.startswith("--title=") for tok in args[1:]
        )
        if not has_title_flag:
            insert_at = 2 if len(args) >= 2 and args[1].lower() in ("new-tab", "nt") else 1
            args[insert_at:insert_at] = ["--title", title, "--suppressApplicationTitle"]
        return args

    if exe == "cmd":
        safe_title = _sanitize_cmd_title(title)
        for idx, tok in enumerate(args):
            if tok.lower() == "/k":
                if idx == len(args) - 1:
                    args.append(f"title {safe_title}")
                elif not args[idx + 1].lstrip().lower().startswith("title "):
                    args[idx + 1] = f"title {safe_title} && {args[idx + 1]}"
                return args
        return args

    if exe in ("pwsh", "powershell"):
        has_cmd_flag = any(tok.lower() in ("-command", "-c") for tok in args[1:])
        if not has_cmd_flag:
            ps_title = _escape_ps_single_quoted(title)
            args.extend(["-Command", f"$Host.UI.RawUI.WindowTitle = '{ps_title}'"])
        return args

    return args


def expand_command_template(
    template: Sequence[str],
    target_dir: Path,
    *,
    title: str | None = None,
    append_path_if_missing: bool = True,
) -> list[str]:
    """Expand `{path}`, `{name}`, and `{title}` placeholders into a list-argument command."""
    target_str = str(target_dir)
    clean_name = _clean_title(target_dir.name, "gitit")
    clean_title = _clean_title(title, clean_name)
    expanded: list[str] = []
    has_placeholder = False
    for token in template:
        replaced = token
        if "{path}" in replaced:
            has_placeholder = True
            replaced = replaced.replace("{path}", target_str)
        if "{name}" in replaced:
            replaced = replaced.replace("{name}", clean_name)
        if "{title}" in replaced:
            replaced = replaced.replace("{title}", clean_title)
        expanded.append(replaced)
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
    title: str | None = None,
    apply_terminal_title: bool = False,
    append_path_if_missing: bool = True,
    new_console: bool = False,
    popen: Callable[..., object] = subprocess.Popen,
    which: Callable[[str], str | None] = shutil.which,
) -> LaunchResult:
    if not target_dir.is_dir():
        return LaunchResult(ok=False, error=f"目標資料夾不存在：{target_dir}")

    resolved_title = _clean_title(title, target_dir.name)
    expanded = expand_command_template(
        template,
        target_dir,
        title=resolved_title,
        append_path_if_missing=append_path_if_missing,
    )
    if not expanded:
        return LaunchResult(ok=False, error="尚未設定外部工具啟動指令。")

    if apply_terminal_title:
        expanded = _apply_terminal_title(expanded, resolved_title)

    cmd = _resolve_executable(expanded, which=which)
    spawn_kwargs = _new_console_kwargs(new_console)
    clean_env = build_clean_project_env(target_dir)
    if clean_env != dict(os.environ):
        spawn_kwargs["env"] = clean_env
    try:
        popen(cmd, cwd=target_dir, **spawn_kwargs)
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
    title: str | None = None,
    popen: Callable[..., object] = subprocess.Popen,
    which: Callable[[str], str | None] = shutil.which,
) -> LaunchResult:
    """Open a standalone Command Prompt (`cmd.exe /k`) window directly in `target_dir`."""
    cfg = tools or ToolsConfig()
    return _spawn_command(
        cfg.cmd_command,
        target_dir,
        title=title,
        apply_terminal_title=True,
        append_path_if_missing=False,
        new_console=True,
        popen=popen,
        which=which,
    )


def open_in_pwsh(
    target_dir: Path,
    tools: ToolsConfig | None = None,
    *,
    title: str | None = None,
    popen: Callable[..., object] = subprocess.Popen,
    which: Callable[[str], str | None] = shutil.which,
) -> LaunchResult:
    """Open PowerShell (`pwsh`) in `target_dir`, falling back to Windows `powershell.exe`."""
    cfg = tools or ToolsConfig()
    primary = _spawn_command(
        cfg.pwsh_command,
        target_dir,
        title=title,
        apply_terminal_title=True,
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
        title=title,
        apply_terminal_title=True,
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
    title: str | None = None,
    popen: Callable[..., object] = subprocess.Popen,
    which: Callable[[str], str | None] = shutil.which,
) -> LaunchResult:
    """Open Windows Terminal (`wt`) in `target_dir`, falling back safely to PowerShell."""
    cfg = tools or ToolsConfig()
    primary = _spawn_command(
        cfg.terminal_command,
        target_dir,
        title=title,
        apply_terminal_title=True,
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
            title=title,
            apply_terminal_title=True,
            append_path_if_missing=False,
            new_console=True,
            popen=popen,
            which=which,
        )
        if fallback.ok:
            return fallback
    return open_in_pwsh(target_dir, cfg, title=title, popen=popen, which=which)


def open_in_terminal(
    target_dir: Path,
    tools: ToolsConfig | None = None,
    *,
    profile: TerminalProfile | str | None = None,
    title: str | None = None,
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
        return open_in_cmd(target_dir, cfg, title=title, popen=popen, which=which)
    if resolved == TerminalProfile.PWSH:
        return open_in_pwsh(target_dir, cfg, title=title, popen=popen, which=which)
    return open_in_wt(target_dir, cfg, title=title, popen=popen, which=which)


def open_file_in_editor(
    file_path: Path,
    tools: ToolsConfig | None = None,
    *,
    popen: Callable[..., object] = subprocess.Popen,
    which: Callable[[str], str | None] = shutil.which,
) -> LaunchResult:
    """Open a specific file in the configured editor (default: VS Code)."""
    if not file_path.is_file():
        return LaunchResult(ok=False, error=f"目標檔案不存在：{file_path}")
    cfg = tools or ToolsConfig()
    expanded = expand_command_template(cfg.editor_command, file_path)
    if not expanded:
        return LaunchResult(ok=False, error="尚未設定編輯器指令。")
    cmd = _resolve_executable(expanded, which=which)
    try:
        popen(cmd, cwd=file_path.parent)
    except FileNotFoundError:
        return LaunchResult(
            ok=False,
            command=tuple(cmd),
            error=f"找不到執行檔 '{expanded[0]}'，請確認已安裝或至 Settings 調整指令。",
        )
    except OSError as exc:
        return LaunchResult(ok=False, command=tuple(cmd), error=f"無法啟動 '{expanded[0]}'：{exc}")
    return LaunchResult(ok=True, command=tuple(cmd))


def reveal_in_explorer(
    target_path: Path,
    *,
    popen: Callable[..., object] = subprocess.Popen,
    platform: str | None = None,
) -> LaunchResult:
    """Open Explorer highlighting `target_path` if it is a file, or opening it if a directory."""
    if target_path.is_dir():
        return open_in_explorer(target_path, popen=popen, platform=platform)
    if not target_path.is_file():
        return LaunchResult(ok=False, error=f"目標路徑不存在：{target_path}")

    plat = platform or sys.platform
    if plat == "win32":
        cmd = ["explorer", "/select,", str(target_path)]
    elif plat == "darwin":
        cmd = ["open", "-R", str(target_path)]
    else:
        cmd = ["xdg-open", str(target_path.parent)]

    try:
        popen(cmd)
    except OSError as exc:
        return LaunchResult(ok=False, command=tuple(cmd), error=f"無法開啟檔案管理員：{exc}")
    return LaunchResult(ok=True, command=tuple(cmd))


def run_command_in_terminal(
    target_dir: Path,
    command: Sequence[str],
    tools: ToolsConfig | None = None,
    *,
    profile: TerminalProfile | str | None = None,
    title: str | None = None,
    popen: Callable[..., object] = subprocess.Popen,
    which: Callable[[str], str | None] = shutil.which,
) -> LaunchResult:
    """Launch a visible terminal window in `target_dir` executing `command` and staying open."""
    if not target_dir.is_dir():
        return LaunchResult(ok=False, error=f"目標資料夾不存在：{target_dir}")
    args = [str(part) for part in command if str(part)]
    if not args:
        return LaunchResult(ok=False, error="指令不可為空白。")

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

    default_title = f"{target_dir.name}: {' '.join(args[:2])}"
    tab_title = _clean_title(title, default_title)

    if resolved == TerminalProfile.CMD:
        cmd_line = subprocess.list2cmdline(args)
        safe_title = _sanitize_cmd_title(tab_title)
        template: list[str] = ["cmd.exe", "/k", f"title {safe_title} && {cmd_line}"]
        return _spawn_command(
            template,
            target_dir,
            append_path_if_missing=False,
            new_console=True,
            popen=popen,
            which=which,
        )

    if resolved == TerminalProfile.PWSH:
        ps_tokens = " ".join("'" + tok.replace("'", "''") + "'" for tok in args)
        ps_title = _escape_ps_single_quoted(tab_title)
        ps_expr = f"$Host.UI.RawUI.WindowTitle = '{ps_title}'; & {ps_tokens}"
        primary = _spawn_command(
            ["pwsh", "-NoExit", "-WorkingDirectory", str(target_dir), "-Command", ps_expr],
            target_dir,
            append_path_if_missing=False,
            new_console=True,
            popen=popen,
            which=which,
        )
        if primary.ok:
            return primary
        return _spawn_command(
            ["powershell.exe", "-NoExit", "-Command", ps_expr],
            target_dir,
            append_path_if_missing=False,
            new_console=True,
            popen=popen,
            which=which,
        )

    # Windows Terminal (`wt`): set tab title & run inside `cmd /k` so output stays visible
    cmd_line = subprocess.list2cmdline(args)
    primary = _spawn_command(
        [
            "wt",
            "--title",
            tab_title,
            "--suppressApplicationTitle",
            "-d",
            str(target_dir),
            "cmd.exe",
            "/k",
            cmd_line,
        ],
        target_dir,
        append_path_if_missing=False,
        popen=popen,
        which=which,
    )
    if primary.ok:
        return primary
    return run_command_in_terminal(
        target_dir,
        args,
        cfg,
        profile=TerminalProfile.PWSH,
        title=tab_title,
        popen=popen,
        which=which,
    )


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
