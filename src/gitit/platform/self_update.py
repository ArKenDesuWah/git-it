"""Safe self-update (`git pull --ff-only`) and detached OS restart helper for `gitit`."""

from __future__ import annotations

import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from gitit.git_ops import GitClient

_DEPENDENCY_FILES = frozenset({"pyproject.toml", "uv.lock"})
_PROJECT_NAME_RE = re.compile(r'^\s*name\s*=\s*"gitit"\s*$', re.MULTILINE)


@dataclass(frozen=True)
class SelfUpdateResult:
    """Outcome of checking and fast-forward pulling updates for `gitit` itself."""

    ok: bool
    updated: bool
    needs_sync: bool
    head_before: str
    head_after: str
    changed_files: tuple[str, ...] = ()
    message: str = ""
    detail: str = ""


def detect_self_repo_dir(anchor_file: Path | None = None) -> Path | None:
    """Locate the editable `gitit` source repository root containing `.git` and `pyproject.toml`."""
    origin = Path(anchor_file if anchor_file is not None else __file__).resolve()
    candidates = [origin, *origin.parents[:5]]
    for candidate in candidates:
        if not candidate.is_dir():
            continue
        pyproject = candidate / "pyproject.toml"
        if not (candidate / ".git").exists() or not pyproject.is_file():
            continue
        try:
            content = pyproject.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        if _PROJECT_NAME_RE.search(content):
            return candidate
    return None


def is_running_from_project_venv(
    repo_dir: Path,
    executable: str | Path | None = None,
) -> bool:
    """Return True when `executable` lives inside `<repo_dir>/.venv`."""
    try:
        exe_resolved = Path(executable if executable is not None else sys.executable).resolve()
        venv_resolved = (repo_dir / ".venv").resolve()
        exe_resolved.relative_to(venv_resolved)
        return True
    except (OSError, ValueError):
        return False


def pull_self_update(
    repo_dir: Path,
    *,
    startup_head: str | None = None,
    git_factory: Callable[[Path], GitClient] = GitClient,
) -> SelfUpdateResult:
    """Safely fast-forward pull `origin/<branch>` for `repo_dir` without rebasing or stashing."""
    if not repo_dir.is_dir():
        return SelfUpdateResult(
            ok=False,
            updated=False,
            needs_sync=False,
            head_before="",
            head_after="",
            message="找不到 gitit 原始碼目錄。",
            detail=str(repo_dir),
        )

    git = git_factory(repo_dir)
    if not git.is_repository():
        return SelfUpdateResult(
            ok=False,
            updated=False,
            needs_sync=False,
            head_before="",
            head_after="",
            message="目前的 gitit 目錄不是 Git 倉庫。",
            detail=str(repo_dir),
        )

    if not git.has_remote("origin"):
        return SelfUpdateResult(
            ok=False,
            updated=False,
            needs_sync=False,
            head_before="",
            head_after="",
            message="尚未設定 origin 遠端倉庫，無法自動拉取更新。",
        )

    branch = git.get_current_branch()
    head_before = git.get_head_hash() or ""
    pull_res = git.pull_ff_only(branch or None)
    if not pull_res.ok:
        detail = pull_res.stderr or pull_res.stdout or "git pull --ff-only 失敗"
        return SelfUpdateResult(
            ok=False,
            updated=False,
            needs_sync=False,
            head_before=head_before,
            head_after=head_before,
            message="自動拉取失敗（可能有本機未提交變更或分支已分歧）。",
            detail=detail,
        )

    head_after = git.get_head_hash() or head_before
    baseline = (startup_head or "").strip() or head_before
    if head_after == baseline:
        return SelfUpdateResult(
            ok=True,
            updated=False,
            needs_sync=False,
            head_before=baseline,
            head_after=head_after,
            message="gitit 已是最新版本，無需重啟。",
        )

    changed = git.get_changed_files_between(baseline, head_after)
    needs_sync = any(Path(rel).name in _DEPENDENCY_FILES for rel in changed)
    short_before = baseline[:7] if baseline else "?"
    short_after = head_after[:7] if head_after else "?"
    sync_note = "（偵測到相依套件變更，將自動執行 uv sync）" if needs_sync else ""
    if head_before == head_after:
        message = (
            f"本機 gitit 倉庫已有較新版本（{short_before} → {short_after}），"
            f"重啟即可套用。{sync_note}"
        )
    else:
        message = f"已拉取 gitit 更新（{short_before} → {short_after}），正在重啟…{sync_note}"
    return SelfUpdateResult(
        ok=True,
        updated=True,
        needs_sync=needs_sync,
        head_before=baseline,
        head_after=head_after,
        changed_files=changed,
        message=message,
    )


def build_relaunch_command(
    repo_dir: Path,
    *,
    active_project: Path | None = None,
    executable: str | Path | None = None,
    platform: str | None = None,
) -> tuple[list[str], str]:
    """Build the relaunch argv and sync mode (`project_venv` | `uv_tool`)."""
    plat = platform or sys.platform
    exe_path = Path(executable if executable is not None else sys.executable)
    sync_mode = "project_venv" if is_running_from_project_venv(repo_dir, exe_path) else "uv_tool"
    extra = ["--project", str(active_project)] if active_project is not None else []

    if plat == "win32":
        gui_exe = exe_path.parent / "gitit-app.exe"
        pythonw_exe = exe_path.parent / "pythonw.exe"
        if gui_exe.is_file():
            cmd = [str(gui_exe), *extra]
        elif pythonw_exe.is_file():
            cmd = [str(pythonw_exe), "-m", "gitit", "app", *extra]
        else:
            cmd = [str(exe_path), "-m", "gitit", "app", *extra]
    else:
        gui_bin = exe_path.parent / "gitit-app"
        if gui_bin.is_file():
            cmd = [str(gui_bin), *extra]
        else:
            cmd = [str(exe_path), "-m", "gitit", "app", *extra]

    return cmd, sync_mode


def _ps_quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def render_windows_restart_script(
    *,
    wait_pid: int,
    repo_dir: Path,
    relaunch_cmd: Sequence[str],
    needs_sync: bool,
    sync_mode: str,
    uv_exe: str | None,
) -> str:
    """Render a standalone PowerShell script executed outside `.venv` to avoid Windows locks."""
    lines = [
        "$ErrorActionPreference = 'Continue'",
        f"Wait-Process -Id {int(wait_pid)} -Timeout 25 -ErrorAction SilentlyContinue",
        "Start-Sleep -Milliseconds 400",
        f"Set-Location -LiteralPath {_ps_quote(str(repo_dir))}",
    ]
    if needs_sync and uv_exe:
        q_uv = _ps_quote(uv_exe)
        if sync_mode == "uv_tool":
            lines.append(f"& {q_uv} tool install --editable '.[app]' --force")
        else:
            lines.append(
                f"& {q_uv} sync --locked --dev; if ($LASTEXITCODE -ne 0) {{ & {q_uv} sync --dev }}"
            )
    if relaunch_cmd:
        q_exe = _ps_quote(str(relaunch_cmd[0]))
        q_cwd = _ps_quote(str(repo_dir))
        if len(relaunch_cmd) > 1:
            arg_list = ", ".join(_ps_quote(str(a)) for a in relaunch_cmd[1:])
            lines.append(
                f"Start-Process -FilePath {q_exe} -ArgumentList @({arg_list})"
                f" -WorkingDirectory {q_cwd}"
            )
        else:
            lines.append(f"Start-Process -FilePath {q_exe} -WorkingDirectory {q_cwd}")
    lines.append("Remove-Item -LiteralPath $PSCommandPath -Force -ErrorAction SilentlyContinue")
    return "\n".join(lines) + "\n"


def render_posix_restart_script(
    *,
    wait_pid: int,
    repo_dir: Path,
    relaunch_cmd: Sequence[str],
    needs_sync: bool,
    sync_mode: str,
    uv_exe: str | None,
) -> str:
    """Render a POSIX `/bin/sh` helper script to wait, optionally sync, and relaunch `gitit`."""
    lines = [
        "#!/bin/sh",
        f"PID={int(wait_pid)}",
        "i=0",
        'while kill -0 "$PID" 2>/dev/null && [ "$i" -lt 125 ]; do',
        "  sleep 0.2",
        "  i=$((i + 1))",
        "done",
        "sleep 0.3",
        f"cd {shlex.quote(str(repo_dir))} || exit 0",
    ]
    if needs_sync and uv_exe:
        q_uv = shlex.quote(uv_exe)
        if sync_mode == "uv_tool":
            lines.append(f"{q_uv} tool install --editable '.[app]' --force || true")
        else:
            lines.append(f"{q_uv} sync --locked --dev || {q_uv} sync --dev || true")
    if relaunch_cmd:
        quoted_cmd = " ".join(shlex.quote(str(a)) for a in relaunch_cmd)
        lines.append(f"nohup {quoted_cmd} >/dev/null 2>&1 &")
    lines.append('rm -f "$0"')
    return "\n".join(lines) + "\n"


def spawn_self_restart_helper(
    repo_dir: Path,
    *,
    wait_pid: int | None = None,
    active_project: Path | None = None,
    needs_sync: bool = False,
    executable: str | Path | None = None,
    platform: str | None = None,
    temp_dir: Path | None = None,
    popen: Callable[..., object] = subprocess.Popen,
    which: Callable[[str], str | None] = shutil.which,
) -> tuple[bool, str | None]:
    """Write and spawn a detached OS restart script outside `.venv` (never `shell=True`)."""
    plat = platform or sys.platform
    pid = int(wait_pid if wait_pid is not None else os.getpid())
    relaunch_cmd, sync_mode = build_relaunch_command(
        repo_dir,
        active_project=active_project,
        executable=executable,
        platform=plat,
    )
    uv_exe = which("uv")
    target_dir = temp_dir if temp_dir is not None else Path(tempfile.gettempdir())
    token = uuid.uuid4().hex[:10]

    try:
        target_dir.mkdir(parents=True, exist_ok=True)
        if plat == "win32":
            script_path = target_dir / f"gitit_self_restart_{token}.ps1"
            script_body = render_windows_restart_script(
                wait_pid=pid,
                repo_dir=repo_dir,
                relaunch_cmd=relaunch_cmd,
                needs_sync=needs_sync,
                sync_mode=sync_mode,
                uv_exe=uv_exe,
            )
            script_path.write_text(script_body, encoding="utf-8-sig")
            shell_exe = which("pwsh") or which("powershell.exe") or "powershell.exe"
            cmd = [
                shell_exe,
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(script_path),
            ]
            kwargs: dict[str, Any] = {
                "cwd": str(target_dir),
                "stdin": subprocess.DEVNULL,
                "stdout": subprocess.DEVNULL,
                "stderr": subprocess.DEVNULL,
            }
            flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | getattr(
                subprocess, "CREATE_NO_WINDOW", 0
            )
            if flags:
                kwargs["creationflags"] = flags
        else:
            script_path = target_dir / f"gitit_self_restart_{token}.sh"
            script_body = render_posix_restart_script(
                wait_pid=pid,
                repo_dir=repo_dir,
                relaunch_cmd=relaunch_cmd,
                needs_sync=needs_sync,
                sync_mode=sync_mode,
                uv_exe=uv_exe,
            )
            script_path.write_text(script_body, encoding="utf-8")
            script_path.chmod(0o700)
            cmd = ["/bin/sh", str(script_path)]
            kwargs = {
                "cwd": str(target_dir),
                "stdin": subprocess.DEVNULL,
                "stdout": subprocess.DEVNULL,
                "stderr": subprocess.DEVNULL,
                "start_new_session": True,
            }

        popen(cmd, **kwargs)
        return True, None
    except OSError as exc:
        return False, f"無法啟動自動重啟輔助腳本：{exc}"
