"""CLI entrypoint and argument parser for gitit."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from gitit import __version__
from gitit.config import load_config
from gitit.git_ops import GitClient, GitCommandError
from gitit.github_api import GitHubClient
from gitit.platform.launcher import open_in_terminal, run_command_in_terminal
from gitit.projects_cli import run_projects_workflow
from gitit.routines_cli import run_routine_cli
from gitit.ui import QuestionaryUI
from gitit.workflows import (
    run_config_workflow,
    run_create_project_workflow,
    run_log_workflow,
    run_smart_workflow,
)


def _positive_int(raw: str) -> int:
    try:
        value = int(raw)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("必須為正整數。") from exc
    if value <= 0:
        raise argparse.ArgumentTypeError("必須為大於 0 的正整數。")
    return value


def build_parser() -> argparse.ArgumentParser:
    """Construct the top-level CLI parser with subcommand extensibility."""
    parser = argparse.ArgumentParser(
        prog="gitit",
        description="互動式開發工作流工具，整合多類型專案初始化、Git/GitHub 與 Python (uv) 管理。",
    )
    parser.add_argument(
        "-V",
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )

    subparsers = parser.add_subparsers(dest="command", metavar="<command>")

    config_parser = subparsers.add_parser(
        "config",
        help="檢視目前設定與偏好狀態，或建立 ~/.config/gitit/ 範本",
    )
    config_parser.add_argument(
        "--init",
        action="store_true",
        help="直接建立全域認證與初始化偏好範本（若已存在則不覆蓋）",
    )

    subparsers.add_parser(
        "init",
        help="互動式建立全新專案（Python / 靜態網頁 / React+Vite / Git）",
    )

    log_parser = subparsers.add_parser(
        "log",
        help="互動式查看 Git Commit 歷史紀錄與差異",
    )
    log_parser.add_argument(
        "-n",
        "--limit",
        type=_positive_int,
        default=20,
        help="最多顯示的 Commit 筆數（預設：20）",
    )
    log_parser.add_argument(
        "--all",
        action="store_true",
        help="包含所有分支與標籤的 Commit 紀錄",
    )
    log_parser.add_argument(
        "--type",
        dest="commit_type",
        help="依 Conventional Commit 類型篩選（例如 feat、fix、refactor）",
    )
    log_parser.add_argument(
        "--search",
        help="依 Commit 訊息關鍵字篩選（不分大小寫）",
    )
    log_parser.add_argument(
        "--plain",
        action="store_true",
        help="以純文字列表輸出，不進入互動選單",
    )

    app_parser = subparsers.add_parser(
        "app",
        help="啟動 Master Dev Manager 桌面應用程式（需安裝 PySide6）",
    )
    app_parser.add_argument(
        "--project",
        type=Path,
        default=None,
        help="啟動後直接定位到指定專案資料夾",
    )
    app_parser.add_argument(
        "--theme-pack",
        type=Path,
        default=None,
        help="套用指定本機 Theme Pack 目錄（含 theme.json）",
    )
    app_parser.add_argument(
        "--tray",
        action="store_true",
        help="以系統匣常駐模式啟動（背景待命，不立即彈出主視窗）",
    )
    app_parser.add_argument(
        "--self-test",
        nargs="?",
        const="",
        default=None,
        metavar="REPORT_FILE",
        help="執行無副作用桌面環境自檢並退出",
    )

    routine_parser = subparsers.add_parser(
        "routine",
        help="Application Dock 批次管理：列出、檢查存活狀態 (Alive)、批次同步或啟動 Routine",
    )
    routine_sub = routine_parser.add_subparsers(dest="routine_action", metavar="<action>")
    r_list = routine_sub.add_parser("list", help="列出所有已設定的 Routine")
    r_list.add_argument("--json", action="store_true", help="輸出 JSON 格式供外部工具解析")

    r_status = routine_sub.add_parser("status", help="檢查專案或 Routine 執行中狀態 (Check Alive)")
    r_status.add_argument("name", nargs="?", default=None, help="Routine ID 或名稱（選填）")
    r_status.add_argument("--json", action="store_true", help="輸出 JSON 格式")

    r_sync = routine_sub.add_parser("sync", help="批次安全同步／檢查 Routine 專案清單")
    r_sync.add_argument("name", help="Routine ID 或名稱")
    r_sync.add_argument(
        "--open-conflicts",
        action="store_true",
        help="針對有未提交變更、未推送或衝突的專案自動開啟終端機",
    )
    r_sync.add_argument("--json", action="store_true", help="輸出 JSON 格式")

    r_run = routine_sub.add_parser("run", help="執行 Routine（批次同步＋防重複啟動專案程式）")
    r_run.add_argument("name", help="Routine ID 或名稱")
    r_run.add_argument("--no-sync", action="store_true", help="略過 Git 同步，僅執行啟動檢查")
    r_run.add_argument(
        "--open-conflicts",
        action="store_true",
        help="針對有未提交變更、未推送或衝突的專案自動開啟終端機",
    )
    r_run.add_argument("--json", action="store_true", help="輸出 JSON 格式")

    open_parser = subparsers.add_parser(
        "open",
        help="快速搜尋並開啟專案資料夾、CMD / PowerShell / Windows Terminal 或切換 gitit 工作流",
    )
    open_parser.add_argument(
        "query",
        nargs="?",
        default=None,
        help="專案名稱關鍵字或資料夾路徑（選填；省略時進入互動選單）",
    )
    action_group = open_parser.add_mutually_exclusive_group()
    action_group.add_argument(
        "--folder",
        action="store_const",
        const="folder",
        dest="open_action",
        help="直接以檔案管理員開啟專案資料夾",
    )
    action_group.add_argument(
        "--cmd",
        action="store_const",
        const="cmd",
        dest="open_action",
        help="直接在專案目錄開啟獨立 CMD (cmd.exe) 視窗",
    )
    action_group.add_argument(
        "--pwsh",
        action="store_const",
        const="pwsh",
        dest="open_action",
        help="直接在專案目錄開啟 PowerShell (pwsh)",
    )
    action_group.add_argument(
        "--wt",
        action="store_const",
        const="wt",
        dest="open_action",
        help="直接在專案目錄開啟 Windows Terminal (wt)",
    )
    action_group.add_argument(
        "--terminal",
        action="store_const",
        const="terminal",
        dest="open_action",
        help="直接在專案目錄開啟預設終端機 Profile",
    )
    action_group.add_argument(
        "--editor",
        action="store_const",
        const="editor",
        dest="open_action",
        help="直接以預設編輯器 (VS Code) 開啟專案",
    )
    action_group.add_argument(
        "--app",
        action="store_const",
        const="app",
        dest="open_action",
        help="在 gitit-app 桌面視窗開啟該專案",
    )
    action_group.add_argument(
        "--git",
        action="store_const",
        const="git",
        dest="open_action",
        help="直接以該專案目錄進入 gitit 互動工作流",
    )

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run the gitit CLI and return a POSIX exit code."""
    parser = build_parser()
    args = parser.parse_args(argv)

    ui = QuestionaryUI()

    try:
        if args.command == "app":
            try:
                from gitit.desktop.entry import run_desktop_options

                return run_desktop_options(
                    project=args.project,
                    theme_pack=args.theme_pack,
                    self_test=args.self_test,
                    start_in_tray=bool(args.tray),
                )
            except ModuleNotFoundError as exc:
                if exc.name and exc.name.startswith("PySide6"):
                    ui.error(
                        "尚未安裝桌面版依賴 PySide6。請執行 `uv sync --extra app` 或 "
                        "`uv pip install 'gitit[app]'` 後再啟動 `gitit app`。"
                    )
                    return 1
                raise

        if args.command == "routine":
            action = args.routine_action or "list"
            return run_routine_cli(
                action,
                name=getattr(args, "name", None),
                as_json=bool(getattr(args, "json", False)),
                no_sync=bool(getattr(args, "no_sync", False)),
                open_conflicts=bool(getattr(args, "open_conflicts", False)),
                open_terminal_cb=lambda p: open_in_terminal(p),
                run_terminal_cb=lambda p, cmd: (
                    (res := run_command_in_terminal(p, cmd)).ok,
                    res.error,
                ),
            )

        if args.command == "open":
            github = GitHubClient()
            return run_projects_workflow(
                ui,
                query=args.query,
                action=args.open_action,
                enter_project_workflow=lambda target: run_smart_workflow(
                    ui=ui,
                    git=GitClient(cwd=target),
                    github=github,
                    config=load_config(cwd=target),
                ),
                back_label="👋 離開",
            )

        if args.command == "config":
            return run_config_workflow(ui=ui, config=load_config(), init_only=bool(args.init))

        git = GitClient()
        if args.command == "init":
            return run_create_project_workflow(ui=ui, git=git)

        if args.command == "log":
            is_interactive_tty = sys.stdin.isatty() and sys.stdout.isatty()
            use_plain = bool(args.plain) or not is_interactive_tty
            return run_log_workflow(
                ui=ui,
                git=git,
                limit=args.limit,
                all_branches=bool(args.all),
                commit_type=args.commit_type,
                search=args.search,
                plain=use_plain,
            )

        github = GitHubClient()
        return run_smart_workflow(ui=ui, git=git, github=github, config=load_config())
    except KeyboardInterrupt:
        ui.info("\n👋 已中斷操作。")
        return 0
    except GitCommandError as exc:
        ui.error(f"❌ 執行失敗：{exc.message}")
        return 1
