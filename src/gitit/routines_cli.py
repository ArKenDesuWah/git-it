"""Pure-Python CLI handlers for `gitit routine` (list / status / sync / run)."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

from gitit.git_ops import GitClient
from gitit.routines_ops import (
    check_all_projects_alive,
    resolve_routine_items,
    run_routine,
    snapshot_running_processes,
    summarize_routine_counts,
    sync_routine,
)
from gitit.workspace import (
    WorkspaceConfig,
    discover_workspace,
    find_routine,
    get_running_pids_path,
    load_workspace_config,
)


def _emit_json(payload: object) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2))


def run_routine_cli(
    action: str,
    *,
    name: str | None = None,
    as_json: bool = False,
    no_sync: bool = False,
    open_conflicts: bool = False,
    config_path: Path | None = None,
    git_factory: Callable[[Path], GitClient] = GitClient,
    open_terminal_cb: Callable[[Path], object] | None = None,
    run_terminal_cb: Callable[[Path, list[str]], tuple[bool, str | None]] | None = None,
    process_probe: Callable[[], object] | None = None,
) -> int:
    """Execute `gitit routine <list|status|sync|run>` and return a POSIX exit code."""
    cfg, warn = load_workspace_config(config_path)
    if warn and not as_json:
        print(f"⚠ {warn}")

    scan = discover_workspace(cfg)
    projects_by_key = {p.key: p for p in scan.projects}
    pids_path = get_running_pids_path(config_path)
    probe = process_probe if process_probe is not None else snapshot_running_processes

    if action == "list":
        return _handle_list(cfg, as_json=as_json)

    if action == "status":
        return _handle_status(
            cfg,
            scan.projects,
            projects_by_key,
            name=name,
            pids_path=pids_path,
            as_json=as_json,
            process_probe=probe,  # type: ignore[arg-type]
        )

    if action == "sync":
        if not name:
            return _error(
                "請指定 Routine 名稱或 ID（例如 `gitit routine sync morning`）。", as_json
            )
        routine = find_routine(cfg, name)
        if routine is None:
            return _error(f"找不到 Routine：{name}", as_json)
        report = sync_routine(routine, projects_by_key, config=cfg, git_factory=git_factory)
        if open_conflicts and open_terminal_cb is not None:
            for item in report.attention_items:
                if item.project_path.is_dir():
                    open_terminal_cb(item.project_path)
        if as_json:
            _emit_json(report.to_dict())
        else:
            print(f"↻ Routine 同步結果：{routine.name}")
            for item in report.items:
                flag = "⚠" if item.needs_attention else "✓"
                print(f"  {flag} {item.project_name} [{item.status}] — {item.detail}")
        return 0

    if action == "run":
        if not name:
            return _error("請指定 Routine 名稱或 ID（例如 `gitit routine run morning`）。", as_json)
        routine = find_routine(cfg, name)
        if routine is None:
            return _error(f"找不到 Routine：{name}", as_json)
        report = run_routine(
            routine,
            projects_by_key,
            cfg,
            include_sync=not no_sync,
            pids_path=pids_path,
            git_factory=git_factory,
            terminal_runner=run_terminal_cb,
            process_probe=probe,  # type: ignore[arg-type]
        )
        if open_conflicts and open_terminal_cb is not None and report.sync_report is not None:
            for item in report.sync_report.attention_items:
                if item.project_path.is_dir():
                    open_terminal_cb(item.project_path)
        if as_json:
            _emit_json(report.to_dict())
        else:
            print(f"⚡ Routine 執行結果：{routine.name}")
            if report.sync_report is not None:
                for item in report.sync_report.items:
                    flag = "⚠" if item.needs_attention else "✓"
                    print(f"  [sync] {flag} {item.project_name} [{item.status}] — {item.detail}")
            for launch in report.launches:
                print(f"  [launch] {launch.project_name} [{launch.status}] — {launch.detail}")
        return 0

    return _error(f"不支援的 routine 子指令：{action}", as_json)


def _error(message: str, as_json: bool) -> int:
    if as_json:
        _emit_json({"ok": False, "error": message})
    else:
        print(f"❌ {message}")
    return 1


def _handle_list(cfg: WorkspaceConfig, *, as_json: bool) -> int:
    if as_json:
        rows = []
        for r in cfg.routines:
            resolved = resolve_routine_items(r, cfg)
            sync_n, launch_n = summarize_routine_counts(r, cfg)
            rows.append(
                {
                    "id": r.id,
                    "name": r.name,
                    "itemCount": len(resolved),
                    "syncCount": sync_n,
                    "launchCount": launch_n,
                    "includeRoutines": list(r.include_routines),
                }
            )
        _emit_json({"routines": rows})
        return 0
    if not cfg.routines:
        print("尚未建立任何 Routine，可在 `gitit app` 的「⚙ 管理 Routine」建立。")
        return 0
    for r in cfg.routines:
        resolved = resolve_routine_items(r, cfg)
        sync_n, launch_n = summarize_routine_counts(r, cfg)
        extra = f", includes={list(r.include_routines)}" if r.include_routines else ""
        print(
            f"- {r.id} ({r.name}): {len(resolved)} projects "
            f"(sync={sync_n}, launch={launch_n}{extra})"
        )
    return 0


def _handle_status(
    cfg: WorkspaceConfig,
    projects: tuple[object, ...],
    projects_by_key: dict[str, object],
    *,
    name: str | None,
    pids_path: Path,
    as_json: bool,
    process_probe: Callable[[], object],
) -> int:
    target_projects = list(projects)
    if name:
        routine = find_routine(cfg, name)
        if routine is None:
            return _error(f"找不到 Routine：{name}", as_json)
        target_projects = [
            projects_by_key[i.project_key]
            for i in routine.items
            if i.project_key in projects_by_key
        ]

    alive_map = check_all_projects_alive(
        target_projects,  # type: ignore[arg-type]
        cfg,
        pids_path=pids_path,
        process_probe=process_probe,  # type: ignore[arg-type]
    )
    entries = []
    for proj in target_projects:
        st = alive_map.get(proj.key)  # type: ignore[attr-defined]
        entries.append(
            {
                "projectKey": proj.key,  # type: ignore[attr-defined]
                "name": proj.name,  # type: ignore[attr-defined]
                "alive": bool(st and st.alive),
                "pid": st.pid if st else None,
                "matchedBy": st.matched_by if st else "",
            }
        )

    if as_json:
        _emit_json({"runningCount": sum(1 for e in entries if e["alive"]), "projects": entries})
        return 0
    running = [e for e in entries if e["alive"]]
    print(f"● Running: {len(running)} / {len(entries)}")
    for e in running:
        print(f"  ● {e['name']} (PID {e['pid']}, {e['matchedBy']})")
    return 0
