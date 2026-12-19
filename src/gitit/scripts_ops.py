"""Project script discovery across Python (uv), Node, and scripts/ folders."""

from __future__ import annotations

import json
import shlex
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from gitit.uv_ops import inspect_uv_project

_SCRIPT_FILE_RUNNERS: dict[str, tuple[str, ...]] = {
    ".py": ("python",),
    ".mjs": ("node",),
    ".js": ("node",),
    ".ps1": ("pwsh", "-File"),
    ".bat": ("cmd.exe", "/c"),
    ".cmd": ("cmd.exe", "/c"),
}


@dataclass(frozen=True)
class ProjectScript:
    """A single runnable project script with safe list-argument command."""

    name: str
    source: str  # e.g. "pyproject", "tool.gitit", "uv shortcut", "npm", "pnpm", "scripts/"
    command: tuple[str, ...]
    description: str = ""
    prefer_terminal: bool = False

    @property
    def command_display(self) -> str:
        return " ".join(self.command)


def _detect_node_runner(project_dir: Path) -> str:
    if (project_dir / "pnpm-lock.yaml").is_file():
        return "pnpm"
    if (project_dir / "yarn.lock").is_file():
        return "yarn"
    return "npm"


def _parse_custom_command(raw: Any, *, prefix_uv: bool = True) -> tuple[str, ...] | None:
    tokens: list[str]
    if isinstance(raw, list):
        tokens = [str(item).strip() for item in raw if str(item).strip()]
    elif isinstance(raw, str) and raw.strip():
        try:
            tokens = shlex.split(raw.strip(), posix=False)
        except ValueError:
            tokens = raw.strip().split()
    else:
        return None
    if not tokens:
        return None
    if prefix_uv and tokens[0].lower() not in ("uv", "npm", "pnpm", "yarn", "npx", "node"):
        return ("uv", "run", *tokens)
    return tuple(tokens)


def _discover_pyproject_scripts(project_dir: Path) -> list[ProjectScript]:
    pyproject = project_dir / "pyproject.toml"
    if not pyproject.is_file():
        return []
    try:
        data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        return []

    found: list[ProjectScript] = []
    seen_names: set[str] = set()

    # 1. User-defined [tool.gitit.scripts] aliases (highest priority)
    tool_sec = data.get("tool") if isinstance(data.get("tool"), dict) else {}
    gitit_sec = tool_sec.get("gitit") if isinstance(tool_sec.get("gitit"), dict) else {}
    custom_scripts = gitit_sec.get("scripts") if isinstance(gitit_sec.get("scripts"), dict) else {}
    for name, raw_cmd in custom_scripts.items():
        clean_name = str(name).strip()
        if not clean_name:
            continue
        cmd = _parse_custom_command(raw_cmd, prefix_uv=True)
        if cmd is None:
            continue
        seen_names.add(clean_name)
        found.append(
            ProjectScript(
                name=clean_name,
                source="tool.gitit",
                command=cmd,
                description="自訂 [tool.gitit.scripts]",
                prefer_terminal=clean_name.lower() in ("dev", "serve", "watch", "preview"),
            )
        )

    # 2. Standard [project.scripts] and [project.gui-scripts]
    project_sec = data.get("project") if isinstance(data.get("project"), dict) else {}
    for sec_key, label in (("scripts", "project.scripts"), ("gui-scripts", "gui-scripts")):
        sec = project_sec.get(sec_key)
        if not isinstance(sec, dict):
            continue
        for name, target in sec.items():
            clean_name = str(name).strip()
            if not clean_name or clean_name in seen_names:
                continue
            seen_names.add(clean_name)
            found.append(
                ProjectScript(
                    name=clean_name,
                    source=label,
                    command=("uv", "run", clean_name),
                    description=str(target),
                    prefer_terminal=(sec_key == "scripts"),
                )
            )

    # 3. Dev-tool shortcuts inferred from dependency-groups / packaging
    uv_info = inspect_uv_project(project_dir)
    all_deps = {d.lower() for d in (*uv_info.dependencies, *uv_info.dev_dependencies)}

    if "pytest" in all_deps and "test" not in seen_names:
        seen_names.add("test")
        found.append(
            ProjectScript(
                name="test",
                source="uv shortcut",
                command=("uv", "run", "pytest", "-v"),
                description="執行 pytest 測試套件",
            )
        )
    if "ruff" in all_deps:
        if "lint" not in seen_names:
            seen_names.add("lint")
            found.append(
                ProjectScript(
                    name="lint",
                    source="uv shortcut",
                    command=("uv", "run", "ruff", "check", "."),
                    description="執行 ruff 靜態檢查",
                )
            )
        if "format-check" not in seen_names:
            seen_names.add("format-check")
            found.append(
                ProjectScript(
                    name="format-check",
                    source="uv shortcut",
                    command=("uv", "run", "ruff", "format", "--check", "."),
                    description="檢查 ruff 程式碼格式",
                )
            )

    packaging_dir = project_dir / "packaging"
    if "pyinstaller" in all_deps and packaging_dir.is_dir():
        for spec_file in sorted(packaging_dir.glob("*.spec")):
            script_name = f"build:{spec_file.stem}"
            if script_name in seen_names:
                continue
            seen_names.add(script_name)
            found.append(
                ProjectScript(
                    name=script_name,
                    source="uv shortcut",
                    command=(
                        "uv",
                        "run",
                        "pyinstaller",
                        "--noconfirm",
                        f"packaging/{spec_file.name}",
                    ),
                    description=f"使用 PyInstaller 打包 {spec_file.name}",
                )
            )

    return found


def _discover_package_json_scripts(project_dir: Path) -> list[ProjectScript]:
    pkg_path = project_dir / "package.json"
    if not pkg_path.is_file():
        return []
    try:
        data = json.loads(pkg_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    if not isinstance(data, dict):
        return []

    raw_scripts = data.get("scripts")
    if not isinstance(raw_scripts, dict):
        return []

    runner = _detect_node_runner(project_dir)
    found: list[ProjectScript] = []
    for name, body in raw_scripts.items():
        clean_name = str(name).strip()
        if not clean_name:
            continue
        cmd = (runner, "run", clean_name) if runner != "yarn" else ("yarn", clean_name)
        lower = clean_name.lower()
        found.append(
            ProjectScript(
                name=clean_name,
                source=runner,
                command=cmd,
                description=str(body).strip(),
                prefer_terminal=any(k in lower for k in ("dev", "watch", "preview", "serve")),
            )
        )
    return found


def _discover_scripts_folder(project_dir: Path, *, is_uv_project: bool) -> list[ProjectScript]:
    scripts_dir = project_dir / "scripts"
    if not scripts_dir.is_dir():
        return []

    found: list[ProjectScript] = []
    try:
        entries = sorted(scripts_dir.iterdir(), key=lambda p: p.name.casefold())
    except OSError:
        return []

    for item in entries:
        if not item.is_file() or item.name.startswith("."):
            continue
        suffix = item.suffix.lower()
        runner_prefix = _SCRIPT_FILE_RUNNERS.get(suffix)
        if runner_prefix is None:
            continue
        rel_str = f"scripts/{item.name}"
        if suffix == ".py" and is_uv_project:
            cmd: tuple[str, ...] = ("uv", "run", "python", rel_str)
        else:
            cmd = (*runner_prefix, rel_str)
        found.append(
            ProjectScript(
                name=rel_str,
                source="scripts/",
                command=cmd,
                description=f"專案腳本檔 {item.name}",
            )
        )
    return found


def discover_project_scripts(project_dir: Path) -> list[ProjectScript]:
    """Discover runnable scripts from `pyproject.toml`, `package.json`, and `scripts/`."""
    if not project_dir.is_dir():
        return []

    scripts: list[ProjectScript] = []
    scripts.extend(_discover_pyproject_scripts(project_dir))
    scripts.extend(_discover_package_json_scripts(project_dir))
    scripts.extend(
        _discover_scripts_folder(
            project_dir,
            is_uv_project=(project_dir / "pyproject.toml").is_file(),
        )
    )
    return scripts
