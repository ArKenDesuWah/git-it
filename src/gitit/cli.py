"""CLI entrypoint and argument parser for gitit."""

from __future__ import annotations

import argparse
from collections.abc import Sequence

from gitit import __version__
from gitit.config import load_config
from gitit.git_ops import GitClient, GitCommandError
from gitit.github_api import GitHubClient
from gitit.ui import QuestionaryUI
from gitit.workflows import run_config_workflow, run_smart_workflow


def build_parser() -> argparse.ArgumentParser:
    """Construct the top-level CLI parser with subcommand extensibility."""
    parser = argparse.ArgumentParser(
        prog="gitit",
        description="互動式 Git 提交輔助工具，整合 Conventional Commits 與 Gitmoji。",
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
        help="檢視目前設定狀態或建立 ~/.config/gitit/.env 範本",
    )
    config_parser.add_argument(
        "--init",
        action="store_true",
        help="直接建立全域設定檔範本（若已存在則不覆蓋）",
    )

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run the gitit CLI and return a POSIX exit code."""
    parser = build_parser()
    args = parser.parse_args(argv)

    ui = QuestionaryUI()
    config = load_config()

    try:
        if args.command == "config":
            return run_config_workflow(ui=ui, config=config, init_only=bool(args.init))

        git = GitClient()
        github = GitHubClient()
        return run_smart_workflow(ui=ui, git=git, github=github, config=config)
    except KeyboardInterrupt:
        ui.info("\n👋 已中斷操作。")
        return 0
    except GitCommandError as exc:
        ui.error(f"❌ 執行失敗：{exc.message}")
        return 1
