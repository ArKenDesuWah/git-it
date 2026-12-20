"""pytest-qt tests for Milestone 2: Files, Scripts & Env, Init/uv dialogs & Non-Git tabs."""

from __future__ import annotations

import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage

from gitit.config import InitPreferences
from gitit.desktop.app_icon import build_app_icon
from gitit.desktop.files_view import FilesView
from gitit.desktop.m2_dialogs import GlobalUvToolsDialog, ProjectInitWizardDialog
from gitit.desktop.main_window import DevManagerWindow
from gitit.desktop.portfolio_panel import format_sync_freshness
from gitit.desktop.scripts_env_view import CustomScriptDialog, ScriptsEnvView
from gitit.file_browser import PreviewKind
from gitit.uv_ops import UvClient
from gitit.workspace import (
    CustomScriptDef,
    RootScanMode,
    WorkspaceConfig,
    WorkspaceRoot,
    get_project_custom_scripts,
    load_workspace_config,
    normalize_project_key,
)


def test_files_view_lazy_tree_text_image_preview_and_hidden_toggle(
    qtbot: Any,
    tmp_path: Path,
) -> None:
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "app.py").write_text("print('hello m2')\n", encoding="utf-8")
    (tmp_path / ".venv").mkdir()
    img_path = tmp_path / "icon.png"
    img = QImage(16, 16, QImage.Format.Format_ARGB32)
    img.fill(0xFF4F8CFF)
    assert img.save(str(img_path), "PNG") is True

    view = FilesView()
    qtbot.addWidget(view)
    view.set_project(tmp_path)

    # Top level hides .venv by default
    top_labels = [view.tree.topLevelItem(i).text(0) for i in range(view.tree.topLevelItemCount())]
    assert any("src/" in lbl for lbl in top_labels)
    assert not any(".venv" in lbl for lbl in top_labels)

    # Expanding src/ lazily loads app.py
    src_item = view.tree.topLevelItem(0)
    assert src_item is not None
    src_item.setExpanded(True)
    qtbot.waitUntil(lambda: src_item.childCount() == 1, timeout=2000)
    assert "app.py" in src_item.child(0).text(0)

    # Preview text file
    view.preview_file("src/app.py")
    qtbot.waitUntil(lambda: "hello m2" in view.text_viewer.toPlainText(), timeout=3000)
    assert view.current_preview is not None
    assert view.current_preview.kind == PreviewKind.TEXT

    # Preview image file
    view.preview_file("icon.png")
    qtbot.waitUntil(
        lambda: view.current_preview is not None and view.current_preview.kind == PreviewKind.IMAGE,
        timeout=3000,
    )

    # Toggling show_hidden reveals .venv
    view.show_hidden_check.setChecked(True)
    all_labels = [view.tree.topLevelItem(i).text(0) for i in range(view.tree.topLevelItemCount())]
    assert any(".venv" in lbl for lbl in all_labels)
    view.shutdown()


def test_scripts_env_view_discovers_and_runs_inline_command(
    qtbot: Any,
    tmp_path: Path,
) -> None:
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "demo"\nversion = "0.1.0"\ndependencies = ["httpx>=0.27"]\n'
        '[tool.gitit.scripts]\nhello = "python -c \\"print(12345)\\""\n',
        encoding="utf-8",
    )

    view = ScriptsEnvView()
    qtbot.addWidget(view)
    view.set_project(tmp_path)

    assert any(s.name == "hello" for s in view.scripts)
    assert view.deps_list.count() == 1

    # Run a fast real Python command via QProcess and verify live console streaming
    assert view.run_command_inline([sys.executable, "-c", "print('LIVE_M2_OUTPUT')"]) is True
    qtbot.waitUntil(lambda: "LIVE_M2_OUTPUT" in view.console_viewer.toPlainText(), timeout=5000)
    qtbot.waitUntil(lambda: not view.is_process_running, timeout=5000)
    view.shutdown()


def test_non_git_project_routes_directly_to_files_tab_in_main_window(
    qtbot: Any,
    tmp_path: Path,
) -> None:
    ws_root = tmp_path / "projects"
    non_git = ws_root / "notes" / "plain-node"
    non_git.mkdir(parents=True)
    (non_git / "package.json").write_text(
        '{"name": "plain-node", "scripts": {"dev": "node index.js"}}',
        encoding="utf-8",
    )
    (non_git / "index.js").write_text("console.log('ok');\n", encoding="utf-8")

    cfg = WorkspaceConfig(
        roots=(WorkspaceRoot(id="r1", path=str(ws_root), mode=RootScanMode.CATEGORIZED),)
    )
    window = DevManagerWindow(config=cfg, config_path=tmp_path / "workspace.json")
    qtbot.addWidget(window)

    # Non-Git project auto-routes to Files tab (index 2) and populates Scripts tab
    qtbot.waitUntil(lambda: window.tabs.currentIndex() == 2, timeout=4000)
    assert window.files_view.tree.topLevelItemCount() >= 2
    assert any(s.name == "dev" for s in window.scripts_env_view.scripts)

    window.close()


def test_init_wizard_and_global_uv_tools_dialogs(qtbot: Any, tmp_path: Path) -> None:
    prefs = InitPreferences(python_version="3.13", python_layout="src")
    wizard = ProjectInitWizardDialog(default_parent_dir=tmp_path, prefs=prefs)
    qtbot.addWidget(wizard)

    wizard.name_edit.setText("cool-cli")
    assert wizard.pkg_edit.text() == "cool_cli"
    req, err = wizard.build_request()
    assert err is None
    assert req is not None
    assert req.stack == "python"
    assert req.target_dir == tmp_path / "cool-cli"

    # Global uv Tools dialog parses injected UvClient output cleanly
    fake_uv = UvClient(
        cwd=tmp_path,
        runner=lambda cmd, **_kw: subprocess.CompletedProcess(
            cmd, 0, stdout="gitit v0.2.0\n- gitit\n- gitit-app\n", stderr=""
        ),
    )
    uv_dlg = GlobalUvToolsDialog(uv_client=fake_uv)
    qtbot.addWidget(uv_dlg)
    qtbot.waitUntil(lambda: len(uv_dlg.tools) == 1, timeout=3000)
    assert uv_dlg.tools[0].name == "gitit"
    assert uv_dlg.tools_list.count() == 1


def test_custom_scripts_crud_extra_args_and_persistence(
    qtbot: Any,
    tmp_path: Path,
) -> None:
    ws_root = tmp_path / "projects"
    proj = ws_root / "tool-utilities" / "scribe"
    proj.mkdir(parents=True)
    (proj / "pyproject.toml").write_text(
        '[project]\nname = "scribe"\nversion = "0.1.0"\n'
        '[project.scripts]\nscribe = "scribe.cli:main"\n',
        encoding="utf-8",
    )

    # CustomScriptDialog parses command line safely
    dlg = CustomScriptDialog(project_name="scribe")
    qtbot.addWidget(dlg)
    dlg.name_input.setText("dev")
    dlg.command_input.setText("uv run scribe --dev")
    parsed = dlg.result_script()
    assert parsed == CustomScriptDef(
        name="dev",
        command=("uv", "run", "scribe", "--dev"),
        prefer_terminal=True,
    )

    cfg_path = tmp_path / "workspace.json"
    cfg = WorkspaceConfig(
        roots=(WorkspaceRoot(id="r1", path=str(ws_root), mode=RootScanMode.CATEGORIZED),)
    )
    window = DevManagerWindow(config=cfg, config_path=cfg_path)
    qtbot.addWidget(window)

    # Adding a custom script updates ScriptsEnvView immediately and persists to workspace.json
    window.scripts_env_view.add_custom_script(parsed)
    assert window.scripts_env_view.scripts[0].name == "dev"
    assert window.scripts_env_view.scripts[0].is_custom is True

    # Extra args input cleanly appends flags to composed commands
    window.scripts_env_view.extra_args_input.setText("--verbose --port 9000")
    assert window.scripts_env_view._compose_command(("uv", "run", "scribe")) == [
        "uv",
        "run",
        "scribe",
        "--verbose",
        "--port",
        "9000",
    ]

    # Updating custom script persists updated command
    updated = CustomScriptDef(
        name="dev-debug",
        command=("uv", "run", "scribe", "--dev", "--debug"),
        prefer_terminal=True,
    )
    assert window.scripts_env_view.update_custom_script(0, updated) is True
    assert window.scripts_env_view.scripts[0].name == "dev-debug"
    window.close()

    reloaded, warn = load_workspace_config(cfg_path)
    assert warn is None
    assert get_project_custom_scripts(reloaded, normalize_project_key(proj)) == (updated,)

    # Re-opening window loads persisted custom script back into Scripts & Env
    window2 = DevManagerWindow(config=reloaded, config_path=cfg_path)
    qtbot.addWidget(window2)
    assert window2.scripts_env_view.scripts[0].name == "dev-debug"

    # Reorder scripts (drag-and-drop & move_script) and verify persistence
    scribe_id = next(s.script_id for s in window2.scripts_env_view.scripts if s.name == "scribe")
    assert window2.scripts_env_view.reorder_script_drop(scribe_id, 0) is True
    assert [s.name for s in window2.scripts_env_view.scripts[:2]] == ["scribe", "dev-debug"]
    assert window2.scripts_env_view.move_script(scribe_id, "down") is True
    assert [s.name for s in window2.scripts_env_view.scripts[:2]] == ["dev-debug", "scribe"]

    assert window2.scripts_env_view.delete_custom_script(0) is True
    assert all(not s.is_custom for s in window2.scripts_env_view.scripts)
    window2.close()


def test_app_icon_frameless_title_bar_and_sync_freshness(
    qtbot: Any,
    tmp_path: Path,
) -> None:
    icon = build_app_icon()
    assert not icon.isNull()
    assert not icon.pixmap(32, 32).isNull()

    # Sync freshness labels accurately communicate cache age vs unsynced count
    now = datetime(2026, 12, 20, 20, 30, 0, tzinfo=timezone(timedelta(hours=8)))
    lbl_never, _tip = format_sync_freshness(None, unsynced_count=10, total_count=12, now=now)
    assert "未全庫同步" in lbl_never
    assert "10/12" in lbl_never

    lbl_recent, tip_recent = format_sync_freshness(
        "2026-12-20T20:25:00+08:00",
        unsynced_count=0,
        total_count=12,
        now=now,
    )
    assert "5 分鐘前" in lbl_recent
    assert "2026-12-20 20:25:00" in tip_recent

    # DevManagerWindow uses merged frameless title bar with window icon and controls
    window = DevManagerWindow(config=WorkspaceConfig(), config_path=tmp_path / "workspace.json")
    qtbot.addWidget(window)
    assert bool(window.windowFlags() & Qt.WindowType.FramelessWindowHint) is True
    assert not window.windowIcon().isNull()
    assert window.minimize_btn is not None
    assert window.maximize_btn is not None
    assert window.close_btn is not None
    window.close()
