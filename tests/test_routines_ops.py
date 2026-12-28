"""Pure-Python tests for Named Routines, Dual-Track Check Alive, Batch Sync & CLI."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

from gitit.cli import build_parser
from gitit.git_ops import GitClient, PullResult
from gitit.routines_cli import run_routine_cli
from gitit.routines_ops import (
    DevPortEntry,
    RunningProcessInfo,
    TrackedProcessRecord,
    check_all_projects_alive,
    check_project_alive,
    derive_alive_signature,
    extract_local_dev_urls,
    inspect_routine_script_alerts,
    list_dev_listening_ports,
    load_tracked_pids,
    parse_lsof_listening_ports,
    parse_netstat_listening_ports,
    refresh_routine_script_snapshots,
    release_dev_port,
    resolve_routine_items,
    resolve_routine_script_steps,
    run_routine,
    save_tracked_pids,
    spawn_detached_project_command,
    stop_tracked_project,
    summarize_routine_counts,
    sync_routine,
)
from gitit.workspace import (
    AppearanceConfig,
    RootScanMode,
    RoutineDef,
    RoutineItemDef,
    RoutineScriptStep,
    WorkspaceConfig,
    WorkspaceRoot,
    delete_routine,
    discover_workspace,
    find_routine,
    load_workspace_config,
    normalize_project_key,
    save_workspace_config,
    slugify_routine_id,
    upsert_routine,
)


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(
        ["git", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )


def _init_repo_with_origin(tmp_path: Path, name: str) -> Path:
    repo = tmp_path / "ws" / "cat" / name
    repo.mkdir(parents=True)
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.name", "Test User")
    _git(repo, "config", "user.email", "test@example.com")
    (repo / "README.md").write_text(f"# {name}\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "🎉 init(init): initial commit")
    _git(repo, "remote", "add", "origin", "https://example.invalid/demo.git")
    _git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    _git(repo, "config", "branch.main.remote", "origin")
    _git(repo, "config", "branch.main.merge", "refs/heads/main")
    return repo


def test_routine_schema_roundtrip_and_helpers(tmp_path: Path) -> None:
    proj_key = normalize_project_key(tmp_path / "scribe")
    routine = RoutineDef(
        id=slugify_routine_id("Morning Sync"),
        name="Morning Sync",
        items=(
            RoutineItemDef(
                project_key=proj_key,
                sync_git=True,
                launch_enabled=True,
                launch_command=("uv", "run", "scribe", "--dev"),
                launch_in_terminal=False,
                alive_match="scribe",
            ),
        ),
    )
    cfg = WorkspaceConfig(appearance=AppearanceConfig(close_to_tray=True))
    cfg = upsert_routine(cfg, routine)
    assert find_routine(cfg, "morning-sync") == routine
    assert find_routine(cfg, "MORNING SYNC") == routine

    cfg_path = tmp_path / "workspace.json"
    save_workspace_config(cfg, cfg_path)
    loaded, warn = load_workspace_config(cfg_path)
    assert warn is None
    assert loaded.appearance.close_to_tray is True
    assert loaded.routines == (routine,)

    removed = delete_routine(loaded, "morning-sync")
    assert removed.routines == ()


def test_derive_alive_signature_and_dual_track_check_alive(tmp_path: Path) -> None:
    assert derive_alive_signature(("uv", "run", "scribe", "--dev")) == "scribe"
    assert derive_alive_signature(("python", "scripts/bot.py")) == "scripts/bot.py"
    assert derive_alive_signature(("uv", "run", "app"), "custom-app.exe") == "custom-app.exe"

    proj_a = tmp_path / "ws" / "cat" / "alpha"
    proj_b = tmp_path / "ws" / "cat" / "beta"
    proj_c = tmp_path / "ws" / "cat" / "gamma"
    for p in (proj_a, proj_b, proj_c):
        p.mkdir(parents=True)
        (p / "pyproject.toml").write_text("[project]\nname='p'\n", encoding="utf-8")

    pids_path = tmp_path / "running_pids.json"
    key_a = normalize_project_key(proj_a)
    key_b = normalize_project_key(proj_b)
    key_c = normalize_project_key(proj_c)
    save_tracked_pids(
        {
            key_a: TrackedProcessRecord(key_a, pid=1111, command=("alpha",), started_at="now"),
            key_c: TrackedProcessRecord(key_c, pid=9999, command=("gamma",), started_at="now"),
        },
        pids_path,
    )

    procs = (
        RunningProcessInfo(pid=1111, name="python.exe", command_line="python alpha.py"),
        RunningProcessInfo(pid=2222, name="scribe.exe", command_line="scribe --dev"),
        RunningProcessInfo(pid=3333, name="gitit.exe", command_line="gitit routine status scribe"),
    )

    # Track 1 matches tracked PID
    st_a = check_project_alive(
        key_a,
        tracked=load_tracked_pids(pids_path),
        processes=procs,
    )
    assert st_a.alive is True
    assert st_a.matched_by == "tracked_pid"
    assert st_a.pid == 1111

    # Track 2 matches external process & ignores `gitit routine` self-invocation
    st_b = check_project_alive(key_b, signature="scribe", processes=procs)
    assert st_b.alive is True
    assert st_b.matched_by == "process_match"
    assert st_b.pid == 2222

    # Dead tracked PID is pruned by check_all_projects_alive
    cfg = WorkspaceConfig(
        roots=(WorkspaceRoot(id="r1", path=str(tmp_path / "ws"), mode=RootScanMode.CATEGORIZED),),
        routines=(
            RoutineDef(
                id="r1",
                name="Daily",
                items=(RoutineItemDef(project_key=key_b, alive_match="scribe"),),
            ),
        ),
    )
    scan = discover_workspace(cfg)
    alive_map = check_all_projects_alive(
        scan.projects,
        cfg,
        pids_path=pids_path,
        process_probe=lambda: procs,
    )
    assert set(alive_map) == {key_a, key_b}
    assert set(load_tracked_pids(pids_path)) == {key_a}


def test_sync_and_run_routine_with_real_repos_and_duplicate_guard(tmp_path: Path) -> None:
    clean_repo = _init_repo_with_origin(tmp_path, "clean-svc")
    dirty_repo = _init_repo_with_origin(tmp_path, "dirty-svc")
    (dirty_repo / "README.md").write_text("# dirty local edit\n", encoding="utf-8")

    ahead_repo = _init_repo_with_origin(tmp_path, "ahead-svc")
    (ahead_repo / "extra.txt").write_text("local commit\n", encoding="utf-8")
    _git(ahead_repo, "add", ".")
    _git(ahead_repo, "commit", "-m", "✨ feat(core): unpushed commit")

    class SandboxSafePullGitClient(GitClient):
        def pull(self, branch: str) -> PullResult:
            # Avoid invoking MSYS sh.exe in sandbox while testing real repo summary logic
            return PullResult(ok=True, stdout=f"Already up to date ({branch}).")

    cfg = WorkspaceConfig(
        roots=(WorkspaceRoot(id="r1", path=str(tmp_path / "ws"), mode=RootScanMode.CATEGORIZED),)
    )
    scan = discover_workspace(cfg)
    proj_map = {p.key: p for p in scan.projects}

    routine = RoutineDef(
        id="morning",
        name="Morning",
        items=(
            RoutineItemDef(
                project_key=normalize_project_key(clean_repo),
                sync_git=True,
                launch_enabled=True,
                launch_command=("clean-svc", "--bg"),
                alive_match="clean-svc",
            ),
            RoutineItemDef(
                project_key=normalize_project_key(dirty_repo),
                sync_git=True,
                launch_enabled=True,
                launch_command=("dirty-svc",),
                alive_match="dirty-svc",
            ),
            RoutineItemDef(
                project_key=normalize_project_key(ahead_repo),
                sync_git=True,
                launch_enabled=False,
            ),
        ),
    )

    sync_report = sync_routine(routine, proj_map, git_factory=SandboxSafePullGitClient)
    by_name = {i.project_name: i for i in sync_report.items}
    assert by_name["clean-svc"].status == "synced"
    assert by_name["dirty-svc"].status == "dirty"
    assert by_name["dirty-svc"].needs_attention is True
    assert by_name["ahead-svc"].status == "unpushed"
    assert by_name["ahead-svc"].needs_attention is True

    spawned: list[list[str]] = []

    class FakeProc:
        pid = 4321

    def fake_popen(cmd: list[str], **_kw: Any) -> FakeProc:
        spawned.append(list(cmd))
        return FakeProc()

    pids_path = tmp_path / "running_pids.json"
    procs = (RunningProcessInfo(pid=7777, name="dirty-svc.exe", command_line="dirty-svc"),)
    run_report = run_routine(
        routine,
        proj_map,
        cfg,
        include_sync=False,
        pids_path=pids_path,
        popen=fake_popen,
        which=lambda x: x,
        process_probe=lambda: procs,
    )
    launch_by_name = {i.project_name: i for i in run_report.launches}
    assert launch_by_name["clean-svc"].status == "launched"
    assert launch_by_name["clean-svc"].pid == 4321
    assert launch_by_name["dirty-svc"].status == "already_alive"
    assert spawned == [["clean-svc", "--bg"]]

    # Stopping tracked PID removes it cleanly
    ok, _msg = stop_tracked_project(
        normalize_project_key(clean_repo),
        pids_path=pids_path,
        runner=lambda *_a, **_kw: subprocess.CompletedProcess([], 0, "", ""),
    )
    assert ok is True
    assert load_tracked_pids(pids_path) == {}

    # Detached spawn helper handles missing dir safely
    ok2, pid2, err2 = spawn_detached_project_command(tmp_path / "missing", ("app",))
    assert ok2 is False
    assert pid2 is None
    assert err2 is not None


def test_cli_routine_parser_and_json_output(tmp_path: Path, capsys: Any) -> None:
    parser = build_parser()
    args = parser.parse_args(["routine", "run", "morning", "--no-sync", "--json"])
    assert args.command == "routine"
    assert args.routine_action == "run"
    assert args.name == "morning"
    assert args.no_sync is True
    assert args.json is True

    ws = tmp_path / "ws"
    proj = ws / "cat" / "demo-svc"
    proj.mkdir(parents=True)
    (proj / "pyproject.toml").write_text("[project]\nname='demo'\n", encoding="utf-8")

    cfg_path = tmp_path / "workspace.json"
    cfg = WorkspaceConfig(
        roots=(WorkspaceRoot(id="r1", path=str(ws), mode=RootScanMode.CATEGORIZED),),
        routines=(
            RoutineDef(
                id="morning",
                name="Morning",
                items=(RoutineItemDef(project_key=normalize_project_key(proj), sync_git=False),),
            ),
        ),
    )
    save_workspace_config(cfg, cfg_path)

    assert run_routine_cli("list", as_json=True, config_path=cfg_path) == 0
    listed = json.loads(capsys.readouterr().out)
    assert listed["routines"][0]["id"] == "morning"

    assert (
        run_routine_cli(
            "status",
            name="morning",
            as_json=True,
            config_path=cfg_path,
            process_probe=lambda: (),
        )
        == 0
    )
    status_out = json.loads(capsys.readouterr().out)
    assert status_out["runningCount"] == 0
    assert status_out["projects"][0]["name"] == "demo-svc"


def test_routine_composition_roundtrip_cycle_guard_and_pruning(tmp_path: Path) -> None:
    k_a = normalize_project_key(tmp_path / "alpha")
    k_b = normalize_project_key(tmp_path / "beta")
    k_c = normalize_project_key(tmp_path / "gamma")

    r_sync = RoutineDef(
        id="daily-sync",
        name="Daily Sync",
        items=(RoutineItemDef(project_key=k_a, sync_git=True, launch_enabled=False),),
    )
    r_open = RoutineDef(
        id="start-apps",
        name="Start Apps",
        items=(
            RoutineItemDef(
                project_key=k_b,
                sync_git=False,
                launch_enabled=True,
                launch_command=("beta", "--dev"),
                alive_match="beta",
            ),
            RoutineItemDef(
                project_key=k_a,
                sync_git=False,
                launch_enabled=True,
                launch_command=("alpha",),
            ),
        ),
    )
    r_combo = RoutineDef(
        id="morning-all",
        name="Morning All",
        items=(RoutineItemDef(project_key=k_c, sync_git=True, launch_enabled=False),),
        include_routines=("daily-sync", "start-apps"),
    )

    cfg = WorkspaceConfig(routines=(r_sync, r_open, r_combo))
    resolved = resolve_routine_items(r_combo, cfg)
    by_key = {item.project_key: item for item in resolved}
    assert set(by_key) == {k_a, k_b, k_c}
    # k_a merged sync=True from daily-sync + launch=True from start-apps
    assert by_key[k_a].sync_git is True
    assert by_key[k_a].launch_enabled is True
    assert by_key[k_a].launch_command == ("alpha",)
    assert by_key[k_b].sync_git is False
    assert by_key[k_b].launch_enabled is True
    assert by_key[k_c].sync_git is True
    assert by_key[k_c].launch_enabled is False
    assert summarize_routine_counts(r_combo, cfg) == (2, 2)

    # Round-trip workspace.json preserves includeRoutines
    cfg_path = tmp_path / "workspace.json"
    save_workspace_config(cfg, cfg_path)
    loaded, warn = load_workspace_config(cfg_path)
    assert warn is None
    assert find_routine(loaded, "morning-all").include_routines == ("daily-sync", "start-apps")

    # Deleting sub-routine prunes dangling reference cleanly
    pruned = delete_routine(loaded, "daily-sync")
    assert find_routine(pruned, "morning-all").include_routines == ("start-apps",)

    # Cycle guard prevents infinite recursion on A -> B -> A
    cyc_a = RoutineDef(
        id="cyc-a",
        name="A",
        items=(RoutineItemDef(project_key=k_a, sync_git=True),),
        include_routines=("cyc-b",),
    )
    cyc_b = RoutineDef(
        id="cyc-b",
        name="B",
        items=(RoutineItemDef(project_key=k_b, launch_enabled=True, sync_git=False),),
        include_routines=("cyc-a",),
    )
    cyc_cfg = WorkspaceConfig(routines=(cyc_a, cyc_b))
    assert summarize_routine_counts(cyc_a, cyc_cfg) == (1, 1)


def test_extract_local_dev_urls_strips_ansi_and_normalizes_hosts() -> None:
    sample = (
        "  \x1b[32m➜\x1b[39m  \x1b[1mLocal\x1b[22m:   "
        "\x1b[36mhttp://localhost:\x1b[1m4174\x1b[22m/\x1b[39m\n"
        "  listening on http://0.0.0.0:5173/app, and http://[::1]:8000.\n"
        "  duplicate http://localhost:4174/\n"
        "  invalid http://localhost:99999/ and external https://example.com:8443/\n"
    )
    assert extract_local_dev_urls(sample) == [
        ("http://localhost:4174/", 4174),
        ("http://localhost:5173/app", 5173),
        ("http://localhost:8000", 8000),
    ]


def test_parse_listening_ports_and_filter_dev_only() -> None:
    win_netstat = (
        "  Proto  Local Address          Foreign Address        State           PID\n"
        "  TCP    0.0.0.0:135            0.0.0.0:0              LISTENING       888\n"
        "  TCP    127.0.0.1:4173         0.0.0.0:0              LISTENING       1001\n"
        "  TCP    [::1]:4173             [::]:0                 LISTENING       1001\n"
        "  TCP    [::1]:5173             [::]:0                 LISTENING       2002\n"
        "  TCP    127.0.0.1:8080         0.0.0.0:0              LISTENING       9999\n"
        "  TCP    127.0.0.1:49999        0.0.0.0:0              TIME_WAIT       1001\n"
    )
    assert parse_netstat_listening_ports(win_netstat) == [
        ("0.0.0.0", 135, 888),
        ("127.0.0.1", 4173, 1001),
        ("::1", 4173, 1001),
        ("::1", 5173, 2002),
        ("127.0.0.1", 8080, 9999),
    ]

    posix_lsof = (
        "COMMAND   PID USER   FD   TYPE DEVICE SIZE/OFF NODE NAME\n"
        "node    1001 user   20u  IPv4 0x1234      0t0  TCP 127.0.0.1:4173 (LISTEN)\n"
        "python  3003 user   21u  IPv6 0x5678      0t0  TCP [::1]:8000 (LISTEN)\n"
    )
    assert parse_lsof_listening_ports(posix_lsof) == [
        ("127.0.0.1", 4173, 1001),
        ("::1", 8000, 3003),
    ]

    def _fake_runner(cmd: list[str], **_kwargs: Any) -> subprocess.CompletedProcess[str]:
        if cmd[-1] == "tcp":
            return subprocess.CompletedProcess(cmd, 0, win_netstat, "")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    procs = [
        RunningProcessInfo(pid=888, name="svchost.exe", command_line="svchost -k rpcss"),
        RunningProcessInfo(pid=1001, name="node.exe", command_line="node vite --port 4173"),
        RunningProcessInfo(pid=2002, name="python.exe", command_line="python -m http.server 5173"),
        RunningProcessInfo(pid=9999, name="python.exe", command_line="gitit app"),
    ]
    entries = list_dev_listening_ports(
        runner=_fake_runner,
        process_snapshot=procs,
        platform="win32",
        self_pid=9999,
    )
    assert entries == [
        DevPortEntry(
            port=4173,
            pid=1001,
            process_name="node.exe",
            address="127.0.0.1",
            url="http://localhost:4173/",
            command_line="node vite --port 4173",
        ),
        DevPortEntry(
            port=5173,
            pid=2002,
            process_name="python.exe",
            address="::1",
            url="http://localhost:5173/",
            command_line="python -m http.server 5173",
        ),
    ]

    # release_dev_port refuses self PID and delegates valid PIDs to taskkill
    calls: list[list[str]] = []

    def _kill_runner(cmd: list[str], **_kwargs: Any) -> subprocess.CompletedProcess[str]:
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, "", "")

    ok_self, msg_self = release_dev_port(9999, runner=_kill_runner, platform="win32", self_pid=9999)
    assert ok_self is False
    assert "gitit" in msg_self
    assert calls == []

    ok_kill, _msg_kill = release_dev_port(
        1001, runner=_kill_runner, platform="win32", self_pid=9999
    )
    assert ok_kill is True
    assert calls == [["taskkill", "/PID", "1001", "/T", "/F"]]


def test_routine_script_steps_roundtrip_drift_alerts_and_merge(tmp_path: Path) -> None:
    proj = tmp_path / "web-app"
    proj.mkdir()
    (proj / "pyproject.toml").write_text(
        '[tool.gitit.scripts]\nbuild = "python -c print(1)"\ndev = "python -c print(2)"\n',
        encoding="utf-8",
    )
    key = normalize_project_key(proj)
    cfg = WorkspaceConfig(
        roots=(WorkspaceRoot(id="r1", path=str(tmp_path), mode=RootScanMode.FLAT, max_depth=1),),
    )
    scan = discover_workspace(cfg)
    proj_map = {e.key: e for e in scan.projects}

    r_build = RoutineDef(
        id="build-only",
        name="Build",
        items=(
            RoutineItemDef(
                project_key=key,
                sync_git=False,
                launch_enabled=True,
                launch_mode="live_output",
                launch_scripts=(
                    RoutineScriptStep(
                        script_id="tool.gitit:build",
                        label="build",
                        expected_command=("uv", "run", "python", "-c", "print(1)"),
                    ),
                ),
            ),
        ),
    )
    r_dev = RoutineDef(
        id="dev-and-old",
        name="Dev",
        items=(
            RoutineItemDef(
                project_key=key,
                sync_git=False,
                launch_enabled=True,
                launch_mode="live_output",
                launch_scripts=(
                    RoutineScriptStep(
                        script_id="tool.gitit:build",
                        label="build",
                        expected_command=("uv", "run", "python", "-c", "print(1)"),
                    ),
                    RoutineScriptStep(
                        script_id="tool.gitit:dev",
                        label="dev",
                        expected_command=("uv", "run", "python", "-c", "print(2)"),
                    ),
                ),
            ),
        ),
    )
    r_combo = RoutineDef(
        id="combo",
        name="Combo",
        include_routines=("build-only", "dev-and-old"),
    )
    cfg = WorkspaceConfig(roots=cfg.roots, routines=(r_build, r_dev, r_combo))

    # Round-trip workspace.json preserves launchMode and launchScripts
    cfg_path = tmp_path / "workspace.json"
    save_workspace_config(cfg, cfg_path)
    loaded, warn = load_workspace_config(cfg_path)
    assert warn is None
    loaded_build = find_routine(loaded, "build-only")
    assert loaded_build.items[0].effective_launch_mode == "live_output"
    assert loaded_build.items[0].launch_scripts[0].script_id == "tool.gitit:build"

    # Combined routine merges and deduplicates script steps in order
    merged_items = resolve_routine_items(find_routine(loaded, "combo"), loaded)
    assert len(merged_items) == 1
    assert [s.script_id for s in merged_items[0].launch_scripts] == [
        "tool.gitit:build",
        "tool.gitit:dev",
    ]
    assert inspect_routine_script_alerts(find_routine(loaded, "combo"), proj_map, loaded) == ()

    # Modify `build` command and remove `dev` script -> detects both updated and missing
    (proj / "pyproject.toml").write_text(
        '[tool.gitit.scripts]\nbuild = "python -c print(999)"\n',
        encoding="utf-8",
    )
    alerts = inspect_routine_script_alerts(find_routine(loaded, "combo"), proj_map, loaded)
    assert [(a.script_id, a.kind) for a in alerts] == [
        ("tool.gitit:build", "updated"),
        ("tool.gitit:dev", "missing"),
    ]
    resolved = resolve_routine_script_steps(merged_items[0], proj, "web-app", loaded)
    assert len(resolved.steps) == 1
    assert resolved.steps[0].command == ("uv", "run", "python", "-c", "print(999)")

    # Refreshing snapshots updates expected_command for `build` cleanly
    refreshed_cfg = refresh_routine_script_snapshots(loaded, "combo", proj_map)
    after_alerts = inspect_routine_script_alerts(
        find_routine(refreshed_cfg, "combo"),
        proj_map,
        refreshed_cfg,
    )
    assert [(a.script_id, a.kind) for a in after_alerts] == [("tool.gitit:dev", "missing")]
