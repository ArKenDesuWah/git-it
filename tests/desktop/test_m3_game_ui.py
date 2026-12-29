"""pytest-qt tests for M3 Game-UI Redesign: Card Wall, Hero Stage, Icons & Dual Themes."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QBoxLayout

from gitit.desktop.library_home_view import compute_card_columns
from gitit.desktop.main_window import DevManagerWindow
from gitit.desktop.project_icon_renderer import clear_icon_cache, render_project_icon_pixmap
from gitit.project_icons import (
    IconSourceKind,
    ProjectIconResolution,
    StackCrestStyle,
    build_fallback_crest,
    resolve_project_icon,
)
from gitit.theme import TWILIGHT_FORGE, compile_qss
from gitit.workspace import (
    RootScanMode,
    WorkspaceConfig,
    WorkspaceRoot,
    get_project_custom_icon,
    get_project_launch_pref,
    load_workspace_config,
    normalize_project_key,
)


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True)


def test_render_project_icon_pixmap_handles_svg_png_corrupt_and_all_crests(
    qtbot: Any,
    tmp_path: Path,
) -> None:
    clear_icon_cache()

    svg_path = tmp_path / "icon.svg"
    svg_path.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">'
        '<rect width="64" height="64" fill="#F29A30"/></svg>',
        encoding="utf-8",
    )
    png_path = tmp_path / "icon.png"
    img = QImage(32, 32, QImage.Format.Format_ARGB32)
    img.fill(0xFF7CC5F8)
    assert img.save(str(png_path), "PNG") is True

    corrupt_path = tmp_path / "broken.png"
    corrupt_path.write_bytes(b"not-a-real-image")

    crest_py = build_fallback_crest("routine-trigger", ("Python/uv",))
    for path in (svg_path, png_path, corrupt_path):
        res = ProjectIconResolution(
            kind=IconSourceKind.DETECTED,
            icon_path=path,
            source_label=path.name,
            crest=crest_py,
        )
        pm = render_project_icon_pixmap(res, 56, pinned=True)
        assert not pm.isNull()
        assert pm.width() == 56
        assert pm.height() == 56

    for tags, expected_style in (
        (("Python/uv",), StackCrestStyle.PYTHON),
        (("React/Vite",), StackCrestStyle.WEB),
        (("Chrome Ext",), StackCrestStyle.EXTENSION),
        (("Rust",), StackCrestStyle.SYSTEMS),
        (("Git",), StackCrestStyle.GENERIC),
    ):
        crest = build_fallback_crest("sample-app", tags)
        assert crest.style == expected_style
        res = ProjectIconResolution(
            kind=IconSourceKind.CREST,
            icon_path=None,
            source_label=f"{crest.stack_label} Crest",
            crest=crest,
        )
        pm = render_project_icon_pixmap(res, 76)
        assert not pm.isNull()
        assert pm.width() == 76


def test_library_card_wall_enters_hero_stage_overview_and_toggles_atelier_themes(
    qtbot: Any,
    tmp_path: Path,
) -> None:
    ws_root = tmp_path / "projects"
    repo = ws_root / "tool-devops" / "atelier-cli"
    repo.mkdir(parents=True)
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.name", "Test User")
    _git(repo, "config", "user.email", "test@example.com")
    (repo / "README.md").write_text("# Atelier CLI\n\nWelcome to the forge.\n", encoding="utf-8")
    (repo / "pyproject.toml").write_text(
        '[project]\nname = "atelier-cli"\nversion = "0.1.0"\n'
        '[project.scripts]\natelier = "atelier.cli:main"\n',
        encoding="utf-8",
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "🎉 init(init): initial commit")

    custom_icon = tmp_path / "override.svg"
    custom_icon.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">'
        '<circle cx="32" cy="32" r="28" fill="#4CC38A"/></svg>',
        encoding="utf-8",
    )

    cfg_path = tmp_path / "workspace.json"
    cfg = WorkspaceConfig(
        roots=(WorkspaceRoot(id="r1", path=str(ws_root), mode=RootScanMode.CATEGORIZED),)
    )
    window = DevManagerWindow(config=cfg, config_path=cfg_path)
    qtbot.addWidget(window)

    # Starts on the full-screen Game Library Card Wall with Twilight Forge dark theme
    assert window.is_library_visible is True
    assert window.active_tokens.id == "twilight-forge"
    assert window.library_view.visible_project_keys() == [normalize_project_key(repo)]

    # Toggle switches cleanly to Lavender Atelier light theme and back
    window.toggle_builtin_theme()
    assert window.active_tokens.id == "lavender-atelier"
    assert window.active_tokens.mode == "light"
    window.toggle_builtin_theme()
    assert window.active_tokens.id == "twilight-forge"

    # Clicking/selecting a project enters the Project Hero Stage defaulting to Overview
    assert window.select_project_by_path(repo) is True
    assert window.is_library_visible is False
    assert window.tabs.widget(0) is window.overview_view
    assert window.tabs.widget(1) is window.files_view
    assert window.tabs.currentWidget() is window.overview_view
    assert "Welcome to the forge." in window.overview_view.readme_browser.toPlainText()
    assert "atelier" in window.launch_btn.text()

    # Custom icon override persists in workspace.json without creating files in the repo
    window.set_custom_project_icon(repo, str(custom_icon))
    resolved = resolve_project_icon(repo, ("Python/uv",), custom_icon=str(custom_icon))
    assert resolved.kind == IconSourceKind.CUSTOM
    saved, warn = load_workspace_config(cfg_path)
    assert warn is None
    assert get_project_custom_icon(saved, normalize_project_key(repo)) == str(custom_icon)
    assert not (repo / "override.svg").exists()

    # Back button returns to the full-screen Library Card Wall
    window.back_to_library_btn.click()
    assert window.is_library_visible is True
    window.close()


def test_responsive_window_reflows_card_columns_and_stacks_stage_views(
    qtbot: Any,
    tmp_path: Path,
) -> None:
    assert compute_card_columns(420) == 1
    assert compute_card_columns(680) == 2
    assert compute_card_columns(960) == 3
    assert compute_card_columns(1240) == 4
    assert compute_card_columns(1520) == 5
    assert compute_card_columns(1800) == 6

    ws_root = tmp_path / "projects"
    names = [
        "alpha",
        "beta",
        "gamma",
        "delta",
        "epsilon",
        "zeta",
        "eta",
        "aov-tactical-compass-legacy-edition",
    ]
    repos: list[Path] = []
    for name in names:
        proj = ws_root / "cat" / name
        proj.mkdir(parents=True)
        (proj / "pyproject.toml").write_text("[project]\nname='p'\n", encoding="utf-8")
        repos.append(proj)

    cfg = WorkspaceConfig(
        roots=(WorkspaceRoot(id="r1", path=str(ws_root), mode=RootScanMode.CATEGORIZED),)
    )
    window = DevManagerWindow(config=cfg, config_path=tmp_path / "workspace.json")
    qtbot.addWidget(window)
    window.resize(1400, 860)
    window.show()
    qtbot.wait(50)

    assert window.library_view.scroll_area.horizontalScrollBarPolicy() == (
        Qt.ScrollBarPolicy.ScrollBarAlwaysOff
    )
    assert window.library_view.current_column_count >= 4
    assert len(window.library_view.visible_project_keys()) == 8

    # Shrink to medium desktop width -> 3 columns, all 8 cards remain visible
    window.resize(1000, 760)
    qtbot.waitUntil(lambda: window.library_view.current_column_count == 3, timeout=2000)
    assert len(window.library_view.visible_project_keys()) == 8

    # Shrink to half-screen width -> 2 columns
    window.resize(720, 620)
    qtbot.waitUntil(lambda: window.library_view.current_column_count == 2, timeout=2000)
    assert len(window.library_view.visible_project_keys()) == 8

    # Enter Project Hero Stage at narrow width -> hero & overview stack vertically
    assert window.select_project_by_path(repos[0]) is True
    qtbot.wait(50)
    assert window._hero_main_layout.direction() == QBoxLayout.Direction.TopToBottom
    assert window.overview_view.is_stacked is True

    # Expand back to wide desktop -> hero & overview return side-by-side
    window.resize(1400, 860)
    qtbot.waitUntil(lambda: not window.overview_view.is_stacked, timeout=2000)
    assert window._hero_main_layout.direction() == QBoxLayout.Direction.LeftToRight
    window.close()


def test_primary_buttons_retain_amber_background_and_pinned_reorder_reuses_cards(
    qtbot: Any,
    tmp_path: Path,
) -> None:
    ws_root = tmp_path / "projects"
    repos: list[Path] = []
    for name in ("alpha", "beta", "gamma"):
        repo = ws_root / "cat" / name
        repo.mkdir(parents=True)
        _git(repo, "init", "-b", "main")
        _git(repo, "config", "user.name", "Test User")
        _git(repo, "config", "user.email", "test@example.com")
        (repo / "pyproject.toml").write_text(
            f'[project]\nname = "{name}"\nversion = "0.1.0"\n'
            f'[project.scripts]\n{name} = "{name}:main"\n',
            encoding="utf-8",
        )
        _git(repo, "add", ".")
        _git(repo, "commit", "-m", "🎉 init(init): initial commit")
        repos.append(repo)

    cfg = WorkspaceConfig(
        roots=(WorkspaceRoot(id="r1", path=str(ws_root), mode=RootScanMode.CATEGORIZED),)
    )
    window = DevManagerWindow(config=cfg, config_path=tmp_path / "workspace.json")
    qtbot.addWidget(window)
    window.resize(1280, 820)
    window.show()
    qtbot.wait(50)

    # Pin all 3 projects and verify drag-drop reorder reuses exact card instances in-place
    keys = [normalize_project_key(r) for r in repos]
    for k in keys:
        window.library_view.pin_toggled.emit(k, True)
    assert window.library_view.pinned_project_keys() == keys
    ids_before = {k: id(window.library_view._cards_by_key[k]) for k in keys}

    assert window.library_view.reorder_pinned_drop(2, 0) is True
    assert window.library_view.pinned_project_keys() == [keys[2], keys[0], keys[1]]
    ids_after = {k: id(window.library_view._cards_by_key[k]) for k in keys}
    assert ids_before == ids_after

    # Enter Project Hero Stage on a local-only repo and verify LAUNCH & Publish stay bright amber
    assert window.select_project_by_path(repos[0]) is True
    qtbot.waitUntil(lambda: window._publish_btn.isVisible(), timeout=4000)
    qtbot.wait(50)

    # Verify hero action groups sit on a single horizontal row in exact L->R order
    from PySide6.QtCore import QPoint

    assert window._open_tools_group.geometry().y() == window._git_tools_group.geometry().y()
    assert (
        window._vscode_btn.mapTo(window._tools_wrap, QPoint(0, 0)).x()
        < window._term_btn.mapTo(window._tools_wrap, QPoint(0, 0)).x()
        < window._folder_btn.mapTo(window._tools_wrap, QPoint(0, 0)).x()
        < window._tools_divider.mapTo(window._tools_wrap, QPoint(0, 0)).x()
        < window._refresh_btn.mapTo(window._tools_wrap, QPoint(0, 0)).x()
    )

    # Verify QSS has hover outline only (no persistent selected outline on non-hovered cards)
    qss = compile_qss(TWILIGHT_FORGE)
    assert 'QFrame#gameCard[selected="true"]' not in qss
    assert "QFrame#gameCard:hover" in qss

    for btn in (window.launch_btn, window._publish_btn):
        img = btn.grab().toImage()
        # Sample top-left interior pixel away from text glyph strokes
        c = img.pixelColor(6, 6)
        rgb = f"rgb({c.red()},{c.green()},{c.blue()})"
        assert c.red() > 180, f"Expected amber red channel on {btn.text()!r}, got {rgb}"
        assert c.green() > 110, f"Expected amber green channel on {btn.text()!r}, got {rgb}"

    window.close()


def test_toast_popup_floats_without_shifting_window_layout(
    qtbot: Any,
    tmp_path: Path,
) -> None:
    window = DevManagerWindow(config=WorkspaceConfig(), config_path=tmp_path / "workspace.json")
    qtbot.addWidget(window)
    window.resize(1200, 760)
    window.show()
    qtbot.wait(50)

    initial_stack_geo = window._screen_stack.geometry()

    window.show_banner("已建立虛擬資料夾「aurora」（2 個專案）。", tone="success")
    qtbot.wait(20)
    assert window._toast.isVisible() is True
    assert window._toast.tone == "success"
    assert window._screen_stack.geometry() == initial_stack_geo
    assert window._toast.geometry().right() < window.width()
    assert window._toast.geometry().bottom() < window.height()

    # Error toast with expandable detail keeps _screen_stack geometry completely stable
    window.show_banner("Sync failed", tone="error", detail="fatal: remote rejected")
    qtbot.wait(20)
    assert window._toast.tone == "error"
    assert window._toast._detail_toggle_btn.isVisible() is True
    window._toast._detail_toggle_btn.click()
    qtbot.wait(20)
    assert window._toast._detail_viewer.isVisible() is True
    assert window._screen_stack.geometry() == initial_stack_geo

    window._toast.close_btn.click()
    assert window._toast.isVisible() is False
    assert window._screen_stack.geometry() == initial_stack_geo
    window.close()


def test_launch_button_defaults_inline_and_remembers_last_selection(
    qtbot: Any,
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    ws_root = tmp_path / "projects"
    repo = ws_root / "tool-devops" / "atelier-cli"
    scripts_dir = repo / "scripts"
    scripts_dir.mkdir(parents=True)
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.name", "Test User")
    _git(repo, "config", "user.email", "test@example.com")
    (scripts_dir / "release.ps1").write_text("Write-Output 'release'\n", encoding="utf-8")
    (repo / "pyproject.toml").write_text(
        '[project]\nname = "atelier-cli"\nversion = "0.1.0"\n'
        'dependencies = ["pytest>=8.0"]\n'
        '[project.scripts]\natelier = "atelier.cli:main"\n',
        encoding="utf-8",
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "🎉 init(init): initial commit")

    cfg_path = tmp_path / "workspace.json"
    cfg = WorkspaceConfig(
        roots=(WorkspaceRoot(id="r1", path=str(ws_root), mode=RootScanMode.CATEGORIZED),)
    )
    window = DevManagerWindow(config=cfg, config_path=cfg_path)
    qtbot.addWidget(window)
    assert window.select_project_by_path(repo) is True

    inline_calls: list[list[str]] = []
    term_calls: list[tuple[Path, list[str]]] = []
    monkeypatch.setattr(
        window.scripts_env_view,
        "run_command_inline",
        lambda cmd: inline_calls.append(list(cmd)) or True,
    )
    monkeypatch.setattr(
        window,
        "_on_run_script_in_terminal",
        lambda target, cmd: term_calls.append((target, list(cmd))),
    )

    # Unbound default follows the #1 script in PROJECT SCRIPTS
    assert window.launch_btn.text() == "▶ LAUNCH  atelier"
    window.launch_btn.click()
    assert inline_calls == [["uv", "run", "atelier"]]
    assert term_calls == []
    assert window.tabs.currentWidget() is window.scripts_env_view

    # While unbound, dragging `scripts/release.ps1` to top makes LAUNCH follow #1
    assert window.scripts_env_view.move_script("scripts/:scripts/release.ps1", "top") is True
    assert window.launch_btn.text() == "▶ LAUNCH  scripts/release.ps1"

    # Running "test" as a one-off action must NOT overwrite LAUNCH
    test_action = next(
        a for a in window._launch_menu.actions() if "▶ test" in a.text() and a.menu() is None
    )
    test_action.trigger()
    assert inline_calls[-1] == ["uv", "run", "pytest", "-v"]
    assert term_calls == []
    assert window.launch_btn.text() == "▶ LAUNCH  scripts/release.ps1"

    # Explicitly binding `atelier` locks LAUNCH regardless of scriptOrder
    bind_menu_act = next(
        a for a in window._launch_menu.actions() if "變更預設 LAUNCH 綁定" in a.text()
    )
    bind_term_sub = next(a for a in bind_menu_act.menu().actions() if a.menu() is not None)
    atelier_bind_term = next(a for a in bind_term_sub.menu().actions() if "↗ atelier" in a.text())
    atelier_bind_term.trigger()
    assert window.launch_btn.text() == "↗ LAUNCH  atelier"
    saved, warn = load_workspace_config(cfg_path)
    assert warn is None
    key = normalize_project_key(repo)
    assert get_project_launch_pref(saved, key) == ("project.scripts:atelier", True)
    window.close()

    # Re-open fresh window from persisted config -> stays bound to `atelier` in terminal
    window2 = DevManagerWindow(config=saved, config_path=cfg_path)
    qtbot.addWidget(window2)
    assert window2.select_project_by_path(repo) is True
    assert window2.launch_btn.text() == "↗ LAUNCH  atelier"
    reopen_term_calls: list[tuple[Path, list[str]]] = []
    monkeypatch.setattr(
        window2,
        "_on_run_script_in_terminal",
        lambda target, cmd: reopen_term_calls.append((target, list(cmd))),
    )
    window2.launch_btn.click()
    assert reopen_term_calls == [(repo, ["uv", "run", "atelier"])]

    # Unbinding returns LAUNCH to following the #1 script (`scripts/release.ps1`)
    window2.bind_launch_script(repo, None, in_terminal=False)
    assert window2.launch_btn.text() == "▶ LAUNCH  scripts/release.ps1"
    window2.close()


def test_refresh_f5_and_reenter_sync_updated_pyproject_scripts_from_any_tab(
    qtbot: Any,
    tmp_path: Path,
) -> None:
    ws_root = tmp_path / "projects"
    repo = ws_root / "tool-devops" / "sample-pkg"
    packaging = repo / "packaging"
    packaging.mkdir(parents=True)
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.name", "Test User")
    _git(repo, "config", "user.email", "test@example.com")
    (repo / "README.md").write_text("# Sample\n\nVersion ONE lore.\n", encoding="utf-8")
    (repo / "pyproject.toml").write_text(
        '[project]\nname = "alpha-old"\nversion = "0.1.0"\n'
        '[project.scripts]\nalpha-old = "alpha_old:main"\n'
        '[dependency-groups]\ndev = ["pyinstaller>=6.0"]\n',
        encoding="utf-8",
    )
    (packaging / "alpha-old.spec").write_text("# spec v1\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "🎉 init(init): initial commit")

    cfg = WorkspaceConfig(
        roots=(WorkspaceRoot(id="r1", path=str(ws_root), mode=RootScanMode.CATEGORIZED),)
    )
    window = DevManagerWindow(config=cfg, config_path=tmp_path / "workspace.json")
    qtbot.addWidget(window)
    assert window.select_project_by_path(repo) is True
    assert window.tabs.currentWidget() is window.overview_view
    assert window.launch_btn.text() == "▶ LAUNCH  alpha-old"
    old_names = {s.name for s in window.scripts_env_view.scripts}
    assert {"alpha-old", "build:alpha-old"} <= old_names

    # Externally rename script, spec, and README while staying on the Overview tab
    (repo / "pyproject.toml").write_text(
        '[project]\nname = "alpha-new"\nversion = "1.0.0"\n'
        '[project.scripts]\nalpha-new = "alpha_new:main"\n'
        '[dependency-groups]\ndev = ["pyinstaller>=6.0"]\n',
        encoding="utf-8",
    )
    (packaging / "alpha-old.spec").rename(packaging / "alpha-new.spec")
    (repo / "README.md").write_text("# Sample\n\nVersion TWO lore.\n", encoding="utf-8")

    window.refresh_current_project()
    assert window.launch_btn.text() == "▶ LAUNCH  alpha-new"
    new_names = {s.name for s in window.scripts_env_view.scripts}
    assert {"alpha-new", "build:alpha-new"} <= new_names
    assert "alpha-old" not in new_names
    assert "build:alpha-old" not in new_names
    assert "Version TWO lore." in window.overview_view.readme_browser.toPlainText()

    # Externally update again, return to Library, and re-enter the same project
    (repo / "pyproject.toml").write_text(
        '[project]\nname = "alpha-v3"\nversion = "2.0.0"\n'
        '[project.scripts]\nalpha-v3 = "alpha_v3:main"\n',
        encoding="utf-8",
    )
    window.show_library_home()
    assert window.select_project_by_path(repo) is True
    assert window.launch_btn.text() == "▶ LAUNCH  alpha-v3"
    window.close()


def test_hero_action_deck_groups_divider_and_conditional_push_highlight(
    qtbot: Any,
    tmp_path: Path,
) -> None:
    ws_root = tmp_path / "projects"
    repo = ws_root / "cat" / "deck-repo"
    repo.mkdir(parents=True)
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.name", "Test User")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "remote", "add", "origin", "https://example.com/user/deck-repo.git")
    (repo / "README.md").write_text("# deck\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "🎉 init(init): initial commit")
    _git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    _git(repo, "branch", "--set-upstream-to=origin/main", "main")

    cfg = WorkspaceConfig(
        roots=(WorkspaceRoot(id="r1", path=str(ws_root), mode=RootScanMode.CATEGORIZED),)
    )
    window = DevManagerWindow(config=cfg, config_path=tmp_path / "workspace.json")
    qtbot.addWidget(window)
    assert window.select_project_by_path(repo) is True
    qtbot.waitUntil(lambda: window._active_summary is not None, timeout=4000)

    # Action buttons are grouped into two clusters with divider and compact refresh text
    assert window._open_tools_group.objectName() == "heroActionGroup"
    assert window._tools_divider.objectName() == "heroActionDivider"
    assert window._git_tools_group.objectName() == "heroActionGroup"
    assert window._refresh_btn.text() == "↻ F5"

    # When ahead == 0, Push stays secondary so LAUNCH remains the single primary CTA
    assert window._active_summary.ahead == 0
    assert window._push_btn.property("variant") == ""
    assert window._push_btn.text() == "↑ Push"

    # When ahead > 0, Push highlights as primary CTA with commit count
    (repo / "extra.txt").write_text("hi\n", encoding="utf-8")
    _git(repo, "add", "extra.txt")
    _git(repo, "commit", "-m", "✨ feat(deck): add extra file")
    window.refresh_current_project()
    qtbot.waitUntil(
        lambda: window._active_summary is not None and window._active_summary.ahead == 1,
        timeout=4000,
    )
    assert window._push_btn.property("variant") == "primary"
    assert window._push_btn.text() == "↑ Push (1)"

    # Responsive narrow layout hides vertical divider when hero stacks
    window.resize(780, 620)
    window._update_responsive_hero()
    assert window._tools_divider.isHidden() is True
    window.resize(1360, 820)
    window._update_responsive_hero()
    assert window._tools_divider.isHidden() is False
    window.close()
