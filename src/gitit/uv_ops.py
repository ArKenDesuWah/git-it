"""uv environment and dependency management operations for gitit."""

from __future__ import annotations

import os
import re
import subprocess
import tomllib
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from gitit.git_ops import GitCommandError, subprocess_no_window_kwargs

_REQ_NAME_RE = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)")


def _extract_dep_name(spec: str) -> str | None:
    match = _REQ_NAME_RE.match(spec)
    return match.group(1) if match else None


@dataclass(frozen=True)
class InstalledUvTool:
    """Structured entry parsed from `uv tool list` output."""

    name: str
    version: str
    executables: tuple[str, ...] = ()


def parse_uv_tool_list(raw: str) -> list[InstalledUvTool]:
    """Parse `uv tool list` text output into structured tool records."""
    tools: list[InstalledUvTool] = []
    current_name: str | None = None
    current_ver: str = ""
    current_exes: list[str] = []

    def _flush() -> None:
        if current_name is not None:
            tools.append(
                InstalledUvTool(
                    name=current_name,
                    version=current_ver,
                    executables=tuple(current_exes),
                )
            )

    for line in raw.splitlines():
        stripped = line.strip()
        if not stripped or stripped.lower().startswith("no tools installed"):
            continue
        if stripped.startswith("- "):
            exe = stripped[2:].strip()
            if exe:
                current_exes.append(exe)
            continue
        _flush()
        parts = stripped.split(maxsplit=1)
        current_name = parts[0]
        current_ver = parts[1].strip() if len(parts) > 1 else ""
        current_exes = []

    _flush()
    return tools


@dataclass(frozen=True)
class UvProjectInfo:
    """Detected Python/uv project metadata from `pyproject.toml`."""

    is_uv_project: bool
    project_name: str | None = None
    has_scripts: bool = False
    has_venv: bool = False
    dependencies: tuple[str, ...] = ()
    dev_dependencies: tuple[str, ...] = ()


def inspect_uv_project(cwd: Path) -> UvProjectInfo:
    """Inspect a directory for a valid `pyproject.toml`, scripts, `.venv`, and dependencies."""
    pyproject = cwd / "pyproject.toml"
    try:
        if not pyproject.is_file():
            return UvProjectInfo(is_uv_project=False)
        data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        return UvProjectInfo(is_uv_project=False)

    project = data.get("project") if isinstance(data.get("project"), dict) else {}
    dep_groups = (
        data.get("dependency-groups") if isinstance(data.get("dependency-groups"), dict) else {}
    )
    scripts = project.get("scripts") if isinstance(project.get("scripts"), dict) else {}

    raw_deps = project.get("dependencies") if isinstance(project.get("dependencies"), list) else []
    raw_dev = dep_groups.get("dev") if isinstance(dep_groups.get("dev"), list) else []

    deps = tuple(
        name for item in raw_deps if isinstance(item, str) and (name := _extract_dep_name(item))
    )
    dev_deps = tuple(
        name for item in raw_dev if isinstance(item, str) and (name := _extract_dep_name(item))
    )

    project_name = project.get("name") if isinstance(project.get("name"), str) else None
    has_venv = (cwd / ".venv").is_dir()

    return UvProjectInfo(
        is_uv_project=True,
        project_name=project_name,
        has_scripts=bool(scripts),
        has_venv=has_venv,
        dependencies=deps,
        dev_dependencies=dev_deps,
    )


def _is_path_within(candidate: Path, root: Path) -> bool:
    try:
        candidate.resolve().relative_to(root.resolve())
        return True
    except (OSError, ValueError):
        return False


def build_clean_project_env(
    target_dir: Path | None = None,
    *,
    base_env: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """Strip foreign `VIRTUAL_ENV` (e.g. gitit's own `.venv`) when spawning child processes.

    Prevents `uv` from emitting `VIRTUAL_ENV=... does not match the project environment path`
    and keeps target-project terminals/scripts isolated from gitit's runtime environment.
    """
    source = os.environ if base_env is None else base_env
    env = dict(source)

    venv_key = next((k for k in env if k.upper() == "VIRTUAL_ENV"), None)
    if venv_key is None:
        return env

    venv_raw = env.get(venv_key, "").strip()
    if not venv_raw:
        env.pop(venv_key, None)
        return env

    venv_path = Path(venv_raw)
    if target_dir is not None and _is_path_within(venv_path, target_dir):
        return env

    # Remove foreign virtualenv markers
    for key in list(env):
        if key.upper() in ("VIRTUAL_ENV", "PYTHONHOME", "__PYVENV_LAUNCHER__"):
            env.pop(key, None)

    # Also strip `<foreign_venv>/Scripts` and `<foreign_venv>/bin` from PATH
    path_key = next((k for k in env if k.upper() == "PATH"), None)
    if path_key is not None and env[path_key]:
        strip_targets = {
            os.path.normcase(str(venv_path / "Scripts")),
            os.path.normcase(str(venv_path / "bin")),
        }
        try:
            resolved_venv = venv_path.resolve()
            strip_targets.add(os.path.normcase(str(resolved_venv / "Scripts")))
            strip_targets.add(os.path.normcase(str(resolved_venv / "bin")))
        except OSError:
            pass
        kept = [
            seg
            for seg in env[path_key].split(os.pathsep)
            if os.path.normcase(seg.rstrip("\\/")) not in strip_targets
        ]
        env[path_key] = os.pathsep.join(kept)

    return env


class UvClient:
    """Encapsulates `uv` CLI commands for a Python project working directory."""

    def __init__(
        self,
        cwd: Path | None = None,
        *,
        runner: Callable[..., Any] = subprocess.run,
    ) -> None:
        self.cwd = cwd if cwd is not None else Path.cwd()
        self._runner = runner

    def _run(self, cmd: Sequence[str]) -> str:
        try:
            result = self._runner(
                list(cmd),
                cwd=self.cwd,
                env=build_clean_project_env(self.cwd),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                **subprocess_no_window_kwargs(),
            )
        except FileNotFoundError as exc:
            raise GitCommandError("系統找不到 `uv` 指令，請先安裝 uv。") from exc

        if result.returncode != 0:
            detail = (result.stderr or result.stdout or "uv 執行失敗").strip()
            raise GitCommandError(
                detail,
                cmd=cmd,
                returncode=result.returncode,
                stdout=result.stdout,
                stderr=result.stderr,
            )
        return (result.stdout or result.stderr or "").strip()

    def add(self, packages: Sequence[str], *, dev: bool = False) -> str:
        cmd = ["uv", "add"]
        if dev:
            cmd.append("--dev")
        cmd.extend(packages)
        return self._run(cmd)

    def remove(self, packages: Sequence[str], *, dev: bool = False) -> str:
        cmd = ["uv", "remove"]
        if dev:
            cmd.append("--dev")
        cmd.extend(packages)
        return self._run(cmd)

    def sync(self, *, dev: bool = True) -> str:
        cmd = ["uv", "sync"]
        if dev:
            cmd.append("--dev")
        return self._run(cmd)

    def venv(self, *, clear: bool = False) -> str:
        cmd = ["uv", "venv"]
        if clear:
            cmd.append("--clear")
        return self._run(cmd)

    def tool_install_editable(self) -> str:
        return self._run(["uv", "tool", "install", "--editable", ".", "--force"])

    def tool_list(self) -> str:
        return self._run(["uv", "tool", "list"])

    def tool_upgrade(self, name: str) -> str:
        return self._run(["uv", "tool", "upgrade", name])

    def tool_upgrade_all(self) -> str:
        return self._run(["uv", "tool", "upgrade", "--all"])

    def tool_uninstall(self, name: str) -> str:
        return self._run(["uv", "tool", "uninstall", name])
