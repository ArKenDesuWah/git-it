"""Desktop application entrypoint (`gitit app` / `gitit-app`)."""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import MutableMapping, Sequence
from pathlib import Path
from typing import Any

from gitit.desktop.self_test import run_self_test


def add_desktop_arguments(parser: argparse.ArgumentParser) -> None:
    """Attach canonical desktop launch options to an argparse parser."""
    parser.add_argument(
        "--project",
        type=Path,
        default=None,
        help="啟動並直接開啟指定專案目錄",
    )
    parser.add_argument(
        "--theme-pack",
        type=Path,
        default=None,
        help="啟動時套用指定本機 Theme Pack 目錄（含 theme.json）",
    )
    parser.add_argument(
        "--tray",
        action="store_true",
        help="以系統匣常駐模式啟動（背景待命，不立即彈出主視窗）",
    )
    parser.add_argument(
        "--self-test",
        nargs="?",
        const="",
        default=None,
        metavar="REPORT_FILE",
        help="執行無副作用桌面環境自檢並立即退出（不開啟視窗、不碰 IPC）",
    )


def build_desktop_parser() -> argparse.ArgumentParser:
    """Build argument parser for standalone `gitit-app` launches."""
    parser = argparse.ArgumentParser(
        prog="gitit app",
        description="啟動 gitit Master Dev Manager 桌面視窗。",
    )
    add_desktop_arguments(parser)
    return parser


def _build_handoff_commands(
    *,
    project: Path | None,
    theme_pack: Path | None,
) -> list[dict[str, Any]]:
    commands: list[dict[str, Any]] = []
    if theme_pack is not None:
        commands.append({"command": "apply_theme", "pack_path": str(theme_pack.expanduser())})
    if project is not None:
        commands.append({"command": "open_project", "path": str(project.expanduser())})
    if not commands:
        commands.append({"command": "focus"})
    return commands


def _configure_desktop_multimedia_logging(
    env: MutableMapping[str, str] | None = None,
    *,
    apply_ffmpeg_level: bool = True,
) -> bool:
    """Silence benign Qt Multimedia FFmpeg startup and encoder-probe logs by default.

    Respects `QT_FFMPEG_DEBUG` when explicitly enabled and preserves existing
    `QT_LOGGING_RULES` entries.
    """
    target_env = os.environ if env is None else env
    debug_flag = target_env.get("QT_FFMPEG_DEBUG", "").strip().lower()
    if debug_flag and debug_flag not in ("0", "false", "no", "off"):
        return False

    existing = target_env.get("QT_LOGGING_RULES", "").strip()
    if "qt.multimedia.ffmpeg" not in existing.lower():
        rule = "qt.multimedia.ffmpeg*=false"
        target_env["QT_LOGGING_RULES"] = f"{existing};{rule}" if existing else rule

    if apply_ffmpeg_level:
        from gitit.platform.app_identity import set_bundled_ffmpeg_log_level

        set_bundled_ffmpeg_log_level()
    return True


def run_desktop_options(
    *,
    project: Path | None = None,
    theme_pack: Path | None = None,
    self_test: str | None = None,
    start_in_tray: bool = False,
) -> int:
    """Execute desktop app directly from already-parsed CLI options."""
    if self_test is not None:
        report = Path(self_test) if self_test else None
        return run_self_test(report)

    _configure_desktop_multimedia_logging()

    from PySide6.QtWidgets import QApplication

    from gitit.desktop.app_icon import build_app_icon
    from gitit.desktop.main_window import DevManagerWindow
    from gitit.platform.app_identity import set_app_user_model_id
    from gitit.platform.single_instance import SingleInstanceServer

    set_app_user_model_id()

    app = QApplication.instance()
    owns_app = app is None
    if app is None:
        app = QApplication(sys.argv[:1])
    app.setApplicationName("gitit Dev Manager")
    app.setWindowIcon(build_app_icon())

    ipc = SingleInstanceServer()
    if ipc.try_notify_existing(_build_handoff_commands(project=project, theme_pack=theme_pack)):
        return 0

    ipc.listen()
    window = DevManagerWindow(
        initial_project=project,
        initial_theme_pack=theme_pack,
        start_in_tray=start_in_tray,
    )
    # Register synchronous handler so rejected commands return `err:rejected\n` instead of `ok\n`
    ipc.set_handler(window.handle_ipc_command)
    if not (start_in_tray and window.is_tray_mode_active):
        window.show()

    try:
        return int(app.exec()) if owns_app else 0
    finally:
        ipc.close()


def run_desktop_app(argv: Sequence[str] | None = None) -> int:
    """Parse desktop flags and launch DevManagerWindow."""
    parser = build_desktop_parser()
    args = parser.parse_args(list(argv) if argv is not None else [])
    return run_desktop_options(
        project=args.project,
        theme_pack=args.theme_pack,
        self_test=args.self_test,
        start_in_tray=bool(args.tray),
    )


def main_gui() -> None:
    """Console-less GUI script entrypoint (`gitit-app`)."""
    raise SystemExit(run_desktop_app(sys.argv[1:]))
