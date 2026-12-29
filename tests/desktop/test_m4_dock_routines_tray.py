"""pytest-qt tests for M4: Application Dock, Named Routines, IPC & Opt-in System Tray."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from gitit.desktop.main_window import DevManagerWindow
from gitit.desktop.routine_dialog import RoutineEditorDialog
from gitit.routines_ops import AliveStatus
from gitit.workspace import (
    AppearanceConfig,
    RootScanMode,
    RoutineDef,
    RoutineItemDef,
    WorkspaceConfig,
    WorkspaceRoot,
    discover_workspace,
    normalize_project_key,
)


def test_routine_editor_dialog_creates_and_updates_named_routines(
    qtbot: Any,
    tmp_path: Path,
) -> None:
    ws = tmp_path / "ws"
    p_alpha = ws / "cat" / "alpha-app"
    p_beta = ws / "cat" / "beta-app"
    p_gamma = ws / "cat" / "gamma-app"
    for p, name in ((p_alpha, "alpha-app"), (p_beta, "beta-app"), (p_gamma, "gamma-app")):
        p.mkdir(parents=True)
        (p / "pyproject.toml").write_text(
            f'[project]\nname = "{name}"\nversion = "0.1.0"\n'
            f'[project.scripts]\n{name} = "{name.replace("-", "_")}:main"\n',
            encoding="utf-8",
        )
    k_alpha, k_beta, k_gamma = (normalize_project_key(p) for p in (p_alpha, p_beta, p_gamma))
    cfg = WorkspaceConfig(
        roots=(WorkspaceRoot(id="r1", path=str(ws), mode=RootScanMode.CATEGORIZED),)
    )
    scan = discover_workspace(cfg)

    dlg = RoutineEditorDialog(cfg, scan.projects)
    qtbot.addWidget(dlg)

    # Task 1: Sync-only routine (alpha-app)
    r_sync = dlg.create_routine("Daily Sync")
    assert r_sync is not None
    assert r_sync.id == "daily-sync"
    assert dlg.set_project_sync(k_alpha, True) is True

    # Task 2: Open-only routine (beta-app)
    r_open = dlg.create_routine("Start Apps")
    assert r_open is not None
    assert r_open.id == "start-apps"
    assert dlg.set_project_open(k_beta, True, alive_match="beta-app") is True

    # Task 3: Combined routine (includes Daily Sync + Start Apps + extra mixed item gamma-app)
    r_all = dlg.create_routine("Morning Flow")
    assert r_all is not None
    assert r_all.id == "morning-flow"
    dlg.set_included_routines(["daily-sync", "start-apps"])
    assert dlg.set_project_sync(k_gamma, True) is True
    assert dlg.set_project_open(k_gamma, True, in_terminal=True) is True

    routines = dlg.result_routines()
    assert len(routines) == 3

    by_id = {r.id: r for r in routines}
    assert by_id["daily-sync"].items[0].sync_git is True
    assert by_id["daily-sync"].items[0].launch_enabled is False
    assert by_id["start-apps"].items[0].sync_git is False
    assert by_id["start-apps"].items[0].launch_enabled is True
    assert by_id["start-apps"].items[0].alive_match == "beta-app"
    assert by_id["morning-flow"].include_routines == ("daily-sync", "start-apps")
    assert len(by_id["morning-flow"].items) == 1
    assert by_id["morning-flow"].items[0].project_key == k_gamma

    # Verify LibraryHomeView routine bar badges & smart Sync button enablement
    window = DevManagerWindow(
        config=WorkspaceConfig(
            roots=cfg.roots,
            routines=routines,
        ),
        config_path=tmp_path / "workspace.json",
    )
    qtbot.addWidget(window)
    lv = window.library_view
    # Select Open-only routine -> Sync button disabled, Run button enabled
    open_idx = lv.routine_combo.findData("start-apps")
    assert open_idx >= 0
    lv.routine_combo.setCurrentIndex(open_idx)
    assert "▶1" in lv.routine_combo.currentText()
    assert lv._sync_routine_btn.isEnabled() is False
    assert lv._run_routine_btn.isEnabled() is True

    # Select Combined routine -> both Sync & Run enabled with merged counts (↻2 · ▶2)
    all_idx = lv.routine_combo.findData("morning-flow")
    assert all_idx >= 0
    lv.routine_combo.setCurrentIndex(all_idx)
    assert "↻2" in lv.routine_combo.currentText()
    assert "▶2" in lv.routine_combo.currentText()
    assert lv._sync_routine_btn.isEnabled() is True
    assert lv._run_routine_btn.isEnabled() is True
    window.close()


def test_running_filter_and_ipc_routine_commands(
    qtbot: Any,
    tmp_path: Path,
) -> None:
    ws = tmp_path / "ws"
    p1 = ws / "cat" / "alpha-app"
    p2 = ws / "cat" / "beta-app"
    for p in (p1, p2):
        p.mkdir(parents=True)
        (p / "pyproject.toml").write_text("[project]\nname='p'\n", encoding="utf-8")

    k1 = normalize_project_key(p1)
    cfg = WorkspaceConfig(
        roots=(WorkspaceRoot(id="r1", path=str(ws), mode=RootScanMode.CATEGORIZED),),
        routines=(
            RoutineDef(
                id="daily",
                name="Daily",
                items=(RoutineItemDef(project_key=k1, sync_git=False, launch_enabled=False),),
            ),
        ),
    )
    window = DevManagerWindow(config=cfg, config_path=tmp_path / "workspace.json")
    qtbot.addWidget(window)

    assert window.library_view.selected_routine_id() == "daily"

    # Running filter shows only alive projects
    window.library_view.set_alive_statuses(
        {k1: AliveStatus(alive=True, pid=1234, matched_by="tracked_pid")}
    )
    window.library_view.set_filter("running")
    assert window.library_view.visible_project_keys() == [k1]
    window.library_view.set_filter("all")

    # IPC accepts known routine and rejects unknown routine
    assert window.handle_ipc_command({"command": "sync_routine", "name": "daily"}) is True
    assert window.handle_ipc_command({"command": "run_routine", "name": "missing"}) is False
    window.request_quit()


def test_opt_in_system_tray_hide_restore_and_explicit_quit(
    qtbot: Any,
    tmp_path: Path,
) -> None:
    # Default close_to_tray=False keeps tray inactive
    w_off = DevManagerWindow(
        config=WorkspaceConfig(),
        config_path=tmp_path / "ws_off.json",
        force_tray=True,
    )
    qtbot.addWidget(w_off)
    assert w_off.is_tray_mode_active is False
    w_off.close()

    # Opt-in close_to_tray=True hides window on close() instead of terminating
    w_tray = DevManagerWindow(
        config=WorkspaceConfig(appearance=AppearanceConfig(close_to_tray=True)),
        config_path=tmp_path / "ws_tray.json",
        force_tray=True,
    )
    qtbot.addWidget(w_tray)
    assert w_tray.is_tray_mode_active is True
    w_tray.show()
    qtbot.wait(30)
    assert w_tray.isVisible() is True

    w_tray.close()
    assert w_tray.isVisible() is False
    assert w_tray.is_tray_mode_active is True

    # Tray toggle restores window
    w_tray._toggle_window_visibility()
    assert w_tray.isVisible() is True

    # Explicit request_quit shuts down tray and exits cleanly
    w_tray.request_quit()
    assert w_tray.is_tray_mode_active is False


def test_routine_script_steps_live_output_sequential_and_drift_alerts(
    qtbot: Any,
    tmp_path: Path,
) -> None:
    import sys

    from gitit.workspace import (
        CustomScriptDef,
        discover_workspace,
        load_workspace_config,
        set_project_custom_scripts,
    )

    ws = tmp_path / "ws"
    p_one = ws / "cat" / "app-one"
    p_two = ws / "cat" / "app-two"
    p_one.mkdir(parents=True)
    p_two.mkdir(parents=True)
    (p_one / "pyproject.toml").write_text('[project]\nname = "app-one"\n', encoding="utf-8")
    (p_two / "pyproject.toml").write_text('[project]\nname = "app-two"\n', encoding="utf-8")

    k_one, k_two = normalize_project_key(p_one), normalize_project_key(p_two)
    cfg = WorkspaceConfig(
        roots=(WorkspaceRoot(id="r1", path=str(ws), mode=RootScanMode.CATEGORIZED),),
        appearance=AppearanceConfig(refresh_on_focus=False, sync_portfolio_on_startup=False),
    )
    cfg = set_project_custom_scripts(
        cfg,
        k_one,
        [
            CustomScriptDef(name="build", command=(sys.executable, "-c", "print('BUILD_ONE')")),
            CustomScriptDef(
                name="dev",
                command=(
                    sys.executable,
                    "-c",
                    "import time;print('DEV_ONE',flush=True);time.sleep(30)",
                ),
            ),
        ],
    )
    cfg = set_project_custom_scripts(
        cfg,
        k_two,
        [
            CustomScriptDef(name="build", command=(sys.executable, "-c", "print('BUILD_TWO')")),
            CustomScriptDef(
                name="dev",
                command=(
                    sys.executable,
                    "-c",
                    "import time;print('DEV_TWO',flush=True);time.sleep(30)",
                ),
            ),
        ],
    )
    scan = discover_workspace(cfg)

    dlg = RoutineEditorDialog(cfg, scan.projects)
    qtbot.addWidget(dlg)
    dlg.create_routine("Dual Dev")
    row_one = dlg._open_row_map[k_one]
    assert row_one.add_step_btn.property("variant") == "primary"
    assert row_one._picker_host.isHidden() is False
    assert row_one._empty_steps_hint.isHidden() is False
    assert row_one._custom_cmd_row.isHidden() is True
    assert row_one._alive_row.isHidden() is True

    # Switching to dock mode reveals Alive row; returning to live_output hides it
    row_one.set_launch_mode("dock")
    assert row_one._alive_row.isHidden() is False
    row_one.set_launch_mode("live_output")
    assert row_one._alive_row.isHidden() is True

    assert dlg.set_project_open(
        k_one,
        True,
        launch_mode="live_output",
        script_ids=["custom:build", "custom:dev"],
    )
    assert row_one._empty_steps_hint.isHidden() is True
    assert row_one._steps_host.isHidden() is False

    # Verify step buttons use icon variant (never clipped 28px)
    step_buttons = row_one._steps_host.findChildren(type(row_one.row_up_btn))
    assert step_buttons
    assert all(btn.property("variant") == "icon" for btn in step_buttons)

    assert dlg.set_project_open(
        k_two,
        True,
        launch_mode="live_output",
        script_ids=["custom:build", "custom:dev"],
    )
    routines = dlg.result_routines()

    alert_calls: list[list[tuple[str, str]]] = []
    alert_decisions: list[str] = ["cancel", "update_and_run"]
    cfg_path = tmp_path / "workspace.json"
    window = DevManagerWindow(
        config=WorkspaceConfig(
            roots=cfg.roots,
            appearance=cfg.appearance,
            project_overrides=cfg.project_overrides,
            routines=routines,
        ),
        config_path=cfg_path,
        confirm_routine_alerts=lambda alerts: (
            alert_calls.append([(a.script_id, a.kind) for a in alerts]),
            alert_decisions.pop(0),
        )[1],
    )
    qtbot.addWidget(window)
    window.show()
    try:
        # 1. Run routine -> BOTH projects execute build THEN dev inside their own Live Output
        assert window.run_routine_by_id("dual-dev", include_sync=False) is True
        qtbot.waitUntil(
            lambda: (
                k_one in window.scripts_env_view._sessions
                and k_two in window.scripts_env_view._sessions
                and "BUILD_ONE" in window.scripts_env_view._sessions[k_one].viewer.toPlainText()
                and "DEV_ONE" in window.scripts_env_view._sessions[k_one].viewer.toPlainText()
                and "BUILD_TWO" in window.scripts_env_view._sessions[k_two].viewer.toPlainText()
                and "DEV_TWO" in window.scripts_env_view._sessions[k_two].viewer.toPlainText()
            ),
            timeout=10000,
        )
        assert len(window.scripts_env_view.running_inline_sessions()) == 2
        assert window.running_alert_btn.isVisible() is True
        assert "2 個 Live Output" in window.running_alert_btn.text()

        # Stop both sessions
        assert window.scripts_env_view.stop_all_processes() == 2

        # 2. Modify app-one build to fail (must abort dev step) and remove dev from app-two
        window._config = set_project_custom_scripts(
            window._config,
            k_one,
            [
                CustomScriptDef(
                    name="build",
                    command=(
                        sys.executable,
                        "-c",
                        "import sys;print('FAIL_ONE',flush=True);sys.exit(3)",
                    ),
                ),
                CustomScriptDef(
                    name="dev",
                    command=(sys.executable, "-c", "print('SHOULD_NOT_RUN',flush=True)"),
                ),
            ],
        )
        window._config = set_project_custom_scripts(
            window._config,
            k_two,
            [
                CustomScriptDef(
                    name="build",
                    command=(sys.executable, "-c", "print('BUILD_TWO_ONLY',flush=True)"),
                ),
            ],
        )

        # First run with alerts -> cancelled
        assert window.run_routine_by_id("dual-dev", include_sync=False) is False
        assert len(alert_calls) == 1
        assert ("custom:build", "updated") in alert_calls[0]
        assert ("custom:dev", "missing") in alert_calls[0]

        # Second run -> update_and_run refreshes snapshot in workspace.json and runs valid steps
        assert window.run_routine_by_id("dual-dev", include_sync=False) is True
        qtbot.waitUntil(
            lambda: (
                "FAIL_ONE" in window.scripts_env_view._sessions[k_one].viewer.toPlainText()
                and "已中止後續 1 個步驟"
                in window.scripts_env_view._sessions[k_one].viewer.toPlainText()
                and "BUILD_TWO_ONLY"
                in window.scripts_env_view._sessions[k_two].viewer.toPlainText()
            ),
            timeout=10000,
        )
        assert "SHOULD_NOT_RUN" not in window.scripts_env_view._sessions[k_one].viewer.toPlainText()

        saved_cfg, _ = load_workspace_config(cfg_path)
        one_item = next(it for it in saved_cfg.routines[0].items if it.project_key == k_one)
        assert "sys.exit(3)" in " ".join(one_item.launch_scripts[0].expected_command)
    finally:
        window.scripts_env_view.stop_all_processes()
        window.request_quit()


def test_routine_editor_orders_open_projects_and_persists_sequence(
    qtbot: Any,
    tmp_path: Path,
) -> None:
    from gitit.routines_ops import resolve_routine_items
    from gitit.workspace import discover_workspace

    ws = tmp_path / "ws"
    p_alpha = ws / "cat" / "alpha-app"
    p_beta = ws / "cat" / "beta-app"
    p_gamma = ws / "cat" / "gamma-app"
    for p in (p_alpha, p_beta, p_gamma):
        p.mkdir(parents=True)
        (p / "pyproject.toml").write_text(f'[project]\nname = "{p.name}"\n', encoding="utf-8")

    k_alpha, k_beta, k_gamma = (normalize_project_key(p) for p in (p_alpha, p_beta, p_gamma))
    cfg = WorkspaceConfig(
        roots=(WorkspaceRoot(id="r1", path=str(ws), mode=RootScanMode.CATEGORIZED),)
    )
    scan = discover_workspace(cfg)

    dlg = RoutineEditorDialog(cfg, scan.projects)
    qtbot.addWidget(dlg)
    dlg.create_routine("Ordered Launch")
    assert dlg.set_project_open(k_alpha, True, launch_mode="live_output")
    assert dlg.set_project_open(k_beta, True, launch_mode="live_output")

    assert dlg._open_row_map[k_alpha].order_badge.text() == "#1"
    assert dlg._open_row_map[k_beta].order_badge.text() == "#2"
    assert dlg._open_row_map[k_gamma].order_badge.isHidden() is True
    assert dlg._open_row_map[k_alpha].row_up_btn.isEnabled() is False
    assert dlg._open_row_map[k_alpha].row_down_btn.isEnabled() is True
    assert dlg._open_row_map[k_beta].row_up_btn.isEnabled() is True
    assert dlg._open_row_map[k_beta].row_down_btn.isEnabled() is False

    # Move beta above alpha via ↑ button helper
    assert dlg.move_open_project(k_beta, -1) is True
    assert dlg._open_row_map[k_beta].order_badge.text() == "#1"
    assert dlg._open_row_map[k_alpha].order_badge.text() == "#2"

    # Drag-drop alpha back to top (insert_index=0)
    assert dlg.reorder_open_project_drop(k_alpha, 0) is True
    assert dlg._open_row_map[k_alpha].order_badge.text() == "#1"
    assert dlg._open_row_map[k_beta].order_badge.text() == "#2"

    # Move beta back to #1 and save
    assert dlg.move_open_project(k_beta, -1) is True
    routines = dlg.result_routines()
    assert [it.project_key for it in routines[0].items] == [k_beta, k_alpha]
    assert [it.project_key for it in resolve_routine_items(routines[0], cfg)] == [
        k_beta,
        k_alpha,
    ]

    # Re-opening editor restores exact saved #1/#2 order
    saved_cfg = WorkspaceConfig(roots=cfg.roots, routines=routines)
    dlg2 = RoutineEditorDialog(saved_cfg, scan.projects)
    qtbot.addWidget(dlg2)
    assert dlg2._open_row_map[k_beta].order_badge.text() == "#1"
    assert dlg2._open_row_map[k_alpha].order_badge.text() == "#2"
    assert dlg2._open_rows[0].entry.key == k_beta
    assert dlg2._open_rows[1].entry.key == k_alpha
    dlg2.close()
    dlg.close()


def test_routine_editor_library_grouping_scope_filter_and_library_quick_add(
    qtbot: Any,
    tmp_path: Path,
) -> None:
    from gitit.workspace import (
        ProjectFolderDef,
        ProjectOverride,
        discover_workspace,
        load_workspace_config,
    )

    ws = tmp_path / "ws"
    p_pin = ws / "cat-a" / "pinned-app"
    p_f1 = ws / "cat-b" / "web-one"
    p_f2 = ws / "cat-b" / "web-two"
    p_other = ws / "cat-c" / "other-tool"
    for p in (p_pin, p_f1, p_f2, p_other):
        p.mkdir(parents=True)
        (p / "pyproject.toml").write_text(f'[project]\nname = "{p.name}"\n', encoding="utf-8")

    k_pin, k_f1, k_f2, k_other = (normalize_project_key(p) for p in (p_pin, p_f1, p_f2, p_other))
    cfg = WorkspaceConfig(
        roots=(WorkspaceRoot(id="r1", path=str(ws), mode=RootScanMode.CATEGORIZED),),
        project_overrides={k_pin: ProjectOverride(pinned=True)},
        folders=(
            ProjectFolderDef(
                id="web-suite",
                name="Web Suite",
                project_keys=(k_f1, k_f2),
            ),
        ),
    )
    scan = discover_workspace(cfg)

    dlg = RoutineEditorDialog(cfg, scan.projects)
    qtbot.addWidget(dlg)
    dlg.create_routine("Grouped Flow")

    # Groups reflect Library hierarchy: Pinned -> Folder -> Categories
    group_ids = list(dlg._open_group_map.keys())
    assert group_ids[0] == "pinned"
    assert group_ids[1] == "folder:web-suite"
    assert "category:cat-c" in group_ids

    # Scope filter: pinned shows only pinned-app
    assert dlg.set_scope_filter("pinned") is True
    assert dlg._open_row_map[k_pin].isHidden() is False
    assert dlg._open_row_map[k_f1].isHidden() is True
    assert dlg._open_row_map[k_other].isHidden() is True

    # Scope filter: folder shows only Web Suite members
    assert dlg.set_scope_filter("folder:web-suite") is True
    assert dlg._open_row_map[k_f1].isHidden() is False
    assert dlg._open_row_map[k_f2].isHidden() is False
    assert dlg._open_row_map[k_pin].isHidden() is True

    # Folder-name search also matches members inside that folder
    assert dlg.set_scope_filter("all") is True
    dlg.filter_input.setText("Web Suite")
    assert dlg._open_row_map[k_f1].isHidden() is False
    assert dlg._open_row_map[k_f2].isHidden() is False
    assert dlg._open_row_map[k_other].isHidden() is True
    dlg.filter_input.clear()

    # One-click group add enables both members in Web Suite
    folder_header, _ = dlg._open_group_map["folder:web-suite"]
    folder_header.add_all_btn.click()
    assert dlg._open_row_map[k_f1].open_check.isChecked() is True
    assert dlg._open_row_map[k_f2].open_check.isChecked() is True
    dlg.close()

    # Window helper: add directly from Library to new Sync routine and existing Open routine
    cfg_path = tmp_path / "workspace.json"
    window = DevManagerWindow(config=cfg, config_path=cfg_path)
    qtbot.addWidget(window)
    created = window.add_projects_to_routine(
        None,
        [k_f1, k_f2],
        mode="sync",
        new_routine_name="Suite Sync",
        open_editor=False,
    )
    assert created is not None
    assert created.id == "suite-sync"
    assert all(it.sync_git and not it.launch_enabled for it in created.items)

    updated = window.add_projects_to_routine(
        created.id,
        [k_pin],
        mode="open",
        open_editor=False,
    )
    assert updated is not None
    pin_item = next(it for it in updated.items if it.project_key == k_pin)
    assert pin_item.launch_enabled is True
    assert pin_item.effective_launch_mode == "live_output"

    loaded, warn = load_workspace_config(cfg_path)
    assert warn is None
    assert loaded.routines[0].id == "suite-sync"
    assert len(loaded.routines[0].items) == 3
    window.close()
