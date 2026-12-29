"""Main desktop window: Full-Screen Game Library Card Wall + Project Hero Stage."""

from __future__ import annotations

import contextlib
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Any

from PySide6.QtCore import QEvent, QObject, QPoint, Qt, QTimer
from PySide6.QtGui import QKeySequence, QMouseEvent, QResizeEvent, QShortcut
from PySide6.QtWidgets import (
    QAbstractButton,
    QApplication,
    QBoxLayout,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QStackedWidget,
    QTabWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from gitit.config import ConfigSnapshot, load_config
from gitit.desktop.app_icon import (
    build_app_icon,
    ensure_app_icon_ico_file,
    render_app_icon_pixmap,
)
from gitit.desktop.changes_view import ChangesView
from gitit.desktop.dialogs import PublishOptions, PublishRepoDialog, WorkspaceRootDialog
from gitit.desktop.files_view import FilesView
from gitit.desktop.flow_layout import FlowLayout
from gitit.desktop.history_view import HistoryFilter, HistoryView
from gitit.desktop.library_home_view import LibraryHomeView
from gitit.desktop.m2_dialogs import (
    DevPortsDialog,
    GitHubCloneDialog,
    GlobalUvToolsDialog,
    ProjectInitWizardDialog,
)
from gitit.desktop.overview_view import ProjectOverviewView
from gitit.desktop.project_icon_renderer import render_project_icon_pixmap
from gitit.desktop.routine_dialog import RoutineEditorDialog
from gitit.desktop.scripts_env_view import RunningInlineSession, ScriptsEnvView
from gitit.desktop.settings_dialog import SettingsDialog
from gitit.desktop.toast_popup import ToastPopup
from gitit.desktop.tray_controller import TrayController
from gitit.desktop.workers import TaskRunner
from gitit.git_ops import (
    ChangedFile,
    CommitDetail,
    CommitEntry,
    DiscardResult,
    FileDiffPreview,
    GitClient,
    PullResult,
    PushResult,
    RepoSummary,
)
from gitit.github_api import GitHubClient
from gitit.platform.app_identity import (
    WindowsTaskbarBinding,
    apply_windows_taskbar_icon,
    release_windows_taskbar_icon,
)
from gitit.platform.launcher import (
    LaunchResult,
    open_file_in_editor,
    open_in_editor,
    open_in_explorer,
    open_in_terminal,
    reveal_in_explorer,
    run_command_in_terminal,
)
from gitit.platform.self_update import (
    SelfUpdateResult,
    detect_self_repo_dir,
    pull_self_update,
    spawn_self_restart_helper,
)
from gitit.project_icons import resolve_project_icon
from gitit.routines_ops import (
    AliveStatus,
    RoutineRunReport,
    RoutineScriptAlert,
    RoutineSyncReport,
    check_all_projects_alive,
    check_project_alive,
    derive_alive_signature,
    inspect_routine_script_alerts,
    refresh_routine_script_snapshots,
    resolve_routine_items,
    resolve_routine_script_steps,
    run_routine,
    spawn_detached_project_command,
    stop_tracked_project,
    sync_routine,
)
from gitit.scripts_ops import ProjectScript
from gitit.theme import (
    BUILTIN_THEMES,
    LAVENDER_ATELIER,
    TWILIGHT_FORGE,
    ThemeTokens,
    compile_qss,
    load_theme_pack,
    resolve_theme,
)
from gitit.workspace import (
    DEFAULT_CATEGORY,
    DEFAULT_TEXT_ZOOM,
    TEXT_ZOOM_STEP,
    CategoryDef,
    CustomScriptDef,
    ProjectEntry,
    ProjectOverride,
    RoutineDef,
    RoutineItemDef,
    TerminalProfile,
    ToolsConfig,
    WorkspaceConfig,
    apply_config_to_projects,
    assign_project_to_folder,
    assign_projects_to_folder,
    clamp_text_zoom,
    create_project_folder,
    delete_project_folder,
    detect_stack_tags,
    discover_workspace,
    find_routine,
    get_project_custom_icon,
    get_project_custom_scripts,
    get_project_launch_pref,
    get_project_script_labels,
    get_project_script_order,
    get_project_script_prefer_terminal,
    get_running_pids_path,
    get_status_cache_path,
    get_workspace_config_path,
    list_effective_categories,
    load_status_cache_snapshot,
    load_workspace_config,
    normalize_project_key,
    record_recent_project,
    rename_project_folder,
    reorder_folder_projects,
    reorder_pinned_projects,
    save_status_cache,
    save_workspace_config,
    set_folder_category,
    set_folder_pinned,
    set_items_pinned,
    set_project_custom_icon,
    set_project_custom_scripts,
    set_project_launch_pref,
    set_project_pinned,
    set_project_script_label,
    set_project_script_order,
    set_project_script_prefer_terminal,
    set_projects_category,
    set_projects_hidden,
    slugify_routine_id,
    upsert_routine,
)
from gitit.workspace import set_project_display_name as apply_project_display_name_override

_LAUNCH_TARGET_DOCK = "__dock__"
_LAUNCH_TARGET_EDITOR = "__editor__"


class _MergedTitleBar(QFrame):
    """Unified application header + frameless OS title bar with native move & double-click."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("topBar")
        self.setFixedHeight(44)

    def _is_interactive_child(self, pos: QPoint) -> bool:
        child = self.childAt(pos)
        while child is not None and child is not self:
            if isinstance(child, QAbstractButton):
                return True
            child = child.parentWidget()
        return False

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and not self._is_interactive_child(
            event.position().toPoint()
        ):
            win = self.window()
            handle = win.windowHandle() if win is not None else None
            if handle is not None and handle.startSystemMove():
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and not self._is_interactive_child(
            event.position().toPoint()
        ):
            win = self.window()
            if win is not None:
                if win.isMaximized():
                    win.showNormal()
                else:
                    win.showMaximized()
                event.accept()
                return
        super().mouseDoubleClickEvent(event)


@dataclass(frozen=True)
class ProjectSnapshot:
    """Loaded Git state for the active project."""

    project_key: str
    summary: RepoSummary
    changes: tuple[ChangedFile, ...]
    commits: tuple[CommitEntry, ...]


def _format_self_restart_prompt(
    result: SelfUpdateResult | None,
    running_sessions: Sequence[RunningInlineSession],
    *,
    force_sync: bool = False,
) -> tuple[str, str]:
    """Build `(window_title, body_text)` for the pre-restart confirmation dialog."""
    sections: list[str] = []
    if result is not None and not force_sync:
        title = "gitit 已拉取最新更新"
        short_before = result.head_before[:7] if result.head_before else "?"
        short_after = result.head_after[:7] if result.head_after else "?"
        lines = [
            f"已成功更新至最新版本：{short_before} → {short_after}"
            f"（共變更 {len(result.changed_files)} 個檔案）"
        ]
        if result.changed_files:
            preview = list(result.changed_files[:5])
            lines.extend(f"  • {path}" for path in preview)
            extra = len(result.changed_files) - len(preview)
            if extra > 0:
                lines.append(f"  … 另有 {extra} 個檔案")
        if result.needs_sync:
            lines.append("• 偵測到相依套件變更，重啟前會自動在背景執行 uv sync。")
        sections.append("\n".join(lines))
    else:
        title = "確認同步套件並重啟 gitit"
        sections.append("即將關閉視窗，在背景執行 uv sync 同步相依套件後自動重新啟動 gitit。")

    if running_sessions:
        proc_lines = [f"• {s.project_name}: {s.command} (PID {s.pid})" for s in running_sessions]
        sections.append(
            f"目前有 {len(running_sessions)} 個專案的 Live Output 仍在執行中：\n"
            + "\n".join(proc_lines)
            + "\n重啟 gitit 會直接終止這些 Live Output 行程樹並釋放對應的 Port。"
        )

    sections.append("外部終端機與背景 Dock 啟動的獨立服務不受影響，會持續運作。")
    sections.append("是否立即關閉並自動重啟 gitit？")
    return title, "\n\n".join(sections)


def _format_discard_prompt(files: Sequence[ChangedFile]) -> tuple[str, str]:
    """Build `(window_title, body_text)` for the GitHub Desktop-style Discard confirmation."""
    will_remove = [
        item.display_path for item in files if item.is_untracked or item.index_status in ("A", "C")
    ]
    will_restore = [
        item.display_path
        for item in files
        if not (item.is_untracked or item.index_status in ("A", "C"))
    ]

    title = "放棄變更" if len(files) == 1 else f"放棄 {len(files)} 個檔案的變更"
    sections: list[str] = []

    if will_restore:
        shown = will_restore[:8]
        lines = [f"以下 {len(will_restore)} 個已追蹤檔案將還原至上次 Commit (HEAD)："]
        lines.extend(f"  • {path}" for path in shown)
        if len(will_restore) > len(shown):
            lines.append(f"  … 另有 {len(will_restore) - len(shown)} 個檔案")
        sections.append("\n".join(lines))

    if will_remove:
        shown = will_remove[:8]
        lines = [f"以下 {len(will_remove)} 個未追蹤／新增檔案將從磁碟永久刪除："]
        lines.extend(f"  • {path}" for path in shown)
        if len(will_remove) > len(shown):
            lines.append(f"  … 另有 {len(will_remove) - len(shown)} 個檔案")
        sections.append("\n".join(lines))

    sections.append("此操作無法透過 Git 復原，確定要放棄這些變更嗎？")
    return title, "\n\n".join(sections)


class DevManagerWindow(QMainWindow):
    """Master Dev Manager desktop window with Game Library Card Wall & Hero Stage."""

    def __init__(
        self,
        *,
        config: WorkspaceConfig | None = None,
        config_path: Path | None = None,
        initial_theme_pack: Path | None = None,
        initial_project: Path | None = None,
        git_factory: Callable[[Path], GitClient] = GitClient,
        github_client: Any | None = None,
        config_loader: Callable[..., ConfigSnapshot] = load_config,
        editor_opener: Callable[[Path, ToolsConfig], LaunchResult] = open_in_editor,
        terminal_opener: Callable[..., LaunchResult] = open_in_terminal,
        explorer_opener: Callable[[Path], LaunchResult] = open_in_explorer,
        start_in_tray: bool = False,
        force_tray: bool = False,
        confirm_close_running: Callable[[Sequence[RunningInlineSession]], bool] | None = None,
        confirm_self_restart: (
            Callable[[SelfUpdateResult | None, Sequence[RunningInlineSession]], bool] | None
        ) = None,
        confirm_discard: Callable[[Sequence[ChangedFile]], bool] | None = None,
        confirm_routine_alerts: (Callable[[Sequence[RoutineScriptAlert]], str] | None) = None,
        self_repo_dir: Path | None = None,
        self_restart_spawner: Callable[..., tuple[bool, str | None]] = spawn_self_restart_helper,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowFlags(
            Qt.WindowType.Window
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowSystemMenuHint
            | Qt.WindowType.WindowMinimizeButtonHint
            | Qt.WindowType.WindowMaximizeButtonHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setWindowTitle("gitit — Master Dev Manager")
        self.setWindowIcon(build_app_icon())
        self.resize(1400, 880)
        self.setMinimumSize(680, 520)
        self._resize_margin = 6
        self._taskbar_binding: WindowsTaskbarBinding | None = None
        self.installEventFilter(self)

        self._config_path = config_path
        self._status_cache_path = get_status_cache_path(config_path)
        self._pids_path = get_running_pids_path(config_path)
        self._start_in_tray = start_in_tray
        self._quit_requested = False
        self._skip_close_running_confirm = False
        self._confirm_close_running = confirm_close_running
        self._confirm_self_restart = confirm_self_restart
        self._confirm_discard = confirm_discard
        self._confirm_routine_alerts = confirm_routine_alerts
        self._self_repo_dir = self_repo_dir if self_repo_dir is not None else detect_self_repo_dir()
        self._startup_self_head: str | None = None
        if self._self_repo_dir is not None:
            try:
                self._startup_self_head = git_factory(self._self_repo_dir).get_head_hash()
            except Exception:
                self._startup_self_head = None
        self._self_restart_spawner = self_restart_spawner
        self._self_update_busy = False
        self._alive_statuses: dict[str, AliveStatus] = {}
        self._git_factory = git_factory
        self._github_client = github_client if github_client is not None else GitHubClient()
        self._config_loader = config_loader
        self._editor_opener = editor_opener
        self._terminal_opener = terminal_opener
        self._explorer_opener = explorer_opener

        if config is not None:
            self._config = config
            load_warn = None
        else:
            self._config, load_warn = load_workspace_config(config_path)

        pack_override = initial_theme_pack or (
            Path(self._config.appearance.external_theme_pack_path)
            if self._config.appearance.external_theme_pack_path
            else None
        )
        self._tokens, theme_warn = resolve_theme(
            self._config.appearance.active_theme_id,
            pack_override,
        )

        self._runner = TaskRunner(self)
        self._projects: list[ProjectEntry] = []
        self._projects_by_key: dict[str, ProjectEntry] = {}
        self._active_project: ProjectEntry | None = None
        self._active_summary: RepoSummary | None = None
        self._active_changes: list[ChangedFile] = []
        self._active_commits: list[CommitEntry] = []
        self._last_snapshot: ProjectSnapshot | None = None
        self._pending_history_hash: str | None = None
        self._silent_diff_reload = False
        self._suppress_scripts_refresh_sync = False
        self._busy = False
        self._busy_action: str | None = None
        self._manual_refresh_in_flight = False
        self._retry_action: Callable[[], None] | None = None
        self._was_app_inactive = False
        self._last_refresh_ts = 0.0

        self._portfolio_gen = 0
        self._sync_done_count = 0
        self._sync_total_count = 0
        self._last_synced_at: str | None = None
        self._selection_gen = 0
        self._diff_gen = 0
        self._history_gen = 0

        self._focus_timer = QTimer(self)
        self._focus_timer.setSingleShot(True)
        self._focus_timer.setInterval(500)
        self._focus_timer.timeout.connect(self._on_focus_refresh_timeout)

        # Calm refresh hint: only update Refresh button label if >300ms
        self._refresh_hint_timer = QTimer(self)
        self._refresh_hint_timer.setSingleShot(True)
        self._refresh_hint_timer.setInterval(300)
        self._refresh_hint_timer.timeout.connect(self._show_refreshing_label)

        self._tray = TrayController(self, force_enable=force_tray)
        self._tray.toggle_window_requested.connect(self._toggle_window_visibility)
        self._tray.show_window_requested.connect(self._focus_window)
        self._tray.run_routine_requested.connect(self.run_routine_by_id)
        self._tray.sync_routine_requested.connect(self.sync_routine_by_id)
        self._tray.dock_launch_requested.connect(self.dock_launch_project)
        self._tray.check_alive_requested.connect(self.refresh_alive_statuses)
        self._tray.quit_requested.connect(self.request_quit)

        self._build_ui()
        self._sync_tray_state()
        cache_snap = load_status_cache_snapshot(self._status_cache_path)
        self._last_synced_at = cache_snap.last_synced_at
        self.library_view.preload_summaries(
            cache_snap.summaries,
            last_synced_at=cache_snap.last_synced_at,
        )
        self._bind_shortcuts()
        self.apply_theme(self._tokens)

        if load_warn:
            self.show_banner(load_warn, tone="warning")
        elif theme_warn:
            self.show_banner(theme_warn, tone="warning")

        self.refresh_portfolio(
            select_path=initial_project,
            sync_badges=self._config.appearance.sync_portfolio_on_startup,
        )
        if initial_project is not None and self._active_project is not None:
            self._show_project_stage()
        else:
            self.show_library_home()

    def _custom_icons_map(self) -> dict[str, str]:
        return {
            key: ov.custom_icon
            for key, ov in self._config.project_overrides.items()
            if ov.custom_icon
        }

    def _build_ui(self) -> None:
        root = QWidget()
        self.setCentralWidget(root)
        outer = QVBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # ==================== Merged Application + Window Title Bar ====================
        self._title_bar = _MergedTitleBar(self)
        top_layout = QHBoxLayout(self._title_bar)
        top_layout.setContentsMargins(14, 0, 0, 0)
        top_layout.setSpacing(8)

        brand_icon = QLabel()
        brand_icon.setPixmap(render_app_icon_pixmap(20))
        brand_icon.setFixedSize(20, 20)
        brand = QLabel("gitit")
        brand.setObjectName("brandTitle")
        self._crumb_label = QLabel("✦ LIBRARY")
        self._crumb_label.setObjectName("crumbPill")
        self._crumb_label.setMaximumWidth(260)
        self.running_alert_btn = QToolButton()
        self.running_alert_btn.setObjectName("runningAlertPill")
        self.running_alert_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.running_alert_btn.setVisible(False)
        self._running_alert_menu = QMenu(self.running_alert_btn)
        self.running_alert_btn.setMenu(self._running_alert_menu)
        top_layout.addWidget(brand_icon)
        top_layout.addWidget(brand)
        top_layout.addWidget(self._crumb_label)
        top_layout.addWidget(self.running_alert_btn)
        top_layout.addStretch(1)

        self.self_update_btn = QToolButton()
        self.self_update_btn.setText("↻ 更新 gitit")
        self.self_update_btn.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
        self.self_update_btn.setToolTip(
            "一鍵安全拉取 gitit 最新版本（git pull --ff-only），若相依套件變更會自動 uv sync 並重啟"
        )
        self.self_update_btn.clicked.connect(
            lambda: self.trigger_self_update(force_sync_restart=False)
        )
        self_update_menu = QMenu(self.self_update_btn)
        self_update_menu.addAction(
            "↻ 拉取最新更新並自動重啟",
            lambda: self.trigger_self_update(force_sync_restart=False),
        )
        self_update_menu.addAction(
            "⚙ 強制同步套件 (uv sync) 並重啟 gitit",
            lambda: self.trigger_self_update(force_sync_restart=True),
        )
        self.self_update_btn.setMenu(self_update_menu)
        self.self_update_btn.setVisible(self._self_repo_dir is not None)
        top_layout.addWidget(self.self_update_btn)

        self._uv_tools_btn = QPushButton("uv Tools")
        self._uv_tools_btn.setProperty("variant", "accentSoft")
        self._uv_tools_btn.setToolTip("檢視、升級或移除全域 uv tool 工具")
        self._uv_tools_btn.clicked.connect(self.open_uv_tools_manager)
        top_layout.addWidget(self._uv_tools_btn)

        self.dev_ports_top_btn = QPushButton("⚡ Ports")
        self.dev_ports_top_btn.setToolTip("檢視並釋放殘留的本機開發伺服器 Port")
        self.dev_ports_top_btn.clicked.connect(self.open_dev_ports_manager)
        top_layout.addWidget(self.dev_ports_top_btn)

        self._theme_toggle_btn = QToolButton()
        self._theme_toggle_btn.setText(self._tokens.name)
        self._theme_toggle_btn.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
        self._theme_toggle_btn.setToolTip(
            "點擊切換深／淺 RPG Atelier 主題；點箭頭可選擇全部內建主題"
        )
        self._theme_toggle_btn.clicked.connect(self.toggle_builtin_theme)
        theme_menu = QMenu(self._theme_toggle_btn)
        for tid, tkn in BUILTIN_THEMES.items():
            theme_menu.addAction(
                f"{tkn.name} ({tkn.mode})",
                lambda _checked=False, chosen_id=tid: self._select_builtin_theme(chosen_id),
            )
        self._theme_toggle_btn.setMenu(theme_menu)
        top_layout.addWidget(self._theme_toggle_btn)

        settings_btn = QPushButton("Settings")
        settings_btn.setToolTip("開啟設定 (Ctrl+,)")
        settings_btn.clicked.connect(self.open_settings)
        top_layout.addWidget(settings_btn)

        divider = QFrame()
        divider.setObjectName("topBarDivider")
        top_layout.addWidget(divider)

        self.minimize_btn = QPushButton("─")
        self.minimize_btn.setObjectName("winControlBtn")
        self.minimize_btn.setToolTip("最小化")
        self.minimize_btn.clicked.connect(self.showMinimized)

        self.maximize_btn = QPushButton("☐")
        self.maximize_btn.setObjectName("winControlBtn")
        self.maximize_btn.setToolTip("最大化")
        self.maximize_btn.clicked.connect(self._toggle_maximize)

        self.close_btn = QPushButton("✕")
        self.close_btn.setObjectName("winCloseBtn")
        self.close_btn.setToolTip("關閉視窗")
        self.close_btn.clicked.connect(self.close)

        win_ctrl_row = QHBoxLayout()
        win_ctrl_row.setContentsMargins(0, 0, 0, 0)
        win_ctrl_row.setSpacing(0)
        win_ctrl_row.addWidget(self.minimize_btn)
        win_ctrl_row.addWidget(self.maximize_btn)
        win_ctrl_row.addWidget(self.close_btn)
        top_layout.addLayout(win_ctrl_row)

        outer.addWidget(self._title_bar)

        # ==================== Dual-Screen Stack: 0 = Card Wall, 1 = Hero Stage ====================
        self._screen_stack = QStackedWidget()
        outer.addWidget(self._screen_stack, 1)

        # Screen 0: Full-Screen 4-Column Game Library Card Wall
        self.library_view = LibraryHomeView(self._tokens)
        self.portfolio_panel = self.library_view
        self.library_view.set_collapsed_categories(self._config.ui_state.collapsed_categories)
        self.library_view.set_custom_icons(self._custom_icons_map())
        self.library_view.project_selected.connect(self._on_portfolio_project_selected)
        self.library_view.refresh_requested.connect(self.sync_portfolio)
        self.library_view.sync_project_requested.connect(self._on_sync_single_project)
        self.library_view.init_project_requested.connect(self.open_init_wizard)
        self.library_view.clone_project_requested.connect(self.open_clone_dialog)
        self.library_view.add_root_requested.connect(self._quick_add_root)
        self.library_view.manage_settings_requested.connect(self.open_settings)
        self.library_view.pin_toggled.connect(self._on_pin_toggled)
        self.library_view.pinned_reordered.connect(self._on_pinned_reordered)
        self.library_view.category_reassigned.connect(self._on_category_reassigned)
        self.library_view.hide_requested.connect(self._on_hide_requested)
        self.library_view.quick_open_requested.connect(self._on_quick_open_for_key)
        self.library_view.collapsed_changed.connect(self._on_collapsed_changed)
        self.library_view.change_icon_requested.connect(self._on_change_icon_for_key)
        self.library_view.reset_icon_requested.connect(self._on_reset_icon_for_key)
        self.library_view.rename_project_requested.connect(self._on_rename_project_for_key)
        self.library_view.reset_project_name_requested.connect(self._on_reset_project_name_for_key)
        self.library_view.run_routine_requested.connect(self.run_routine_by_id)
        self.library_view.sync_routine_requested.connect(self.sync_routine_by_id)
        self.library_view.manage_routines_requested.connect(self.open_routine_manager)
        self.library_view.add_projects_to_routine_requested.connect(self.add_projects_to_routine)
        self.library_view.check_alive_requested.connect(self.refresh_alive_statuses)
        self.library_view.dock_launch_requested.connect(self.dock_launch_project)
        self.library_view.dock_stop_requested.connect(self.dock_stop_project)
        self.library_view.folder_created_requested.connect(self._on_folder_created)
        self.library_view.folder_renamed_requested.connect(self._on_folder_renamed)
        self.library_view.folder_deleted_requested.connect(self._on_folder_deleted)
        self.library_view.folder_pin_toggled.connect(self._on_folder_pin_toggled)
        self.library_view.folder_category_reassigned.connect(self._on_folder_category_reassigned)
        self.library_view.project_folder_assigned.connect(self._on_project_folder_assigned)
        self.library_view.folder_projects_reordered.connect(self._on_folder_projects_reordered)
        self.library_view.folder_view_changed.connect(self._on_folder_view_changed)
        self.library_view.batch_pin_requested.connect(self._on_batch_pin_requested)
        self.library_view.batch_folder_assigned.connect(self._on_batch_folder_assigned)
        self.library_view.batch_category_reassigned.connect(self._on_batch_category_reassigned)
        self.library_view.batch_hide_requested.connect(self._on_batch_hide_requested)
        self.library_view.batch_sync_requested.connect(self._on_batch_sync_requested)
        self._screen_stack.addWidget(self.library_view)

        # Screen 1: Dedicated Project Hero Stage
        self._stage_page = QWidget()
        stage_layout = QVBoxLayout(self._stage_page)
        stage_layout.setContentsMargins(0, 0, 0, 0)
        stage_layout.setSpacing(0)

        # Hero Banner
        self._project_header = QFrame()
        self._project_header.setObjectName("stageHero")
        self._hero_outer = QVBoxLayout(self._project_header)
        self._hero_outer.setContentsMargins(24, 14, 24, 16)
        self._hero_outer.setSpacing(12)

        hero_nav_row = QHBoxLayout()
        self.back_to_library_btn = QPushButton("← 專案總庫")
        self.back_to_library_btn.setProperty("variant", "backPill")
        self.back_to_library_btn.setToolTip("返回全螢幕專案卡片牆 (Alt+Left)")
        self.back_to_library_btn.clicked.connect(self.show_library_home)
        hero_nav_row.addWidget(self.back_to_library_btn)
        hero_nav_row.addStretch(1)
        self._hero_icon_source_caption = QLabel("")
        self._hero_icon_source_caption.setObjectName("mutedText")
        hero_nav_row.addWidget(self._hero_icon_source_caption)
        self._hero_outer.addLayout(hero_nav_row)

        self._hero_main_layout = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self._hero_main_layout.setSpacing(16)

        hero_identity_wrap = QWidget()
        hero_identity_row = QHBoxLayout(hero_identity_wrap)
        hero_identity_row.setContentsMargins(0, 0, 0, 0)
        hero_identity_row.setSpacing(16)

        # 76x76 Large Icon Squircle + corner edit button
        icon_box = QWidget()
        icon_box.setFixedSize(84, 84)
        self._hero_icon_label = QLabel(icon_box)
        self._hero_icon_label.setGeometry(0, 0, 76, 76)
        self._hero_icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self._edit_icon_btn = QToolButton(icon_box)
        self._edit_icon_btn.setObjectName("heroIconEditBtn")
        self._edit_icon_btn.setText("✎")
        self._edit_icon_btn.setGeometry(56, 56, 26, 26)
        self._edit_icon_btn.setToolTip("更換或還原專案圖示（僅寫入本機 workspace.json）")
        self._edit_icon_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        icon_menu = QMenu(self._edit_icon_btn)
        icon_menu.addAction("🎨 選擇自訂圖示檔…", self._pick_custom_project_icon)
        self._reset_icon_action = icon_menu.addAction(
            "還原預設自動偵測圖示", self._reset_custom_project_icon
        )
        self._edit_icon_btn.setMenu(icon_menu)
        hero_identity_row.addWidget(icon_box)

        # Title + Badges + Git Status Row
        title_col = QVBoxLayout()
        title_col.setSpacing(6)
        title_row = QHBoxLayout()
        title_row.setSpacing(8)
        self._project_title = QLabel("選擇一個專案開始")
        self._project_title.setObjectName("heroTitle")
        self._project_title.setMinimumWidth(80)
        self._rename_project_btn = QPushButton("✎")
        self._rename_project_btn.setProperty("variant", "link")
        self._rename_project_btn.setToolTip("重新命名專案顯示名稱（僅改顯示，不更動磁碟資料夾）")
        self._rename_project_btn.setFixedWidth(26)
        self._rename_project_btn.clicked.connect(self._prompt_rename_active_project)
        self._stage_pin_btn = QPushButton("☆")
        self._stage_pin_btn.setProperty("variant", "link")
        self._stage_pin_btn.setToolTip("切換釘選至 PINNED FAVORITES")
        self._stage_pin_btn.setFixedWidth(30)
        self._stage_pin_btn.clicked.connect(self._toggle_active_pin)
        self._stack_badge = QLabel("")
        self._stack_badge.setObjectName("badgeStack")
        self._stack_badge.setVisible(False)
        self._category_badge = QLabel("")
        self._category_badge.setObjectName("statusPill")
        self._category_badge.setVisible(False)
        title_row.addWidget(self._project_title, 0, Qt.AlignmentFlag.AlignVCenter)
        title_row.addWidget(self._rename_project_btn, 0, Qt.AlignmentFlag.AlignVCenter)
        title_row.addWidget(self._stage_pin_btn, 0, Qt.AlignmentFlag.AlignVCenter)
        title_row.addWidget(self._stack_badge, 0, Qt.AlignmentFlag.AlignVCenter)
        title_row.addWidget(self._category_badge, 0, Qt.AlignmentFlag.AlignVCenter)
        title_row.addStretch(1)

        self._git_meta_label = QLabel("")
        self._git_meta_label.setObjectName("monoText")
        self._git_meta_label.setWordWrap(True)
        title_col.addLayout(title_row)
        title_col.addWidget(self._git_meta_label)
        hero_identity_row.addLayout(title_col, 1)
        self._hero_main_layout.addWidget(hero_identity_wrap, 1)

        # Responsive Game Action Deck
        deck_wrap = QWidget()
        deck_col = QVBoxLayout(deck_wrap)
        deck_col.setContentsMargins(0, 0, 0, 0)
        deck_col.setSpacing(8)
        self._launch_row = QHBoxLayout()
        self._launch_lead_stretch = 1
        self._launch_row.addStretch(1)
        self.launch_btn = QToolButton()
        self.launch_btn.setText("▶ LAUNCH")
        self.launch_btn.setProperty("variant", "launch")
        self.launch_btn.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
        self.launch_btn.clicked.connect(self._on_primary_launch_clicked)
        self._launch_menu = QMenu(self.launch_btn)
        self.launch_btn.setMenu(self._launch_menu)
        self._launch_row.addWidget(self.launch_btn)
        deck_col.addLayout(self._launch_row)

        self._tools_wrap = QWidget()
        self._tools_flow = FlowLayout(
            self._tools_wrap,
            margin=0,
            h_spacing=6,
            v_spacing=6,
            align_right=True,
        )
        self._vscode_btn = QPushButton("VS Code")
        self._vscode_btn.clicked.connect(lambda: self._quick_open_active("editor"))

        self._term_btn = QToolButton()
        self._term_btn.setText("Terminal")
        self._term_btn.setToolTip("點擊開啟預設終端機；點右側箭頭可指定 WT / CMD / PowerShell")
        self._term_btn.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
        self._term_btn.clicked.connect(lambda: self._quick_open_active("terminal"))
        term_menu = QMenu(self._term_btn)
        term_menu.addAction("Windows Terminal (wt)", lambda: self._quick_open_active("wt"))
        term_menu.addAction("CMD (cmd.exe)", lambda: self._quick_open_active("cmd"))
        term_menu.addAction("PowerShell (pwsh)", lambda: self._quick_open_active("pwsh"))
        self._term_btn.setMenu(term_menu)

        self._folder_btn = QPushButton("Folder")
        self._folder_btn.clicked.connect(lambda: self._quick_open_active("explorer"))

        self._pull_btn = QPushButton("↓ Safe Pull")
        self._pull_btn.setAttribute(Qt.WidgetAttribute.WA_AlwaysShowToolTips, True)
        self._pull_btn.clicked.connect(self._on_pull_clicked)
        self._push_btn = QPushButton("↑ Push")
        self._push_btn.setAttribute(Qt.WidgetAttribute.WA_AlwaysShowToolTips, True)
        self._push_btn.setProperty("variant", "primary")
        self._push_btn.clicked.connect(self._on_push_clicked)
        self._publish_btn = QPushButton("☁ Publish")
        self._publish_btn.setAttribute(Qt.WidgetAttribute.WA_AlwaysShowToolTips, True)
        self._publish_btn.setProperty("variant", "primary")
        self._publish_btn.clicked.connect(self._on_publish_clicked)
        self._publish_btn.setVisible(False)
        self._refresh_btn = QPushButton("↻ F5")
        self._refresh_btn.setToolTip("重新整理目前選取的專案 (F5 / Ctrl+R)")
        self._refresh_btn.clicked.connect(self.refresh_current_project)

        self._open_tools_group = QFrame()
        self._open_tools_group.setObjectName("heroActionGroup")
        open_grp_layout = QHBoxLayout(self._open_tools_group)
        open_grp_layout.setContentsMargins(4, 3, 4, 3)
        open_grp_layout.setSpacing(4)
        for btn in (self._vscode_btn, self._term_btn, self._folder_btn):
            open_grp_layout.addWidget(btn)

        self._tools_divider = QFrame()
        self._tools_divider.setObjectName("heroActionDivider")

        self._git_tools_group = QFrame()
        self._git_tools_group.setObjectName("heroActionGroup")
        git_grp_layout = QHBoxLayout(self._git_tools_group)
        git_grp_layout.setContentsMargins(4, 3, 4, 3)
        git_grp_layout.setSpacing(4)
        for btn in (self._pull_btn, self._push_btn, self._publish_btn, self._refresh_btn):
            git_grp_layout.addWidget(btn)

        self._tools_flow.addWidget(self._open_tools_group)
        self._tools_flow.addWidget(self._tools_divider)
        self._tools_flow.addWidget(self._git_tools_group)
        deck_col.addWidget(self._tools_wrap)

        self._hero_main_layout.addWidget(deck_wrap)
        self._hero_outer.addLayout(self._hero_main_layout)
        stage_layout.addWidget(self._project_header)

        # Stage Workbench Stack: 0 = Empty message, 1 = 5-Tab Game Workbench
        self._body_stack = QStackedWidget()
        stage_layout.addWidget(self._body_stack, 1)

        empty_page = QWidget()
        empty_layout = QVBoxLayout(empty_page)
        empty_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._empty_workbench_label = QLabel(
            "請返回專案總庫選擇專案，或至 Settings 新增工作區根目錄。"
        )
        self._empty_workbench_label.setObjectName("mutedText")
        empty_layout.addWidget(self._empty_workbench_label)
        self._body_stack.addWidget(empty_page)

        self.tabs = QTabWidget()

        self.overview_view = ProjectOverviewView(self._tokens)
        self.overview_view.run_script_inline_requested.connect(self._on_overview_run_inline)
        self.overview_view.run_script_terminal_requested.connect(self._on_overview_run_terminal)
        self.overview_view.view_all_scripts_requested.connect(
            lambda: self.tabs.setCurrentWidget(self.scripts_env_view)
        )
        self.overview_view.status_message.connect(
            lambda msg, tone: self.show_banner(msg, tone=tone)
        )
        self.overview_view.zoom_step_requested.connect(
            lambda step: self.zoom_in_text() if step > 0 else self.zoom_out_text()
        )

        self._changes_stack = QStackedWidget()
        self._non_git_changes_label = QLabel(
            "此專案目前不是 Git 倉庫；可使用 Overview / Files / Scripts & Env 分頁。"
        )
        self._non_git_changes_label.setObjectName("mutedText")
        self._non_git_changes_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.changes_view = ChangesView(self._tokens)
        self.changes_view.file_selected.connect(self._on_changed_file_selected)
        self.changes_view.commit_requested.connect(self._on_commit_requested)
        self.changes_view.ignore_requested.connect(self._on_ignore_requested)
        self.changes_view.discard_requested.connect(self._on_discard_requested)
        self._changes_stack.addWidget(self._non_git_changes_label)
        self._changes_stack.addWidget(self.changes_view)

        self._history_stack = QStackedWidget()
        self._non_git_history_label = QLabel("此專案目前不是 Git 倉庫，尚無 Commit 歷史紀錄。")
        self._non_git_history_label.setObjectName("mutedText")
        self._non_git_history_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.history_view = HistoryView(self._tokens)
        self.history_view.filter_changed.connect(self._on_history_filter_changed)
        self.history_view.commit_selected.connect(self._on_commit_selected)
        self.history_view.load_diff_requested.connect(self._on_load_commit_diff)
        self._history_stack.addWidget(self._non_git_history_label)
        self._history_stack.addWidget(self.history_view)

        self.files_view = FilesView(
            tokens=self._tokens,
            zoom_percent=self._config.ui_state.text_zoom_percent,
        )
        self.files_view.open_file_requested.connect(self._on_open_file_in_editor)
        self.files_view.reveal_path_requested.connect(self._on_reveal_in_explorer)
        self.files_view.file_saved.connect(self._on_project_file_saved)
        self.files_view.files_changed.connect(self._on_project_files_changed)
        self.files_view.zoom_changed.connect(self._on_text_zoom_changed)
        self.files_view.status_message.connect(lambda msg, tone: self.show_banner(msg, tone=tone))
        self.overview_view.set_zoom_percent(self._config.ui_state.text_zoom_percent)

        self.scripts_env_view = ScriptsEnvView(tokens=self._tokens)
        self.scripts_env_view.run_in_terminal_requested.connect(self._on_run_script_in_terminal)
        self.scripts_env_view.custom_scripts_changed.connect(self._on_custom_scripts_changed)
        self.scripts_env_view.script_order_changed.connect(self._on_script_order_changed)
        self.scripts_env_view.script_label_changed.connect(self._on_script_label_changed)
        self.scripts_env_view.script_prefer_terminal_changed.connect(
            self._on_script_prefer_terminal_changed
        )
        self.scripts_env_view.bind_launch_script_requested.connect(
            self._on_bind_launch_script_requested
        )
        self.scripts_env_view.unbind_launch_script_requested.connect(
            self._on_unbind_launch_script_requested
        )
        self.scripts_env_view.open_file_requested.connect(self._on_open_file_in_editor)
        self.scripts_env_view.status_message.connect(
            lambda msg, tone: self.show_banner(msg, tone=tone)
        )
        self.scripts_env_view.inline_process_state_changed.connect(
            self._on_inline_process_state_changed
        )
        self.scripts_env_view.open_dev_ports_requested.connect(self.open_dev_ports_manager)
        self.scripts_env_view.scripts_refreshed.connect(self._on_scripts_refreshed)

        self.tabs.addTab(self.overview_view, "✦ Overview")
        self.tabs.addTab(self.files_view, "Files")
        self.tabs.addTab(self._changes_stack, "Changes")
        self.tabs.addTab(self._history_stack, "History")
        self._scripts_tab_index = self.tabs.addTab(self.scripts_env_view, "Scripts && Env")
        self.tabs.currentChanged.connect(self._on_tab_changed)
        self._body_stack.addWidget(self.tabs)

        self._screen_stack.addWidget(self._stage_page)
        self._update_header_actions()

        # Floating overlay toast popup (never shifts layout)
        self._toast = ToastPopup(self)
        self._banner = self._toast

    def _bind_shortcuts(self) -> None:
        QShortcut(QKeySequence("Ctrl+K"), self).activated.connect(self._jump_to_library_search)
        QShortcut(QKeySequence("Ctrl+F"), self).activated.connect(self._jump_to_library_search)
        QShortcut(QKeySequence("Alt+Left"), self).activated.connect(self.show_library_home)
        QShortcut(QKeySequence("Escape"), self).activated.connect(self._on_escape_shortcut)
        QShortcut(QKeySequence("Ctrl+A"), self).activated.connect(self._on_select_all_shortcut)
        QShortcut(QKeySequence("Return"), self).activated.connect(self._on_activate_shortcut)
        QShortcut(QKeySequence("Enter"), self).activated.connect(self._on_activate_shortcut)
        QShortcut(QKeySequence("F5"), self).activated.connect(self.refresh_current_project)
        QShortcut(QKeySequence("Ctrl+R"), self).activated.connect(self.refresh_current_project)
        QShortcut(QKeySequence("Ctrl+Shift+R"), self).activated.connect(self.sync_portfolio)
        QShortcut(QKeySequence("Ctrl+,"), self).activated.connect(self.open_settings)
        QShortcut(QKeySequence(QKeySequence.StandardKey.Save), self).activated.connect(
            self._on_save_shortcut
        )

        # Deduplicate zoom shortcuts so Windows StandardKey.ZoomIn == "Ctrl++" never warns
        seen_zoom_keys: set[str] = set()
        for seq, slot in (
            (QKeySequence(QKeySequence.StandardKey.ZoomIn), self.zoom_in_text),
            (QKeySequence("Ctrl++"), self.zoom_in_text),
            (QKeySequence("Ctrl+="), self.zoom_in_text),
            (QKeySequence(QKeySequence.StandardKey.ZoomOut), self.zoom_out_text),
            (QKeySequence("Ctrl+-"), self.zoom_out_text),
            (QKeySequence("Ctrl+_"), self.zoom_out_text),
            (QKeySequence("Ctrl+0"), self.reset_text_zoom),
        ):
            key_text = seq.toString()
            if key_text and key_text not in seen_zoom_keys:
                seen_zoom_keys.add(key_text)
                QShortcut(seq, self).activated.connect(slot)

    def set_text_zoom_percent(self, percent: int) -> int:
        """Apply and persist text zoom across Files Markdown/Text editors and Overview README."""
        clamped = clamp_text_zoom(percent)
        self.files_view.set_zoom_percent(clamped, emit_signal=False)
        self.overview_view.set_zoom_percent(clamped)
        if clamped != self._config.ui_state.text_zoom_percent:
            self._config = replace(
                self._config,
                ui_state=replace(self._config.ui_state, text_zoom_percent=clamped),
            )
            self._persist_config()
        return clamped

    def zoom_in_text(self) -> int:
        return self.set_text_zoom_percent(self._config.ui_state.text_zoom_percent + TEXT_ZOOM_STEP)

    def zoom_out_text(self) -> int:
        return self.set_text_zoom_percent(self._config.ui_state.text_zoom_percent - TEXT_ZOOM_STEP)

    def reset_text_zoom(self) -> int:
        return self.set_text_zoom_percent(DEFAULT_TEXT_ZOOM)

    def _on_text_zoom_changed(self, percent: int) -> None:
        self.set_text_zoom_percent(percent)

    def _on_save_shortcut(self) -> None:
        if not self.is_library_visible and self.tabs.currentWidget() is self.files_view:
            self.files_view.save_current_file()

    def _on_project_file_saved(self, _saved_path: Path) -> None:
        self._last_snapshot = None
        self.refresh_active_project(silent=True)
        self._refresh_hero_icon_and_overview()

    def _on_project_files_changed(self) -> None:
        self._last_snapshot = None
        self.refresh_active_project(silent=True)
        self._refresh_hero_icon_and_overview()

    # ==================== Navigation & Public Seams ====================

    @property
    def active_tokens(self) -> ThemeTokens:
        """Return the currently applied ThemeTokens."""
        return self._tokens

    @property
    def projects(self) -> tuple[ProjectEntry, ...]:
        """Return currently discovered projects in display order."""
        return tuple(self._projects)

    @property
    def active_changes(self) -> tuple[ChangedFile, ...]:
        """Return changed files for the currently selected project."""
        return tuple(self._active_changes)

    @property
    def is_library_visible(self) -> bool:
        """Return True when the full-screen Game Library Card Wall is active."""
        return self._screen_stack.currentIndex() == 0

    @property
    def is_tray_mode_active(self) -> bool:
        """Return True when opt-in system tray residency mode is active."""
        return self._tray.is_active

    @property
    def alive_statuses(self) -> dict[str, AliveStatus]:
        """Return last-checked Dual-Track Alive status map keyed by project key."""
        return dict(self._alive_statuses)

    def trigger_self_update(self, *, force_sync_restart: bool = False) -> bool:
        """Pull updates for `gitit` itself and optionally auto-sync & restart cleanly."""
        if self._self_repo_dir is None or self._self_update_busy:
            return False
        repo_dir = self._self_repo_dir

        if force_sync_restart:
            running = self.scripts_env_view.running_inline_sessions()
            if not self._confirm_before_self_restart(
                result=None,
                running=running,
                force_sync=True,
            ):
                return False
            return self._launch_self_restart(
                needs_sync=True,
                message="正在背景執行 uv sync 並重啟 gitit…",
            )

        self._self_update_busy = True
        self.self_update_btn.setEnabled(False)
        self.self_update_btn.setText("更新中…")

        startup_head = self._startup_self_head

        def _worker() -> SelfUpdateResult:
            return pull_self_update(
                repo_dir,
                startup_head=startup_head,
                git_factory=self._git_factory,
            )

        def _restore_btn() -> None:
            self._self_update_busy = False
            self.self_update_btn.setEnabled(True)
            self.self_update_btn.setText("↻ 更新 gitit")

        def _on_ok(result: SelfUpdateResult) -> None:
            _restore_btn()
            if not result.ok:
                self.show_banner(result.message, tone="error", detail=result.detail or None)
                return
            if not result.updated:
                self.show_banner(result.message, tone="success")
                return
            running = self.scripts_env_view.running_inline_sessions()
            if not self._confirm_before_self_restart(
                result=result,
                running=running,
                force_sync=False,
            ):
                self.show_banner(
                    "已拉取 gitit 更新；稍後手動重開 gitit 即可套用。",
                    tone="info",
                )
                return
            self._launch_self_restart(needs_sync=result.needs_sync, message=result.message)

        def _on_err(exc: Exception) -> None:
            _restore_btn()
            self.show_banner(f"更新 gitit 失敗：{exc}", tone="error")

        self._runner.submit(_worker, on_success=_on_ok, on_error=_on_err)
        return True

    def _launch_self_restart(self, *, needs_sync: bool, message: str | None = None) -> bool:
        if self._self_repo_dir is None:
            return False
        restore_project = (
            self._active_project.path
            if (not self.is_library_visible and self._active_project is not None)
            else None
        )
        ok, err = self._self_restart_spawner(
            self._self_repo_dir,
            active_project=restore_project,
            needs_sync=needs_sync,
        )
        if not ok:
            self.show_banner(err or "無法啟動自動重啟腳本。", tone="error")
            return False
        if message:
            self.show_banner(message, tone="info")
        self._skip_close_running_confirm = True
        self.request_quit()
        return True

    def request_quit(self) -> None:
        """Explicitly exit the application even when system tray residency is enabled."""
        self._quit_requested = True
        self.close()

    def _sync_tray_state(self) -> None:
        wants_tray = bool(self._config.appearance.close_to_tray or self._start_in_tray)
        active = self._tray.set_enabled(wants_tray)
        app = QApplication.instance()
        if isinstance(app, QApplication):
            app.setQuitOnLastWindowClosed(not active)
        if active:
            self._refresh_tray_menu()

    def _refresh_tray_menu(self) -> None:
        if not self._tray.is_active:
            return
        pinned: list[ProjectEntry] = []
        seen: set[str] = set()
        for proj in self._projects:
            if proj.pinned and proj.key not in seen:
                seen.add(proj.key)
                pinned.append(proj)
        for folder in self._config.folders:
            if not folder.pinned:
                continue
            for member_key in folder.project_keys:
                if member_key not in seen and member_key in self._projects_by_key:
                    seen.add(member_key)
                    pinned.append(self._projects_by_key[member_key])
        self._tray.rebuild_menu(
            routines=self._config.routines,
            pinned_projects=pinned,
            alive_map=self._alive_statuses,
        )

    def _toggle_window_visibility(self) -> None:
        if self.isVisible() and not self.isMinimized():
            self.hide()
        else:
            self._focus_window()

    def _library_crumb_text(self) -> str:
        open_fid = self.library_view.open_folder_id
        if open_fid:
            folder = next((f for f in self._config.folders if f.id == open_fid), None)
            if folder is not None:
                return f"📁 {folder.name}"
        return "✦ LIBRARY"

    def _on_folder_view_changed(self, _folder_id: object) -> None:
        if self.is_library_visible:
            self._crumb_label.setText(self._library_crumb_text())

    def _on_escape_shortcut(self) -> None:
        if not self.is_library_visible:
            return
        if self.library_view.has_selection:
            self.library_view.clear_selection()
            return
        if self.library_view.open_folder_id is not None:
            self.library_view.close_folder()

    def _on_select_all_shortcut(self) -> None:
        if self.is_library_visible and not self.library_view.search_input.hasFocus():
            self.library_view.select_all_visible()

    def _on_activate_shortcut(self) -> None:
        if self.is_library_visible and not self.library_view.search_input.hasFocus():
            self.library_view.activate_selected()

    def show_library_home(self) -> None:
        """Switch back to Library Card Wall, or close an open folder when already on Library."""
        if self.is_library_visible and self.library_view.open_folder_id is not None:
            self.library_view.close_folder()
            return
        self._screen_stack.setCurrentIndex(0)
        self._crumb_label.setText(self._library_crumb_text())

    def _show_project_stage(self) -> None:
        self._screen_stack.setCurrentIndex(1)
        if self._active_project is not None:
            self._crumb_label.setText(self._active_project.name)
        self._update_responsive_hero()
        self.overview_view.sync_responsive_layout(self.width())

    def _jump_to_library_search(self) -> None:
        self.show_library_home()
        self.library_view.focus_search()

    def select_project_by_path(self, project_path: Path) -> bool:
        """Select a project by path and open its dedicated Project Hero Stage."""
        key = normalize_project_key(project_path)
        entry = self._projects_by_key.get(key)
        if entry is None:
            return False
        self.library_view.select_project_key(key, ensure_visible=False)
        self._select_project(entry, enter_stage=True)
        return True

    def trigger_quick_open(self, kind: str) -> None:
        """Launch `editor`, `terminal`, `wt`, `cmd`, `pwsh`, or `explorer` for active project."""
        self._quick_open_active(kind)

    def ignore_pattern(self, pattern: str) -> None:
        """Append a relative pattern to the active project's `.gitignore`."""
        self._on_ignore_requested(pattern)

    def set_custom_project_icon(self, project_path: Path, icon_path: str | None) -> None:
        """Set or reset a project's local custom icon override (persisted in workspace.json)."""
        key = normalize_project_key(project_path)
        self._config = set_project_custom_icon(self._config, key, icon_path)
        self._persist_config()
        self.library_view.invalidate_icon_cache(key)
        self.library_view.set_custom_icons(self._custom_icons_map())
        self.library_view.apply_theme(self._tokens)
        if self._active_project is not None and self._active_project.key == key:
            self._refresh_hero_icon_and_overview()

    # ==================== Theme Management ====================

    def apply_theme(self, tokens: ThemeTokens) -> None:
        self._tokens = tokens
        qss = compile_qss(tokens)
        app = QApplication.instance()
        if isinstance(app, QApplication):
            app.setStyleSheet(qss)
        else:
            self.setStyleSheet(qss)
        self.library_view.apply_theme(tokens)
        self.overview_view.apply_theme(tokens)
        self.files_view.apply_theme(tokens)
        self.changes_view.apply_theme(tokens)
        self.history_view.apply_theme(tokens)
        self.scripts_env_view.apply_theme(tokens)
        self._theme_toggle_btn.setText(tokens.name)
        if self._active_project is not None:
            self._refresh_hero_icon_and_overview()

    def _select_builtin_theme(self, theme_id: str) -> None:
        tokens = BUILTIN_THEMES.get(theme_id, TWILIGHT_FORGE)
        self._config = replace(
            self._config,
            appearance=replace(
                self._config.appearance,
                active_theme_id=tokens.id,
                external_theme_pack_path=None,
            ),
        )
        self._persist_config()
        self.apply_theme(tokens)

    def toggle_builtin_theme(self) -> None:
        next_tokens = LAVENDER_ATELIER if self._tokens.mode == "dark" else TWILIGHT_FORGE
        self._select_builtin_theme(next_tokens.id)

    # ==================== Banner / Calm Contextual Status ====================

    def _begin_manual_refresh(self) -> None:
        self._manual_refresh_in_flight = True
        if not self._refresh_hint_timer.isActive():
            self._refresh_hint_timer.start()

    def _end_manual_refresh(self) -> None:
        self._manual_refresh_in_flight = False
        self._refresh_hint_timer.stop()
        self._refresh_btn.setText("↻ F5")

    def _show_refreshing_label(self) -> None:
        if self._manual_refresh_in_flight:
            self._refresh_btn.setText("Refreshing…")

    def show_banner(
        self,
        message: str,
        *,
        tone: str = "info",
        detail: str | None = None,
        retry: Callable[[], None] | None = None,
    ) -> None:
        self._toast.show_toast(message, tone=tone, detail=detail, retry=retry)

    def _dismiss_banner(self) -> None:
        self._toast.dismiss()

    # ==================== Portfolio Scanning & User-Controlled Sync ====================

    def _on_scripts_refreshed(self) -> None:
        if self._suppress_scripts_refresh_sync or self._active_project is None:
            return
        self._update_launch_button()
        self._refresh_hero_icon_and_overview()

    def _reload_active_project_metadata(self, entry: ProjectEntry) -> ProjectEntry:
        """Re-detect stack tags, icon cache, files tree, and scripts for `entry`."""
        new_tags = detect_stack_tags(entry.path)
        if new_tags != entry.stack_tags:
            entry = replace(entry, stack_tags=new_tags)
            self._active_project = entry
            self._projects_by_key[entry.key] = entry
            self._projects = [entry if p.key == entry.key else p for p in self._projects]
        self.library_view.invalidate_icon_cache(entry.key)
        self.files_view.reload_tree()
        self._suppress_scripts_refresh_sync = True
        try:
            self.scripts_env_view.set_project(
                entry.path,
                custom_scripts=get_project_custom_scripts(self._config, entry.key),
                script_order=get_project_script_order(self._config, entry.key),
                script_labels=get_project_script_labels(self._config, entry.key),
                script_prefer_terminal=get_project_script_prefer_terminal(self._config, entry.key),
                project_display_name=entry.name,
                config_path=self._config_path or get_workspace_config_path(),
            )
        finally:
            self._suppress_scripts_refresh_sync = False
        return entry

    def refresh_current_project(self) -> None:
        """Refresh active project metadata & Git state (or sync library when on Library view)."""
        if self.is_library_visible:
            self.sync_portfolio()
            return
        if self._active_project is None:
            return
        self._begin_manual_refresh()
        entry = self._reload_active_project_metadata(self._active_project)
        if entry.stack_tags:
            self._stack_badge.setText(" · ".join(entry.stack_tags))
            self._stack_badge.setVisible(True)
        else:
            self._stack_badge.setVisible(False)
        self._update_launch_button()
        self._refresh_hero_icon_and_overview()
        self._last_snapshot = None
        self.refresh_active_project()

    def sync_portfolio(self) -> None:
        """User-initiated full library sync: rescan folders and refresh all project badges."""
        self._begin_manual_refresh()
        current_path = self._active_project.path if self._active_project else None
        self.refresh_portfolio(select_path=current_path, preserve_scroll=True, sync_badges=True)

    def refresh_all(self) -> None:
        """Compatibility alias triggering a full library sync."""
        self.sync_portfolio()

    def refresh_portfolio(
        self,
        *,
        select_path: Path | None = None,
        preserve_scroll: bool = False,
        sync_badges: bool = False,
    ) -> None:
        self._portfolio_gen += 1
        gen = self._portfolio_gen

        scan = discover_workspace(self._config)
        self._projects = list(scan.projects)
        self._projects_by_key = {p.key: p for p in self._projects}
        categories = list_effective_categories(self._config, self._projects)

        if scan.warnings:
            self.show_banner("；".join(scan.warnings), tone="warning")

        target_key: str | None = None
        if select_path is not None:
            key = normalize_project_key(select_path)
            if key in self._projects_by_key:
                target_key = key
            elif select_path.is_dir():
                temp_entry = ProjectEntry(
                    path=select_path.resolve(),
                    name=select_path.name,
                    category=DEFAULT_CATEGORY,
                    detected_category=DEFAULT_CATEGORY,
                    stack_tags=detect_stack_tags(select_path),
                    is_manual=True,
                )
                self._projects.insert(0, temp_entry)
                self._projects_by_key[temp_entry.key] = temp_entry
                categories = list_effective_categories(self._config, self._projects)
                target_key = temp_entry.key

        if target_key is None and self._config.ui_state.last_selected_project:
            last_key = normalize_project_key(self._config.ui_state.last_selected_project)
            if last_key in self._projects_by_key:
                target_key = last_key

        if target_key is None and self._projects:
            target_key = self._projects[0].key

        self.library_view.invalidate_icon_cache()
        self.library_view.set_custom_icons(self._custom_icons_map())
        self.library_view.set_routines(self._config.routines)
        self.library_view.set_folders(
            self._config.folders,
            pinned_order=self._config.ui_state.pinned_order,
        )
        self.library_view.set_portfolio(
            self._projects,
            categories,
            root_count=len(self._config.roots),
            selected_key=target_key,
            preserve_scroll=preserve_scroll,
        )
        self._refresh_tray_menu()

        if target_key is not None:
            self._select_project(self._projects_by_key[target_key], enter_stage=False)
        else:
            self._active_project = None
            self._active_summary = None
            self._active_commits = []
            self._body_stack.setCurrentIndex(0)
            self._update_header_actions()
            self._end_manual_refresh()

        if sync_badges:
            self._sync_all_portfolio_badges(gen)

    def _sync_all_portfolio_badges(self, gen: int) -> None:
        total = len(self._projects)
        self._sync_done_count = 0
        self._sync_total_count = total
        if total == 0:
            self.library_view.set_sync_progress(0, 0)
            return
        self.library_view.set_sync_progress(0, total)
        for entry in self._projects:
            self.library_view.set_project_syncing(entry.key, True)
            self._load_portfolio_badge(entry, gen, track_batch=True)

    def _on_sync_single_project(self, project_key: str) -> None:
        entry = self._projects_by_key.get(project_key)
        if entry is None:
            return
        self.library_view.set_project_syncing(entry.key, True)
        self._load_portfolio_badge(entry, self._portfolio_gen, track_batch=False)

    def _load_portfolio_badge(
        self,
        entry: ProjectEntry,
        gen: int,
        *,
        track_batch: bool = False,
    ) -> None:
        def _worker() -> RepoSummary:
            return self._git_factory(entry.path).get_repo_summary()

        def _on_done(summary: RepoSummary | None) -> None:
            if gen != self._portfolio_gen:
                return
            if summary is not None:
                self.library_view.update_project_summary(entry.key, summary)
            else:
                self.library_view.set_project_syncing(entry.key, False)
            if track_batch:
                self._sync_done_count += 1
                self.library_view.set_sync_progress(self._sync_done_count, self._sync_total_count)
                if self._sync_done_count >= self._sync_total_count:
                    self._last_synced_at = datetime.now().astimezone().isoformat(timespec="seconds")
                    self.library_view.set_last_synced_at(self._last_synced_at)
                    self._persist_status_cache()
            elif summary is not None:
                self._persist_status_cache()

        self._runner.submit(
            _worker,
            on_success=_on_done,
            on_error=lambda _exc: _on_done(None),
        )

    # ==================== Project Selection, Hero & Snapshot ====================

    def _on_portfolio_project_selected(self, project_key: str) -> None:
        entry = self._projects_by_key.get(project_key)
        if entry is not None:
            self._select_project(entry, enter_stage=True)

    def _select_project(self, entry: ProjectEntry, *, enter_stage: bool = False) -> None:
        previous_key = self._active_project.key if self._active_project else None
        self._active_project = entry
        if previous_key != entry.key:
            self._last_snapshot = None
            self._active_summary = None
            self._active_changes = []
            self._active_commits = []
            self._pending_history_hash = None
            self.changes_view.clear_composer(reset_type=True)
            self.changes_view.set_loading(entry.name)
            self.history_view.set_loading()
            self._changes_stack.setCurrentIndex(1)
            self._history_stack.setCurrentIndex(1)
            changes_idx = self.tabs.indexOf(self._changes_stack)
            if changes_idx >= 0:
                self.tabs.setTabText(changes_idx, "Changes (…)")
            self._git_meta_label.setText("正在讀取專案 Git 狀態…")
            self.files_view.set_project(entry.path)
            self._suppress_scripts_refresh_sync = True
            try:
                self.scripts_env_view.set_project(
                    entry.path,
                    custom_scripts=get_project_custom_scripts(self._config, entry.key),
                    script_order=get_project_script_order(self._config, entry.key),
                    script_labels=get_project_script_labels(self._config, entry.key),
                    project_display_name=entry.name,
                    config_path=self._config_path or get_workspace_config_path(),
                )
            finally:
                self._suppress_scripts_refresh_sync = False
            self.tabs.setCurrentWidget(self.overview_view)
        else:
            entry = self._reload_active_project_metadata(entry)

        self._sync_running_alerts()

        self._config = replace(
            self._config,
            ui_state=replace(self._config.ui_state, last_selected_project=str(entry.path)),
        )
        self._project_title.setText(entry.name)
        self._project_title.setToolTip(
            f"資料夾原名：{entry.path.name}" if entry.name != entry.path.name else ""
        )
        self._stage_pin_btn.setText("★" if entry.pinned else "☆")
        self._stage_pin_btn.setStyleSheet(
            f"color: {self._tokens.accent_primary if entry.pinned else self._tokens.text_muted};"
            " font-size: 18px; padding: 0px;"
        )
        if entry.stack_tags:
            self._stack_badge.setText(" · ".join(entry.stack_tags))
            self._stack_badge.setVisible(True)
        else:
            self._stack_badge.setVisible(False)
        self._category_badge.setText(f"Category: {entry.category}")
        self._category_badge.setVisible(True)

        self._update_launch_button()
        self._refresh_hero_icon_and_overview()
        self._update_header_actions()
        if enter_stage:
            self._show_project_stage()
        self.refresh_active_project()

    def _refresh_hero_icon_and_overview(self) -> None:
        entry = self._active_project
        if entry is None:
            return
        custom_icon = get_project_custom_icon(self._config, entry.key)
        icon_res = resolve_project_icon(entry.path, entry.stack_tags, custom_icon=custom_icon)
        self._hero_icon_label.setPixmap(
            render_project_icon_pixmap(
                icon_res,
                76,
                pinned=entry.pinned,
                tokens=self._tokens,
            )
        )
        self._hero_icon_source_caption.setText(f"Icon: {icon_res.source_label}")
        self._reset_icon_action.setEnabled(bool(custom_icon))
        self.overview_view.set_project_overview(
            entry,
            summary=self._active_summary,
            commits=self._active_commits,
            scripts=self.scripts_env_view.scripts,
            icon_resolution=icon_res,
        )

    def _resolve_primary_launch(self) -> tuple[str, ProjectScript | None, bool]:
        entry = self._active_project
        if entry is None:
            return "none", None, False
        saved_id, saved_in_term = get_project_launch_pref(self._config, entry.key)
        if saved_id == _LAUNCH_TARGET_DOCK:
            return "dock", None, False
        if saved_id == _LAUNCH_TARGET_EDITOR:
            return "editor", None, False
        scripts = self.scripts_env_view.scripts
        if scripts:
            if saved_id:
                matched = next((sc for sc in scripts if sc.script_id == saved_id), None)
                if matched is not None:
                    return "script", matched, saved_in_term
            # Unbound default: follow the #1 script in PROJECT SCRIPTS
            return "script", scripts[0], False
        return "editor", None, False

    def bind_launch_script(
        self,
        project_path: Path,
        script_id: str | None,
        *,
        in_terminal: bool = False,
    ) -> None:
        """Permanently bind the Hero LAUNCH button for `project_path` to a single target."""
        key = normalize_project_key(project_path)
        self._config = set_project_launch_pref(
            self._config,
            key,
            script_id=script_id,
            in_terminal=in_terminal,
        )
        self._persist_config()
        if self._active_project is not None and self._active_project.key == key:
            self._update_launch_button()

    def _bind_active_launch(self, script_id: str | None, *, in_terminal: bool = False) -> None:
        if self._active_project is None:
            return
        self.bind_launch_script(
            self._active_project.path,
            script_id,
            in_terminal=in_terminal,
        )
        label = (
            "背景常駐啟動 (Dock)"
            if script_id == _LAUNCH_TARGET_DOCK
            else "VS Code"
            if script_id == _LAUNCH_TARGET_EDITOR
            else next(
                (s.display_name for s in self.scripts_env_view.scripts if s.script_id == script_id),
                script_id or "",
            )
        )
        mode_hint = "外部終端機" if in_terminal else "內建主控台"
        suffix = (
            f"（{mode_hint}）"
            if script_id not in (_LAUNCH_TARGET_DOCK, _LAUNCH_TARGET_EDITOR)
            else ""
        )
        self.show_banner(f"已固定綁定 LAUNCH 為：{label}{suffix}。", tone="success")

    def _on_bind_launch_script_requested(
        self,
        project_dir: Path,
        script_id: str,
        in_terminal: bool,
    ) -> None:
        self.bind_launch_script(project_dir, script_id, in_terminal=in_terminal)
        label = next(
            (s.display_name for s in self.scripts_env_view.scripts if s.script_id == script_id),
            script_id,
        )
        mode_hint = "外部終端機" if in_terminal else "內建主控台"
        self.show_banner(f"已固定綁定 LAUNCH 為：{label}（{mode_hint}）。", tone="success")

    def _on_unbind_launch_script_requested(self, project_dir: Path) -> None:
        self.bind_launch_script(project_dir, None, in_terminal=False)
        self.show_banner("已取消固定綁定，改回預設跟隨清單第 1 個腳本。", tone="info")

    def _update_launch_button(self) -> None:
        self._launch_menu.clear()
        entry = self._active_project
        if entry is None:
            self.launch_btn.setText("▶ LAUNCH")
            self.launch_btn.setToolTip("")
            self.launch_btn.setEnabled(False)
            self.scripts_env_view.set_bound_launch_script(None)
            return
        self.launch_btn.setEnabled(True)
        scripts = self.scripts_env_view.scripts
        saved_id, _saved_in_term = get_project_launch_pref(self._config, entry.key)
        kind, target_script, target_in_term = self._resolve_primary_launch()
        bound_script_id = target_script.script_id if kind == "script" and target_script else None
        is_explicit = bool(
            saved_id and kind == "script" and target_script and target_script.script_id == saved_id
        )
        self.scripts_env_view.set_bound_launch_script(
            bound_script_id,
            in_terminal=target_in_term,
            explicit=is_explicit,
        )

        if kind == "dock":
            self.launch_btn.setText("🚀 LAUNCH  Dock")
            self.launch_btn.setToolTip(
                "已固定綁定背景常駐啟動（Dock Launch）；可於右側選單「變更預設 LAUNCH 綁定」更換"
            )
        elif kind == "editor":
            self.launch_btn.setText("▶ LAUNCH  VS Code")
            self.launch_btn.setToolTip(
                "已固定綁定以 VS Code 開啟此專案；可於右側選單「變更預設 LAUNCH 綁定」更換"
            )
        elif kind == "script" and target_script is not None:
            if not is_explicit:
                self.launch_btn.setText(f"▶ LAUNCH  {target_script.display_name}")
                self.launch_btn.setToolTip(
                    "目前未固定綁定，預設執行清單第 1 個腳本；"
                    "可將開啟程式拖曳到最上方，或於選單固定綁定"
                )
            elif target_in_term:
                self.launch_btn.setText(f"↗ LAUNCH  {target_script.display_name}")
                self.launch_btn.setToolTip(
                    "已固定綁定「外部終端機」啟動此腳本；"
                    "可於右側選單「變更預設 LAUNCH 綁定」或在 Scripts & Env 右鍵更換"
                )
            else:
                self.launch_btn.setText(f"▶ LAUNCH  {target_script.display_name}")
                self.launch_btn.setToolTip(
                    "已固定綁定「內建主控台」啟動此腳本；"
                    "可於右側選單「變更預設 LAUNCH 綁定」或在 Scripts & Env 右鍵更換"
                )

        # Dedicated submenu to permanently change the bound LAUNCH target
        bind_menu = self._launch_menu.addMenu("🎯 變更預設 LAUNCH 綁定")
        follow_first_act = bind_menu.addAction(
            "↺ 跟隨清單第 1 個腳本（預設）",
            lambda: self._bind_active_launch(None, in_terminal=False),
        )
        follow_first_act.setCheckable(True)
        follow_first_act.setChecked(not saved_id)
        bind_menu.addSeparator()
        if scripts:
            for sc in scripts:
                is_active_inline = (
                    is_explicit and kind == "script" and target_script == sc and not target_in_term
                )
                act = bind_menu.addAction(
                    f"▶ {sc.display_name}  ({sc.source})",
                    lambda _checked=False, sid=sc.script_id: self._bind_active_launch(
                        sid, in_terminal=False
                    ),
                )
                act.setCheckable(True)
                act.setChecked(is_active_inline)
            bind_term_menu = bind_menu.addMenu("↗ 外部終端機啟動")
            for sc in scripts:
                is_active_term = kind == "script" and target_script == sc and target_in_term
                act = bind_term_menu.addAction(
                    f"↗ {sc.display_name}  ({sc.source})",
                    lambda _checked=False, sid=sc.script_id: self._bind_active_launch(
                        sid, in_terminal=True
                    ),
                )
                act.setCheckable(True)
                act.setChecked(is_active_term)
            bind_menu.addSeparator()
        bind_dock_act = bind_menu.addAction(
            "🚀 背景常駐啟動 (Dock Launch)",
            lambda: self._bind_active_launch(_LAUNCH_TARGET_DOCK, in_terminal=False),
        )
        bind_dock_act.setCheckable(True)
        bind_dock_act.setChecked(kind == "dock")
        bind_editor_act = bind_menu.addAction(
            "Open in VS Code",
            lambda: self._bind_active_launch(_LAUNCH_TARGET_EDITOR, in_terminal=False),
        )
        bind_editor_act.setCheckable(True)
        bind_editor_act.setChecked(kind == "editor")
        self._launch_menu.addSeparator()

        # Quick one-off runs (never overwrite the bound LAUNCH script)
        if scripts:
            for sc in scripts:
                is_active_inline = kind == "script" and target_script == sc and not target_in_term
                prefix = "✓ " if is_active_inline else ""
                self._launch_menu.addAction(
                    f"{prefix}▶ {sc.display_name}  ({sc.source})",
                    lambda _checked=False, s=sc: self._run_launch_script(list(s.command), False),
                )
            term_menu = self._launch_menu.addMenu("↗ 在外部終端機執行 (Terminal)")
            for sc in scripts:
                is_active_term = kind == "script" and target_script == sc and target_in_term
                prefix = "✓ " if is_active_term else ""
                term_menu.addAction(
                    f"{prefix}↗ {sc.display_name}  ({sc.source})",
                    lambda _checked=False, s=sc: self._run_launch_script(list(s.command), True),
                )
            self._launch_menu.addSeparator()

        dock_prefix = "✓ " if kind == "dock" else ""
        self._launch_menu.addAction(
            f"{dock_prefix}🚀 背景常駐啟動 (Dock Launch)",
            lambda: self.dock_launch_project(entry.key),
        )
        self._launch_menu.addAction("🔍 檢查執行狀態 (Alive)", self.refresh_alive_statuses)
        alive_st = self._alive_statuses.get(entry.key)
        if alive_st and alive_st.alive and alive_st.matched_by == "tracked_pid":
            self._launch_menu.addAction(
                f"⏹ 停止已追蹤程序 (PID {alive_st.pid})",
                lambda: self.dock_stop_project(entry.key),
            )
        self._launch_menu.addSeparator()
        editor_prefix = "✓ " if kind == "editor" else ""
        self._launch_menu.addAction(
            f"{editor_prefix}Open in VS Code",
            lambda: self._quick_open_active("editor"),
        )
        self._launch_menu.addAction("Open Terminal", lambda: self._quick_open_active("terminal"))

    def _on_primary_launch_clicked(self) -> None:
        if self._active_project is None:
            return
        kind, target_script, target_in_term = self._resolve_primary_launch()
        if kind == "dock":
            self.dock_launch_project(self._active_project.key)
        elif kind == "editor":
            self._quick_open_active("editor")
        elif kind == "script" and target_script is not None:
            self._run_launch_script(list(target_script.command), target_in_term)

    def _run_launch_script(self, command: list[str], prefer_terminal: bool) -> None:
        if prefer_terminal:
            self._on_overview_run_terminal(command)
        else:
            self._on_overview_run_inline(command)

    def _on_overview_run_inline(self, command: list[str]) -> None:
        self.tabs.setCurrentWidget(self.scripts_env_view)
        self.scripts_env_view.run_command_inline(command)

    def _on_overview_run_terminal(self, command: list[str]) -> None:
        if self._active_project is not None:
            self._on_run_script_in_terminal(self._active_project.path, command)

    def refresh_active_project(self, *, silent: bool = False) -> None:
        entry = self._active_project
        if entry is None:
            self._end_manual_refresh()
            return
        self._selection_gen += 1
        gen = self._selection_gen
        self._last_refresh_ts = time.monotonic()
        history_filter = self.history_view.current_filter()

        def _worker() -> ProjectSnapshot:
            git = self._git_factory(entry.path)
            summary = git.get_repo_summary()
            if not summary.is_repo:
                return ProjectSnapshot(entry.key, summary, (), ())
            changes = tuple(git.get_changed_files())
            commits = tuple(
                git.get_commit_log(
                    limit=history_filter.limit,
                    all_branches=history_filter.all_branches,
                    commit_type=history_filter.commit_type,
                    search=history_filter.search,
                )
            )
            return ProjectSnapshot(entry.key, summary, changes, commits)

        def _on_ok(snapshot: ProjectSnapshot) -> None:
            if gen != self._selection_gen:
                return
            self._end_manual_refresh()
            self._apply_project_snapshot(snapshot, silent=silent)

        def _on_err(exc: Exception) -> None:
            if gen != self._selection_gen:
                return
            self._end_manual_refresh()
            self.show_banner(
                f"讀取專案狀態失敗：{exc}",
                tone="error",
                detail=getattr(exc, "stderr", "") or str(exc),
                retry=self.refresh_active_project,
            )

        self._runner.submit(_worker, on_success=_on_ok, on_error=_on_err)

    def _apply_project_snapshot(
        self,
        snapshot: ProjectSnapshot,
        *,
        silent: bool = False,
    ) -> None:
        self._last_refresh_ts = time.monotonic()
        same_project = (
            self._last_snapshot is not None
            and self._last_snapshot.project_key == snapshot.project_key
        )
        if self._last_snapshot == snapshot:
            changed = self.changes_view.current_changed_file()
            if changed is not None:
                self._on_changed_file_selected(changed, show_loading=False)
            self._update_header_actions()
            return
        self._last_snapshot = snapshot
        self._active_summary = snapshot.summary
        self._active_changes = list(snapshot.changes)
        self._active_commits = list(snapshot.commits)
        self.library_view.update_project_summary(snapshot.project_key, snapshot.summary)

        changes_idx = self.tabs.indexOf(self._changes_stack)
        if not snapshot.summary.is_repo:
            self._git_meta_label.setText(
                "○ 非 Git 倉庫（可使用 Overview / Files / Scripts & Env 與上方快速開啟工具）"
            )
            if changes_idx >= 0:
                self.tabs.setTabText(changes_idx, "Changes")
            self._changes_stack.setCurrentIndex(0)
            self._history_stack.setCurrentIndex(0)
            self._body_stack.setCurrentIndex(1)
            if self.tabs.currentWidget() in (self._changes_stack, self._history_stack):
                self.tabs.setCurrentWidget(self.overview_view)
            self._refresh_hero_icon_and_overview()
            self._update_header_actions()
            return

        self._changes_stack.setCurrentIndex(1)
        self._history_stack.setCurrentIndex(1)

        s = snapshot.summary
        branch_text = s.branch or ("(no commits)" if not s.has_commits else "detached HEAD")
        fallback_remote = "origin (未設定 upstream)" if s.has_remote else "◌ Local only"
        remote_text = f"☁ {s.upstream}" if s.upstream else fallback_remote
        sync_text = f"↑{s.ahead} ↓{s.behind}" if s.upstream else ""
        state_text = (
            f"● {len(snapshot.changes)} changed" if snapshot.changes else "● Working tree clean"
        )
        parts = [f"⎇ {branch_text}", remote_text]
        if sync_text:
            parts.append(sync_text)
        parts.append(state_text)
        self._git_meta_label.setText("  ·  ".join(parts))

        if changes_idx >= 0:
            self.tabs.setTabText(changes_idx, f"Changes ({len(snapshot.changes)})")
        self._body_stack.setCurrentIndex(1)
        self._silent_diff_reload = silent or same_project
        try:
            self.changes_view.set_changes(
                snapshot.changes,
                is_first_commit=not s.has_commits,
                preserve_state=same_project,
            )
        finally:
            self._silent_diff_reload = False
        self.history_view.set_commits(snapshot.commits)
        self._refresh_hero_icon_and_overview()
        self._update_header_actions()

    def _update_header_actions(self) -> None:
        has_proj = self._active_project is not None
        self._vscode_btn.setEnabled(has_proj)
        self._term_btn.setEnabled(has_proj)
        self._folder_btn.setEnabled(has_proj)
        self._refresh_btn.setEnabled(has_proj and not self._busy)

        s = self._active_summary
        is_loading = has_proj and s is None
        cached = (
            self.library_view.cached_summaries().get(self._active_project.key)
            if (has_proj and self._active_project is not None)
            else None
        )
        has_git_dir = bool(
            has_proj
            and self._active_project is not None
            and (self._active_project.path / ".git").exists()
        )

        if is_loading:
            if cached is not None and cached.is_repo and not cached.has_remote:
                show_pull_push = False
                show_publish = True
            elif (cached is not None and cached.is_repo) or has_git_dir:
                show_pull_push = True
                show_publish = False
            else:
                show_pull_push = False
                show_publish = False
            pull_enabled = False
            push_enabled = False
            publish_enabled = False
            pull_tip = "正在讀取專案 Git 狀態，載入完成後即可 Pull"
            push_tip = "正在讀取專案 Git 狀態，載入完成後即可 Push"
            publish_tip = "正在讀取專案 Git 狀態，請稍候…"
        else:
            is_repo = bool(has_proj and s is not None and s.is_repo)
            has_remote = bool(is_repo and s is not None and s.has_remote)
            show_pull_push = is_repo and has_remote
            show_publish = is_repo and not has_remote
            pull_enabled = bool(has_remote and s and s.branch and not self._busy)
            push_enabled = bool(has_remote and s and s.has_commits and not self._busy)
            publish_enabled = bool(show_publish and not self._busy)

            if self._busy:
                pull_tip = "正在執行其他 Git 操作，請稍候…"
                push_tip = "正在執行其他 Git 操作，請稍候…"
                publish_tip = "正在執行其他 Git 操作，請稍候…"
            else:
                pull_tip = (
                    "從遠端安全拉取最新變更 (git pull)"
                    if pull_enabled
                    else "目前處於 detached HEAD 狀態，無法直接 Pull"
                )
                push_tip = (
                    "推送本機 Commit 至遠端倉庫 (git push)"
                    if push_enabled
                    else "目前尚無任何 Commit，請先提交後再 Push"
                )
                publish_tip = "將本機倉庫發布至 GitHub 遠端"

        self._pull_btn.setVisible(show_pull_push)
        self._pull_btn.setText(
            "Pulling…" if self._busy and self._busy_action == "pull" else "↓ Safe Pull"
        )
        self._pull_btn.setEnabled(pull_enabled)
        self._pull_btn.setToolTip(pull_tip)

        self._push_btn.setVisible(show_pull_push)
        has_ahead = bool(s is not None and s.ahead > 0)
        if self._busy and self._busy_action == "push":
            self._push_btn.setText("Pushing…")
        elif has_ahead and s is not None:
            self._push_btn.setText(f"↑ Push ({s.ahead})")
        else:
            self._push_btn.setText("↑ Push")
        desired_push_variant = "primary" if has_ahead else ""
        if self._push_btn.property("variant") != desired_push_variant:
            self._push_btn.setProperty("variant", desired_push_variant)
            self._push_btn.style().unpolish(self._push_btn)
            self._push_btn.style().polish(self._push_btn)
        self._push_btn.setEnabled(push_enabled)
        self._push_btn.setToolTip(push_tip)

        self._publish_btn.setVisible(show_publish)
        self._publish_btn.setText(
            "Publishing…" if self._busy and self._busy_action == "publish" else "☁ Publish"
        )
        self._publish_btn.setEnabled(publish_enabled)
        self._publish_btn.setToolTip(publish_tip)
        self._tools_flow.invalidate()
        self._tools_wrap.updateGeometry()

    def _set_busy(self, busy: bool, *, action: str | None = None) -> None:
        self._busy = busy
        self._busy_action = action if busy else None
        commit_label = "Committing…" if busy and action == "commit" else None
        self.changes_view.set_busy(busy, busy_label=commit_label)
        self._update_header_actions()

    # ==================== Diff & History Handlers ====================

    def _on_changed_file_selected(
        self,
        changed: ChangedFile,
        *,
        show_loading: bool = True,
    ) -> None:
        entry = self._active_project
        if entry is None:
            return
        self._diff_gen += 1
        gen = self._diff_gen
        if show_loading and not self._silent_diff_reload:
            self.changes_view.set_diff_loading(changed.display_path)

        def _worker() -> FileDiffPreview:
            return self._git_factory(entry.path).get_file_diff(changed)

        def _on_ok(preview: FileDiffPreview) -> None:
            if gen != self._diff_gen:
                return
            self.changes_view.show_diff_preview(preview)

        def _on_err(exc: Exception) -> None:
            if gen != self._diff_gen:
                return
            self.changes_view.show_diff_preview(
                FileDiffPreview(path=changed.path, content=f"無法載入 Diff：{exc}")
            )

        self._runner.submit(_worker, on_success=_on_ok, on_error=_on_err)

    def _on_history_filter_changed(self, flt: HistoryFilter) -> None:
        entry = self._active_project
        if entry is None or not (self._active_summary and self._active_summary.is_repo):
            return
        self._history_gen += 1
        gen = self._history_gen

        def _worker() -> list[CommitEntry]:
            return self._git_factory(entry.path).get_commit_log(
                limit=flt.limit,
                all_branches=flt.all_branches,
                commit_type=flt.commit_type,
                search=flt.search,
            )

        def _on_ok(entries: list[CommitEntry]) -> None:
            if gen != self._history_gen:
                return
            self.history_view.set_commits(entries)

        def _on_err(exc: Exception) -> None:
            if gen != self._history_gen:
                return
            self.show_banner(
                f"讀取 Commit 歷史失敗：{exc}",
                tone="error",
                detail=getattr(exc, "stderr", "") or str(exc),
                retry=lambda: self._on_history_filter_changed(flt),
            )

        self._runner.submit(_worker, on_success=_on_ok, on_error=_on_err)

    def _on_tab_changed(self, index: int) -> None:
        if self.tabs.widget(index) is self._history_stack and self._pending_history_hash:
            commit_hash = self._pending_history_hash
            self._pending_history_hash = None
            self._load_commit_detail(commit_hash)

    def _on_commit_selected(self, commit_hash: str) -> None:
        if self._active_project is None:
            return
        if self.tabs.currentWidget() is not self._history_stack:
            self._pending_history_hash = commit_hash
            return
        self._pending_history_hash = None
        self._load_commit_detail(commit_hash)

    def _load_commit_detail(self, commit_hash: str) -> None:
        entry = self._active_project
        if entry is None:
            return
        self._history_gen += 1
        gen = self._history_gen

        def _worker() -> CommitDetail:
            return self._git_factory(entry.path).get_commit_detail(commit_hash)

        def _on_ok(detail: CommitDetail) -> None:
            if gen != self._history_gen:
                return
            self.history_view.show_commit_detail(detail)

        def _on_err(exc: Exception) -> None:
            if gen != self._history_gen:
                return
            self.show_banner(
                f"讀取 Commit 詳情失敗：{exc}",
                tone="error",
                detail=getattr(exc, "stderr", "") or str(exc),
                retry=lambda: self._load_commit_detail(commit_hash),
            )

        self._runner.submit(_worker, on_success=_on_ok, on_error=_on_err)

    def _on_load_commit_diff(self, commit_hash: str) -> None:
        entry = self._active_project
        if entry is None:
            return
        self._history_gen += 1
        gen = self._history_gen

        def _worker() -> str:
            return self._git_factory(entry.path).get_commit_diff(commit_hash)

        def _on_ok(diff_text: str) -> None:
            if gen != self._history_gen:
                return
            self.history_view.show_commit_diff(diff_text)

        def _on_err(exc: Exception) -> None:
            if gen != self._history_gen:
                return
            self.show_banner(
                f"載入 Commit Diff 失敗：{exc}",
                tone="error",
                detail=getattr(exc, "stderr", "") or str(exc),
                retry=lambda: self._on_load_commit_diff(commit_hash),
            )

        self._runner.submit(_worker, on_success=_on_ok, on_error=_on_err)

    # ==================== Git Mutations (Commit / Push / Pull / Publish) ====================

    def _on_commit_requested(self, selected_paths: list[str], message: str) -> None:
        entry = self._active_project
        if entry is None or self._busy:
            return
        snapshot_files = list(self._active_changes)
        self._set_busy(True, action="commit")

        def _worker() -> str:
            git = self._git_factory(entry.path)
            git.sync_staging(snapshot_files, selected_paths)
            return git.commit(message)

        def _on_ok(_out: str) -> None:
            self._set_busy(False)
            self.changes_view.clear_composer()
            self.show_banner(f"Commit 成功：{message}", tone="success")
            self.refresh_active_project()

        def _on_err(exc: Exception) -> None:
            self._set_busy(False)
            self.show_banner(
                f"Commit 失敗：{exc}",
                tone="error",
                detail=getattr(exc, "stderr", "") or str(exc),
            )

        self._runner.submit(_worker, on_success=_on_ok, on_error=_on_err)

    def _on_ignore_requested(self, pattern: str) -> None:
        entry = self._active_project
        if entry is None or self._busy:
            return
        self._set_busy(True, action="ignore")

        def _worker() -> tuple[Path, bool]:
            return self._git_factory(entry.path).append_to_gitignore(pattern)

        def _on_ok(result: tuple[Path, bool]) -> None:
            self._set_busy(False)
            _path, added = result
            if added:
                self.show_banner(f"已將「{pattern}」加入 .gitignore。", tone="success")
            else:
                self.show_banner(f"「{pattern}」已存在於 .gitignore 中。", tone="info")
            self.refresh_active_project()

        def _on_err(exc: Exception) -> None:
            self._set_busy(False)
            self.show_banner(f"寫入 .gitignore 失敗：{exc}", tone="error")

        self._runner.submit(_worker, on_success=_on_ok, on_error=_on_err)

    def _prompt_discard_changes(self, files: Sequence[ChangedFile]) -> bool:
        title, body = _format_discard_prompt(files)
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle(title)
        box.setText(body)
        action_label = "放棄變更" if len(files) == 1 else f"放棄 {len(files)} 個變更"
        discard_btn = box.addButton(action_label, QMessageBox.ButtonRole.DestructiveRole)
        cancel_btn = box.addButton("取消", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(cancel_btn)
        box.setEscapeButton(cancel_btn)
        box.exec()
        return box.clickedButton() is discard_btn

    def _on_discard_requested(self, files: list[ChangedFile]) -> None:
        self.discard_changes(files)

    def discard_changes(self, files: Sequence[ChangedFile]) -> bool:
        """Confirm and discard the specified working-tree/index changes asynchronously."""
        entry = self._active_project
        target_files = list(files)
        if entry is None or self._busy or not target_files:
            return False
        confirmer = self._confirm_discard or self._prompt_discard_changes
        if not confirmer(target_files):
            return False

        self._set_busy(True, action="discard")

        def _worker() -> DiscardResult:
            return self._git_factory(entry.path).discard_changes(target_files)

        def _on_ok(result: DiscardResult) -> None:
            self._set_busy(False)
            parts: list[str] = []
            if result.restored_paths:
                parts.append(f"還原 {len(result.restored_paths)} 個檔案")
            if result.removed_paths:
                parts.append(f"刪除 {len(result.removed_paths)} 個未追蹤／新增檔案")
            summary = "、".join(parts) if parts else "無變更需要還原"
            self.show_banner(f"已放棄變更（{summary}）。", tone="success")
            self.refresh_active_project()

        def _on_err(exc: Exception) -> None:
            self._set_busy(False)
            self.show_banner(
                f"放棄變更失敗：{exc}",
                tone="error",
                detail=getattr(exc, "stderr", "") or str(exc),
            )

        self._runner.submit(_worker, on_success=_on_ok, on_error=_on_err)
        return True

    def _on_pull_clicked(self) -> None:
        entry = self._active_project
        summary = self._active_summary
        if entry is None or summary is None or not summary.branch or self._busy:
            return
        self._run_safe_pull(entry.path, summary.branch)

    def _run_safe_pull(self, repo_path: Path, branch: str) -> None:
        self._set_busy(True, action="pull")

        def _worker() -> PullResult:
            return self._git_factory(repo_path).pull(branch)

        def _on_ok(res: PullResult) -> None:
            self._set_busy(False)
            if res.ok:
                self.show_banner(f"Safe Pull 完成（origin/{branch}）。", tone="success")
            else:
                detail = res.stderr or res.stdout or "請檢查衝突或網路狀態。"
                self.show_banner(
                    "Safe Pull 失敗，請展開詳情檢視 Git 訊息。",
                    tone="error",
                    detail=detail,
                )
            self.refresh_active_project()

        def _on_err(exc: Exception) -> None:
            self._set_busy(False)
            self.show_banner(f"Safe Pull 發生錯誤：{exc}", tone="error")

        self._runner.submit(_worker, on_success=_on_ok, on_error=_on_err)

    def _on_push_clicked(self) -> None:
        entry = self._active_project
        summary = self._active_summary
        if entry is None or summary is None or self._busy:
            return
        set_upstream = summary.upstream is None
        branch = summary.branch or None
        self._set_busy(True, action="push")

        def _worker() -> PushResult:
            return self._git_factory(entry.path).push(branch=branch, set_upstream=set_upstream)

        def _on_ok(res: PushResult) -> None:
            self._set_busy(False)
            if res.ok:
                suffix = "（已自動設定 upstream）" if res.used_set_upstream else ""
                self.show_banner(f"Push 成功{suffix}。", tone="success")
                self.refresh_active_project()
                return

            if res.rejected_non_fast_forward and branch:
                answer = QMessageBox.question(
                    self,
                    "遠端有較新的 Commit",
                    "遠端分支已有本機尚未拉取的變更，Push 已安全中止。\n"
                    f"是否執行 Safe Pull（git pull origin {branch}）？",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No,
                )
                if answer == QMessageBox.StandardButton.Yes:
                    self._run_safe_pull(entry.path, branch)
                else:
                    self.show_banner("Push 已取消（未執行 force push）。", tone="warning")
                return

            detail = res.stderr or res.stdout or "未知錯誤"
            self.show_banner(
                "Push 失敗，請展開詳情檢視 Git 訊息。",
                tone="error",
                detail=detail,
            )

        def _on_err(exc: Exception) -> None:
            self._set_busy(False)
            self.show_banner(f"Push 發生錯誤：{exc}", tone="error")

        self._runner.submit(_worker, on_success=_on_ok, on_error=_on_err)

    def _on_publish_clicked(self) -> None:
        entry = self._active_project
        summary = self._active_summary
        if entry is None or summary is None or self._busy:
            return
        if not summary.has_commits:
            self.show_banner(
                "目前倉庫尚無任何 Commit，請先建立首個 Commit 再 Publish。",
                tone="warning",
            )
            return

        cfg_snap = self._config_loader(cwd=entry.path)
        if not cfg_snap.token:
            self.show_banner(
                f"找不到 GITHUB_TOKEN，請至 Settings 或 '{cfg_snap.global_config_path}' "
                "設定後再 Publish。",
                tone="warning",
            )
            return

        dlg = PublishRepoDialog(
            default_name=entry.name,
            default_branch=summary.branch or "main",
            parent=self,
        )
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        opts: PublishOptions = dlg.result_options()
        token = cfg_snap.token
        self._set_busy(True, action="publish")

        def _worker() -> str:
            res = self._github_client.create_repo(
                opts.repo_name,
                token=token,
                private=opts.private,
                description=opts.description,
            )
            if not res.ok or not res.clone_url:
                raise RuntimeError(res.error or "建立 GitHub 倉庫失敗。")
            self._git_factory(entry.path).add_remote_and_publish(
                res.clone_url,
                default_branch=opts.default_branch,
            )
            return res.html_url or res.clone_url

        def _on_ok(url: str) -> None:
            self._set_busy(False)
            self.show_banner(f"已成功 Publish 至 GitHub：{url}", tone="success")
            self.refresh_active_project()

        def _on_err(exc: Exception) -> None:
            self._set_busy(False)
            self.show_banner(f"Publish 失敗：{exc}", tone="error")

        self._runner.submit(_worker, on_success=_on_ok, on_error=_on_err)

    # ==================== Quick Open, Custom Icons & Overrides ====================

    def _quick_open_active(self, kind: str) -> None:
        if self._active_project is not None:
            self._launch_tool(self._active_project.path, kind)

    def _on_quick_open_for_key(self, project_key: str, kind: str) -> None:
        entry = self._projects_by_key.get(project_key)
        if entry is not None:
            self._launch_tool(entry.path, kind)

    def _launch_tool(self, target_dir: Path, kind: str) -> None:
        if kind == "editor":
            res = self._editor_opener(target_dir, self._config.tools)
        elif kind in ("terminal", "wt", "cmd", "pwsh"):
            profile = None if kind == "terminal" else TerminalProfile(kind)
            if profile is not None:
                res = self._terminal_opener(target_dir, self._config.tools, profile=profile)
            else:
                res = self._terminal_opener(target_dir, self._config.tools)
        else:
            res = self._explorer_opener(target_dir)
        if res.ok:
            self._config = record_recent_project(self._config, target_dir)
            self._persist_config()
        elif res.error:
            self.show_banner(res.error, tone="error")

    def _pick_custom_project_icon(self) -> None:
        if self._active_project is not None:
            self._on_change_icon_for_key(self._active_project.key)

    def _reset_custom_project_icon(self) -> None:
        if self._active_project is not None:
            self._on_reset_icon_for_key(self._active_project.key)

    def _on_change_icon_for_key(self, project_key: str) -> None:
        entry = self._projects_by_key.get(project_key)
        if entry is None:
            return
        picked, _filt = QFileDialog.getOpenFileName(
            self,
            f"為 {entry.name} 選擇自訂圖示",
            str(entry.path),
            "Images (*.svg *.png *.ico *.webp *.jpg *.jpeg)",
        )
        if picked:
            self.set_custom_project_icon(entry.path, picked)
            self.show_banner(
                f"已更新 {entry.name} 的本機自訂圖示（未修改 Repo 檔案）。",
                tone="success",
            )

    def set_project_display_name(
        self,
        project_path: Path,
        display_name: str | None,
    ) -> None:
        """Set or reset a project's local display name (never renames disk folder)."""
        key = normalize_project_key(project_path)
        self._config = apply_project_display_name_override(self._config, key, display_name)
        self._persist_config()
        self._apply_portfolio_config_in_place(update_active_header=True)
        if self._active_project is not None and self._active_project.key == key:
            self.scripts_env_view.set_project_display_name(self._active_project.name)
            if not self.is_library_visible:
                self._crumb_label.setText(self._active_project.name)
        self._sync_running_alerts()

    def _prompt_rename_active_project(self) -> None:
        if self._active_project is not None:
            self._on_rename_project_for_key(self._active_project.key)

    def _on_rename_project_for_key(self, project_key: str) -> None:
        entry = self._projects_by_key.get(project_key)
        if entry is None:
            return
        text, ok = QInputDialog.getText(
            self,
            "重新命名專案顯示名稱",
            f"輸入易讀的專案顯示名稱（留白則還原資料夾原名：{entry.path.name}）：\n"
            "僅存於 gitit 本機設定，不會更動磁碟資料夾。",
            text=entry.name,
        )
        if not ok:
            return
        clean = text.strip() or None
        self.set_project_display_name(entry.path, clean)
        if clean and clean != entry.path.name:
            self.show_banner(
                f"已將專案顯示名稱更新為「{clean}」（資料夾原名未更動）。",
                tone="success",
            )
        else:
            self.show_banner(f"已還原專案顯示名稱為「{entry.path.name}」。", tone="info")

    def _on_reset_project_name_for_key(self, project_key: str) -> None:
        entry = self._projects_by_key.get(project_key)
        if entry is None:
            return
        self.set_project_display_name(entry.path, None)
        self.show_banner(f"已還原專案顯示名稱為「{entry.path.name}」。", tone="info")

    def _on_reset_icon_for_key(self, project_key: str) -> None:
        entry = self._projects_by_key.get(project_key)
        if entry is None:
            return
        self.set_custom_project_icon(entry.path, None)
        self.show_banner(f"已還原 {entry.name} 為自動偵測圖示／幾何紋章。", tone="info")

    def _toggle_active_pin(self) -> None:
        if self._active_project is not None:
            self._on_pin_toggled(self._active_project.key, not self._active_project.pinned)

    def _apply_portfolio_config_in_place(self, *, update_active_header: bool = False) -> None:
        previous_active_key = self._active_project.key if self._active_project else None
        self._projects = list(apply_config_to_projects(self._projects, self._config))
        self._projects_by_key = {p.key: p for p in self._projects}
        categories = list_effective_categories(self._config, self._projects)

        if previous_active_key is not None and previous_active_key in self._projects_by_key:
            self._active_project = self._projects_by_key[previous_active_key]
            target_key: str | None = previous_active_key
            switched_project = False
        elif self._projects:
            self._active_project = self._projects[0]
            target_key = self._active_project.key
            switched_project = True
        else:
            self._active_project = None
            target_key = None
            switched_project = True

        self.library_view.set_custom_icons(self._custom_icons_map())
        self.library_view.set_folders(
            self._config.folders,
            pinned_order=self._config.ui_state.pinned_order,
        )
        self.library_view.set_portfolio(
            self._projects,
            categories,
            root_count=len(self._config.roots),
            selected_key=target_key,
            preserve_scroll=not switched_project,
        )
        self._refresh_tray_menu()
        if self.is_library_visible:
            self._crumb_label.setText(self._library_crumb_text())

        if switched_project:
            if self._active_project is not None:
                self._select_project(self._active_project, enter_stage=False)
            else:
                self._active_summary = None
                self._active_commits = []
                self._body_stack.setCurrentIndex(0)
                self._update_header_actions()
            return

        if self._active_project is not None:
            self._stage_pin_btn.setText("★" if self._active_project.pinned else "☆")
            pin_color = (
                self._tokens.accent_primary
                if self._active_project.pinned
                else self._tokens.text_muted
            )
            self._stage_pin_btn.setStyleSheet(f"color: {pin_color}; font-size: 18px; padding: 0px;")
            if update_active_header:
                self._project_title.setText(self._active_project.name)
                self._project_title.setToolTip(
                    f"資料夾原名：{self._active_project.path.name}"
                    if self._active_project.name != self._active_project.path.name
                    else ""
                )
                self._category_badge.setText(f"Category: {self._active_project.category}")
            self._refresh_hero_icon_and_overview()

    def _update_project_override(
        self,
        project_key: str,
        *,
        extra_category: str | None = None,
        update_active_header: bool = False,
        **changes: Any,
    ) -> None:
        overrides = dict(self._config.project_overrides)
        existing = overrides.get(project_key, ProjectOverride())
        overrides[project_key] = replace(existing, **changes)

        cats = list(self._config.categories)
        if extra_category and not any(c.label == extra_category for c in cats):
            cats.append(CategoryDef(id=extra_category, label=extra_category, order=len(cats)))

        self._config = replace(self._config, categories=tuple(cats), project_overrides=overrides)
        self._persist_config()
        self._apply_portfolio_config_in_place(update_active_header=update_active_header)

    def _on_pin_toggled(self, project_key: str, pinned: bool) -> None:
        self._config = set_project_pinned(self._config, project_key, pinned)
        self._persist_config()
        self._apply_portfolio_config_in_place()

    def _on_pinned_reordered(self, ordered_keys: list[str]) -> None:
        self._config = reorder_pinned_projects(self._config, ordered_keys)
        self._persist_config()
        self._projects = list(apply_config_to_projects(self._projects, self._config))
        self._projects_by_key = {p.key: p for p in self._projects}
        if not self.library_view.reorder_pinned_in_place(
            self._projects,
            folders=self._config.folders,
            pinned_order=self._config.ui_state.pinned_order,
        ):
            self._apply_portfolio_config_in_place()
        else:
            self._refresh_tray_menu()

    # ==================== Virtual App-Dock Folders ====================

    def _on_folder_created(self, name: str, project_keys: list[str]) -> None:
        self._config, created = create_project_folder(self._config, name, project_keys)
        self._persist_config()
        self._apply_portfolio_config_in_place()
        self.show_banner(
            f"已建立虛擬資料夾「{created.name}」（{len(created.project_keys)} 個專案）。",
            tone="success",
        )

    def _on_folder_renamed(self, folder_id: str, new_name: str) -> None:
        self._config = rename_project_folder(self._config, folder_id, new_name)
        self._persist_config()
        self._apply_portfolio_config_in_place()

    def _on_folder_deleted(self, folder_id: str) -> None:
        target = next((f for f in self._config.folders if f.id == folder_id), None)
        self._config = delete_project_folder(self._config, folder_id)
        self._persist_config()
        self._apply_portfolio_config_in_place()
        if target is not None:
            self.show_banner(
                f"已解散資料夾「{target.name}」，內部專案已回到總庫（硬碟檔案不受影響）。",
                tone="info",
            )

    def _on_folder_pin_toggled(self, folder_id: str, pinned: bool) -> None:
        self._config = set_folder_pinned(self._config, folder_id, pinned)
        self._persist_config()
        self._apply_portfolio_config_in_place()

    def _on_folder_category_reassigned(self, folder_id: str, category_label: str) -> None:
        cats = list(self._config.categories)
        if category_label and not any(c.label == category_label for c in cats):
            cats.append(CategoryDef(id=category_label, label=category_label, order=len(cats)))
            self._config = replace(self._config, categories=tuple(cats))
        self._config = set_folder_category(self._config, folder_id, category_label)
        self._persist_config()
        self._apply_portfolio_config_in_place()

    def _on_project_folder_assigned(self, project_key: str, folder_id: object) -> None:
        target_fid = str(folder_id) if isinstance(folder_id, str) and folder_id.strip() else None
        self._config = assign_project_to_folder(self._config, project_key, target_fid)
        self._persist_config()
        self._apply_portfolio_config_in_place()

    def _on_folder_projects_reordered(self, folder_id: str, ordered_keys: list[str]) -> None:
        self._config = reorder_folder_projects(self._config, folder_id, ordered_keys)
        self._persist_config()
        self._apply_portfolio_config_in_place()

    # ==================== Batch Multi-Select Operations ====================

    def _on_batch_pin_requested(self, tokens: list[str], pinned: bool) -> None:
        self._config = set_items_pinned(self._config, tokens, pinned)
        self._persist_config()
        self._apply_portfolio_config_in_place()
        action = "釘選" if pinned else "取消釘選"
        self.show_banner(f"已批次{action} {len(tokens)} 個項目。", tone="success")

    def _on_batch_folder_assigned(self, project_keys: list[str], folder_id: object) -> None:
        target_fid = str(folder_id) if isinstance(folder_id, str) and folder_id.strip() else None
        self._config = assign_projects_to_folder(self._config, project_keys, target_fid)
        self._persist_config()
        self._apply_portfolio_config_in_place()
        if target_fid is None:
            self.show_banner(
                f"已將 {len(project_keys)} 個專案移出資料夾。",
                tone="info",
            )
        else:
            folder = next((f for f in self._config.folders if f.id == target_fid), None)
            label = folder.name if folder is not None else target_fid
            self.show_banner(
                f"已將 {len(project_keys)} 個專案移入資料夾「{label}」。",
                tone="success",
            )

    def _on_batch_category_reassigned(self, project_keys: list[str], category_label: str) -> None:
        self._config = set_projects_category(self._config, project_keys, category_label)
        self._persist_config()
        self._apply_portfolio_config_in_place(update_active_header=True)
        self.show_banner(
            f"已將 {len(project_keys)} 個專案分類變更為「{category_label}」。",
            tone="success",
        )

    def _on_batch_hide_requested(self, project_keys: list[str]) -> None:
        self._config = set_projects_hidden(self._config, project_keys, True)
        self._persist_config()
        self._apply_portfolio_config_in_place()
        self.show_banner(
            f"已隱藏 {len(project_keys)} 個專案（可至 Settings 還原）。",
            tone="info",
        )

    def _on_batch_sync_requested(self, project_keys: list[str]) -> None:
        entries = [self._projects_by_key[k] for k in project_keys if k in self._projects_by_key]
        if not entries:
            return
        for entry in entries:
            self.library_view.set_project_syncing(entry.key, True)
            self._load_portfolio_badge(entry, self._portfolio_gen, track_batch=False)
        self.show_banner(f"正在同步選取的 {len(entries)} 個專案狀態…", tone="info")

    def _on_category_reassigned(self, project_key: str, category_label: str) -> None:
        self._update_project_override(
            project_key,
            extra_category=category_label,
            update_active_header=True,
            category=category_label,
        )

    def _on_hide_requested(self, project_key: str) -> None:
        self._update_project_override(project_key, hidden=True)

    def _on_collapsed_changed(self, collapsed: list[str]) -> None:
        self._config = replace(
            self._config,
            ui_state=replace(self._config.ui_state, collapsed_categories=tuple(collapsed)),
        )

    def _default_parent_for_new_project(self) -> Path | None:
        if self._active_project is not None and self._active_project.path.parent.is_dir():
            return self._active_project.path.parent
        if self._config.roots:
            first_root = Path(self._config.roots[0].path).expanduser()
            if first_root.is_dir():
                return first_root
        return None

    def open_init_wizard(self) -> None:
        dlg = ProjectInitWizardDialog(
            default_parent_dir=self._default_parent_for_new_project(),
            parent=self,
        )
        if dlg.exec() == QDialog.DialogCode.Accepted and dlg.created_dir is not None:
            self.show_banner(f"已建立新專案：{dlg.created_dir}", tone="success")
            self.refresh_portfolio(select_path=dlg.created_dir)
            self._show_project_stage()

    def open_clone_dialog(self) -> None:
        dlg = GitHubCloneDialog(
            default_parent_dir=self._default_parent_for_new_project(),
            github_client=self._github_client,
            git_factory=self._git_factory,
            config_loader=self._config_loader,
            parent=self,
        )
        if dlg.exec() == QDialog.DialogCode.Accepted and dlg.cloned_dir is not None:
            self.show_banner(f"已完成 Clone：{dlg.cloned_dir}", tone="success")
            self.refresh_portfolio(select_path=dlg.cloned_dir)
            self._show_project_stage()

    def open_uv_tools_manager(self) -> None:
        dlg = GlobalUvToolsDialog(parent=self)
        dlg.exec()

    def open_dev_ports_manager(self) -> None:
        dlg = DevPortsDialog(parent=self)
        dlg.exec()

    def _on_open_file_in_editor(self, file_path: Path) -> None:
        ws_path = self._config_path or get_workspace_config_path()
        if file_path == ws_path and not file_path.is_file():
            self._persist_config()
        res = open_file_in_editor(file_path, self._config.tools)
        if not res.ok and res.error:
            self.show_banner(res.error, tone="error")

    def _on_reveal_in_explorer(self, target_path: Path) -> None:
        res = reveal_in_explorer(target_path)
        if not res.ok and res.error:
            self.show_banner(res.error, tone="error")

    def _on_run_script_in_terminal(self, target_dir: Path, command: list[str]) -> None:
        res = run_command_in_terminal(target_dir, command, self._config.tools)
        if not res.ok and res.error:
            self.show_banner(res.error, tone="error")

    def _on_custom_scripts_changed(
        self,
        project_dir: Path,
        scripts: list[CustomScriptDef],
    ) -> None:
        key = normalize_project_key(project_dir)
        self._config = set_project_custom_scripts(self._config, key, scripts)
        self._persist_config()
        self._update_launch_button()
        self._refresh_hero_icon_and_overview()

    def _on_script_order_changed(
        self,
        project_dir: Path,
        ordered_ids: list[str],
    ) -> None:
        key = normalize_project_key(project_dir)
        self._config = set_project_script_order(self._config, key, ordered_ids)
        self._persist_config()
        self._update_launch_button()
        self._refresh_hero_icon_and_overview()

    def _on_script_label_changed(
        self,
        project_dir: Path,
        script_id: str,
        label: str | None,
    ) -> None:
        key = normalize_project_key(project_dir)
        self._config = set_project_script_label(self._config, key, script_id, label)
        self._persist_config()
        self._update_launch_button()
        self._refresh_hero_icon_and_overview()

    def _on_script_prefer_terminal_changed(
        self,
        project_dir: Path,
        script_id: str,
        prefer_terminal: bool | None,
    ) -> None:
        key = normalize_project_key(project_dir)
        self._config = set_project_script_prefer_terminal(
            self._config,
            key,
            script_id,
            prefer_terminal,
        )
        self._persist_config()
        self._refresh_hero_icon_and_overview()

    def _quick_add_root(self) -> None:
        dlg = WorkspaceRootDialog(parent=self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            new_roots = (*self._config.roots, dlg.result_root())
            self._config = replace(self._config, roots=new_roots)
            self._persist_config()
            current_path = self._active_project.path if self._active_project else None
            self.refresh_portfolio(select_path=current_path, preserve_scroll=True)

    # ==================== Application Dock: Routines & Alive ====================

    def open_routine_manager(
        self,
        *,
        initial_routine_id: str | None = None,
        initial_tab: int | None = None,
    ) -> None:
        current_rid = initial_routine_id or self.library_view.selected_routine_id() or None
        dlg = RoutineEditorDialog(
            self._config,
            self._projects,
            initial_routine_id=current_rid,
            initial_tab=initial_tab,
            preselected_keys=self.library_view.selected_project_keys(),
            parent=self,
        )
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        self._config = replace(self._config, routines=dlg.result_routines())
        self._persist_config()
        self.library_view.set_routines(self._config.routines)
        self._refresh_tray_menu()
        self.show_banner(
            f"已儲存 {len(self._config.routines)} 組 Routine 設定。",
            tone="success",
        )

    def add_projects_to_routine(
        self,
        routine_id: str | None,
        project_keys: Sequence[str],
        mode: str = "open",
        *,
        new_routine_name: str | None = None,
        open_editor: bool = True,
    ) -> RoutineDef | None:
        """Add Library project(s) into an existing or new Routine (`open` | `sync`)."""
        keys = list(dict.fromkeys(normalize_project_key(k) for k in project_keys if str(k).strip()))
        if not keys:
            return None
        target_mode = "sync" if mode == "sync" else "open"

        if routine_id is None:
            name = (new_routine_name or "").strip()
            if not name:
                text, ok = QInputDialog.getText(
                    self,
                    "建立新 Routine",
                    f"為已選取的 {len(keys)} 個專案輸入新 Routine 名稱：",
                )
                name = text.strip() if ok else ""
            if not name:
                return None
            base_id = slugify_routine_id(name)
            used_ids = {r.id for r in self._config.routines}
            rid = base_id
            suffix = 2
            while rid in used_ids:
                rid = f"{base_id}-{suffix}"
                suffix += 1
            routine = RoutineDef(id=rid, name=name, items=(), include_routines=())
        else:
            existing = find_routine(self._config, routine_id)
            if existing is None:
                self.show_banner(f"找不到 Routine：{routine_id}", tone="warning")
                return None
            routine = existing

        items = list(routine.items)
        idx_by_key = {normalize_project_key(it.project_key): i for i, it in enumerate(items)}
        for key in keys:
            if key in idx_by_key:
                prev = items[idx_by_key[key]]
                if target_mode == "sync":
                    items[idx_by_key[key]] = replace(prev, sync_git=True)
                elif not prev.launch_enabled:
                    items[idx_by_key[key]] = replace(
                        prev,
                        launch_enabled=True,
                        launch_mode=prev.launch_mode or "live_output",
                    )
            else:
                if target_mode == "sync":
                    items.append(
                        RoutineItemDef(
                            project_key=key,
                            sync_git=True,
                            launch_enabled=False,
                        )
                    )
                else:
                    items.append(
                        RoutineItemDef(
                            project_key=key,
                            sync_git=False,
                            launch_enabled=True,
                            launch_mode="live_output",
                        )
                    )
                idx_by_key[key] = len(items) - 1

        updated = replace(routine, items=tuple(items))
        self._config = upsert_routine(self._config, updated)
        self._persist_config()
        self.library_view.set_routines(self._config.routines)
        self._refresh_tray_menu()
        mode_label = "Sync & Pull" if target_mode == "sync" else "Open 開啟"
        self.show_banner(
            f"已將 {len(keys)} 個專案加入「{updated.name}」的 {mode_label}。",
            tone="success",
        )
        if target_mode == "open" and open_editor:
            self.open_routine_manager(initial_routine_id=updated.id, initial_tab=1)
        return updated

    def _sync_running_alerts(self) -> None:
        sessions = self.scripts_env_view.running_inline_sessions()
        active_is_running = self._active_project is not None and any(
            s.project_key == self._active_project.key for s in sessions
        )
        self.tabs.setTabText(
            self._scripts_tab_index,
            "● Scripts && Env" if active_is_running else "Scripts && Env",
        )

        self._running_alert_menu.clear()
        if not sessions:
            self.running_alert_btn.setVisible(False)
            self.running_alert_btn.setToolTip("")
            return

        self.running_alert_btn.setVisible(True)
        if len(sessions) == 1:
            self.running_alert_btn.setText(f"● 執行中：{sessions[0].project_name}")
        else:
            self.running_alert_btn.setText(f"● {len(sessions)} 個 Live Output 執行中")

        tooltip_lines = [f"{s.project_name}: {s.command} (PID {s.pid})" for s in sessions]
        self.running_alert_btn.setToolTip(
            "仍有 Live Output 指令執行中（點擊查看或停止）：\n" + "\n".join(tooltip_lines)
        )

        for session in sessions:
            short_cmd = (
                session.command if len(session.command) <= 42 else f"{session.command[:39]}…"
            )
            self._running_alert_menu.addAction(
                f"▸ 檢視 {session.project_name} — {short_cmd}",
                lambda _checked=False, key=session.project_key: self._jump_to_running_console(key),
            )
            self._running_alert_menu.addAction(
                f"⏹ 停止 {session.project_name}",
                lambda _checked=False, key=session.project_key: self._stop_running_inline_session(
                    key
                ),
            )
        if len(sessions) > 1:
            self._running_alert_menu.addSeparator()
            self._running_alert_menu.addAction(
                f"⏹ 全部停止 ({len(sessions)})",
                self._stop_all_running_inline_sessions,
            )

    def _jump_to_running_console(self, project_key: str) -> None:
        entry = self._projects_by_key.get(project_key)
        if entry is None:
            return
        self._select_project(entry, enter_stage=True)
        self.tabs.setCurrentWidget(self.scripts_env_view)

    def _stop_running_inline_session(self, project_key: str) -> None:
        entry = self._projects_by_key.get(project_key)
        name = entry.name if entry is not None else project_key
        if self.scripts_env_view.stop_project_process(project_key):
            self.show_banner(f"已停止 {name} 的 Live Output 行程。", tone="info")

    def _stop_all_running_inline_sessions(self) -> None:
        stopped = self.scripts_env_view.stop_all_processes()
        if stopped:
            self.show_banner(f"已停止 {stopped} 個 Live Output 行程。", tone="info")

    def _prompt_close_running_inline(
        self,
        sessions: Sequence[RunningInlineSession],
    ) -> bool:
        lines = [f"• {s.project_name}: {s.command} (PID {s.pid})" for s in sessions]
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle("仍有 Live Output 指令執行中")
        box.setText(
            f"目前有 {len(sessions)} 個專案的 Live Output 仍在執行中：\n\n"
            + "\n".join(lines)
            + "\n\n關閉 gitit 會直接終止這些行程，確定要結束並關閉嗎？"
        )
        stop_btn = box.addButton("結束並關閉", QMessageBox.ButtonRole.DestructiveRole)
        cancel_btn = box.addButton("取消", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(cancel_btn)
        box.setEscapeButton(cancel_btn)
        box.exec()
        return box.clickedButton() is stop_btn

    def _confirm_before_self_restart(
        self,
        *,
        result: SelfUpdateResult | None,
        running: Sequence[RunningInlineSession],
        force_sync: bool,
    ) -> bool:
        if self._confirm_self_restart is not None:
            return bool(self._confirm_self_restart(result, running))
        if running and self._confirm_close_running is not None:
            return bool(self._confirm_close_running(running))
        return self._prompt_self_restart(
            result=result,
            running_sessions=running,
            force_sync=force_sync,
        )

    def _prompt_self_restart(
        self,
        *,
        result: SelfUpdateResult | None,
        running_sessions: Sequence[RunningInlineSession],
        force_sync: bool = False,
    ) -> bool:
        title, body = _format_self_restart_prompt(
            result,
            running_sessions,
            force_sync=force_sync,
        )
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning if running_sessions else QMessageBox.Icon.Information)
        box.setWindowTitle(title)
        box.setText(body)
        if running_sessions:
            restart_btn = box.addButton(
                "結束行程並立即重啟", QMessageBox.ButtonRole.DestructiveRole
            )
        else:
            restart_btn = box.addButton("立即重啟套用", QMessageBox.ButtonRole.AcceptRole)
        later_label = "取消" if force_sync else "稍後手動重開"
        cancel_btn = box.addButton(later_label, QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(cancel_btn if running_sessions else restart_btn)
        box.setEscapeButton(cancel_btn)
        box.exec()
        return box.clickedButton() is restart_btn

    def _on_inline_process_state_changed(
        self,
        project_key: str,
        running: bool,
        pid: int,
    ) -> None:
        if running:
            self._alive_statuses[project_key] = AliveStatus(
                alive=True,
                pid=pid or None,
                matched_by="inline_console",
            )
        else:
            existing = self._alive_statuses.get(project_key)
            if existing is not None and existing.matched_by == "inline_console":
                self._alive_statuses.pop(project_key, None)
        self.library_view.set_alive_statuses(self._alive_statuses)
        self._sync_running_alerts()
        self._refresh_tray_menu()

    def refresh_alive_statuses(self) -> None:
        """Probe all projects using Dual-Track Check Alive without blocking the UI thread."""
        projects_snap = list(self._projects)
        cfg_snap = self._config
        pids_path = self._pids_path

        def _worker() -> dict[str, AliveStatus]:
            return check_all_projects_alive(projects_snap, cfg_snap, pids_path=pids_path)

        def _on_ok(result: dict[str, AliveStatus]) -> None:
            for key, pid in self.scripts_env_view.running_inline_processes().items():
                result.setdefault(
                    key,
                    AliveStatus(alive=True, pid=pid or None, matched_by="inline_console"),
                )
            self._alive_statuses = result
            self.library_view.set_alive_statuses(result)
            self._refresh_tray_menu()
            if self._active_project is not None:
                self._update_launch_button()
            self.show_banner(
                f"Check Alive 完成：目前偵測到 {len(result)} 個專案正在執行中。",
                tone="info",
            )

        self._runner.submit(_worker, on_success=_on_ok)

    def dock_launch_project(self, project_key: str) -> None:
        """Launch a project's top script detached with duplicate-launch Alive guard."""
        entry = self._projects_by_key.get(project_key)
        if entry is None:
            return
        from gitit.scripts_ops import discover_project_scripts

        scripts = discover_project_scripts(
            entry.path,
            custom_scripts=get_project_custom_scripts(self._config, entry.key),
            script_order=get_project_script_order(self._config, entry.key),
        )
        if not scripts:
            self.show_banner(
                f"{entry.name} 尚未設定啟動指令；已改為在 VS Code 開啟。",
                tone="info",
            )
            self._launch_tool(entry.path, "editor")
            return
        saved_id, _saved_in_term = get_project_launch_pref(self._config, entry.key)
        chosen = (
            next((sc for sc in scripts if sc.script_id == saved_id), None) if saved_id else None
        )
        if chosen is None:
            chosen = scripts[0]
        cmd = chosen.command
        sig = derive_alive_signature(cmd)
        pids_path = self._pids_path

        def _worker() -> tuple[str, AliveStatus | None, str | None]:
            st = check_project_alive(entry.key, signature=sig)
            if st.alive:
                return "already_alive", st, None
            ok, pid, err = spawn_detached_project_command(
                entry.path,
                cmd,
                pids_path=pids_path,
            )
            if not ok:
                return "failed", None, err
            return "launched", AliveStatus(alive=True, pid=pid, matched_by="tracked_pid"), None

        def _on_ok(payload: tuple[str, AliveStatus | None, str | None]) -> None:
            kind, st, err = payload
            if kind == "already_alive" and st is not None:
                self._alive_statuses[entry.key] = st
                self.library_view.set_alive_statuses(self._alive_statuses)
                self._refresh_tray_menu()
                self.show_banner(
                    f"防重複啟動：{entry.name} 已在執行中（PID {st.pid}）。",
                    tone="info",
                )
            elif kind == "launched" and st is not None:
                self._alive_statuses[entry.key] = st
                self.library_view.set_alive_statuses(self._alive_statuses)
                self._refresh_tray_menu()
                self.show_banner(
                    f"已於背景啟動 {entry.name}（PID {st.pid}）。",
                    tone="success",
                )
            else:
                self.show_banner(f"啟動 {entry.name} 失敗：{err}", tone="error")

        self._runner.submit(_worker, on_success=_on_ok)

    def dock_stop_project(self, project_key: str) -> None:
        entry = self._projects_by_key.get(project_key)
        ok, msg = stop_tracked_project(project_key, pids_path=self._pids_path)
        if ok:
            self._alive_statuses.pop(project_key, None)
            self.library_view.set_alive_statuses(self._alive_statuses)
            self._refresh_tray_menu()
            if self._active_project is not None and self._active_project.key == project_key:
                self._update_launch_button()
        label = entry.name if entry else project_key
        self.show_banner(f"{label}：{msg}", tone="success" if ok else "warning")

    def sync_routine_by_id(self, routine_id: str) -> bool:
        """Run safe batch Git sync for a named Routine on a background thread."""
        routine = find_routine(self._config, routine_id)
        if routine is None:
            self.show_banner(f"找不到 Routine：{routine_id}", tone="warning")
            return False
        proj_map = dict(self._projects_by_key)
        cfg_snap = self._config
        git_factory = self._git_factory
        self.show_banner(f"正在批次同步 Routine「{routine.name}」…", tone="info")

        def _worker() -> RoutineSyncReport:
            return sync_routine(
                routine,
                proj_map,
                config=cfg_snap,
                git_factory=git_factory,
            )

        def _on_ok(report: RoutineSyncReport) -> None:
            for item in report.items:
                entry = self._projects_by_key.get(item.project_key)
                if entry is not None:
                    self._load_portfolio_badge(entry, self._portfolio_gen, track_batch=False)
            attention = report.attention_items
            lines = [f"[{i.status}] {i.project_name}: {i.detail}" for i in report.items]
            detail_text = "\n".join(lines)
            if attention:
                self.show_banner(
                    f"Routine「{routine.name}」同步完成：{len(attention)} 個專案需手動檢查。",
                    tone="warning",
                    detail=detail_text,
                )
            else:
                self.show_banner(
                    f"Routine「{routine.name}」同步完成（{len(report.items)} 項全部正常）。",
                    tone="success",
                    detail=detail_text,
                )

        self._runner.submit(_worker, on_success=_on_ok)
        return True

    def _prompt_routine_script_alerts(
        self,
        routine_name: str,
        alerts: Sequence[RoutineScriptAlert],
    ) -> str:
        lines: list[str] = []
        has_updated = False
        for alert in alerts:
            icon = "⚠ 找不到" if alert.kind == "missing" else "↻ 已變更"
            lines.append(f"• [{alert.project_name}] {icon}：{alert.detail}")
            if alert.kind == "updated":
                has_updated = True
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle(f"Routine「{routine_name}」腳本變更提醒")
        box.setText(
            f"偵測到 {len(alerts)} 個專案腳本與設定快照不一致：\n\n"
            + "\n".join(lines[:10])
            + (f"\n… 另有 {len(alerts) - 10} 項警告" if len(alerts) > 10 else "")
            + "\n\n請選擇是否繼續執行（缺漏的腳本將被略過）："
        )
        update_btn = (
            box.addButton("更新快照並繼續", QMessageBox.ButtonRole.AcceptRole)
            if has_updated
            else None
        )
        run_btn = box.addButton("忽略並繼續執行", QMessageBox.ButtonRole.ActionRole)
        cancel_btn = box.addButton("取消", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(cancel_btn)
        box.setEscapeButton(cancel_btn)
        box.exec()
        clicked = box.clickedButton()
        if update_btn is not None and clicked is update_btn:
            return "update_and_run"
        if clicked is run_btn:
            return "run"
        return "cancel"

    def run_routine_by_id(self, routine_id: str, *, include_sync: bool = True) -> bool:
        """Execute a named Routine (batch sync + script-checked launches)."""
        routine = find_routine(self._config, routine_id)
        if routine is None:
            self.show_banner(f"找不到 Routine：{routine_id}", tone="warning")
            return False

        proj_map = dict(self._projects_by_key)
        alerts = inspect_routine_script_alerts(routine, proj_map, self._config)
        if alerts:
            decision = (
                self._confirm_routine_alerts(alerts)
                if self._confirm_routine_alerts is not None
                else self._prompt_routine_script_alerts(routine.name, alerts)
            )
            if decision == "cancel":
                return False
            if decision == "update_and_run":
                self._config = refresh_routine_script_snapshots(
                    self._config,
                    routine.id,
                    proj_map,
                )
                self._persist_config()
                routine = find_routine(self._config, routine_id) or routine

        cfg_snap = self._config
        pids_path = self._pids_path
        git_factory = self._git_factory
        resolved_items = resolve_routine_items(routine, cfg_snap)
        live_items = [
            item
            for item in resolved_items
            if item.launch_enabled and item.effective_launch_mode == "live_output"
        ]
        self.show_banner(f"正在執行 Routine「{routine.name}」…", tone="info")

        def _worker() -> RoutineRunReport:
            return run_routine(
                routine,
                proj_map,
                cfg_snap,
                include_sync=include_sync,
                skip_live_output=True,
                pids_path=pids_path,
                git_factory=git_factory,
                terminal_runner=lambda p, cmd: (
                    (res := run_command_in_terminal(p, cmd, cfg_snap.tools)).ok,
                    res.error,
                ),
            )

        def _on_ok(report: RoutineRunReport) -> None:
            detail_lines: list[str] = []
            attn = 0
            if report.sync_report is not None:
                attn = len(report.sync_report.attention_items)
                detail_lines.extend(
                    f"[sync:{i.status}] {i.project_name}: {i.detail}"
                    for i in report.sync_report.items
                )
                for item in report.sync_report.items:
                    entry = self._projects_by_key.get(item.project_key)
                    if entry is not None:
                        self._load_portfolio_badge(entry, self._portfolio_gen, track_batch=False)
            for launch in report.launches:
                detail_lines.append(
                    f"[launch:{launch.status}] {launch.project_name}: {launch.detail}"
                )
                if launch.status in ("already_alive", "launched") and launch.pid:
                    self._alive_statuses[launch.project_key] = AliveStatus(
                        alive=True,
                        pid=launch.pid,
                        matched_by="tracked_pid"
                        if launch.status == "launched"
                        else "process_match",
                    )

            live_started = 0
            live_skipped = 0
            for item in live_items:
                entry = proj_map.get(normalize_project_key(item.project_key))
                if entry is None or not entry.path.is_dir():
                    live_skipped += 1
                    detail_lines.append(f"[live:missing] {item.project_key}: 專案資料夾不存在")
                    continue
                resolution = resolve_routine_script_steps(item, entry.path, entry.name, cfg_snap)
                if not resolution.steps:
                    live_skipped += 1
                    reason = "；".join(a.detail for a in resolution.alerts) or "無可執行腳本"
                    detail_lines.append(f"[live:skipped] {entry.name}: {reason}")
                    continue
                seq = [(st.display_name, st.command) for st in resolution.steps]
                ok = self.scripts_env_view.run_project_command_sequence(
                    entry.path,
                    seq,
                    project_display_name=entry.name,
                )
                if ok:
                    live_started += 1
                    step_names = " → ".join(st.display_name for st in resolution.steps)
                    detail_lines.append(f"[live:started] {entry.name}: {step_names}")
                else:
                    live_skipped += 1
                    detail_lines.append(f"[live:busy] {entry.name}: 已有執行中指令，略過")

            self.library_view.set_alive_statuses(self._alive_statuses)
            self._refresh_tray_menu()
            total_launched = len(report.launches) + live_started
            tone = "warning" if (attn > 0 or live_skipped > 0) else "success"
            summary = f"Routine「{routine.name}」完成（啟動 {total_launched}）"
            if live_started > 0:
                summary += f"，其中 {live_started} 個於 Live Output 執行"
            if live_skipped > 0:
                summary += f"，{live_skipped} 個略過"
            if attn > 0:
                summary += f"，{attn} 個 Git 專案需注意"
            self.show_banner(summary, tone=tone, detail="\n".join(detail_lines))

        self._runner.submit(_worker, on_success=_on_ok)
        return True

    def open_settings(self) -> None:
        dlg = SettingsDialog(self._config, parent=self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        self._config = dlg.result_config()
        self._persist_config()
        self._sync_tray_state()
        tokens, warn = resolve_theme(
            self._config.appearance.active_theme_id,
            self._config.appearance.external_theme_pack_path,
        )
        self.apply_theme(tokens)
        if warn:
            self.show_banner(warn, tone="warning")
        current_path = self._active_project.path if self._active_project else None
        self.refresh_portfolio(select_path=current_path, preserve_scroll=True)

    # ==================== External Orchestrator IPC ====================

    def handle_ipc_command(self, payload: dict[str, Any]) -> bool:
        """Handle `focus`, `open_project`, or `apply_theme` commands from QLocalServer."""
        cmd = payload.get("command")
        if cmd == "focus":
            self._focus_window()
            return True

        if cmd == "open_project":
            raw_path = payload.get("path")
            if not isinstance(raw_path, str) or not raw_path.strip():
                return False
            target = Path(raw_path).expanduser()
            if not target.is_dir():
                return False
            self._focus_window()
            self.refresh_portfolio(select_path=target)
            self._show_project_stage()
            return True

        if cmd == "apply_theme":
            pack_path = payload.get("pack_path")
            theme_id = payload.get("theme_id")
            if isinstance(pack_path, str) and pack_path.strip():
                tokens, err = load_theme_pack(Path(pack_path))
                if tokens is None:
                    self.show_banner(err or "無法載入外部主題包。", tone="warning")
                    return False
                self._config = replace(
                    self._config,
                    appearance=replace(
                        self._config.appearance, external_theme_pack_path=pack_path.strip()
                    ),
                )
                self._persist_config()
                self.apply_theme(tokens)
                return True
            if isinstance(theme_id, str) and theme_id.strip():
                tokens, _ = resolve_theme(theme_id.strip())
                self._config = replace(
                    self._config,
                    appearance=replace(
                        self._config.appearance,
                        active_theme_id=tokens.id,
                        external_theme_pack_path=None,
                    ),
                )
                self._persist_config()
                self.apply_theme(tokens)
                return True
            return False

        if cmd == "run_routine":
            raw_name = payload.get("name") or payload.get("id")
            if not isinstance(raw_name, str) or not raw_name.strip():
                return False
            return self.run_routine_by_id(
                raw_name.strip(),
                include_sync=bool(payload.get("sync", True)),
            )

        if cmd == "sync_routine":
            raw_name = payload.get("name") or payload.get("id")
            if not isinstance(raw_name, str) or not raw_name.strip():
                return False
            return self.sync_routine_by_id(raw_name.strip())

        return False

    def _focus_window(self) -> None:
        if self.isMinimized():
            self.showNormal()
        self.show()
        self.raise_()
        self.activateWindow()

    # ==================== Lifecycle ====================

    def _persist_config(self) -> None:
        try:
            save_workspace_config(self._config, self._config_path)
        except OSError as exc:
            self.show_banner(f"儲存設定檔失敗：{exc}", tone="error")

    def _toggle_maximize(self) -> None:
        if self.isMaximized():
            self.showNormal()
        else:
            self.showMaximized()

    def _update_responsive_hero(self) -> None:
        w = self.width()
        stacked = w < 1000
        target_dir = (
            QBoxLayout.Direction.TopToBottom if stacked else QBoxLayout.Direction.LeftToRight
        )
        if self._hero_main_layout.direction() != target_dir:
            self._hero_main_layout.setDirection(target_dir)
        self._launch_row.setStretch(0, 0 if stacked else 1)
        self._tools_flow.set_align_right(not stacked)
        self._tools_divider.setVisible(not stacked)
        horiz = 16 if w < 860 else 24
        self._hero_outer.setContentsMargins(horiz, 12 if stacked else 14, horiz, 14)

    def resizeEvent(self, event: QResizeEvent) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._update_responsive_hero()
        if self._toast.isVisible():
            self._toast.reposition()

    def _hit_test_resize_edges(self, pos: QPoint) -> Qt.Edge:
        edges = Qt.Edge(0)
        if self.isMaximized():
            return edges
        m = self._resize_margin
        w, h = self.width(), self.height()
        if pos.x() <= m:
            edges |= Qt.Edge.LeftEdge
        elif pos.x() >= w - m:
            edges |= Qt.Edge.RightEdge
        if pos.y() <= m:
            if pos.x() < w - 132:
                edges |= Qt.Edge.TopEdge
        elif pos.y() >= h - m:
            edges |= Qt.Edge.BottomEdge
        return edges

    def _cursor_for_edges(self, edges: Qt.Edge) -> Qt.CursorShape | None:
        if edges in (
            Qt.Edge.LeftEdge | Qt.Edge.TopEdge,
            Qt.Edge.RightEdge | Qt.Edge.BottomEdge,
        ):
            return Qt.CursorShape.SizeFDiagCursor
        if edges in (
            Qt.Edge.RightEdge | Qt.Edge.TopEdge,
            Qt.Edge.LeftEdge | Qt.Edge.BottomEdge,
        ):
            return Qt.CursorShape.SizeBDiagCursor
        if edges in (Qt.Edge.LeftEdge, Qt.Edge.RightEdge):
            return Qt.CursorShape.SizeHorCursor
        if edges in (Qt.Edge.TopEdge, Qt.Edge.BottomEdge):
            return Qt.CursorShape.SizeVerCursor
        return None

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802
        if watched is self and not self.isMaximized():
            etype = event.type()
            if etype == QEvent.Type.HoverMove:
                pos = event.position().toPoint()  # type: ignore[attr-defined]
                cursor = self._cursor_for_edges(self._hit_test_resize_edges(pos))
                if cursor is not None:
                    self.setCursor(cursor)
                else:
                    self.unsetCursor()
            elif (
                etype == QEvent.Type.MouseButtonPress
                and isinstance(event, QMouseEvent)
                and event.button() == Qt.MouseButton.LeftButton
            ):
                edges = self._hit_test_resize_edges(event.position().toPoint())
                if edges != Qt.Edge(0):
                    handle = self.windowHandle()
                    if handle is not None and handle.startSystemResize(edges):
                        return True
        return super().eventFilter(watched, event)

    def _persist_status_cache(self) -> None:
        with contextlib.suppress(OSError):
            save_status_cache(
                self.library_view.cached_summaries(),
                self._status_cache_path,
                last_synced_at=self._last_synced_at,
            )

    def changeEvent(self, event: QEvent) -> None:  # noqa: N802 (Qt override)
        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowStateChange:
            is_max = self.isMaximized()
            self.maximize_btn.setText("❐" if is_max else "☐")
            self.maximize_btn.setToolTip("還原視窗" if is_max else "最大化")
            return
        if event.type() != QEvent.Type.ActivationChange:
            return
        if not self.isActiveWindow():
            if QApplication.activeWindow() is None:
                self._was_app_inactive = True
            return

        was_external = self._was_app_inactive
        self._was_app_inactive = False
        if (
            was_external
            and self._config.appearance.refresh_on_focus
            and not self._busy
            and self._active_project is not None
            and (time.monotonic() - self._last_refresh_ts) >= 3.0
        ):
            self._focus_timer.start()

    def _on_focus_refresh_timeout(self) -> None:
        if self.isActiveWindow() and not self._busy and self._active_project is not None:
            self.refresh_active_project(silent=True)

    def _ensure_native_taskbar_icon(self) -> None:
        hwnd = int(self.winId())
        if self._taskbar_binding is not None and self._taskbar_binding.hwnd == hwnd:
            return
        if self._taskbar_binding is not None:
            release_windows_taskbar_icon(self._taskbar_binding)
            self._taskbar_binding = None
        self._taskbar_binding = apply_windows_taskbar_icon(
            hwnd,
            ensure_app_icon_ico_file(),
            display_name=self.windowTitle(),
        )

    def setVisible(self, visible: bool) -> None:  # noqa: N802 (Qt override)
        if visible:
            self._ensure_native_taskbar_icon()
        super().setVisible(visible)

    def closeEvent(self, event: Any) -> None:  # noqa: N802 (Qt override)
        running_sessions = self.scripts_env_view.running_inline_sessions()
        if self.is_tray_mode_active and not self._quit_requested and self.isVisible():
            event.ignore()
            self.hide()
            msg = "已縮小至系統匣背景待命；右鍵系統匣圖示可執行 Routine 或完全退出。"
            if running_sessions:
                msg = (
                    f"已縮小至系統匣；{len(running_sessions)} 個 Live Output 行程會持續在背景執行。"
                )
            self._tray.show_message("gitit Application Dock", msg)
            return
        if running_sessions and not self._skip_close_running_confirm:
            confirmer = self._confirm_close_running or self._prompt_close_running_inline
            if not confirmer(running_sessions):
                self._quit_requested = False
                event.ignore()
                return
        self._skip_close_running_confirm = False
        release_windows_taskbar_icon(self._taskbar_binding)
        self._taskbar_binding = None
        self._focus_timer.stop()
        self._refresh_hint_timer.stop()
        self._toast.shutdown()
        self._tray.shutdown()
        self.files_view.shutdown()
        self.scripts_env_view.shutdown()
        self._persist_config()
        self._persist_status_cache()
        self._runner.shutdown(2000)
        super().closeEvent(event)
