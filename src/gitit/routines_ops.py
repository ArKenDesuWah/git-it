"""Pure-Python Application Dock engine: Named Routines, Dual-Track Check Alive & Batch Sync."""

from __future__ import annotations

import contextlib
import csv
import io
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from gitit.git_ops import GitClient, subprocess_no_window_kwargs
from gitit.scripts_ops import discover_project_scripts, resolve_project_executable
from gitit.uv_ops import build_clean_project_env
from gitit.workspace import (
    ProjectEntry,
    RoutineDef,
    RoutineItemDef,
    WorkspaceConfig,
    get_project_custom_scripts,
    get_project_script_order,
    normalize_project_key,
)

_GENERIC_LAUNCHERS = frozenset(
    {
        "uv",
        "uvx",
        "run",
        "tool",
        "python",
        "python3",
        "python.exe",
        "pythonw",
        "pythonw.exe",
        "py",
        "node",
        "node.exe",
        "npm",
        "pnpm",
        "yarn",
        "npx",
        "cmd",
        "cmd.exe",
        "pwsh",
        "pwsh.exe",
        "powershell",
        "powershell.exe",
    }
)
_PIDS_SCHEMA_VERSION = 1


@dataclass(frozen=True)
class RunningProcessInfo:
    """Normalized snapshot entry for an active OS process."""

    pid: int
    name: str
    command_line: str = ""


@dataclass(frozen=True)
class TrackedProcessRecord:
    """PID record persisted for a detached process launched by gitit."""

    project_key: str
    pid: int
    command: tuple[str, ...]
    started_at: str


@dataclass(frozen=True)
class AliveStatus:
    """Result of Dual-Track Check Alive for a single project."""

    alive: bool
    pid: int | None = None
    matched_by: str = ""  # "tracked_pid" | "process_match" | ""
    signature: str = ""


@dataclass(frozen=True)
class RoutineSyncItemResult:
    """Outcome of syncing/checking one project inside a Routine."""

    project_key: str
    project_name: str
    project_path: Path
    status: str  # synced | dirty | unpushed | conflict | local_only | non_git | missing
    detail: str
    needs_attention: bool = False
    ahead: int = 0
    changed_count: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "projectKey": self.project_key,
            "name": self.project_name,
            "path": str(self.project_path),
            "status": self.status,
            "detail": self.detail,
            "needsAttention": self.needs_attention,
            "ahead": self.ahead,
            "changedCount": self.changed_count,
        }


@dataclass(frozen=True)
class RoutineSyncReport:
    """Aggregated outcome of batch-syncing a Routine's project list."""

    routine_id: str
    routine_name: str
    items: tuple[RoutineSyncItemResult, ...]

    @property
    def attention_items(self) -> tuple[RoutineSyncItemResult, ...]:
        return tuple(item for item in self.items if item.needs_attention)

    def to_dict(self) -> dict[str, Any]:
        return {
            "routineId": self.routine_id,
            "routineName": self.routine_name,
            "attentionCount": len(self.attention_items),
            "items": [item.to_dict() for item in self.items],
        }


@dataclass(frozen=True)
class RoutineLaunchItemResult:
    """Outcome of checking alive & launching one project inside a Routine."""

    project_key: str
    project_name: str
    status: str  # already_alive | launched | launched_terminal | no_command | failed | missing
    pid: int | None = None
    command: tuple[str, ...] = ()
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "projectKey": self.project_key,
            "name": self.project_name,
            "status": self.status,
            "pid": self.pid,
            "command": list(self.command),
            "detail": self.detail,
        }


@dataclass(frozen=True)
class RoutineRunReport:
    """Combined outcome of executing a Routine (optional sync + alive-guarded launches)."""

    routine_id: str
    routine_name: str
    sync_report: RoutineSyncReport | None
    launches: tuple[RoutineLaunchItemResult, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "routineId": self.routine_id,
            "routineName": self.routine_name,
            "sync": self.sync_report.to_dict() if self.sync_report is not None else None,
            "launches": [item.to_dict() for item in self.launches],
        }


def load_tracked_pids(path: Path) -> dict[str, TrackedProcessRecord]:
    """Load persisted tracked PIDs, degrading silently on missing or corrupt files."""
    if not path.is_file():
        return {}
    try:
        parsed = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    if not isinstance(parsed, dict):
        return {}
    raw_items = parsed.get("records")
    if not isinstance(raw_items, dict):
        return {}

    result: dict[str, TrackedProcessRecord] = {}
    for raw_key, item in raw_items.items():
        if not isinstance(raw_key, str) or not isinstance(item, dict):
            continue
        raw_pid = item.get("pid")
        if not isinstance(raw_pid, int) or raw_pid <= 0:
            continue
        raw_cmd = item.get("command")
        cmd = (
            tuple(str(tok) for tok in raw_cmd if str(tok).strip())
            if isinstance(raw_cmd, list)
            else ()
        )
        key = normalize_project_key(raw_key)
        result[key] = TrackedProcessRecord(
            project_key=key,
            pid=raw_pid,
            command=cmd,
            started_at=str(item.get("startedAt") or ""),
        )
    return result


def save_tracked_pids(records: dict[str, TrackedProcessRecord], path: Path) -> Path:
    """Persist tracked PID records atomically."""
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = (
        json.dumps(
            {
                "schemaVersion": _PIDS_SCHEMA_VERSION,
                "records": {
                    key: {
                        "pid": rec.pid,
                        "command": list(rec.command),
                        "startedAt": rec.started_at,
                    }
                    for key, rec in sorted(records.items())
                },
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n"
    )
    fd, tmp_name = tempfile.mkstemp(prefix=".pids-", suffix=".tmp", dir=path.parent)
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(payload)
        os.replace(tmp_path, path)
    except Exception:
        with contextlib.suppress(OSError):
            tmp_path.unlink(missing_ok=True)
        raise
    return path


def snapshot_running_processes(
    *,
    runner: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
    platform: str | None = None,
) -> tuple[RunningProcessInfo, ...]:
    """Capture running OS processes safely without `wmic` or `shell=True`."""
    plat = platform or sys.platform
    self_pid = os.getpid()
    if plat == "win32":
        ps_cmd = [
            "powershell.exe",
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; "
            "Get-CimInstance Win32_Process | "
            "Select-Object ProcessId,Name,CommandLine | ConvertTo-Json -Compress",
        ]
        try:
            res = runner(
                ps_cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=4,
                check=False,
                **subprocess_no_window_kwargs(),
            )
            if res.returncode == 0 and res.stdout.strip():
                raw = json.loads(res.stdout)
                entries = raw if isinstance(raw, list) else [raw]
                procs: list[RunningProcessInfo] = []
                for item in entries:
                    if not isinstance(item, dict):
                        continue
                    pid = item.get("ProcessId")
                    if not isinstance(pid, int) or pid <= 0 or pid == self_pid:
                        continue
                    procs.append(
                        RunningProcessInfo(
                            pid=pid,
                            name=str(item.get("Name") or ""),
                            command_line=str(item.get("CommandLine") or ""),
                        )
                    )
                return tuple(procs)
        except (OSError, subprocess.SubprocessError, json.JSONDecodeError, ValueError):
            pass

        # Fallback: tasklist CSV (no wmic, no shell=True)
        try:
            res = runner(
                ["tasklist", "/FO", "CSV", "/NH"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=4,
                check=False,
                **subprocess_no_window_kwargs(),
            )
            if res.returncode == 0 and res.stdout.strip():
                procs = []
                for row in csv.reader(io.StringIO(res.stdout)):
                    if len(row) >= 2 and row[1].strip().isdigit():
                        pid = int(row[1].strip())
                        if pid != self_pid:
                            procs.append(RunningProcessInfo(pid=pid, name=row[0].strip()))
                return tuple(procs)
        except (OSError, subprocess.SubprocessError, ValueError):
            pass
        return ()

    # POSIX fallback
    try:
        res = runner(
            ["ps", "-eo", "pid=,comm=,args="],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=4,
            check=False,
        )
        if res.returncode == 0:
            procs = []
            for line in res.stdout.splitlines():
                parts = line.strip().split(None, 2)
                if len(parts) >= 2 and parts[0].isdigit():
                    pid = int(parts[0])
                    if pid != self_pid:
                        procs.append(
                            RunningProcessInfo(
                                pid=pid,
                                name=parts[1],
                                command_line=parts[2] if len(parts) >= 3 else "",
                            )
                        )
            return tuple(procs)
    except (OSError, subprocess.SubprocessError, ValueError):
        pass
    return ()


def derive_alive_signature(command: Sequence[str], explicit_match: str = "") -> str:
    """Derive a concise process-matching signature from an explicit hint or command args."""
    if explicit_match.strip():
        return explicit_match.strip()
    for raw in command:
        tok = raw.strip().strip('"').strip("'")
        if not tok or tok.startswith("-"):
            continue
        low = Path(tok).name.casefold()
        if low in _GENERIC_LAUNCHERS:
            continue
        return tok
    return ""


def resolve_item_launch_command(
    item: RoutineItemDef,
    project_dir: Path,
    config: WorkspaceConfig,
) -> tuple[str, ...]:
    """Return explicit routine launch command, falling back to the project's top script."""
    if item.launch_command:
        return tuple(item.launch_command)
    scripts = discover_project_scripts(
        project_dir,
        custom_scripts=get_project_custom_scripts(config, item.project_key),
        script_order=get_project_script_order(config, item.project_key),
    )
    if scripts:
        return scripts[0].command
    return ()


def _matches_process_signature(proc: RunningProcessInfo, signature: str) -> bool:
    needle = signature.strip().casefold()
    if not needle:
        return False

    # Never self-match `gitit routine ...` CLI invocations
    cmd_low = proc.command_line.casefold()
    if "gitit routine" in cmd_low:
        return False

    sig_stem = Path(signature.strip()).stem.casefold()
    proc_stem = Path(proc.name).stem.casefold()
    if sig_stem and proc_stem and proc_stem == sig_stem:
        return True

    return needle in cmd_low


def check_project_alive(
    project_key: str,
    *,
    signature: str = "",
    tracked: dict[str, TrackedProcessRecord] | None = None,
    processes: Sequence[RunningProcessInfo] | None = None,
    process_probe: Callable[[], Sequence[RunningProcessInfo]] = snapshot_running_processes,
) -> AliveStatus:
    """Dual-Track Check Alive: Track 1 (tracked PID) + Track 2 (safe OS process match)."""
    procs = list(processes) if processes is not None else list(process_probe())
    by_pid = {p.pid: p for p in procs}

    norm_key = normalize_project_key(project_key)
    if tracked and norm_key in tracked:
        rec = tracked[norm_key]
        if rec.pid in by_pid:
            return AliveStatus(
                alive=True,
                pid=rec.pid,
                matched_by="tracked_pid",
                signature=signature,
            )

    if signature.strip():
        for proc in procs:
            if _matches_process_signature(proc, signature):
                return AliveStatus(
                    alive=True,
                    pid=proc.pid,
                    matched_by="process_match",
                    signature=signature,
                )

    return AliveStatus(alive=False, signature=signature)


def check_all_projects_alive(
    projects: Sequence[ProjectEntry],
    config: WorkspaceConfig,
    *,
    pids_path: Path | None = None,
    process_probe: Callable[[], Sequence[RunningProcessInfo]] = snapshot_running_processes,
) -> dict[str, AliveStatus]:
    """Probe all projects using a single OS process snapshot and prune stale tracked PIDs."""
    procs = list(process_probe())
    alive_pids = {p.pid for p in procs}

    tracked = load_tracked_pids(pids_path) if pids_path is not None else {}
    if pids_path is not None and tracked:
        pruned = {k: rec for k, rec in tracked.items() if rec.pid in alive_pids}
        if len(pruned) != len(tracked):
            with contextlib.suppress(OSError):
                save_tracked_pids(pruned, pids_path)
            tracked = pruned

    # Gather explicit routine signatures first
    signatures: dict[str, str] = {}
    for routine in config.routines:
        for item in routine.items:
            if item.project_key in signatures:
                continue
            if item.alive_match.strip():
                signatures[item.project_key] = item.alive_match.strip()
            elif item.launch_command:
                sig = derive_alive_signature(item.launch_command)
                if sig:
                    signatures[item.project_key] = sig

    results: dict[str, AliveStatus] = {}
    for entry in projects:
        sig = signatures.get(entry.key, "")
        if not sig:
            custom_scripts = get_project_custom_scripts(config, entry.key)
            if custom_scripts:
                sig = derive_alive_signature(custom_scripts[0].command)
            elif entry.key in tracked:
                sig = derive_alive_signature(tracked[entry.key].command)
        status = check_project_alive(
            entry.key,
            signature=sig,
            tracked=tracked,
            processes=procs,
        )
        if status.alive:
            results[entry.key] = status
    return results


def spawn_detached_project_command(
    project_dir: Path,
    command: Sequence[str],
    *,
    pids_path: Path | None = None,
    popen: Callable[..., Any] = subprocess.Popen,
    which: Callable[[str], str | None] = shutil.which,
) -> tuple[bool, int | None, str | None]:
    """Launch a command detached in background without `shell=True` and persist its PID."""
    if not project_dir.is_dir():
        return False, None, f"目標資料夾不存在：{project_dir}"
    args = [str(tok) for tok in command if str(tok).strip()]
    if not args:
        return False, None, "尚未設定啟動指令。"

    resolved_exe = resolve_project_executable(project_dir, args[0], which=which)
    cmd = [resolved_exe, *args[1:]] if resolved_exe else args

    kwargs: dict[str, Any] = {
        "cwd": project_dir,
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
    }
    clean_env = build_clean_project_env(project_dir)
    if clean_env != dict(os.environ):
        kwargs["env"] = clean_env

    if sys.platform == "win32":
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(
            subprocess, "CREATE_NEW_PROCESS_GROUP", 0
        )
        if flags:
            kwargs["creationflags"] = flags
    else:
        kwargs["start_new_session"] = True

    try:
        proc = popen(cmd, **kwargs)
    except FileNotFoundError:
        return False, None, f"找不到執行檔 '{args[0]}'"
    except OSError as exc:
        return False, None, f"無法啟動 '{args[0]}'：{exc}"

    pid = getattr(proc, "pid", None)
    if isinstance(pid, int) and pid > 0 and pids_path is not None:
        key = normalize_project_key(project_dir)
        records = load_tracked_pids(pids_path)
        records[key] = TrackedProcessRecord(
            project_key=key,
            pid=pid,
            command=tuple(args),
            started_at=datetime.now().astimezone().isoformat(timespec="seconds"),
        )
        with contextlib.suppress(OSError):
            save_tracked_pids(records, pids_path)
    return True, pid if isinstance(pid, int) else None, None


def stop_tracked_project(
    project_key: str,
    *,
    pids_path: Path,
    runner: Callable[..., Any] = subprocess.run,
) -> tuple[bool, str]:
    """Terminate a detached process previously launched and tracked by gitit."""
    key = normalize_project_key(project_key)
    records = load_tracked_pids(pids_path)
    rec = records.get(key)
    if rec is None:
        return False, "此程序非由 gitit 追蹤啟動，無法自動停止。"

    try:
        if sys.platform == "win32":
            runner(
                ["taskkill", "/PID", str(rec.pid), "/T", "/F"],
                capture_output=True,
                text=True,
                check=False,
                timeout=5,
                **subprocess_no_window_kwargs(),
            )
        else:
            os.kill(rec.pid, signal.SIGTERM)
    except OSError:
        pass

    records.pop(key, None)
    with contextlib.suppress(OSError):
        save_tracked_pids(records, pids_path)
    return True, f"已停止並移除追蹤程序（PID {rec.pid}）。"


def resolve_routine_items(
    routine: RoutineDef,
    config: WorkspaceConfig | None = None,
    *,
    routines_by_id: dict[str, RoutineDef] | None = None,
) -> tuple[RoutineItemDef, ...]:
    """Flatten sub-routines and direct items with cycle protection and per-project merge."""
    lookup: dict[str, RoutineDef] = (
        dict(routines_by_id)
        if routines_by_id is not None
        else ({r.id: r for r in config.routines} if config is not None else {})
    )
    merged: dict[str, RoutineItemDef] = {}
    order: list[str] = []
    visited: set[str] = set()

    def _visit(current: RoutineDef) -> None:
        if current.id in visited:
            return
        visited.add(current.id)
        for sub_id in current.include_routines:
            sub = lookup.get(sub_id)
            if sub is not None and sub.id not in visited:
                _visit(sub)
        for item in current.items:
            key = normalize_project_key(item.project_key)
            prev = merged.get(key)
            if prev is None:
                merged[key] = RoutineItemDef(
                    project_key=key,
                    sync_git=bool(item.sync_git),
                    launch_enabled=bool(item.launch_enabled),
                    launch_command=tuple(item.launch_command),
                    launch_in_terminal=bool(item.launch_in_terminal),
                    alive_match=item.alive_match.strip(),
                )
                order.append(key)
            else:
                launch_on = prev.launch_enabled or bool(item.launch_enabled)
                if item.launch_enabled:
                    cmd = tuple(item.launch_command) or prev.launch_command
                    in_term = bool(item.launch_in_terminal)
                    alive = item.alive_match.strip() or prev.alive_match
                else:
                    cmd = prev.launch_command
                    in_term = prev.launch_in_terminal
                    alive = prev.alive_match
                merged[key] = RoutineItemDef(
                    project_key=key,
                    sync_git=prev.sync_git or bool(item.sync_git),
                    launch_enabled=launch_on,
                    launch_command=cmd,
                    launch_in_terminal=in_term,
                    alive_match=alive,
                )

    _visit(routine)
    return tuple(merged[k] for k in order)


def summarize_routine_counts(
    routine: RoutineDef,
    config: WorkspaceConfig | None = None,
    *,
    routines_by_id: dict[str, RoutineDef] | None = None,
) -> tuple[int, int]:
    """Return `(sync_count, launch_count)` across resolved routine + sub-routine items."""
    resolved = resolve_routine_items(routine, config, routines_by_id=routines_by_id)
    sync_n = sum(1 for item in resolved if item.sync_git)
    launch_n = sum(1 for item in resolved if item.launch_enabled)
    return sync_n, launch_n


def sync_routine(
    routine: RoutineDef,
    projects_by_key: dict[str, ProjectEntry],
    *,
    config: WorkspaceConfig | None = None,
    git_factory: Callable[[Path], GitClient] = GitClient,
) -> RoutineSyncReport:
    """Safely check/pull every `sync_git` project in a Routine without destroying local edits."""
    results: list[RoutineSyncItemResult] = []
    for item in resolve_routine_items(routine, config):
        if not item.sync_git:
            continue
        entry = projects_by_key.get(normalize_project_key(item.project_key))
        if entry is None or not entry.path.is_dir():
            results.append(
                RoutineSyncItemResult(
                    project_key=item.project_key,
                    project_name=entry.name if entry else Path(item.project_key).name,
                    project_path=entry.path if entry else Path(item.project_key),
                    status="missing",
                    detail="專案資料夾不存在",
                    needs_attention=True,
                )
            )
            continue

        git = git_factory(entry.path)
        summary = git.get_repo_summary()
        if not summary.is_repo:
            results.append(
                RoutineSyncItemResult(
                    project_key=entry.key,
                    project_name=entry.name,
                    project_path=entry.path,
                    status="non_git",
                    detail="非 Git 倉庫",
                )
            )
            continue

        if summary.changed_count > 0:
            results.append(
                RoutineSyncItemResult(
                    project_key=entry.key,
                    project_name=entry.name,
                    project_path=entry.path,
                    status="dirty",
                    detail=f"{summary.changed_count} 個未提交變更（已略過 Pull 保護工作目錄）",
                    needs_attention=True,
                    ahead=summary.ahead,
                    changed_count=summary.changed_count,
                )
            )
            continue

        if not summary.has_remote:
            results.append(
                RoutineSyncItemResult(
                    project_key=entry.key,
                    project_name=entry.name,
                    project_path=entry.path,
                    status="local_only",
                    detail="僅本機倉庫（未設定遠端）",
                )
            )
            continue

        if summary.branch and (summary.upstream or summary.has_remote):
            pull_res = git.pull(summary.branch)
            if not pull_res.ok:
                results.append(
                    RoutineSyncItemResult(
                        project_key=entry.key,
                        project_name=entry.name,
                        project_path=entry.path,
                        status="conflict",
                        detail=pull_res.stderr.strip() or "Safe Pull 失敗或需手動解決衝突",
                        needs_attention=True,
                        ahead=summary.ahead,
                    )
                )
                continue
            summary = git.get_repo_summary()

        if summary.ahead > 0:
            results.append(
                RoutineSyncItemResult(
                    project_key=entry.key,
                    project_name=entry.name,
                    project_path=entry.path,
                    status="unpushed",
                    detail=f"尚有 ↑{summary.ahead} 個未推送 Commit",
                    needs_attention=True,
                    ahead=summary.ahead,
                )
            )
            continue

        results.append(
            RoutineSyncItemResult(
                project_key=entry.key,
                project_name=entry.name,
                project_path=entry.path,
                status="synced",
                detail="已同步最新",
            )
        )

    return RoutineSyncReport(
        routine_id=routine.id,
        routine_name=routine.name,
        items=tuple(results),
    )


def run_routine(
    routine: RoutineDef,
    projects_by_key: dict[str, ProjectEntry],
    config: WorkspaceConfig,
    *,
    include_sync: bool = True,
    pids_path: Path | None = None,
    git_factory: Callable[[Path], GitClient] = GitClient,
    terminal_runner: Callable[[Path, list[str]], tuple[bool, str | None]] | None = None,
    popen: Callable[..., Any] = subprocess.Popen,
    which: Callable[[str], str | None] = shutil.which,
    process_probe: Callable[[], Sequence[RunningProcessInfo]] = snapshot_running_processes,
) -> RoutineRunReport:
    """Execute a Routine: optional batch Git sync followed by alive-guarded app launches."""
    sync_report = (
        sync_routine(routine, projects_by_key, config=config, git_factory=git_factory)
        if include_sync
        else None
    )

    resolved_items = resolve_routine_items(routine, config)
    launch_items = [item for item in resolved_items if item.launch_enabled]
    if not launch_items:
        return RoutineRunReport(
            routine_id=routine.id,
            routine_name=routine.name,
            sync_report=sync_report,
            launches=(),
        )

    procs = list(process_probe())
    tracked = load_tracked_pids(pids_path) if pids_path is not None else {}
    launches: list[RoutineLaunchItemResult] = []

    for item in launch_items:
        entry = projects_by_key.get(normalize_project_key(item.project_key))
        if entry is None or not entry.path.is_dir():
            launches.append(
                RoutineLaunchItemResult(
                    project_key=item.project_key,
                    project_name=entry.name if entry else Path(item.project_key).name,
                    status="missing",
                    detail="專案資料夾不存在",
                )
            )
            continue

        cmd = resolve_item_launch_command(item, entry.path, config)
        if not cmd:
            launches.append(
                RoutineLaunchItemResult(
                    project_key=entry.key,
                    project_name=entry.name,
                    status="no_command",
                    detail="未設定啟動指令且專案無可用腳本",
                )
            )
            continue

        sig = derive_alive_signature(cmd, item.alive_match)
        alive = check_project_alive(
            entry.key,
            signature=sig,
            tracked=tracked,
            processes=procs,
        )
        if alive.alive:
            launches.append(
                RoutineLaunchItemResult(
                    project_key=entry.key,
                    project_name=entry.name,
                    status="already_alive",
                    pid=alive.pid,
                    command=cmd,
                    detail=f"已在執行中（{alive.matched_by}, PID {alive.pid}）",
                )
            )
            continue

        if item.launch_in_terminal and terminal_runner is not None:
            ok, err = terminal_runner(entry.path, list(cmd))
            launches.append(
                RoutineLaunchItemResult(
                    project_key=entry.key,
                    project_name=entry.name,
                    status="launched_terminal" if ok else "failed",
                    command=cmd,
                    detail="已在外部終端機啟動" if ok else (err or "終端機啟動失敗"),
                )
            )
            continue

        ok, pid, err = spawn_detached_project_command(
            entry.path,
            cmd,
            pids_path=pids_path,
            popen=popen,
            which=which,
        )
        launches.append(
            RoutineLaunchItemResult(
                project_key=entry.key,
                project_name=entry.name,
                status="launched" if ok else "failed",
                pid=pid,
                command=cmd,
                detail=f"已背景啟動（PID {pid}）" if ok else (err or "啟動失敗"),
            )
        )

    return RoutineRunReport(
        routine_id=routine.id,
        routine_name=routine.name,
        sync_report=sync_report,
        launches=tuple(launches),
    )
