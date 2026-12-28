"""pytest-qt tests for Explorer-style mouse multi-select, marquee drag & batch operations."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import QPoint, QRect, Qt

from gitit.desktop.main_window import DevManagerWindow
from gitit.workspace import (
    RootScanMode,
    WorkspaceConfig,
    WorkspaceRoot,
    load_workspace_config,
    normalize_project_key,
)


def _make_four_project_workspace(
    tmp_path: Path,
) -> tuple[WorkspaceConfig, list[Path], list[str]]:
    ws = tmp_path / "projects"
    paths: list[Path] = []
    for name in ("aurora-ep0", "aurora-ep1", "nebula-cli", "zenith-web"):
        proj = ws / "suite" / name
        proj.mkdir(parents=True)
        (proj / "pyproject.toml").write_text("[project]\nname = 'demo'\n", encoding="utf-8")
        paths.append(proj)
    cfg = WorkspaceConfig(
        roots=(WorkspaceRoot(id="r1", path=str(ws), mode=RootScanMode.CATEGORIZED),)
    )
    keys = [normalize_project_key(p) for p in paths]
    return cfg, paths, keys


def test_left_click_opens_while_ctrl_shift_and_marquee_multi_select(
    qtbot: Any,
    tmp_path: Path,
) -> None:
    cfg, _paths, keys = _make_four_project_workspace(tmp_path)
    window = DevManagerWindow(config=cfg, config_path=tmp_path / "workspace.json")
    qtbot.addWidget(window)
    window.resize(1280, 820)
    window.show()
    qtbot.wait(50)

    lv = window.library_view
    initial_scroll_geo = lv.scroll_area.geometry()

    c0 = lv._cards_by_key[keys[0]]
    c1 = lv._cards_by_key[keys[1]]
    c2 = lv._cards_by_key[keys[2]]

    # Ctrl+Click selects a card WITHOUT navigating away from the Library wall
    qtbot.mouseClick(
        c0,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.ControlModifier,
        QPoint(80, 80),
    )
    assert window.is_library_visible is True
    assert lv.selected_project_keys() == [keys[0]]
    assert c0.is_multi_selected() is True
    assert lv._selection_bar.isVisible() is False

    # Ctrl+Click adds a second card and reveals floating bottom batch bar without layout shift
    qtbot.mouseClick(
        c1,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.ControlModifier,
        QPoint(80, 80),
    )
    assert lv.selected_project_keys() == [keys[0], keys[1]]
    assert lv._selection_bar.isVisible() is True
    assert lv.scroll_area.geometry() == initial_scroll_geo

    # Shift+Click selects contiguous visual range from anchor (c0 after toggling off/on via Ctrl)
    qtbot.mouseClick(
        c0,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.ControlModifier,
        QPoint(80, 80),
    )
    qtbot.mouseClick(
        c0,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.ControlModifier,
        QPoint(80, 80),
    )
    qtbot.mouseClick(
        c2,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.ShiftModifier,
        QPoint(80, 80),
    )
    assert lv.selected_project_keys() == [keys[0], keys[1], keys[2]]

    # Escape clears selection while staying on Library
    window._on_escape_shortcut()
    assert lv.has_selection is False
    assert lv._selection_bar.isVisible() is False

    # Plain left-click immediately opens the Project Hero Stage
    qtbot.mouseClick(c1, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(80, 80))
    assert window.is_library_visible is False
    assert window._active_project is not None
    assert window._active_project.key == keys[1]
    window.close()


def test_folder_card_ctrl_click_selects_and_left_click_opens(
    qtbot: Any,
    tmp_path: Path,
) -> None:
    cfg, _paths, keys = _make_four_project_workspace(tmp_path)
    window = DevManagerWindow(config=cfg, config_path=tmp_path / "workspace.json")
    qtbot.addWidget(window)
    window.resize(1280, 820)
    window.show()
    qtbot.wait(50)

    lv = window.library_view
    lv.folder_created_requested.emit("Aurora", [keys[0], keys[1]])
    qtbot.wait(50)

    fcard = lv._folder_cards_by_id["aurora"]

    # Ctrl+Click selects folder card without opening it
    qtbot.mouseClick(
        fcard,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.ControlModifier,
        QPoint(80, 80),
    )
    assert lv.open_folder_id is None
    assert lv.selected_folder_ids() == ["aurora"]

    # Plain left-click opens the folder and clears selection
    qtbot.mouseClick(
        fcard,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
        QPoint(80, 80),
    )
    assert lv.open_folder_id == "aurora"
    assert lv.has_selection is False
    window.close()


def test_marquee_selection_empty_click_and_batch_folder_category_persistence(
    qtbot: Any,
    tmp_path: Path,
) -> None:
    cfg, _paths, keys = _make_four_project_workspace(tmp_path)
    cfg_path = tmp_path / "workspace.json"
    window = DevManagerWindow(config=cfg, config_path=cfg_path)
    qtbot.addWidget(window)
    window.resize(1280, 820)
    window.show()
    qtbot.wait(50)

    lv = window.library_view
    c0 = lv._cards_by_key[keys[0]]
    c1 = lv._cards_by_key[keys[1]]

    # Compute marquee rectangle intersecting c0 and c1 in _wall_host coordinates
    r0 = QRect(c0.mapTo(lv._wall_host, QPoint(0, 0)), c0.size())
    r1 = QRect(c1.mapTo(lv._wall_host, QPoint(0, 0)), c1.size())
    marquee = r0.united(r1).adjusted(10, 10, -10, -10)
    hits = lv.select_by_marquee_rect(marquee)
    assert set(hits) == {keys[0], keys[1]}
    assert lv._selection_bar.isVisible() is True

    # Real mouse drag on empty area below cards clears selection on click
    empty_pt = QPoint(40, lv._wall_host.height() - 20)
    qtbot.mouseClick(lv._wall_host, Qt.MouseButton.LeftButton, pos=empty_pt)
    assert lv.has_selection is False

    # Batch pin, batch category change, and batch create/move into folder persist cleanly
    lv.select_tokens([keys[0], keys[1]])
    lv.batch_pin_requested.emit([keys[0], keys[1]], True)
    lv.batch_category_reassigned.emit([keys[0], keys[1]], "SeriesA")
    lv.folder_created_requested.emit("Aurora", [keys[0]])
    lv.batch_folder_assigned.emit([keys[1]], "aurora")

    saved, warn = load_workspace_config(cfg_path)
    assert warn is None
    assert saved.project_overrides[keys[0]].pinned is True
    assert saved.project_overrides[keys[1]].pinned is True
    assert saved.project_overrides[keys[0]].category == "SeriesA"
    assert saved.project_overrides[keys[1]].category == "SeriesA"
    assert len(saved.folders) == 1
    assert saved.folders[0].project_keys == (keys[0], keys[1])
    window.close()
