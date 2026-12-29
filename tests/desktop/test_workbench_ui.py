"""End-to-end pytest-qt tests targeting public interfaces of DevManagerWindow and dialogs."""

from __future__ import annotations

import json
import subprocess
import time
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt

from gitit.desktop.dialogs import WorkspaceRootDialog
from gitit.desktop.main_window import DevManagerWindow
from gitit.desktop.settings_dialog import SettingsDialog
from gitit.git_ops import GitClient
from gitit.platform.launcher import LaunchResult
from gitit.workspace import (
    CategoryDef,
    ProjectOverride,
    RootScanMode,
    TerminalProfile,
    ToolsConfig,
    WorkspaceConfig,
    WorkspaceRoot,
    load_workspace_config,
    normalize_project_key,
)


def _git(cwd: Path, *args: str) -> str:
    res = subprocess.run(
        ["git", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    return res.stdout.strip()


def _create_sample_repo(repo: Path, *, dirty: bool = True) -> None:
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.name", "Test User")
    _git(repo, "config", "user.email", "test@example.com")
    (repo / "pyproject.toml").write_text("[tool.uv]\npackage = true\n", encoding="utf-8")
    (repo / "hello.py").write_text("print('v1')\n", encoding="utf-8")
    (repo / "other.py").write_text("x = 1\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "🎉 init(init): initial commit")
    if dirty:
        (repo / "hello.py").write_text("print('v2')\n", encoding="utf-8")


def test_workbench_loads_repo_diffs_unstages_commits_and_switches_theme(
    qtbot: Any,
    tmp_path: Path,
) -> None:
    ws_root = tmp_path / "projects"
    repo = ws_root / "tool-devops" / "demo-app"
    _create_sample_repo(repo)
    # Pre-stage other.py so we can verify unchecking a previously staged file unstages it
    (repo / "other.py").write_text("x = 2\n", encoding="utf-8")
    _git(repo, "add", "other.py")

    launched: list[tuple[str, Path, Any]] = []
    cfg_path = tmp_path / "workspace.json"
    cfg = WorkspaceConfig(
        roots=(WorkspaceRoot(id="r1", path=str(ws_root), mode=RootScanMode.CATEGORIZED),)
    )

    window = DevManagerWindow(
        config=cfg,
        config_path=cfg_path,
        editor_opener=lambda p, _t: launched.append(("editor", p, None)) or LaunchResult(ok=True),
        terminal_opener=lambda p, _t, profile=None: (
            launched.append(("terminal", p, profile)) or LaunchResult(ok=True)
        ),
        explorer_opener=lambda p: launched.append(("explorer", p, None)) or LaunchResult(ok=True),
    )
    qtbot.addWidget(window)

    qtbot.waitUntil(lambda: window.changes_view.file_list.count() == 2, timeout=4000)

    # Uncheck pre-staged other.py and check hello.py instead
    for idx in range(window.changes_view.file_list.count()):
        item = window.changes_view.file_list.item(idx)
        assert item is not None
        if "other.py" in item.text():
            item.setCheckState(Qt.CheckState.Unchecked)
        elif "hello.py" in item.text():
            item.setCheckState(Qt.CheckState.Checked)
            window.changes_view.file_list.setCurrentRow(idx)

    qtbot.waitUntil(
        lambda: "+print('v2')" in window.changes_view.diff_viewer.toPlainText(),
        timeout=4000,
    )

    # Live scope + description validation
    window.changes_view.scope_input.setText("INVALID SPACE")
    window.changes_view.desc_input.setText("")
    assert window.changes_view.commit_btn.isEnabled() is False
    assert window.changes_view.desc_status.property("status") == "invalid"

    window.changes_view.scope_input.setText("core")
    window.changes_view.desc_input.setText("update greeting")
    assert window.changes_view.desc_status.property("status") == "valid"
    assert window.changes_view.commit_btn.isEnabled() is True
    assert window.changes_view.preview_label.text() == "✨ feat(core): update greeting"

    # Commit only hello.py; other.py must have been unstaged and remain dirty in working tree
    window.changes_view.commit_btn.click()
    qtbot.waitUntil(lambda: len(window.active_changes) == 1, timeout=4000)
    assert window.active_changes[0].path == "other.py"
    assert window.active_changes[0].is_staged is False

    qtbot.waitUntil(lambda: window.history_view.commit_list.count() == 2, timeout=4000)
    # Switch to History tab (commit detail loads lazily when History tab becomes visible)
    window.tabs.setCurrentWidget(window._history_stack)
    qtbot.waitUntil(
        lambda: "update greeting" in window.history_view.current_subject,
        timeout=4000,
    )
    window.history_view.load_diff_btn.click()
    qtbot.waitUntil(
        lambda: "+print('v2')" in window.history_view.diff_viewer.toPlainText(),
        timeout=4000,
    )

    # Quick open routes through public trigger (editor + explicit CMD profile) and records MRU
    window.trigger_quick_open("editor")
    window.trigger_quick_open("cmd")
    assert launched == [
        ("editor", repo, None),
        ("terminal", repo, TerminalProfile.CMD),
    ]
    saved_cfg, _ = load_workspace_config(cfg_path)
    assert saved_cfg.ui_state.recent_projects == (str(repo),)

    # Built-in theme toggle switches Dark -> Light
    assert window.active_tokens.mode == "dark"
    window.toggle_builtin_theme()
    assert window.active_tokens.mode == "light"

    # IPC apply_theme hot-loads an external theme pack
    pack_dir = tmp_path / "custom-pack"
    pack_dir.mkdir()
    (pack_dir / "theme.json").write_text(
        json.dumps(
            {
                "schemaVersion": 1,
                "id": "custom-pack",
                "name": "Custom Pack",
                "mode": "dark",
                "tokens": {"bg_canvas": "#121018"},
            }
        ),
        encoding="utf-8",
    )
    assert window.handle_ipc_command({"command": "apply_theme", "pack_path": str(pack_dir)}) is True
    assert window.active_tokens.id == "custom-pack"
    assert window.active_tokens.bg_canvas == "#121018"

    window.close()


def test_switching_project_resets_composer_filters_and_handles_gitignore(
    qtbot: Any,
    tmp_path: Path,
) -> None:
    ws_root = tmp_path / "projects"

    zero_repo = ws_root / "cat" / "aaa-empty"
    zero_repo.mkdir(parents=True)
    _git(zero_repo, "init", "-b", "main")
    (zero_repo / "README.md").write_text("# empty\n", encoding="utf-8")

    existing = ws_root / "cat" / "bbb-existing"
    _create_sample_repo(existing, dirty=True)
    (existing / "scratch.tmp").write_text("temp\n", encoding="utf-8")

    clean_repo = ws_root / "cat" / "ccc-clean"
    _create_sample_repo(clean_repo, dirty=False)

    cfg = WorkspaceConfig(
        roots=(WorkspaceRoot(id="r1", path=str(ws_root), mode=RootScanMode.CATEGORIZED),),
        project_overrides={normalize_project_key(clean_repo): ProjectOverride(pinned=True)},
    )
    window = DevManagerWindow(config=cfg, config_path=tmp_path / "workspace.json")
    qtbot.addWidget(window)

    # Select empty repo -> pre-fills init composer
    assert window.select_project_by_path(zero_repo) is True
    qtbot.waitUntil(lambda: window.changes_view.scope_input.text() == "init", timeout=4000)

    # Switch to existing repo -> composer resets, only tracked hello.py auto-checked
    assert window.select_project_by_path(existing) is True
    qtbot.waitUntil(lambda: window.changes_view.file_list.count() == 2, timeout=4000)
    assert window.changes_view.scope_input.text() == ""
    assert window.changes_view.desc_input.text() == ""
    assert window.changes_view.selected_paths() == ["hello.py"]

    # Portfolio filter switching: Pinned shows only ccc-clean
    window.portfolio_panel.set_filter("pinned")
    assert len(window.portfolio_panel.visible_project_keys()) == 1
    assert window.portfolio_panel.visible_project_keys() == [normalize_project_key(clean_repo)]
    window.portfolio_panel.set_filter("all")

    # Ignoring scratch.tmp updates .gitignore and removes it from changes
    window.ignore_pattern("scratch.tmp")
    qtbot.waitUntil(
        lambda: all(c.path != "scratch.tmp" for c in window.active_changes),
        timeout=4000,
    )
    assert "scratch.tmp" in (existing / ".gitignore").read_text(encoding="utf-8")

    window.close()


def test_stale_generation_result_is_discarded_on_rapid_project_switch(
    qtbot: Any,
    tmp_path: Path,
) -> None:
    ws_root = tmp_path / "projects"
    slow_repo = ws_root / "cat" / "aaa-slow"
    fast_repo = ws_root / "cat" / "bbb-fast"
    _create_sample_repo(slow_repo, dirty=True)
    _create_sample_repo(fast_repo, dirty=False)
    (fast_repo / "fast_only.txt").write_text("fast\n", encoding="utf-8")

    class SlowAwareGitClient(GitClient):
        def get_changed_files(self):  # type: ignore[override]
            if self.cwd.name == "aaa-slow":
                time.sleep(0.25)
            return super().get_changed_files()

    cfg = WorkspaceConfig(
        roots=(WorkspaceRoot(id="r1", path=str(ws_root), mode=RootScanMode.CATEGORIZED),)
    )
    window = DevManagerWindow(
        config=cfg,
        config_path=tmp_path / "workspace.json",
        git_factory=SlowAwareGitClient,
    )
    qtbot.addWidget(window)

    # Trigger slow repo load, then immediately switch to fast repo before slow completes
    assert window.select_project_by_path(slow_repo) is True
    assert window.select_project_by_path(fast_repo) is True

    qtbot.waitUntil(
        lambda: any(c.path == "fast_only.txt" for c in window.active_changes),
        timeout=4000,
    )
    # Wait past slow_repo's delay and assert stale result did NOT overwrite fast_repo's changes
    qtbot.wait(400)
    assert [c.path for c in window.active_changes] == ["fast_only.txt"]

    window.close()


def test_settings_dialog_renames_category_and_migrates_overrides(
    qtbot: Any,
    tmp_path: Path,
) -> None:
    proj_key = normalize_project_key(tmp_path / "demo")
    cfg = WorkspaceConfig(
        categories=(CategoryDef(id="OldCat", label="OldCat", order=0),),
        project_overrides={proj_key: ProjectOverride(category="OldCat", pinned=True)},
        tools=ToolsConfig(default_terminal=TerminalProfile.WT),
    )
    dlg = SettingsDialog(cfg)
    qtbot.addWidget(dlg)

    assert dlg.rename_category(0, "NewCat") is True
    assert dlg.select_default_terminal(TerminalProfile.CMD) is True
    updated = dlg.result_config()
    assert [c.label for c in updated.categories] == ["NewCat"]
    assert updated.project_overrides[proj_key].category == "NewCat"
    assert updated.project_overrides[proj_key].pinned is True
    assert updated.tools.default_terminal == TerminalProfile.CMD


def test_workspace_root_dialog_persists_recursive_mode_and_depth(
    qtbot: Any,
    tmp_path: Path,
) -> None:
    existing = WorkspaceRoot(
        id="r1",
        path=str(tmp_path),
        mode=RootScanMode.CATEGORIZED,
        max_depth=2,
    )
    dlg = WorkspaceRootDialog(existing=existing)
    qtbot.addWidget(dlg)

    # Switch from categorized -> recursive and bump max depth to 3
    idx = dlg.mode_combo.findData(RootScanMode.RECURSIVE.value)
    assert idx >= 0
    dlg.mode_combo.setCurrentIndex(idx)
    assert dlg.depth_spin.isEnabled() is True
    dlg.depth_spin.setValue(3)

    updated = dlg.result_root()
    assert updated.mode == RootScanMode.RECURSIVE
    assert updated.max_depth == 3


def test_silent_refresh_preserves_user_checks_and_selected_file(
    qtbot: Any,
    tmp_path: Path,
) -> None:
    ws_root = tmp_path / "projects"
    repo = ws_root / "cat" / "demo"
    _create_sample_repo(repo, dirty=True)
    (repo / "other.py").write_text("x = 2\n", encoding="utf-8")

    cfg = WorkspaceConfig(
        roots=(WorkspaceRoot(id="r1", path=str(ws_root), mode=RootScanMode.CATEGORIZED),)
    )
    window = DevManagerWindow(config=cfg, config_path=tmp_path / "workspace.json")
    qtbot.addWidget(window)

    qtbot.waitUntil(lambda: window.changes_view.file_list.count() == 2, timeout=4000)

    # User unchecks hello.py and selects other.py to inspect its diff
    for idx in range(window.changes_view.file_list.count()):
        item = window.changes_view.file_list.item(idx)
        assert item is not None
        if "hello.py" in item.text():
            item.setCheckState(Qt.CheckState.Unchecked)
        elif "other.py" in item.text():
            window.changes_view.file_list.setCurrentRow(idx)

    qtbot.waitUntil(
        lambda: "+x = 2" in window.changes_view.diff_viewer.toPlainText(),
        timeout=4000,
    )

    # User edits other.py in VS Code AND creates a new untracked file, then silent refresh runs
    (repo / "other.py").write_text("x = 3\n", encoding="utf-8")
    (repo / "extra.txt").write_text("new\n", encoding="utf-8")
    window.refresh_active_project(silent=True)

    qtbot.waitUntil(lambda: window.changes_view.file_list.count() == 3, timeout=4000)
    qtbot.waitUntil(
        lambda: "+x = 3" in window.changes_view.diff_viewer.toPlainText(),
        timeout=4000,
    )
    # Previously unchecked hello.py stays unchecked, other.py stays checked & selected!
    assert window.changes_view.selected_paths() == ["other.py"]
    current_file = window.changes_view.current_changed_file()
    assert current_file is not None
    assert current_file.path == "other.py"

    window.close()


def test_pinning_preserves_scroll_reorders_pinned_and_clicks_do_not_create_recent(
    qtbot: Any,
    tmp_path: Path,
) -> None:
    ws_root = tmp_path / "projects"
    repos: list[Path] = []
    for idx in range(20):
        proj = ws_root / "cat" / f"proj-{idx:02d}"
        proj.mkdir(parents=True)
        (proj / "pyproject.toml").write_text("[project]\nname='p'\n", encoding="utf-8")
        repos.append(proj)

    cfg_path = tmp_path / "workspace.json"
    cfg = WorkspaceConfig(
        roots=(WorkspaceRoot(id="r1", path=str(ws_root), mode=RootScanMode.CATEGORIZED),)
    )
    window = DevManagerWindow(config=cfg, config_path=cfg_path)
    qtbot.addWidget(window)
    window.resize(1200, 520)
    window.show()
    qtbot.wait(50)

    # Clicking/selecting projects must NOT record them as "recent" or create a RECENT group
    assert window.select_project_by_path(repos[1]) is True
    assert window.select_project_by_path(repos[5]) is True
    window.show_library_home()
    top_labels = window.portfolio_panel.section_titles()
    assert all("RECENT" not in label for label in top_labels)

    # Scroll down to the bottom of the library card wall before pinning a project
    vbar = window.portfolio_panel.scroll_area.verticalScrollBar()
    assert vbar.maximum() > 0
    vbar.setValue(vbar.maximum())
    scrolled_before = vbar.value()
    assert scrolled_before > 0

    k15 = normalize_project_key(repos[15])
    k16 = normalize_project_key(repos[16])
    k17 = normalize_project_key(repos[17])

    window.portfolio_panel.pin_toggled.emit(k15, True)
    # Pinning must NOT jump the library scroll position back to the top (0)
    assert vbar.value() >= max(1, scrolled_before - 80)

    window.portfolio_panel.pin_toggled.emit(k16, True)
    window.portfolio_panel.pin_toggled.emit(k17, True)
    assert window.portfolio_panel.pinned_project_keys() == [k15, k16, k17]

    # Context-menu style Move Up / Move to Top
    assert window.portfolio_panel.move_pinned_project(k17, "up") is True
    assert window.portfolio_panel.pinned_project_keys() == [k15, k17, k16]

    assert window.portfolio_panel.move_pinned_project(k16, "top") is True
    assert window.portfolio_panel.pinned_project_keys() == [k16, k15, k17]

    # Drag-and-drop reorder seam (move index 2 -> insert before index 0)
    assert window.portfolio_panel.reorder_pinned_drop(2, 0) is True
    assert window.portfolio_panel.pinned_project_keys() == [k17, k16, k15]

    window.close()

    # Persisted config preserves exact pinnedOrder and has no click-recorded recent_projects
    saved, warn = load_workspace_config(cfg_path)
    assert warn is None
    assert saved.ui_state.pinned_order == (k17, k16, k15)
    assert saved.ui_state.recent_projects == ()


def test_playnite_style_user_controlled_sync_and_status_cache(
    qtbot: Any,
    tmp_path: Path,
) -> None:
    ws_root = tmp_path / "projects"
    r1 = ws_root / "cat" / "aaa-one"
    r2 = ws_root / "cat" / "bbb-two"
    r3 = ws_root / "cat" / "ccc-three"
    for r in (r1, r2, r3):
        _create_sample_repo(r, dirty=False)

    inspected: list[str] = []

    class TrackingGitClient(GitClient):
        def get_repo_summary(self):  # type: ignore[override]
            inspected.append(self.cwd.name)
            return super().get_repo_summary()

    cfg_path = tmp_path / "workspace.json"
    cfg = WorkspaceConfig(
        roots=(WorkspaceRoot(id="r1", path=str(ws_root), mode=RootScanMode.CATEGORIZED),)
    )
    window = DevManagerWindow(
        config=cfg,
        config_path=cfg_path,
        git_factory=TrackingGitClient,
    )
    qtbot.addWidget(window)
    qtbot.waitUntil(
        lambda: normalize_project_key(r1) in window.portfolio_panel.cached_summaries(),
        timeout=4000,
    )
    qtbot.wait(200)

    # Startup must NOT re-fetch all portfolio projects — only the active selected project
    assert set(inspected) == {"aaa-one"}
    assert set(window.portfolio_panel.cached_summaries()) == {normalize_project_key(r1)}

    # Enter Project Stage so F5 refreshes ONLY active project (no Library-wide mass re-fetch)
    assert window.select_project_by_path(r1) is True
    qtbot.waitUntil(lambda: "aaa-one" in inspected, timeout=4000)
    qtbot.wait(200)
    inspected.clear()
    window.refresh_current_project()
    qtbot.waitUntil(lambda: "aaa-one" in inspected, timeout=4000)
    qtbot.wait(300)
    assert set(inspected) == {"aaa-one"}

    # User explicitly triggers full library sync -> all 3 projects are synced and cached
    inspected.clear()
    window.sync_portfolio()
    qtbot.waitUntil(
        lambda: len(window.portfolio_panel.cached_summaries()) == 3,
        timeout=5000,
    )
    assert set(inspected) == {"aaa-one", "bbb-two", "ccc-three"}
    window.close()

    # Re-opening window loads all 3 cached summaries immediately without re-fetching r2/r3
    inspected.clear()
    window2 = DevManagerWindow(
        config=cfg,
        config_path=cfg_path,
        git_factory=TrackingGitClient,
    )
    qtbot.addWidget(window2)
    qtbot.waitUntil(lambda: "aaa-one" in inspected, timeout=4000)
    qtbot.wait(300)
    assert set(inspected) == {"aaa-one"}
    assert len(window2.portfolio_panel.cached_summaries()) == 3
    window2.close()


def test_discard_changes_confirmation_cancel_and_confirm_flow(
    qtbot: Any,
    tmp_path: Path,
) -> None:
    from gitit.desktop.main_window import _format_discard_prompt
    from gitit.git_ops import ChangedFile

    title, body = _format_discard_prompt(
        [
            ChangedFile(" ", "M", "hello.py"),
            ChangedFile("?", "?", "scratch.tmp"),
        ]
    )
    assert title == "放棄 2 個檔案的變更"
    assert "還原至上次 Commit (HEAD)" in body
    assert "hello.py" in body
    assert "從磁碟永久刪除" in body
    assert "scratch.tmp" in body

    ws_root = tmp_path / "projects"
    repo = ws_root / "cat" / "demo-discard"
    _create_sample_repo(repo, dirty=True)
    (repo / "scratch.tmp").write_text("temp\n", encoding="utf-8")

    decisions: list[bool] = [False, True, True]
    prompted: list[list[str]] = []

    def fake_confirm(files: Any) -> bool:
        prompted.append([item.path for item in files])
        return decisions.pop(0)

    cfg = WorkspaceConfig(
        roots=(WorkspaceRoot(id="r1", path=str(ws_root), mode=RootScanMode.CATEGORIZED),)
    )
    window = DevManagerWindow(
        config=cfg,
        config_path=tmp_path / "workspace.json",
        confirm_discard=fake_confirm,
    )
    qtbot.addWidget(window)
    assert window.select_project_by_path(repo) is True
    qtbot.waitUntil(lambda: window.changes_view.file_list.count() == 2, timeout=4000)

    # Select hello.py so diff preview loads and discard_file_btn becomes visible
    hello_row = next(
        idx
        for idx in range(window.changes_view.file_list.count())
        if "hello.py" in (window.changes_view.file_list.item(idx).text())
    )
    window.changes_view.file_list.setCurrentRow(hello_row)
    qtbot.waitUntil(
        lambda: not window.changes_view.discard_file_btn.isHidden(),
        timeout=4000,
    )

    # 1. Cancel discard -> file stays dirty
    window.changes_view.discard_file_btn.click()
    assert prompted == [["hello.py"]]
    assert (repo / "hello.py").read_text(encoding="utf-8") == "print('v2')\n"

    # 2. Confirm single-file discard -> hello.py reverts to v1, scratch.tmp untouched
    window.changes_view.discard_file_btn.click()
    qtbot.waitUntil(lambda: len(window.active_changes) == 1, timeout=4000)
    assert (repo / "hello.py").read_text(encoding="utf-8") == "print('v1')\n"
    assert (repo / "scratch.tmp").is_file()

    # 3. Discard remaining untracked file -> working tree clean and diff button hides
    assert window.discard_changes(list(window.active_changes)) is True
    qtbot.waitUntil(lambda: len(window.active_changes) == 0, timeout=4000)
    assert not (repo / "scratch.tmp").exists()
    assert window.changes_view.discard_file_btn.isHidden() is True
    assert window.changes_view.discard_menu_btn.isEnabled() is False
    window.close()


def test_header_pull_push_stay_visible_disabled_with_reason_while_loading(
    qtbot: Any,
    tmp_path: Path,
) -> None:
    import threading

    ws_root = tmp_path / "projects"
    repo = ws_root / "cat" / "demo-remote"
    _create_sample_repo(repo, dirty=False)
    _git(repo, "remote", "add", "origin", "https://example.com/user/demo-remote.git")

    release = threading.Event()

    class SlowSummaryGitClient(GitClient):
        def get_repo_summary(self):  # type: ignore[override]
            release.wait(timeout=3.0)
            return super().get_repo_summary()

    cfg = WorkspaceConfig(
        roots=(WorkspaceRoot(id="r1", path=str(ws_root), mode=RootScanMode.CATEGORIZED),)
    )
    window = DevManagerWindow(
        config=cfg,
        config_path=tmp_path / "workspace.json",
        git_factory=SlowSummaryGitClient,
    )
    qtbot.addWidget(window)
    assert window.select_project_by_path(repo) is True

    # While Git state loads, Pull & Push stay visible (no layout jump), disabled with tips
    assert window._active_summary is None
    assert window._pull_btn.isHidden() is False
    assert window._push_btn.isHidden() is False
    assert window._pull_btn.isEnabled() is False
    assert window._push_btn.isEnabled() is False
    assert window._pull_btn.testAttribute(Qt.WidgetAttribute.WA_AlwaysShowToolTips) is True
    assert window._push_btn.testAttribute(Qt.WidgetAttribute.WA_AlwaysShowToolTips) is True
    assert "正在讀取專案 Git 狀態" in window._pull_btn.toolTip()
    assert "正在讀取專案 Git 狀態" in window._push_btn.toolTip()

    # Once loaded, both stay visible and become enabled with ready tooltips
    release.set()
    qtbot.waitUntil(lambda: window._active_summary is not None, timeout=5000)
    assert window._pull_btn.isHidden() is False
    assert window._push_btn.isHidden() is False
    assert window._pull_btn.isEnabled() is True
    assert window._push_btn.isEnabled() is True
    assert "git pull" in window._pull_btn.toolTip()
    assert "git push" in window._push_btn.toolTip()
    window.close()
