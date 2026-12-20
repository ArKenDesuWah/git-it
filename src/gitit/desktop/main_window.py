"""Main desktop window coordinating Portfolio, Git Workbench, Workers, Theme, and IPC."""

from __future__ import annotations

import contextlib
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Any

from PySide6.QtCore import QEvent, QObject, QPoint, Qt, QTimer
from PySide6.QtGui import QKeySequence, QMouseEvent, QShortcut
from PySide6.QtWidgets import (
    QAbstractButton,
    QApplication,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QStackedWidget,
    QTabWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from gitit.config import ConfigSnapshot, load_config
from gitit.desktop.app_icon import build_app_icon, render_app_icon_pixmap
from gitit.desktop.changes_view import ChangesView
from gitit.desktop.dialogs import PublishOptions, PublishRepoDialog, WorkspaceRootDialog
from gitit.desktop.files_view import FilesView
from gitit.desktop.history_view import HistoryFilter, HistoryView
from gitit.desktop.m2_dialogs import (
    GitHubCloneDialog,
    GlobalUvToolsDialog,
    ProjectInitWizardDialog,
)
from gitit.desktop.portfolio_panel import PortfolioPanel
from gitit.desktop.scripts_env_view import ScriptsEnvView
from gitit.desktop.settings_dialog import SettingsDialog
from gitit.desktop.workers import TaskRunner
from gitit.git_ops import (
    ChangedFile,
    CommitDetail,
    CommitEntry,
    FileDiffPreview,
    GitClient,
    PullResult,
    PushResult,
    RepoSummary,
)
from gitit.github_api import GitHubClient
from gitit.platform.launcher import (
    LaunchResult,
    open_file_in_editor,
    open_in_editor,
    open_in_explorer,
    open_in_terminal,
    reveal_in_explorer,
    run_command_in_terminal,
)
from gitit.theme import (
    WORKBENCH_DARK,
    WORKBENCH_LIGHT,
    ThemeTokens,
    compile_qss,
    load_theme_pack,
    resolve_theme,
)
from gitit.workspace import (
    DEFAULT_CATEGORY,
    CategoryDef,
    CustomScriptDef,
    ProjectEntry,
    ProjectOverride,
    TerminalProfile,
    ToolsConfig,
    WorkspaceConfig,
    apply_config_to_projects,
    detect_stack_tags,
    discover_workspace,
    get_project_custom_scripts,
    get_project_script_order,
    get_status_cache_path,
    get_workspace_config_path,
    list_effective_categories,
    load_status_cache_snapshot,
    load_workspace_config,
    normalize_project_key,
    record_recent_project,
    reorder_pinned_projects,
    save_status_cache,
    save_workspace_config,
    set_project_custom_scripts,
    set_project_pinned,
    set_project_script_order,
)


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


class DevManagerWindow(QMainWindow):
    """Master Dev Manager M1 desktop window."""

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
        self.resize(1380, 860)
        self.setMinimumSize(1040, 680)
        self._resize_margin = 6
        self.installEventFilter(self)

        self._config_path = config_path
        self._status_cache_path = get_status_cache_path(config_path)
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
        self._last_snapshot: ProjectSnapshot | None = None
        self._pending_history_hash: str | None = None
        self._silent_diff_reload = False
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

        # Calm GitHub Desktop-style refresh hint: only update Refresh button label if >300ms
        self._refresh_hint_timer = QTimer(self)
        self._refresh_hint_timer.setSingleShot(True)
        self._refresh_hint_timer.setInterval(300)
        self._refresh_hint_timer.timeout.connect(self._show_refreshing_label)

        self._build_ui()
        cache_snap = load_status_cache_snapshot(self._status_cache_path)
        self._last_synced_at = cache_snap.last_synced_at
        self.portfolio_panel.preload_summaries(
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

    def _build_ui(self) -> None:
        root = QWidget()
        self.setCentralWidget(root)
        outer = QVBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # ==================== Merged Application + Window Title Bar ====================
        self._title_bar = _MergedTitleBar(self)
        top_layout = QHBoxLayout(self._title_bar)
        top_layout.setContentsMargins(12, 0, 0, 0)
        top_layout.setSpacing(8)

        brand_icon = QLabel()
        brand_icon.setPixmap(render_app_icon_pixmap(20))
        brand_icon.setFixedSize(20, 20)
        brand = QLabel("gitit")
        brand.setObjectName("brandTitle")
        subtitle = QLabel("Dev Manager")
        subtitle.setObjectName("mutedText")
        top_layout.addWidget(brand_icon)
        top_layout.addWidget(brand)
        top_layout.addWidget(subtitle)
        top_layout.addStretch(1)

        self._uv_tools_btn = QPushButton("uv Tools")
        self._uv_tools_btn.setProperty("variant", "accentSoft")
        self._uv_tools_btn.setToolTip("檢視、升級或移除全域 uv tool 工具")
        self._uv_tools_btn.clicked.connect(self.open_uv_tools_manager)
        top_layout.addWidget(self._uv_tools_btn)

        self._theme_toggle_btn = QPushButton("Dark Theme")
        self._theme_toggle_btn.clicked.connect(self.toggle_builtin_theme)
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

        # ==================== Status Banner (Retry & Expandable Detail) ====================
        self._banner = QFrame()
        self._banner.setObjectName("statusBanner")
        self._banner.setVisible(False)
        banner_outer = QVBoxLayout(self._banner)
        banner_outer.setContentsMargins(14, 7, 14, 7)
        banner_outer.setSpacing(6)

        banner_row = QHBoxLayout()
        self._banner_label = QLabel("")
        self._banner_label.setWordWrap(True)
        self._retry_btn = QPushButton("重試")
        self._retry_btn.setVisible(False)
        self._retry_btn.clicked.connect(self._on_banner_retry)
        self._detail_toggle_btn = QPushButton("詳情 ▾")
        self._detail_toggle_btn.setVisible(False)
        self._detail_toggle_btn.clicked.connect(self._toggle_banner_detail)
        close_banner_btn = QPushButton("✕")
        close_banner_btn.setFixedWidth(28)
        close_banner_btn.clicked.connect(self._dismiss_banner)
        banner_row.addWidget(self._banner_label, 1)
        banner_row.addWidget(self._retry_btn)
        banner_row.addWidget(self._detail_toggle_btn)
        banner_row.addWidget(close_banner_btn)
        banner_outer.addLayout(banner_row)

        self._detail_viewer = QPlainTextEdit()
        self._detail_viewer.setObjectName("errorDetailViewer")
        self._detail_viewer.setReadOnly(True)
        self._detail_viewer.setMaximumHeight(110)
        self._detail_viewer.setVisible(False)
        banner_outer.addWidget(self._detail_viewer)
        outer.addWidget(self._banner)

        # ==================== Body Splitter ====================
        splitter = QSplitter(Qt.Orientation.Horizontal)
        outer.addWidget(splitter, 1)

        self.portfolio_panel = PortfolioPanel(self._tokens)
        self.portfolio_panel.set_collapsed_categories(self._config.ui_state.collapsed_categories)
        self.portfolio_panel.project_selected.connect(self._on_portfolio_project_selected)
        self.portfolio_panel.refresh_requested.connect(self.sync_portfolio)
        self.portfolio_panel.sync_project_requested.connect(self._on_sync_single_project)
        self.portfolio_panel.init_project_requested.connect(self.open_init_wizard)
        self.portfolio_panel.clone_project_requested.connect(self.open_clone_dialog)
        self.portfolio_panel.add_root_requested.connect(self._quick_add_root)
        self.portfolio_panel.manage_settings_requested.connect(self.open_settings)
        self.portfolio_panel.pin_toggled.connect(self._on_pin_toggled)
        self.portfolio_panel.pinned_reordered.connect(self._on_pinned_reordered)
        self.portfolio_panel.category_reassigned.connect(self._on_category_reassigned)
        self.portfolio_panel.hide_requested.connect(self._on_hide_requested)
        self.portfolio_panel.quick_open_requested.connect(self._on_quick_open_for_key)
        self.portfolio_panel.collapsed_changed.connect(self._on_collapsed_changed)
        splitter.addWidget(self.portfolio_panel)

        # Right side container
        right_panel = QWidget()
        right_layout = QVBoxLayout(right_panel)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(0)

        # Project Header Bar
        self._project_header = QFrame()
        self._project_header.setObjectName("projectHeader")
        header_layout = QHBoxLayout(self._project_header)
        header_layout.setContentsMargins(18, 12, 18, 12)
        header_layout.setSpacing(10)

        title_col = QVBoxLayout()
        title_col.setSpacing(4)
        title_row = QHBoxLayout()
        title_row.setSpacing(8)
        self._project_title = QLabel("選擇一個專案開始")
        self._project_title.setObjectName("projectTitle")
        self._stack_badge = QLabel("")
        self._stack_badge.setObjectName("badgeStack")
        self._stack_badge.setVisible(False)
        self._project_path_label = QLabel("")
        self._project_path_label.setObjectName("monoText")
        self._project_path_label.setVisible(False)
        title_row.addWidget(self._project_title)
        title_row.addWidget(self._stack_badge)
        title_row.addWidget(self._project_path_label)
        title_row.addStretch(1)

        self._git_meta_label = QLabel("")
        self._git_meta_label.setObjectName("monoText")
        title_col.addLayout(title_row)
        title_col.addWidget(self._git_meta_label)
        header_layout.addLayout(title_col, 1)

        # Quick Open buttons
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
        header_layout.addWidget(self._vscode_btn)
        header_layout.addWidget(self._term_btn)
        header_layout.addWidget(self._folder_btn)

        # Git action buttons
        self._pull_btn = QPushButton("↓ Safe Pull")
        self._pull_btn.clicked.connect(self._on_pull_clicked)
        self._push_btn = QPushButton("↑ Push")
        self._push_btn.setProperty("variant", "primary")
        self._push_btn.clicked.connect(self._on_push_clicked)
        self._publish_btn = QPushButton("☁ Publish")
        self._publish_btn.setProperty("variant", "primary")
        self._publish_btn.clicked.connect(self._on_publish_clicked)
        self._publish_btn.setVisible(False)
        self._refresh_btn = QPushButton("Refresh F5")
        self._refresh_btn.setToolTip("重新整理目前選取的專案 (F5 / Ctrl+R)")
        self._refresh_btn.clicked.connect(self.refresh_current_project)

        header_layout.addWidget(self._pull_btn)
        header_layout.addWidget(self._push_btn)
        header_layout.addWidget(self._publish_btn)
        header_layout.addWidget(self._refresh_btn)

        right_layout.addWidget(self._project_header)

        # Workbench stack: 0 = Empty/Non-Git notice, 1 = Git Workbench Tabs
        self._body_stack = QStackedWidget()
        right_layout.addWidget(self._body_stack, 1)

        empty_page = QWidget()
        empty_layout = QVBoxLayout(empty_page)
        empty_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._empty_workbench_label = QLabel(
            "請從左側 Portfolio 選擇專案，或至 Settings 新增工作區根目錄。"
        )
        self._empty_workbench_label.setObjectName("mutedText")
        self._empty_workbench_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_layout.addWidget(self._empty_workbench_label)
        self._body_stack.addWidget(empty_page)

        self.tabs = QTabWidget()
        self._changes_stack = QStackedWidget()
        self._non_git_changes_label = QLabel(
            "此專案目前不是 Git 倉庫；可直接切換至 Files 或 Scripts & Env 分頁。"
        )
        self._non_git_changes_label.setObjectName("mutedText")
        self._non_git_changes_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.changes_view = ChangesView(self._tokens)
        self.changes_view.file_selected.connect(self._on_changed_file_selected)
        self.changes_view.commit_requested.connect(self._on_commit_requested)
        self.changes_view.ignore_requested.connect(self._on_ignore_requested)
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

        self.files_view = FilesView()
        self.files_view.open_file_requested.connect(self._on_open_file_in_editor)
        self.files_view.reveal_path_requested.connect(self._on_reveal_in_explorer)

        self.scripts_env_view = ScriptsEnvView()
        self.scripts_env_view.run_in_terminal_requested.connect(self._on_run_script_in_terminal)
        self.scripts_env_view.custom_scripts_changed.connect(self._on_custom_scripts_changed)
        self.scripts_env_view.script_order_changed.connect(self._on_script_order_changed)
        self.scripts_env_view.open_file_requested.connect(self._on_open_file_in_editor)
        self.scripts_env_view.status_message.connect(
            lambda msg, tone: self.show_banner(msg, tone=tone)
        )

        self.tabs.addTab(self._changes_stack, "Changes")
        self.tabs.addTab(self._history_stack, "History")
        self.tabs.addTab(self.files_view, "Files")
        self.tabs.addTab(self.scripts_env_view, "Scripts && Env")
        self.tabs.currentChanged.connect(self._on_tab_changed)
        self._body_stack.addWidget(self.tabs)

        splitter.addWidget(right_panel)
        splitter.setSizes([312, 1068])

        self._update_header_actions()

    def _bind_shortcuts(self) -> None:
        QShortcut(QKeySequence("Ctrl+K"), self).activated.connect(self.portfolio_panel.focus_search)
        QShortcut(QKeySequence("Ctrl+F"), self).activated.connect(self.portfolio_panel.focus_search)
        QShortcut(QKeySequence("F5"), self).activated.connect(self.refresh_current_project)
        QShortcut(QKeySequence("Ctrl+R"), self).activated.connect(self.refresh_current_project)
        QShortcut(QKeySequence("Ctrl+Shift+R"), self).activated.connect(self.sync_portfolio)
        QShortcut(QKeySequence("Ctrl+,"), self).activated.connect(self.open_settings)

    # ==================== Public Inspection & Action Seams ====================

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

    def select_project_by_path(self, project_path: Path) -> bool:
        """Select a project by path through the public window interface."""
        key = normalize_project_key(project_path)
        entry = self._projects_by_key.get(key)
        if entry is None:
            return False
        self.portfolio_panel.select_project_key(key)
        self._select_project(entry)
        return True

    def trigger_quick_open(self, kind: str) -> None:
        """Launch `editor`, `terminal`, or `explorer` for the active project."""
        self._quick_open_active(kind)

    def ignore_pattern(self, pattern: str) -> None:
        """Append a relative pattern to the active project's `.gitignore`."""
        self._on_ignore_requested(pattern)

    # ==================== Theme Management ====================

    def apply_theme(self, tokens: ThemeTokens) -> None:
        self._tokens = tokens
        qss = compile_qss(tokens)
        app = QApplication.instance()
        if isinstance(app, QApplication):
            app.setStyleSheet(qss)
        else:
            self.setStyleSheet(qss)
        self.portfolio_panel.apply_theme(tokens)
        self.changes_view.apply_theme(tokens)
        self.history_view.apply_theme(tokens)
        self._theme_toggle_btn.setText(tokens.name)

    def toggle_builtin_theme(self) -> None:
        next_tokens = WORKBENCH_LIGHT if self._tokens.mode == "dark" else WORKBENCH_DARK
        self._config = replace(
            self._config,
            appearance=replace(
                self._config.appearance,
                active_theme_id=next_tokens.id,
                external_theme_pack_path=None,
            ),
        )
        self._persist_config()
        self.apply_theme(next_tokens)

    # ==================== Banner / Calm Contextual Status ====================

    def _begin_manual_refresh(self) -> None:
        self._manual_refresh_in_flight = True
        if not self._refresh_hint_timer.isActive():
            self._refresh_hint_timer.start()

    def _end_manual_refresh(self) -> None:
        self._manual_refresh_in_flight = False
        self._refresh_hint_timer.stop()
        self._refresh_btn.setText("Refresh F5")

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
        self._banner_label.setText(message)
        self._banner.setProperty("tone", tone)
        self._banner.style().unpolish(self._banner)
        self._banner.style().polish(self._banner)

        clean_detail = detail.strip() if detail else ""
        self._detail_viewer.setPlainText(clean_detail)
        self._detail_viewer.setVisible(False)
        self._detail_toggle_btn.setText("詳情 ▾")
        self._detail_toggle_btn.setVisible(bool(clean_detail))

        self._retry_action = retry
        self._retry_btn.setVisible(retry is not None)
        self._banner.setVisible(True)

    def _toggle_banner_detail(self) -> None:
        visible = not self._detail_viewer.isVisible()
        self._detail_viewer.setVisible(visible)
        self._detail_toggle_btn.setText("收合 ▴" if visible else "詳情 ▾")

    def _on_banner_retry(self) -> None:
        action = self._retry_action
        self._dismiss_banner()
        if action is not None:
            action()

    def _dismiss_banner(self) -> None:
        self._retry_action = None
        self._detail_viewer.setVisible(False)
        self._banner.setVisible(False)

    # ==================== Portfolio Scanning & User-Controlled Sync ====================

    def refresh_current_project(self) -> None:
        """Refresh only the active project without re-fetching all other portfolio items."""
        if self._active_project is None:
            return
        self._begin_manual_refresh()
        self.refresh_active_project()
        if self.tabs.currentIndex() == 2:
            self.files_view.reload_tree()
        elif self.tabs.currentIndex() == 3:
            self.scripts_env_view.refresh_project()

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

        self.portfolio_panel.set_portfolio(
            self._projects,
            categories,
            root_count=len(self._config.roots),
            selected_key=target_key,
            preserve_scroll=preserve_scroll,
        )

        if target_key is not None:
            self._select_project(self._projects_by_key[target_key])
        else:
            self._active_project = None
            self._active_summary = None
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
            self.portfolio_panel.set_sync_progress(0, 0)
            return
        self.portfolio_panel.set_sync_progress(0, total)
        for entry in self._projects:
            self.portfolio_panel.set_project_syncing(entry.key, True)
            self._load_portfolio_badge(entry, gen, track_batch=True)

    def _on_sync_single_project(self, project_key: str) -> None:
        entry = self._projects_by_key.get(project_key)
        if entry is None:
            return
        self.portfolio_panel.set_project_syncing(entry.key, True)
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
                self.portfolio_panel.update_project_summary(entry.key, summary)
            else:
                self.portfolio_panel.set_project_syncing(entry.key, False)
            if track_batch:
                self._sync_done_count += 1
                self.portfolio_panel.set_sync_progress(
                    self._sync_done_count, self._sync_total_count
                )
                if self._sync_done_count >= self._sync_total_count:
                    self._last_synced_at = datetime.now().astimezone().isoformat(timespec="seconds")
                    self.portfolio_panel.set_last_synced_at(self._last_synced_at)
                    self._persist_status_cache()
            elif summary is not None:
                self._persist_status_cache()

        self._runner.submit(
            _worker,
            on_success=_on_done,
            on_error=lambda _exc: _on_done(None),
        )

    # ==================== Project Selection & Snapshot ====================

    def _on_portfolio_project_selected(self, project_key: str) -> None:
        entry = self._projects_by_key.get(project_key)
        if entry is not None:
            self._select_project(entry)

    def _select_project(self, entry: ProjectEntry) -> None:
        previous_key = self._active_project.key if self._active_project else None
        self._active_project = entry
        if previous_key != entry.key:
            self._last_snapshot = None
            self._active_summary = None
            self._active_changes = []
            self._pending_history_hash = None
            self.changes_view.clear_composer(reset_type=True)
            self.changes_view.set_loading(entry.name)
            self.history_view.set_loading()
            self._changes_stack.setCurrentIndex(1)
            self._history_stack.setCurrentIndex(1)
            self.tabs.setTabText(0, "Changes (…)")
            self._git_meta_label.setText("正在讀取專案 Git 狀態…")
            self.files_view.set_project(entry.path)
            self.scripts_env_view.set_project(
                entry.path,
                custom_scripts=get_project_custom_scripts(self._config, entry.key),
                script_order=get_project_script_order(self._config, entry.key),
                config_path=self._config_path or get_workspace_config_path(),
            )
        self._config = replace(
            self._config,
            ui_state=replace(self._config.ui_state, last_selected_project=str(entry.path)),
        )
        self._project_title.setText(entry.name)
        self._project_path_label.setText(str(entry.path))
        self._project_path_label.setToolTip(str(entry.path))
        self._project_path_label.setVisible(True)
        if entry.stack_tags:
            self._stack_badge.setText(" · ".join(entry.stack_tags))
            self._stack_badge.setVisible(True)
        else:
            self._stack_badge.setVisible(False)
        self._update_header_actions()
        self.refresh_active_project()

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
            # Even when file list & counts are unchanged, silently refresh current file's diff
            # in case a modified tracked file received new edits in VS Code.
            changed = self.changes_view.current_changed_file()
            if changed is not None:
                self._on_changed_file_selected(changed, show_loading=False)
            self._update_header_actions()
            return
        self._last_snapshot = snapshot
        self._active_summary = snapshot.summary
        self._active_changes = list(snapshot.changes)
        self.portfolio_panel.update_project_summary(snapshot.project_key, snapshot.summary)

        if not snapshot.summary.is_repo:
            self._git_meta_label.setText(
                "非 Git 倉庫（可使用 Files / Scripts & Env 與上方快速開啟工具）"
            )
            self.tabs.setTabText(0, "Changes")
            self._changes_stack.setCurrentIndex(0)
            self._history_stack.setCurrentIndex(0)
            self._body_stack.setCurrentIndex(1)
            if self.tabs.currentIndex() in (0, 1):
                self.tabs.setCurrentIndex(2)
            self._update_header_actions()
            return

        self._changes_stack.setCurrentIndex(1)
        self._history_stack.setCurrentIndex(1)

        s = snapshot.summary
        branch_text = s.branch or ("(no commits)" if not s.has_commits else "detached HEAD")
        fallback_remote = "origin (未設定 upstream)" if s.has_remote else "無遠端 origin"
        remote_text = s.upstream or fallback_remote
        sync_text = f"↑{s.ahead} ↓{s.behind}" if s.upstream else ""
        parts = [f"⎇ {branch_text}", remote_text]
        if sync_text:
            parts.append(sync_text)
        if self._active_project:
            parts.append(f"Category: {self._active_project.category}")
        self._git_meta_label.setText("  ·  ".join(parts))

        self.tabs.setTabText(0, f"Changes ({len(snapshot.changes)})")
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
        self._update_header_actions()

    def _update_header_actions(self) -> None:
        has_proj = self._active_project is not None
        self._vscode_btn.setEnabled(has_proj)
        self._term_btn.setEnabled(has_proj)
        self._folder_btn.setEnabled(has_proj)
        self._refresh_btn.setEnabled(has_proj and not self._busy)

        s = self._active_summary
        is_repo = bool(has_proj and s is not None and s.is_repo)
        has_remote = bool(is_repo and s is not None and s.has_remote)

        self._pull_btn.setVisible(is_repo and has_remote)
        self._pull_btn.setText(
            "Pulling…" if self._busy and self._busy_action == "pull" else "↓ Safe Pull"
        )
        self._pull_btn.setEnabled(bool(has_remote and s and s.branch and not self._busy))

        self._push_btn.setVisible(is_repo and has_remote)
        if self._busy and self._busy_action == "push":
            self._push_btn.setText("Pushing…")
        elif s is not None and s.ahead > 0:
            self._push_btn.setText(f"↑ Push ({s.ahead})")
        else:
            self._push_btn.setText("↑ Push")
        self._push_btn.setEnabled(bool(has_remote and s and s.has_commits and not self._busy))

        self._publish_btn.setVisible(is_repo and not has_remote)
        self._publish_btn.setText(
            "Publishing…" if self._busy and self._busy_action == "publish" else "☁ Publish"
        )
        self._publish_btn.setEnabled(bool(is_repo and not has_remote and not self._busy))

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
        if index == 1 and self._pending_history_hash is not None:
            commit_hash = self._pending_history_hash
            self._pending_history_hash = None
            self._load_commit_detail(commit_hash)

    def _on_commit_selected(self, commit_hash: str) -> None:
        if self._active_project is None:
            return
        # Defer `git show` until History tab is visible (avoids double flash on Changes)
        if self.tabs.currentIndex() != 1:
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

    # ==================== Quick Open & Portfolio Overrides ====================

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

    def _apply_portfolio_config_in_place(self, *, update_active_header: bool = False) -> None:
        """Re-apply overrides & ordering to the sidebar immediately without jumping scroll."""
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

        self.portfolio_panel.set_portfolio(
            self._projects,
            categories,
            root_count=len(self._config.roots),
            selected_key=target_key,
            preserve_scroll=not switched_project,
        )

        if switched_project:
            if self._active_project is not None:
                self._select_project(self._active_project)
            else:
                self._active_summary = None
                self._body_stack.setCurrentIndex(0)
                self._update_header_actions()
            return

        if update_active_header and self._active_project is not None and self._active_summary:
            s = self._active_summary
            if s.is_repo:
                branch_text = s.branch or ("(no commits)" if not s.has_commits else "detached HEAD")
                fallback_remote = "origin (未設定 upstream)" if s.has_remote else "無遠端 origin"
                remote_text = s.upstream or fallback_remote
                sync_text = f"↑{s.ahead} ↓{s.behind}" if s.upstream else ""
                parts = [f"⎇ {branch_text}", remote_text]
                if sync_text:
                    parts.append(sync_text)
                parts.append(f"Category: {self._active_project.category}")
                self._git_meta_label.setText("  ·  ".join(parts))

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
        self._apply_portfolio_config_in_place()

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

    def open_uv_tools_manager(self) -> None:
        dlg = GlobalUvToolsDialog(parent=self)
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

    def _on_script_order_changed(
        self,
        project_dir: Path,
        ordered_ids: list[str],
    ) -> None:
        key = normalize_project_key(project_dir)
        self._config = set_project_script_order(self._config, key, ordered_ids)
        self._persist_config()

    def _quick_add_root(self) -> None:
        dlg = WorkspaceRootDialog(parent=self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            new_roots = (*self._config.roots, dlg.result_root())
            self._config = replace(self._config, roots=new_roots)
            self._persist_config()
            current_path = self._active_project.path if self._active_project else None
            self.refresh_portfolio(select_path=current_path, preserve_scroll=True)

    def open_settings(self) -> None:
        dlg = SettingsDialog(self._config, parent=self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        self._config = dlg.result_config()
        self._persist_config()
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
            # Avoid stealing clicks on top-right window control buttons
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
                self.portfolio_panel.cached_summaries(),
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
            # Only mark external deactivation when focus actually left this Qt application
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

    def closeEvent(self, event: Any) -> None:  # noqa: N802 (Qt override)
        self._focus_timer.stop()
        self._refresh_hint_timer.stop()
        self.files_view.shutdown()
        self.scripts_env_view.shutdown()
        self._persist_config()
        self._persist_status_cache()
        self._runner.wait_for_done(2000)
        super().closeEvent(event)
