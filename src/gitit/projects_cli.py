"""CLI multi-project picker, Quick Open (`gitit open`), and workspace root management."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Sequence
from dataclasses import replace
from pathlib import Path

from gitit.git_ops import GitClient, RepoSummary
from gitit.platform.launcher import (
    LaunchResult,
    open_in_editor,
    open_in_explorer,
    open_in_terminal,
)
from gitit.ui import Choice, Prompter
from gitit.workspace import (
    ProjectEntry,
    ProjectOverride,
    RootScanMode,
    TerminalProfile,
    ToolsConfig,
    WorkspaceConfig,
    WorkspaceRoot,
    discover_workspace,
    find_matching_projects,
    load_workspace_config,
    normalize_project_key,
    record_recent_project,
    save_workspace_config,
)

TERMINAL_LABELS: dict[TerminalProfile, str] = {
    TerminalProfile.WT: "Windows Terminal (wt)",
    TerminalProfile.CMD: "CMD (cmd.exe)",
    TerminalProfile.PWSH: "PowerShell (pwsh)",
}


def _format_project_choice(entry: ProjectEntry, recent_keys: set[str]) -> str:
    prefix = "📌 " if entry.pinned else ("🕒 " if entry.key in recent_keys else "   ")
    stack = f" ({', '.join(entry.stack_tags)})" if entry.stack_tags else ""
    return f"{prefix}{entry.name}  [{entry.category}]{stack}"


def _format_git_summary(entry: ProjectEntry, summary: RepoSummary) -> str:
    if not summary.is_repo:
        return f"📍 {entry.name} [{entry.category}]｜非 Git 倉庫｜{entry.path}"
    branch = summary.branch or ("(0 commits)" if not summary.has_commits else "detached HEAD")
    dirty = f"異動 {summary.changed_count} 檔" if summary.changed_count > 0 else "工作區乾淨"
    parts = [f"{entry.name} [{entry.category}]", f"分支：{branch}", dirty]
    if summary.upstream:
        parts.append(f"↑{summary.ahead} ↓{summary.behind}")
    elif summary.has_commits and not summary.has_remote:
        parts.append("尚未綁定 origin")
    return f"📍 {'｜'.join(parts)}"


def _add_root_interactive(
    ui: Prompter,
    config: WorkspaceConfig,
    workspace_path: Path | None,
) -> WorkspaceConfig:
    default_projects = Path.home() / "projects"
    default_hint = str(default_projects) if default_projects.is_dir() else str(Path.cwd())
    raw_path = ui.text("請輸入要掃描的專案根目錄路徑：", default=default_hint)
    if not raw_path or not raw_path.strip():
        return config
    root_dir = Path(raw_path.strip()).expanduser()
    if not root_dir.is_dir():
        ui.error(f"資料夾不存在：{root_dir}")
        return config

    mode_val = ui.select(
        "請選擇該根目錄的資料夾結構模式",
        [
            Choice("categorized（兩層：<root>/<category>/<project>）", RootScanMode.CATEGORIZED),
            Choice("flat（單層：<root>/<project>）", RootScanMode.FLAT),
            Choice("recursive（遞迴掃描，遇專案特徵即停）", RootScanMode.RECURSIVE),
        ],
        default=RootScanMode.CATEGORIZED,
    )
    if mode_val is None:
        return config
    mode = mode_val if isinstance(mode_val, RootScanMode) else RootScanMode.CATEGORIZED
    new_root = WorkspaceRoot(
        id=f"root-{uuid.uuid4().hex[:8]}",
        path=str(root_dir),
        mode=mode,
        max_depth=3 if mode == RootScanMode.RECURSIVE else 2,
    )
    updated = replace(config, roots=(*config.roots, new_root))
    save_workspace_config(updated, workspace_path)
    ui.success(f"✨ 已新增工作區根目錄：{root_dir} ({mode.value})")
    return updated


def _manage_workspace_menu(
    ui: Prompter,
    config: WorkspaceConfig,
    workspace_path: Path | None,
) -> WorkspaceConfig:
    current = config
    while True:
        term_label = TERMINAL_LABELS.get(current.tools.default_terminal, "wt")
        choice = ui.select(
            f"工作區與終端機設定（目前 {len(current.roots)} 個根目錄｜預設終端機：{term_label}）",
            [
                Choice("➕ 新增工作區根目錄", "add_root"),
                Choice("💻 切換預設終端機 Profile (WT / CMD / PowerShell)", "default_term"),
                Choice("↩️ 返回專案清單", "back"),
            ],
            default="back",
        )
        if choice == "add_root":
            current = _add_root_interactive(ui, current, workspace_path)
        elif choice == "default_term":
            picked = ui.select(
                "選擇一鍵開啟的預設終端機",
                [
                    Choice("🪟 Windows Terminal (wt)", TerminalProfile.WT),
                    Choice("⬛ CMD (cmd.exe)", TerminalProfile.CMD),
                    Choice("🔷 PowerShell (pwsh)", TerminalProfile.PWSH),
                ],
                default=current.tools.default_terminal,
            )
            if isinstance(picked, TerminalProfile):
                current = replace(current, tools=replace(current.tools, default_terminal=picked))
                save_workspace_config(current, workspace_path)
                ui.success(f"✅ 預設終端機已切換為：{TERMINAL_LABELS[picked]}")
        else:
            return current


def _execute_project_action(
    ui: Prompter,
    entry: ProjectEntry,
    action: str,
    config: WorkspaceConfig,
    workspace_path: Path | None,
    *,
    enter_project_workflow: Callable[[Path], int] | None,
    open_desktop_app: Callable[[Path], int] | None,
    editor_opener: Callable[[Path, ToolsConfig], LaunchResult],
    terminal_opener: Callable[..., LaunchResult],
    explorer_opener: Callable[[Path], LaunchResult],
) -> tuple[int, WorkspaceConfig]:
    updated = record_recent_project(config, entry.path)
    save_workspace_config(updated, workspace_path)

    if action == "folder":
        res = explorer_opener(entry.path)
        if res.ok:
            ui.success(f"📂 已開啟資料夾：{entry.path}")
            return 0, updated
        ui.error(res.error or "開啟資料夾失敗。")
        return 1, updated

    if action in ("terminal", "cmd", "pwsh", "wt"):
        profile = None if action == "terminal" else TerminalProfile(action)
        res = terminal_opener(entry.path, updated.tools, profile=profile)
        used = profile or updated.tools.default_terminal
        if res.ok:
            ui.success(f"💻 已在 {entry.name} 開啟 {TERMINAL_LABELS[used]}。")
            return 0, updated
        ui.error(res.error or "開啟終端機失敗。")
        return 1, updated

    if action == "editor":
        res = editor_opener(entry.path, updated.tools)
        if res.ok:
            ui.success(f"📝 已在編輯器開啟：{entry.path}")
            return 0, updated
        ui.error(res.error or "開啟編輯器失敗。")
        return 1, updated

    if action == "git":
        if enter_project_workflow is None:
            ui.error("目前無法直接切入 gitit 互動工作流。")
            return 1, updated
        ui.info(f"🐙 切換工作目錄至：{entry.path}")
        return enter_project_workflow(entry.path), updated

    if action == "app":
        if open_desktop_app is not None:
            return open_desktop_app(entry.path), updated
        try:
            from gitit.desktop.entry import run_desktop_options

            return run_desktop_options(project=entry.path), updated
        except ModuleNotFoundError as exc:
            if exc.name and exc.name.startswith("PySide6"):
                ui.error(
                    "尚未安裝桌面版依賴 PySide6。"
                    "請執行 `uv sync --extra app` 後再啟動 `gitit app`。"
                )
                return 1, updated
            raise

    ui.error(f"不支援的動作：{action}")
    return 1, updated


def _run_selected_project_menu(
    ui: Prompter,
    entry: ProjectEntry,
    config: WorkspaceConfig,
    workspace_path: Path | None,
    *,
    enter_project_workflow: Callable[[Path], int] | None,
    open_desktop_app: Callable[[Path], int] | None,
    git_factory: Callable[[Path], GitClient],
    editor_opener: Callable[[Path, ToolsConfig], LaunchResult],
    terminal_opener: Callable[..., LaunchResult],
    explorer_opener: Callable[[Path], LaunchResult],
) -> tuple[str, WorkspaceConfig]:
    """Show live Git summary + action menu for a chosen project; returns ('back'|'exit', cfg)."""
    current = config
    pinned = entry.pinned

    while True:
        summary = git_factory(entry.path).get_repo_summary()
        ui.info(_format_git_summary(entry, summary))

        default_term = current.tools.default_terminal
        choices: list[Choice] = [
            Choice("📂 開啟資料夾 (Explorer)", "folder"),
            Choice(f"💻 開啟預設終端機 ({TERMINAL_LABELS[default_term]})", "terminal"),
        ]
        if default_term != TerminalProfile.CMD:
            choices.append(Choice("⬛ 開啟 CMD (cmd.exe)", "cmd"))
        if default_term != TerminalProfile.PWSH:
            choices.append(Choice("🔷 開啟 PowerShell (pwsh)", "pwsh"))
        if default_term != TerminalProfile.WT:
            choices.append(Choice("🪟 開啟 Windows Terminal (wt)", "wt"))

        choices.extend(
            [
                Choice("📝 在編輯器開啟 (VS Code)", "editor"),
                Choice("🐙 進入此專案的 gitit 工作流", "git"),
                Choice("🖥️ 在 gitit-app 桌面視窗開啟", "app"),
                Choice("📌 取消置頂" if pinned else "📌 置頂此專案", "toggle_pin"),
                Choice("↩️ 返回專案清單", "back"),
            ]
        )

        picked = ui.select(f"專案動作：{entry.name}", choices, default="folder")
        if picked in (None, "back"):
            return "back", current

        if picked == "toggle_pin":
            pinned = not pinned
            overrides = dict(current.project_overrides)
            existing = overrides.get(entry.key, ProjectOverride())
            overrides[entry.key] = replace(existing, pinned=pinned)
            current = replace(current, project_overrides=overrides)
            save_workspace_config(current, workspace_path)
            ui.success(f"{'📌 已置頂' if pinned else '已取消置頂'}：{entry.name}")
            continue

        code, current = _execute_project_action(
            ui,
            entry,
            str(picked),
            current,
            workspace_path,
            enter_project_workflow=enter_project_workflow,
            open_desktop_app=open_desktop_app,
            editor_opener=editor_opener,
            terminal_opener=terminal_opener,
            explorer_opener=explorer_opener,
        )
        if picked in ("git", "app") or code == 0:
            return "back", current


def _pick_from_projects(
    ui: Prompter,
    projects: Sequence[ProjectEntry],
    recent_keys: set[str],
    *,
    allow_filter: bool,
    allow_manage: bool,
    back_label: str,
) -> ProjectEntry | str | None:
    choices: list[Choice] = []
    if allow_filter and len(projects) > 6:
        choices.append(Choice("🔍 關鍵字篩選專案…", "__filter__"))
    choices.extend(
        Choice(_format_project_choice(entry, recent_keys), entry.key) for entry in projects
    )
    if allow_manage:
        choices.append(Choice("⚙️ 管理工作區根目錄與預設終端機", "__manage__"))
    choices.append(Choice(back_label, "__back__"))

    selected = ui.select("請選擇專案", choices, default=choices[0].value)
    if selected in (None, "__back__"):
        return None
    if selected in ("__filter__", "__manage__"):
        return str(selected)
    return next((p for p in projects if p.key == selected), None)


def run_projects_workflow(
    ui: Prompter,
    *,
    query: str | None = None,
    action: str | None = None,
    workspace_path: Path | None = None,
    enter_project_workflow: Callable[[Path], int] | None = None,
    open_desktop_app: Callable[[Path], int] | None = None,
    git_factory: Callable[[Path], GitClient] = GitClient,
    editor_opener: Callable[[Path, ToolsConfig], LaunchResult] = open_in_editor,
    terminal_opener: Callable[..., LaunchResult] = open_in_terminal,
    explorer_opener: Callable[[Path], LaunchResult] = open_in_explorer,
    back_label: str = "👋 離開",
) -> int:
    """Shared CLI multi-project finder & quick launcher backed by `workspace.json`."""
    config, warn = load_workspace_config(workspace_path)
    if warn:
        ui.warning(f"⚠️ {warn}")

    # Direct filesystem directory fast path (works even before any root is configured)
    if query and action:
        direct_dir = Path(query).expanduser()
        if direct_dir.is_dir():
            direct_entry = ProjectEntry(
                path=direct_dir.resolve(),
                name=direct_dir.name,
                category="Direct",
                detected_category="Direct",
                stack_tags=(),
            )
            code, _ = _execute_project_action(
                ui,
                direct_entry,
                action,
                config,
                workspace_path,
                enter_project_workflow=enter_project_workflow,
                open_desktop_app=open_desktop_app,
                editor_opener=editor_opener,
                terminal_opener=terminal_opener,
                explorer_opener=explorer_opener,
            )
            return code

    if not config.roots and not config.manual_projects:
        if query and action:
            ui.warning(
                "尚未設定工作區根目錄，請先執行 `gitit open` 新增根目錄或傳入完整資料夾路徑。"
            )
            return 1
        ui.info("ℹ️ 尚未設定任何專案根目錄，現在先新增第一個工作區資料夾。")
        config = _add_root_interactive(ui, config, workspace_path)
        if not config.roots and not config.manual_projects:
            return 0

    active_query = query.strip() if query else ""

    while True:
        scan = discover_workspace(config)
        if scan.warnings:
            for item in scan.warnings:
                ui.warning(f"⚠️ {item}")

        matches = find_matching_projects(scan.projects, active_query)
        if active_query and not matches:
            ui.warning(f"找不到符合 '{active_query}' 的專案。")
            if query:
                return 1
            active_query = ""
            continue

        # Fast zero-prompt execution when query matches uniquely and action flag was given
        if query and action and len(matches) == 1:
            code, _ = _execute_project_action(
                ui,
                matches[0],
                action,
                config,
                workspace_path,
                enter_project_workflow=enter_project_workflow,
                open_desktop_app=open_desktop_app,
                editor_opener=editor_opener,
                terminal_opener=terminal_opener,
                explorer_opener=explorer_opener,
            )
            return code

        # Unique query without action flag jumps straight to project action menu
        if query and not action and len(matches) == 1:
            _state, config = _run_selected_project_menu(
                ui,
                matches[0],
                config,
                workspace_path,
                enter_project_workflow=enter_project_workflow,
                open_desktop_app=open_desktop_app,
                git_factory=git_factory,
                editor_opener=editor_opener,
                terminal_opener=terminal_opener,
                explorer_opener=explorer_opener,
            )
            return 0

        recent_keys = {normalize_project_key(p) for p in config.ui_state.recent_projects}
        picked = _pick_from_projects(
            ui,
            matches,
            recent_keys,
            allow_filter=not bool(query),
            allow_manage=not bool(query),
            back_label=back_label,
        )
        if picked is None:
            return 0
        if picked == "__filter__":
            typed = ui.text(
                "輸入專案名稱、分類或路徑關鍵字（留空顯示全部）：", default=active_query
            )
            active_query = (typed or "").strip()
            continue
        if picked == "__manage__":
            config = _manage_workspace_menu(ui, config, workspace_path)
            continue

        assert isinstance(picked, ProjectEntry)
        if action:
            code, config = _execute_project_action(
                ui,
                picked,
                action,
                config,
                workspace_path,
                enter_project_workflow=enter_project_workflow,
                open_desktop_app=open_desktop_app,
                editor_opener=editor_opener,
                terminal_opener=terminal_opener,
                explorer_opener=explorer_opener,
            )
            return code

        _state, config = _run_selected_project_menu(
            ui,
            picked,
            config,
            workspace_path,
            enter_project_workflow=enter_project_workflow,
            open_desktop_app=open_desktop_app,
            git_factory=git_factory,
            editor_opener=editor_opener,
            terminal_opener=terminal_opener,
            explorer_opener=explorer_opener,
        )
        if query:
            return 0
