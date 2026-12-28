"""Tests for safe self-update (`git pull --ff-only`) and detached auto-restart helpers."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from typing import Any

from gitit.git_ops import GitClient, PullResult
from gitit.platform.self_update import (
    build_relaunch_command,
    detect_self_repo_dir,
    pull_self_update,
    render_posix_restart_script,
    render_windows_restart_script,
    spawn_self_restart_helper,
)


def _git(cwd: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    return proc.stdout.strip()


def _init_self_repo_with_history(tmp_path: Path) -> tuple[Path, str, str, str]:
    """Create a real local gitit repo plus commit hashes without spawning MSYS `sh.exe`."""
    repo = tmp_path / "gitit-local"
    repo.mkdir()
    _git(repo, "init", "-b", "master")
    _git(repo, "config", "user.name", "Test User")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "remote", "add", "origin", "https://example.com/gitit.git")

    (repo / "pyproject.toml").write_text(
        '[project]\nname = "gitit"\nversion = "0.2.0"\n',
        encoding="utf-8",
    )
    src_pkg = repo / "src" / "gitit"
    src_pkg.mkdir(parents=True)
    (src_pkg / "sample.py").write_text("VALUE = 1\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "initial")
    c_init = _git(repo, "rev-parse", "HEAD")

    (src_pkg / "sample.py").write_text("VALUE = 2\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "code update")
    c_code = _git(repo, "rev-parse", "HEAD")

    (repo / "pyproject.toml").write_text(
        '[project]\nname = "gitit"\nversion = "0.2.1"\n',
        encoding="utf-8",
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "bump version")
    c_deps = _git(repo, "rev-parse", "HEAD")

    # Rewind master back to initial commit for deterministic fast-forward pulls
    _git(repo, "reset", "--hard", c_init)
    return repo, c_init, c_code, c_deps


def test_detect_self_repo_dir_finds_real_repo_and_rejects_unrelated(tmp_path: Path) -> None:
    detected = detect_self_repo_dir()
    assert detected is not None
    assert (detected / "pyproject.toml").is_file()
    assert (detected / ".git").exists()

    unrelated = tmp_path / "other"
    unrelated.mkdir()
    (unrelated / "pyproject.toml").write_text('[project]\nname = "other"\n', encoding="utf-8")
    assert detect_self_repo_dir(unrelated / "file.py") is None


def test_git_client_pull_ff_only_builds_exact_command(tmp_path: Path, monkeypatch: Any) -> None:
    recorded: list[list[str]] = []
    client = GitClient(tmp_path)

    def fake_run(cmd: list[str], **_kwargs: Any) -> subprocess.CompletedProcess[str]:
        recorded.append(list(cmd))
        return subprocess.CompletedProcess(cmd, 0, stdout="Already up to date.\n", stderr="")

    monkeypatch.setattr(client, "_run", fake_run)
    res = client.pull_ff_only("master")
    assert res.ok is True
    assert recorded == [["git", "pull", "--ff-only", "origin", "master"]]


def test_pull_self_update_handles_uptodate_code_deps_and_divergence(tmp_path: Path) -> None:
    repo, c_init, c_code, c_deps = _init_self_repo_with_history(tmp_path)
    targets: list[str | None] = [None, c_code, c_deps, "DIVERGE"]

    class FakeRemoteGitClient(GitClient):
        def pull_ff_only(self, branch: str | None = None) -> PullResult:
            nxt = targets.pop(0)
            if nxt == "DIVERGE":
                return PullResult(
                    ok=False,
                    stderr="fatal: Not possible to fast-forward, aborting.",
                )
            if nxt is not None:
                _git(self.cwd, "merge", "--ff-only", nxt)
            return PullResult(ok=True, stdout="ok")

    # 1. Already up to date
    res0 = pull_self_update(repo, git_factory=FakeRemoteGitClient)
    assert res0.ok is True
    assert res0.updated is False
    assert res0.needs_sync is False
    assert res0.head_before == c_init

    # 2. Code-only update -> updated=True, needs_sync=False
    res1 = pull_self_update(repo, git_factory=FakeRemoteGitClient)
    assert res1.ok is True
    assert res1.updated is True
    assert res1.needs_sync is False
    assert res1.head_after == c_code
    assert "src/gitit/sample.py" in res1.changed_files

    # 3. Dependency update touching pyproject.toml -> needs_sync=True
    res2 = pull_self_update(repo, git_factory=FakeRemoteGitClient)
    assert res2.ok is True
    assert res2.updated is True
    assert res2.needs_sync is True
    assert res2.head_after == c_deps
    assert "pyproject.toml" in res2.changed_files

    # 4. Diverged local commit -> refused safely without touching HEAD
    res3 = pull_self_update(repo, git_factory=FakeRemoteGitClient)
    assert res3.ok is False
    assert res3.updated is False
    assert _git(repo, "rev-parse", "HEAD") == c_deps


def test_restart_script_builders_and_spawner_use_detached_external_shell(tmp_path: Path) -> None:
    repo = tmp_path / "gitit-repo"
    scripts_dir = repo / ".venv" / "Scripts"
    scripts_dir.mkdir(parents=True)
    gui_exe = scripts_dir / "gitit-app.exe"
    gui_exe.write_bytes(b"MZ")
    py_exe = scripts_dir / "python.exe"
    py_exe.write_bytes(b"MZ")
    active_proj = tmp_path / "my app"

    cmd, mode = build_relaunch_command(
        repo,
        active_project=active_proj,
        executable=py_exe,
        platform="win32",
    )
    assert mode == "project_venv"
    assert cmd == [str(gui_exe), "--project", str(active_proj)]

    ps_body = render_windows_restart_script(
        wait_pid=4242,
        repo_dir=repo,
        relaunch_cmd=cmd,
        needs_sync=True,
        sync_mode="project_venv",
        uv_exe="C:/Tools/uv.exe",
    )
    assert "Wait-Process -Id 4242" in ps_body
    assert "sync --locked --dev" in ps_body
    assert "Start-Process -FilePath" in ps_body
    assert "Remove-Item -LiteralPath $PSCommandPath" in ps_body

    sh_body = render_posix_restart_script(
        wait_pid=4242,
        repo_dir=repo,
        relaunch_cmd=["/usr/bin/gitit-app", "--project", "/tmp/my app"],
        needs_sync=True,
        sync_mode="uv_tool",
        uv_exe="/usr/bin/uv",
    )
    assert "PID=4242" in sh_body
    assert "tool install --editable '.[app]' --force" in sh_body
    assert "nohup /usr/bin/gitit-app --project '/tmp/my app'" in sh_body

    spawned: list[tuple[list[str], dict[str, Any]]] = []

    def fake_popen(argv: list[str], **kwargs: Any) -> object:
        spawned.append((list(argv), dict(kwargs)))
        return object()

    ok, err = spawn_self_restart_helper(
        repo,
        wait_pid=9999,
        active_project=active_proj,
        needs_sync=True,
        executable=py_exe,
        platform="win32",
        temp_dir=tmp_path / "tmp",
        popen=fake_popen,
        which=lambda name: "C:/Windows/pwsh.exe" if name == "pwsh" else "C:/Tools/uv.exe",
    )
    assert ok is True
    assert err is None
    assert len(spawned) == 1
    argv, kwargs = spawned[0]
    assert argv[0] == "C:/Windows/pwsh.exe"
    assert "-File" in argv
    assert "shell" not in kwargs
    script_file = Path(argv[-1])
    assert script_file.is_file()
    assert ".venv" not in argv[0]


def test_main_window_self_update_button_and_running_guard(qtbot: Any, tmp_path: Path) -> None:
    from gitit.desktop.main_window import DevManagerWindow
    from gitit.workspace import AppearanceConfig, RootScanMode, WorkspaceConfig, WorkspaceRoot

    repo, _c_init, _c_code, c_deps = _init_self_repo_with_history(tmp_path)
    proj_dir = tmp_path / "workspace" / "demo-proj"
    proj_dir.mkdir(parents=True)
    (proj_dir / ".git").mkdir()

    pull_targets: list[str | None] = [None, c_deps]

    class FakeRemoteGitClient(GitClient):
        def pull_ff_only(self, branch: str | None = None) -> PullResult:
            nxt = pull_targets.pop(0) if pull_targets else None
            if nxt is not None:
                _git(self.cwd, "merge", "--ff-only", nxt)
            return PullResult(ok=True, stdout="ok")

    cfg = WorkspaceConfig(
        roots=(
            WorkspaceRoot(
                id="r1",
                path=str(tmp_path / "workspace"),
                mode=RootScanMode.FLAT,
                max_depth=1,
            ),
        ),
        appearance=AppearanceConfig(refresh_on_focus=False, sync_portfolio_on_startup=False),
    )
    restarts: list[tuple[Path, bool]] = []
    confirm_decisions: list[bool] = [False, True]

    def fake_spawner(repo_dir: Path, **kwargs: Any) -> tuple[bool, str | None]:
        restarts.append((repo_dir, bool(kwargs.get("needs_sync"))))
        return True, None

    window = DevManagerWindow(
        config=cfg,
        config_path=tmp_path / "workspace.json",
        git_factory=FakeRemoteGitClient,
        self_repo_dir=repo,
        self_restart_spawner=fake_spawner,
        confirm_close_running=lambda _sessions: confirm_decisions.pop(0),
    )
    qtbot.addWidget(window)
    window.show()
    assert window.self_update_btn.isVisible() is True

    # 1. Already up to date -> no restart spawned, window stays open
    assert window.trigger_self_update() is True
    qtbot.waitUntil(lambda: not window._self_update_busy, timeout=5000)
    assert restarts == []
    assert window.isVisible() is True

    # 2. Dependency update available while a Live Output console is running; user cancels restart
    assert window.select_project_by_path(proj_dir) is True
    window.tabs.setCurrentWidget(window.scripts_env_view)
    assert window.scripts_env_view.run_command_inline(
        [sys.executable, "-c", "import time; print('UP', flush=True); time.sleep(30)"]
    )
    qtbot.waitUntil(lambda: "UP" in window.scripts_env_view.console_viewer.toPlainText())

    assert window.trigger_self_update() is True
    qtbot.waitUntil(lambda: not window._self_update_busy, timeout=5000)
    assert restarts == []
    assert window.isVisible() is True
    assert window.scripts_env_view.is_process_running is True

    # 3. Force sync restart with confirmation -> spawns helper with needs_sync=True and closes
    assert window.trigger_self_update(force_sync_restart=True) is True
    assert restarts == [(repo, True)]
    assert window.isVisible() is False
    assert window.scripts_env_view.is_project_running(proj_dir) is False


def test_format_self_restart_prompt_and_idle_confirmation(qtbot: Any, tmp_path: Path) -> None:
    from gitit.desktop.main_window import DevManagerWindow, _format_self_restart_prompt
    from gitit.desktop.scripts_env_view import RunningInlineSession
    from gitit.platform.self_update import SelfUpdateResult
    from gitit.workspace import AppearanceConfig, RootScanMode, WorkspaceConfig, WorkspaceRoot

    # 1. Dependency update with >5 changed files and no running sessions
    res = SelfUpdateResult(
        ok=True,
        updated=True,
        needs_sync=True,
        head_before="1111111abcdef",
        head_after="2222222fedcba",
        changed_files=tuple(f"src/file_{i}.py" for i in range(7)),
        message="updated",
    )
    title, body = _format_self_restart_prompt(res, ())
    assert title == "gitit 已拉取最新更新"
    assert "1111111 → 2222222" in body
    assert "共變更 7 個檔案" in body
    assert "src/file_0.py" in body
    assert "src/file_4.py" in body
    assert "src/file_5.py" not in body
    assert "… 另有 2 個檔案" in body
    assert "uv sync" in body
    assert "外部終端機與背景 Dock 啟動的獨立服務不受影響" in body
    assert "Live Output 仍在執行中" not in body

    # 2. Running Live Output sessions warning
    sessions = [
        RunningInlineSession(
            project_key="demo",
            project_name="demo-web",
            command="npm run dev",
            pid=4321,
        )
    ]
    _, running_body = _format_self_restart_prompt(res, sessions)
    assert "目前有 1 個專案的 Live Output 仍在執行中" in running_body
    assert "demo-web: npm run dev (PID 4321)" in running_body
    assert "終止這些 Live Output 行程樹並釋放對應的 Port" in running_body
    assert "外部終端機與背景 Dock 啟動的獨立服務不受影響" in running_body

    # 3. Force sync prompt
    sync_title, sync_body = _format_self_restart_prompt(None, (), force_sync=True)
    assert sync_title == "確認同步套件並重啟 gitit"
    assert "uv sync" in sync_body
    assert "外部終端機與背景 Dock 啟動的獨立服務不受影響" in sync_body

    # 4. GUI: with NO running Live Output sessions, user still gets confirmation dialog
    repo, _c_init, c_code, _c_deps = _init_self_repo_with_history(tmp_path)
    targets = [c_code]

    class FakeRemoteGitClient(GitClient):
        def pull_ff_only(self, branch: str | None = None) -> PullResult:
            nxt = targets.pop(0) if targets else None
            if nxt is not None:
                _git(self.cwd, "merge", "--ff-only", nxt)
            return PullResult(ok=True, stdout="ok")

    cfg = WorkspaceConfig(
        roots=(
            WorkspaceRoot(
                id="r1",
                path=str(tmp_path),
                mode=RootScanMode.FLAT,
                max_depth=1,
            ),
        ),
        appearance=AppearanceConfig(refresh_on_focus=False, sync_portfolio_on_startup=False),
    )
    prompts: list[tuple[SelfUpdateResult | None, int]] = []
    decisions: list[bool] = [False, True]
    restarts: list[tuple[Path, bool]] = []

    def fake_confirm(
        update_result: SelfUpdateResult | None,
        running_items: Any,
    ) -> bool:
        prompts.append((update_result, len(running_items)))
        return decisions.pop(0)

    def fake_spawner(repo_dir: Path, **kwargs: Any) -> tuple[bool, str | None]:
        restarts.append((repo_dir, bool(kwargs.get("needs_sync"))))
        return True, None

    window = DevManagerWindow(
        config=cfg,
        config_path=tmp_path / "workspace.json",
        git_factory=FakeRemoteGitClient,
        self_repo_dir=repo,
        self_restart_spawner=fake_spawner,
        confirm_self_restart=fake_confirm,
    )
    qtbot.addWidget(window)
    window.show()

    # First pull: user chooses "稍後手動重開" -> no restart, window remains visible
    assert window.trigger_self_update() is True
    qtbot.waitUntil(lambda: not window._self_update_busy, timeout=5000)
    assert len(prompts) == 1
    assert prompts[0][0] is not None
    assert prompts[0][0].updated is True
    assert prompts[0][1] == 0
    assert restarts == []
    assert window.isVisible() is True

    # Force sync restart: user confirms -> spawns restart helper and closes
    assert window.trigger_self_update(force_sync_restart=True) is True
    assert len(prompts) == 2
    assert prompts[1] == (None, 0)
    assert restarts == [(repo, True)]
    assert window.isVisible() is False


def test_pull_self_update_detects_repo_ahead_of_startup_head(
    qtbot: Any,
    tmp_path: Path,
) -> None:
    from gitit.desktop.main_window import DevManagerWindow
    from gitit.workspace import AppearanceConfig, RootScanMode, WorkspaceConfig, WorkspaceRoot

    repo, c_init, c_code, c_deps = _init_self_repo_with_history(tmp_path)

    class NoOpPullClient(GitClient):
        def pull_ff_only(self, branch: str | None = None) -> PullResult:
            return PullResult(ok=True, stdout="Already up to date.")

    # Simulate external git pull advancing repo from c_init -> c_deps while gitit stayed open
    _git(repo, "merge", "--ff-only", c_deps)

    res = pull_self_update(repo, startup_head=c_init, git_factory=NoOpPullClient)
    assert res.ok is True
    assert res.updated is True
    assert res.needs_sync is True
    assert res.head_before == c_init
    assert res.head_after == c_deps
    assert "pyproject.toml" in res.changed_files
    assert "已有較新版本" in res.message

    # Same startup_head as current HEAD -> truly up to date
    res_same = pull_self_update(repo, startup_head=c_deps, git_factory=NoOpPullClient)
    assert res_same.ok is True
    assert res_same.updated is False

    # GUI integration: start window at c_init, advance repo externally to c_code, click update
    _git(repo, "reset", "--hard", c_init)
    cfg = WorkspaceConfig(
        roots=(WorkspaceRoot(id="r1", path=str(tmp_path), mode=RootScanMode.FLAT, max_depth=1),),
        appearance=AppearanceConfig(refresh_on_focus=False, sync_portfolio_on_startup=False),
    )
    prompted: list[Any] = []
    restarts: list[tuple[Path, bool]] = []
    window = DevManagerWindow(
        config=cfg,
        config_path=tmp_path / "workspace.json",
        git_factory=NoOpPullClient,
        self_repo_dir=repo,
        self_restart_spawner=lambda d, **kw: (
            restarts.append((d, bool(kw.get("needs_sync")))),
            (True, None),
        )[1],
        confirm_self_restart=lambda result, _sessions: (prompted.append(result), True)[1],
    )
    qtbot.addWidget(window)
    window.show()
    assert window._startup_self_head == c_init

    # Externally advance repo while window is open
    _git(repo, "merge", "--ff-only", c_code)
    assert window.trigger_self_update() is True
    qtbot.waitUntil(lambda: len(restarts) == 1, timeout=5000)
    assert len(prompted) == 1
    assert prompted[0] is not None
    assert prompted[0].updated is True
    assert prompted[0].head_before == c_init
    assert prompted[0].head_after == c_code
    assert restarts == [(repo, False)]
    assert window.isVisible() is False
