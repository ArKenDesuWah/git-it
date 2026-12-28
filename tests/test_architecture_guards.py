"""Architecture guardrails enforcing Zero-Qt purity across pure-Python core modules."""

from __future__ import annotations

import ast
from pathlib import Path

FORBIDDEN_CORE_IMPORTS = frozenset({"PySide6", "ctypes", "winreg"})
SRC_ROOT = Path(__file__).resolve().parent.parent / "src" / "gitit"

CORE_MODULES = (
    "commit_rules.py",
    "config.py",
    "git_ops.py",
    "github_api.py",
    "project_init.py",
    "uv_ops.py",
    "workspace.py",
    "project_icons.py",
    "theme.py",
    "scripts_ops.py",
    "routines_ops.py",
    "routines_cli.py",
    "file_browser.py",
    "projects_cli.py",
    "workflows.py",
    "ui.py",
    "cli.py",
    "main.py",
)


def _imported_roots(file_path: Path) -> set[str]:
    tree = ast.parse(file_path.read_text(encoding="utf-8"), filename=str(file_path))
    roots: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                roots.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom) and node.module:
            roots.add(node.module.split(".")[0])
    return roots


def test_pure_core_and_cli_modules_never_import_qt_or_win32_apis() -> None:
    violations: list[str] = []
    for filename in CORE_MODULES:
        module_path = SRC_ROOT / filename
        assert module_path.is_file(), f"Expected module missing: {module_path}"
        bad = _imported_roots(module_path) & FORBIDDEN_CORE_IMPORTS
        if bad:
            violations.append(f"{filename}: {sorted(bad)}")

    assert not violations, f"Forbidden imports in pure core/CLI modules: {violations}"
