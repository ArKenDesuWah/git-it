"""Project script discovery across Python (uv), Node, and scripts/ folders."""

from __future__ import annotations

import contextlib
import json
import shlex
import shutil
import tomllib
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from gitit.uv_ops import inspect_uv_project
from gitit.workspace import CustomScriptDef, get_workspace_config_path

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
    source: str  # e.g. "custom", "pyproject", "tool.gitit", "uv shortcut", "npm", "scripts/"
    command: tuple[str, ...]
    description: str = ""
    prefer_terminal: bool = False
    is_custom: bool = False
    custom_index: int | None = None
    source_file: Path | None = None
    label: str = ""

    @property
    def script_id(self) -> str:
        return f"{self.source}:{self.name}"

    @property
    def display_name(self) -> str:
        return self.label or self.name

    @property
    def command_display(self) -> str:
        return " ".join(self.command)


def parse_command_args(raw: str) -> tuple[str, ...]:
    """Safely split a user-entered command or extra-args string into list arguments."""
    clean = raw.strip()
    if not clean:
        return ()
    try:
        tokens = shlex.split(clean, posix=False)
    except ValueError:
        tokens = clean.split()
    result: list[str] = []
    for tok in tokens:
        if len(tok) >= 2 and tok[0] == tok[-1] and tok[0] in ('"', "'"):
            tok = tok[1:-1]
        if tok:
            result.append(tok)
    return tuple(result)


def append_extra_args(command: Sequence[str], extra_args: str) -> list[str]:
    """Append parsed extra CLI arguments to a base command safely (handling `npm run --`)."""
    base = [str(part) for part in command if str(part)]
    extras = list(parse_command_args(extra_args))
    if not extras:
        return base
    if (
        len(base) >= 2
        and base[0].lower() == "npm"
        and base[1].lower() == "run"
        and "--" not in base
        and extras[0] != "--"
    ):
        return [*base, "--", *extras]
    return [*base, *extras]


def _detect_node_runner(project_dir: Path) -> str:
    if (project_dir / "pnpm-lock.yaml").is_file():
        return "pnpm"
    if (project_dir / "yarn.lock").is_file():
        return "yarn"
    return "npm"


@dataclass(frozen=True)
class NodeProjectInfo:
    """Inspection summary for a Node / frontend project (`package.json`)."""

    is_node_project: bool
    runner: str = "npm"
    has_node_modules: bool = False
    has_lockfile: bool = False
    dependencies: tuple[str, ...] = ()
    dev_dependencies: tuple[str, ...] = ()


def inspect_node_project(project_dir: Path) -> NodeProjectInfo:
    """Inspect `package.json`, lockfile runner, `node_modules`, and declared dependencies."""
    pkg_path = project_dir / "package.json"
    if not pkg_path.is_file():
        return NodeProjectInfo(is_node_project=False)

    runner = _detect_node_runner(project_dir)
    lockfile_name = (
        "pnpm-lock.yaml"
        if runner == "pnpm"
        else "yarn.lock"
        if runner == "yarn"
        else "package-lock.json"
    )
    has_lockfile = (project_dir / lockfile_name).is_file()
    has_node_modules = (project_dir / "node_modules").is_dir()

    deps: tuple[str, ...] = ()
    dev_deps: tuple[str, ...] = ()
    try:
        data = json.loads(pkg_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        data = None
    if isinstance(data, dict):
        raw_deps = data.get("dependencies")
        if isinstance(raw_deps, dict):
            deps = tuple(sorted(str(k) for k in raw_deps))
        raw_dev = data.get("devDependencies")
        if isinstance(raw_dev, dict):
            dev_deps = tuple(sorted(str(k) for k in raw_dev))

    return NodeProjectInfo(
        is_node_project=True,
        runner=runner,
        has_node_modules=has_node_modules,
        has_lockfile=has_lockfile,
        dependencies=deps,
        dev_dependencies=dev_deps,
    )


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
                source_file=pyproject,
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
                    source_file=pyproject,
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
                source_file=pyproject,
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
                    source_file=pyproject,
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
                    source_file=pyproject,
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
                    source_file=spec_file,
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
                source_file=pkg_path,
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
                source_file=item,
            )
        )
    return found


_IGNORED_EXE_PREFIXES: tuple[str, ...] = (
    "unins",
    "setup",
    "vc_redist",
    "python",
    "pip",
    "uv",
    "node",
    "crashpad",
)


def _is_ignored_exe(exe_path: Path) -> bool:
    stem = exe_path.stem.lower()
    if any(stem.startswith(prefix) for prefix in _IGNORED_EXE_PREFIXES):
        return True
    return "helper" in stem


def _discover_executables(project_dir: Path) -> list[ProjectScript]:
    """Discover standalone/built `.exe` binaries in project root and `dist/` folders."""
    candidates: list[Path] = []
    search_dirs: list[Path] = [project_dir]
    dist_dir = project_dir / "dist"
    if dist_dir.is_dir():
        search_dirs.append(dist_dir)
        with contextlib.suppress(OSError):
            search_dirs.extend(
                sub
                for sub in sorted(dist_dir.iterdir(), key=lambda p: p.name.casefold())
                if (
                    sub.is_dir()
                    and not sub.name.startswith((".", "_"))
                    and sub.name.lower() != "_internal"
                )
            )

    for folder in search_dirs:
        try:
            entries = sorted(folder.iterdir(), key=lambda p: p.name.casefold())
        except OSError:
            continue
        for item in entries:
            if (
                not item.is_file()
                or item.name.startswith(".")
                or item.suffix.lower() != ".exe"
                or _is_ignored_exe(item)
            ):
                continue
            candidates.append(item)

    found: list[ProjectScript] = []
    seen_rel: set[str] = set()
    for exe_path in candidates:
        try:
            rel_posix = exe_path.relative_to(project_dir).as_posix()
        except ValueError:
            continue
        if rel_posix in seen_rel:
            continue
        seen_rel.add(rel_posix)
        found.append(
            ProjectScript(
                name=rel_posix,
                source="exe",
                command=(rel_posix,),
                description=f"執行檔 {rel_posix}",
                prefer_terminal=False,
                source_file=exe_path,
            )
        )
    return found


def resolve_project_executable(
    project_dir: Path,
    raw_exe: str,
    *,
    search_path: str | None = None,
    which: Callable[..., str | None] = shutil.which,
) -> str:
    """Resolve absolute, project-relative (`.exe`), or PATH executable safely."""
    clean = raw_exe.strip()
    if not clean:
        return raw_exe
    direct = Path(clean)
    if direct.is_absolute():
        return str(direct) if direct.is_file() else raw_exe
    rel = project_dir / clean
    if rel.is_file():
        try:
            return str(rel.resolve())
        except OSError:
            return str(rel)
    if which is shutil.which:
        found = which(clean, path=search_path) or which(clean)
    else:
        found = which(clean)
    return found or raw_exe


def discover_project_scripts(
    project_dir: Path,
    *,
    custom_scripts: Sequence[CustomScriptDef] = (),
    script_order: Sequence[str] = (),
    script_labels: Mapping[str, str] | None = None,
    script_prefer_terminal: Mapping[str, bool] | None = None,
    config_path: Path | None = None,
) -> list[ProjectScript]:
    """Discover runnable scripts from custom overrides, pyproject.toml, package.json & scripts/."""
    if not project_dir.is_dir():
        return []

    resolved_cfg = config_path if config_path is not None else get_workspace_config_path()
    scripts: list[ProjectScript] = []
    for idx, custom in enumerate(custom_scripts):
        if not custom.name.strip() or not custom.command:
            continue
        scripts.append(
            ProjectScript(
                name=custom.name.strip(),
                source="custom",
                command=tuple(custom.command),
                description="gitit 本機自訂指令（存於 workspace.json，不修改專案檔案）",
                prefer_terminal=custom.prefer_terminal,
                is_custom=True,
                custom_index=idx,
                source_file=resolved_cfg,
            )
        )
    scripts.extend(_discover_pyproject_scripts(project_dir))
    scripts.extend(_discover_package_json_scripts(project_dir))
    scripts.extend(
        _discover_scripts_folder(
            project_dir,
            is_uv_project=(project_dir / "pyproject.toml").is_file(),
        )
    )
    scripts.extend(_discover_executables(project_dir))
    if script_order:
        rank = {sid: idx for idx, sid in enumerate(script_order)}
        scripts = [
            script
            for _, script in sorted(
                enumerate(scripts),
                key=lambda pair: (
                    0 if pair[1].script_id in rank else 1,
                    rank.get(pair[1].script_id, 10_000),
                    pair[0],
                ),
            )
        ]
    if script_labels:
        relabeled: list[ProjectScript] = []
        for script in scripts:
            raw_lbl = script_labels.get(script.script_id)
            clean_lbl = str(raw_lbl).strip() if isinstance(raw_lbl, str) else ""
            if clean_lbl and clean_lbl != script.name:
                relabeled.append(replace(script, label=clean_lbl))
            else:
                relabeled.append(script)
        scripts = relabeled
    if script_prefer_terminal:
        scripts = [
            replace(script, prefer_terminal=bool(script_prefer_terminal[script.script_id]))
            if script.script_id in script_prefer_terminal
            else script
            for script in scripts
        ]
    return scripts


_NON_APP_SCRIPT_NAMES = frozenset(
    {"test", "tests", "lint", "format", "format-check", "typecheck", "check", "release", "publish"}
)


def _is_utility_name(name: str) -> bool:
    lowered = name.strip().lower()
    if lowered in _NON_APP_SCRIPT_NAMES:
        return True
    return any(
        lowered.startswith(prefix)
        for prefix in ("build:", "test:", "lint:", "release:", "push", "deploy")
    )


def pick_default_launch_script(scripts: Sequence[ProjectScript]) -> ProjectScript | None:
    """Pick a sensible default app/dev script when no explicit LAUNCH binding exists."""
    if not scripts:
        return None

    # 1. Prefer explicit app entrypoints and primary dev/start scripts
    for script in scripts:
        if script.source in ("project.scripts", "gui-scripts"):
            return script
        lower_name = script.name.strip().lower()
        if script.source == "custom" and not _is_utility_name(lower_name):
            return script
        if script.source in ("npm", "pnpm", "yarn") and (
            lower_name in ("dev", "start", "preview", "serve") or lower_name.startswith("dev:")
        ):
            return script

    # 2. Avoid raw scripts/ folder helpers and utility tasks as fallback
    for script in scripts:
        if script.source != "scripts/" and not _is_utility_name(script.name):
            return script

    return scripts[0]
