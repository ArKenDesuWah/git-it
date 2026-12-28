"""Side-effect-free `--self-test` verification for packaged or installed desktop builds."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class SelfTestCheck:
    """Result of a single side-effect-free self-test assertion."""

    name: str
    ok: bool
    detail: str


def run_self_test_checks() -> list[SelfTestCheck]:
    """Verify core imports, themes, QSS compilation, and PySide6 without touching OS state."""
    checks: list[SelfTestCheck] = []

    try:
        from gitit import commit_rules, config, git_ops, theme, workspace

        assert len(commit_rules.COMMIT_TYPES) == 17
        assert config.get_global_config_path().name == ".env"
        assert workspace.WORKSPACE_SCHEMA_VERSION == 1
        assert git_ops.GitClient is not None
        assert len(theme.BUILTIN_THEMES) >= 2
        checks.append(SelfTestCheck("core_imports", True, "All pure-Python core modules ready"))
    except Exception as exc:
        checks.append(SelfTestCheck("core_imports", False, str(exc)))

    try:
        from gitit.theme import BUILTIN_THEMES, compile_qss

        for theme_id, tokens in BUILTIN_THEMES.items():
            qss = compile_qss(tokens)
            if not qss.strip() or tokens.bg_canvas not in qss:
                raise RuntimeError(f"QSS compilation failed for {theme_id}")
        checks.append(
            SelfTestCheck(
                "theme_qss",
                True,
                f"Compiled QSS for {len(BUILTIN_THEMES)} built-in themes",
            )
        )
    except Exception as exc:
        checks.append(SelfTestCheck("theme_qss", False, str(exc)))

    try:
        from gitit.desktop.app_icon import get_app_icon_ico_path

        ico_path = get_app_icon_ico_path()
        data = ico_path.read_bytes() if ico_path.is_file() else b""
        if len(data) < 22 or data[:4] != b"\x00\x00\x01\x00":
            raise RuntimeError(f"Invalid or missing bundled icon asset: {ico_path}")
        checks.append(
            SelfTestCheck(
                "app_icon_asset",
                True,
                f"Bundled multi-size ICO ready ({ico_path.name}, {len(data)} bytes)",
            )
        )
    except Exception as exc:
        checks.append(SelfTestCheck("app_icon_asset", False, str(exc)))

    try:
        from PySide6 import QtCore, QtNetwork, QtWidgets

        checks.append(
            SelfTestCheck(
                "pyside6_runtime",
                True,
                f"PySide6 Qt {QtCore.qVersion()} (Widgets/Network available)",
            )
        )
        _ = (QtWidgets.QApplication, QtNetwork.QLocalServer)
    except Exception as exc:
        checks.append(SelfTestCheck("pyside6_runtime", False, str(exc)))

    return checks


def run_self_test(report_path: Path | None = None) -> int:
    """Execute `--self-test`, optionally writing a report file; returns 0 on all pass."""
    checks = run_self_test_checks()
    all_ok = all(item.ok for item in checks)
    lines = [
        f"gitit desktop self-test: {'PASS' if all_ok else 'FAIL'}",
        *[f"[{'OK' if c.ok else 'FAIL'}] {c.name}: {c.detail}" for c in checks],
    ]
    report = "\n".join(lines) + "\n"

    if report_path is not None:
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(report, encoding="utf-8")
    else:
        print(report, end="")

    return 0 if all_ok else 1
