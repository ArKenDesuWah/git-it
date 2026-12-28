"""pytest-qt tests for virtual App-Dock Project Folders: 2x2 cards, merge, pin order & search."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import QPoint, Qt

from gitit.desktop.library_home_view import _ProjectFolderCard, _ProjectGameCard
from gitit.desktop.main_window import DevManagerWindow
from gitit.desktop.project_icon_renderer import render_folder_preview_pixmap
from gitit.git_ops import RepoSummary
from gitit.project_icons import resolve_project_icon
from gitit.theme import TWILIGHT_FORGE
from gitit.workspace import (
    ProjectEntry,
    ProjectFolderDef,
    RootScanMode,
    WorkspaceConfig,
    WorkspaceRoot,
    load_workspace_config,
    make_folder_pin_token,
    normalize_project_key,
)


def _make_sample_workspace(tmp_path: Path) -> tuple[WorkspaceConfig, Path, Path, Path]:
    ws = tmp_path / "projects"
    p0 = ws / "suite" / "aurora-ep0"
    p1 = ws / "suite" / "aurora-ep1"
    p2 = ws / "tools" / "nebula-cli"
    for p in (p0, p1, p2):
        p.mkdir(parents=True)
        (p / "pyproject.toml").write_text("[project]\nname = 'demo'\n", encoding="utf-8")
    cfg = WorkspaceConfig(
        roots=(WorkspaceRoot(id="r1", path=str(ws), mode=RootScanMode.CATEGORIZED),)
    )
    return cfg, p0, p1, p2


def test_folder_preview_pixmap_renders_empty_and_2x2_grid(qtbot: Any, tmp_path: Path) -> None:
    empty_pm = render_folder_preview_pixmap([], size=56, pinned=False)
    assert not empty_pm.isNull()
    assert empty_pm.width() == 56
    assert empty_pm.height() == 56

    icons = [resolve_project_icon(tmp_path / f"proj-{i}", ("Python/uv",)) for i in range(4)]
    grid_pm = render_folder_preview_pixmap(icons, size=56, pinned=True)
    assert not grid_pm.isNull()
    assert grid_pm.width() == 56
    assert grid_pm.toImage().pixelColor(28, 28).alpha() > 0


def test_merge_projects_into_folder_collapses_wall_drills_in_and_dissolves(
    qtbot: Any,
    tmp_path: Path,
) -> None:
    cfg, p0, p1, p2 = _make_sample_workspace(tmp_path)
    cfg_path = tmp_path / "workspace.json"
    window = DevManagerWindow(config=cfg, config_path=cfg_path)
    qtbot.addWidget(window)

    k0, k1, k2 = (normalize_project_key(p) for p in (p0, p1, p2))
    assert set(window.library_view.visible_project_keys()) == {k0, k1, k2}
    assert window.library_view.visible_folder_ids() == []

    # Pin all 3 projects, then merge aurora-ep0 + aurora-ep1 into one folder
    for k in (k0, k1, k2):
        window.library_view.pin_toggled.emit(k, True)

    assert window.library_view.merge_projects_into_folder(k0, k1, "Aurora") is True

    # Folder card replaces both members on root wall; nebula-cli stays standalone
    assert window.library_view.visible_folder_ids() == ["aurora"]
    assert window.library_view.visible_project_keys() == [k2]
    folder_token = make_folder_pin_token("aurora")
    assert window.library_view.pinned_project_keys() == [folder_token, k2]

    # Reorder pinned folder after standalone nebula-cli and verify persistence
    assert window.library_view.reorder_pinned_drop(0, 2) is True
    assert window.library_view.pinned_project_keys() == [k2, folder_token]

    saved, warn = load_workspace_config(cfg_path)
    assert warn is None
    assert len(saved.folders) == 1
    assert saved.folders[0].id == "aurora"
    assert saved.folders[0].project_keys == (k0, k1)
    assert saved.folders[0].pinned is True
    assert saved.ui_state.pinned_order[:2] == (k2, folder_token)

    # Drill into the folder card -> shows both member cards and updates crumb pill
    assert window.library_view.open_folder("aurora") is True
    assert window.library_view.open_folder_id == "aurora"
    assert window.library_view.visible_project_keys() == [k0, k1]
    assert "Aurora" in window._crumb_label.text()

    # Reorder members inside the open folder
    assert window.library_view.reorder_open_folder_drop(1, 0) is True
    assert window.library_view.visible_project_keys() == [k1, k0]

    # Calling show_library_home() (Alt+Left) while on Library closes the open folder
    window.show_library_home()
    assert window.library_view.open_folder_id is None
    assert window._crumb_label.text() == "✦ LIBRARY"
    # Zero orphaned member cards remain parented under _wall_host behind the root wall
    lingering_cards = window.library_view._wall_host.findChildren(_ProjectGameCard)
    assert [c.entry.key for c in lingering_cards] == [k2]

    # Also verify returning via the folder header's "← 返回專案總庫" button leaves no ghosts
    assert window.library_view.open_folder("aurora") is True
    back_btns = [
        btn
        for btn in window.library_view._wall_host.findChildren(type(window.back_to_library_btn))
        if btn.text() == "← 返回專案總庫"
    ]
    assert len(back_btns) == 1
    back_btns[0].click()
    assert window.library_view.open_folder_id is None
    lingering_after_btn = window.library_view._wall_host.findChildren(_ProjectGameCard)
    assert [c.entry.key for c in lingering_after_btn] == [k2]

    # Search and Dirty filter surface inner grouped projects directly
    window.library_view.update_project_summary(
        k1,
        RepoSummary(is_repo=True, has_commits=True, branch="main", changed_count=2),
    )
    window.library_view.set_filter("dirty")
    assert window.library_view.visible_project_keys() == [k1]
    window.library_view.set_filter("all")

    window.library_view.search_input.setText("ep1")
    assert window.library_view.visible_project_keys() == [k1]
    window.library_view.search_input.clear()

    # Dissolving folder restores aurora-ep0 and aurora-ep1 as standalone cards
    window.library_view.folder_deleted_requested.emit("aurora")
    assert window.library_view.visible_folder_ids() == []
    assert set(window.library_view.visible_project_keys()) == {k0, k1, k2}
    reloaded, _ = load_workspace_config(cfg_path)
    assert reloaded.folders == ()
    assert folder_token not in reloaded.ui_state.pinned_order
    assert p0.is_dir()
    assert p1.is_dir()

    window.close()


def test_folder_card_renders_tab_silhouette_and_overflow_tile(
    qtbot: Any,
    tmp_path: Path,
) -> None:
    entries = [
        ProjectEntry(
            path=tmp_path / f"aurora-ep{i}",
            name=f"aurora-ep{i}",
            category="suite",
            detected_category="suite",
            stack_tags=("Python/uv",),
        )
        for i in range(6)
    ]
    icons = [resolve_project_icon(e.path, e.stack_tags) for e in entries]

    for count in (0, 3, 6):
        folder = ProjectFolderDef(
            id=f"f-{count}",
            name=f"folder-{count}",
            project_keys=tuple(e.key for e in entries[:count]),
            pinned=(count == 3),
        )
        card = _ProjectFolderCard(
            folder,
            entries[:count],
            icons[:count],
            {},
            {},
            TWILIGHT_FORGE,
            display_category="suite",
        )
        qtbot.addWidget(card)
        card.resize(290, 178)
        img = card.grab().toImage()

        # Verify raised top-left ear tab is filled while top-right above shoulder stays clear
        assert img.pixelColor(40, 6).alpha() > 0
        # Grabbing onto a blank background fills widget's corner; compare tab pixel != shoulder
        assert img.pixelColor(40, 6) != img.pixelColor(240, 6)

        if count == 6:
            assert "+3" in [lbl.text() for lbl in card.findChildren(type(card._status_label))]


def test_double_click_empty_space_inside_opened_folder_returns_to_library(
    qtbot: Any,
    tmp_path: Path,
) -> None:
    cfg, p0, p1, _p2 = _make_sample_workspace(tmp_path)
    window = DevManagerWindow(config=cfg, config_path=tmp_path / "workspace.json")
    qtbot.addWidget(window)
    window.resize(1280, 820)
    window.show()
    qtbot.wait(50)

    k0, k1 = normalize_project_key(p0), normalize_project_key(p1)
    lv = window.library_view
    lv.folder_created_requested.emit("Aurora", [k0, k1])
    qtbot.wait(50)

    assert lv.open_folder("aurora") is True
    assert lv.open_folder_id == "aurora"

    # Unarmed double-click immediately after opening does not bounce the folder shut
    empty_pt = QPoint(40, max(10, lv._wall_host.height() - 20))
    qtbot.mouseDClick(lv._wall_host, Qt.MouseButton.LeftButton, pos=empty_pt)
    assert lv.open_folder_id == "aurora"

    # Real user left double-click (press + dblclick) on empty space returns to root wall
    qtbot.mouseClick(lv._wall_host, Qt.MouseButton.LeftButton, pos=empty_pt)
    qtbot.mouseDClick(lv._wall_host, Qt.MouseButton.LeftButton, pos=empty_pt)
    assert lv.open_folder_id is None
    assert window._crumb_label.text() == "✦ LIBRARY"
    window.close()
