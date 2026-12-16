"""Multi-type project scaffolding for gitit (Python/uv, Zero-build Web, React+Vite, Git)."""

from __future__ import annotations

import keyword
import re
import subprocess
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from gitit.git_ops import GitCommandError, subprocess_no_window_kwargs

_INVALID_PROJECT_NAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_NON_IDENT_CHARS = re.compile(r"[^a-z0-9_]+")

PYTHON_EXTRA_DIR_OPTIONS: tuple[tuple[str, str], ...] = (
    ("tests", "tests/   （自動化測試目錄）"),
    ("docs", "docs/    （架構與設計文件目錄）"),
    ("scripts", "scripts/ （開發輔助腳本目錄）"),
)

WEB_EXTRA_DIR_OPTIONS: tuple[tuple[str, str], ...] = (
    ("assets", "assets/  （圖片與靜態資源）"),
    ("styles", "styles/  （樣式表）"),
    ("scripts", "scripts/ （前端腳本）"),
)

GIT_EXTRA_DIR_OPTIONS: tuple[tuple[str, str], ...] = (
    ("docs", "docs/    （文件目錄）"),
    ("scripts", "scripts/ （腳本目錄）"),
    ("tests", "tests/   （測試目錄）"),
)

_PYTHON_GITIGNORE = (
    "__pycache__/\n"
    "*.py[oc]\n"
    "build/\n"
    "dist/\n"
    "*.egg-info/\n"
    ".venv/\n"
    ".pytest_cache/\n"
    ".ruff_cache/\n"
    ".env\n"
    "HANDOFF.md\n"
)

_BASIC_GITIGNORE = ".DS_Store\nThumbs.db\n.env\nHANDOFF.md\n"
_REACT_GITIGNORE = "node_modules/\ndist/\n.DS_Store\n.env\n.env.local\nHANDOFF.md\n"


def validate_project_name(raw: str) -> str | None:
    """Validate a new project directory name."""
    name = raw.strip()
    if not name:
        return "請輸入專案名稱。"
    if name in (".", "..") or _INVALID_PROJECT_NAME.search(name):
        return "專案名稱不可包含路徑分隔符號或非法字元。"
    return None


def derive_package_name(project_name: str) -> str:
    """Convert a project name into a valid lowercase Python package identifier."""
    cleaned = _NON_IDENT_CHARS.sub("_", project_name.strip().lower()).strip("_")
    if not cleaned:
        cleaned = "app"
    if cleaned[0].isdigit() or keyword.iskeyword(cleaned):
        cleaned = f"pkg_{cleaned}"
    return cleaned


def validate_package_name(raw: str) -> str | None:
    """Validate that a Python package directory name is a safe lowercase identifier."""
    name = raw.strip()
    if not name:
        return "請輸入 Python 套件名稱。"
    if name != name.lower():
        return "Python 套件名稱請使用全小寫（例如 my_app）。"
    if not name.isidentifier() or keyword.iskeyword(name):
        return "必須為合法的 Python 識別字（小寫英數字與底線，不可為保留字）。"
    return None


def configure_pyproject_toml(
    raw_toml: str,
    *,
    package_name: str,
    cli_command: str | None = None,
    layout: str = "src",
    build_backend: str = "hatchling",
) -> str:
    """Append standard uv / scripts / hatchling sections if not already present."""
    sections = [raw_toml.rstrip()]

    if cli_command and "[project.scripts]" not in raw_toml:
        sections.append(f'[project.scripts]\n{cli_command} = "{package_name}.cli:main"')

    if layout == "src" and "[tool.uv]" not in raw_toml:
        sections.append("[tool.uv]\npackage = true")

    if layout == "src" and build_backend == "hatchling" and "[build-system]" not in raw_toml:
        sections.append(
            '[build-system]\nrequires = ["hatchling"]\nbuild-backend = "hatchling.build"\n\n'
            f'[tool.hatch.build.targets.wheel]\npackages = ["src/{package_name}"]'
        )

    return "\n\n".join(s for s in sections if s) + "\n"


@dataclass(frozen=True)
class PythonInitOptions:
    project_name: str
    package_name: str
    python_version: str = "3.13"
    layout: str = "src"
    cli_command: str | None = None
    extra_dirs: tuple[str, ...] = ("tests", "docs")
    create_readme: bool = True
    create_venv: bool = True
    initial_commit: bool = True


@dataclass(frozen=True)
class WebInitOptions:
    project_name: str
    extra_dirs: tuple[str, ...] = ()
    create_readme: bool = True
    initial_commit: bool = True


@dataclass(frozen=True)
class ReactInitOptions:
    project_name: str
    typescript: bool = False
    initial_commit: bool = True


@dataclass(frozen=True)
class GitInitOptions:
    project_name: str
    extra_dirs: tuple[str, ...] = ()
    create_readme: bool = True
    initial_commit: bool = True


@dataclass(frozen=True)
class ScaffoldResult:
    target_dir: Path
    initial_commit_created: bool
    initial_commit_warning: str | None = None


class ProjectScaffolder:
    """Creates minimal, stack-appropriate project skeletons cleanly and safely."""

    def __init__(self, *, runner: Callable[..., Any] = subprocess.run) -> None:
        self._runner = runner

    def _run(
        self,
        cmd: Sequence[str],
        *,
        cwd: Path | None = None,
        check: bool = True,
    ) -> subprocess.CompletedProcess[str]:
        result = self._runner(
            list(cmd),
            cwd=cwd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            **subprocess_no_window_kwargs(),
        )
        if check and result.returncode != 0:
            detail = (result.stderr or result.stdout or "未知錯誤").strip()
            raise GitCommandError(
                detail,
                cmd=cmd,
                returncode=result.returncode,
                stdout=result.stdout,
                stderr=result.stderr,
            )
        return result

    def _ensure_new_dir(self, target_dir: Path) -> None:
        if target_dir.exists():
            raise FileExistsError(f"目標路徑已存在：{target_dir}")

    def _create_extra_dirs(self, target_dir: Path, extra_dirs: Sequence[str]) -> None:
        for rel in extra_dirs:
            cleaned = rel.strip().strip("/\\")
            if not cleaned or ".." in cleaned:
                continue
            folder = target_dir / cleaned
            folder.mkdir(parents=True, exist_ok=True)
            if not any(folder.iterdir()):
                (folder / ".gitkeep").write_text("", encoding="utf-8")

    def _ensure_readme(self, target_dir: Path, project_name: str, body: str = "") -> None:
        readme = target_dir / "README.md"
        if not readme.exists() or not readme.read_text(encoding="utf-8").strip():
            content = f"# {project_name}\n"
            if body:
                content += f"\n{body.strip()}\n"
            readme.write_text(content, encoding="utf-8")

    def _ensure_gitignore(self, target_dir: Path, default_content: str) -> None:
        gitignore = target_dir / ".gitignore"
        if not gitignore.exists():
            gitignore.write_text(default_content, encoding="utf-8")

    def _ensure_git_and_initial_commit(
        self,
        target_dir: Path,
        *,
        initial_commit: bool,
    ) -> ScaffoldResult:
        if not (target_dir / ".git").exists():
            self._run(["git", "init"], cwd=target_dir)

        if not initial_commit:
            return ScaffoldResult(target_dir=target_dir, initial_commit_created=False)

        self._run(["git", "add", "."], cwd=target_dir)
        commit_res = self._run(
            ["git", "commit", "-m", "🎉 init(project): initialize project baseline"],
            cwd=target_dir,
            check=False,
        )
        if commit_res.returncode == 0:
            return ScaffoldResult(target_dir=target_dir, initial_commit_created=True)

        detail = (commit_res.stderr or commit_res.stdout or "無法建立初始 Commit").strip()
        return ScaffoldResult(
            target_dir=target_dir,
            initial_commit_created=False,
            initial_commit_warning=detail,
        )

    def scaffold_python(self, target_dir: Path, options: PythonInitOptions) -> ScaffoldResult:
        """Create a Python project powered by `uv` without forcing a root `main.py`."""
        self._ensure_new_dir(target_dir)

        self._run(
            ["uv", "init", "--no-workspace", "--python", options.python_version, str(target_dir)]
        )
        (target_dir / ".python-version").write_text(f"{options.python_version}\n", encoding="utf-8")

        if options.layout == "src":
            for default_entry in ("main.py", "hello.py"):
                entry_path = target_dir / default_entry
                if entry_path.exists():
                    entry_path.unlink()

            pkg_dir = target_dir / "src" / options.package_name
            pkg_dir.mkdir(parents=True, exist_ok=True)
            (pkg_dir / "__init__.py").write_text(
                f'"""{options.project_name} package."""\n',
                encoding="utf-8",
            )
            if options.cli_command:
                (pkg_dir / "cli.py").write_text(
                    '"""CLI entrypoint."""\n\n\n'
                    "def main() -> int:\n"
                    f'    print("Hello from {options.project_name}!")\n'
                    "    return 0\n",
                    encoding="utf-8",
                )

            pyproject_path = target_dir / "pyproject.toml"
            if pyproject_path.is_file():
                raw = pyproject_path.read_text(encoding="utf-8")
                updated = configure_pyproject_toml(
                    raw,
                    package_name=options.package_name,
                    cli_command=options.cli_command,
                    layout=options.layout,
                )
                pyproject_path.write_text(updated, encoding="utf-8")

        if options.create_readme:
            self._ensure_readme(
                target_dir,
                options.project_name,
                body="Python project managed with `uv`.",
            )
        self._ensure_gitignore(target_dir, _PYTHON_GITIGNORE)
        self._create_extra_dirs(target_dir, options.extra_dirs)

        if options.create_venv:
            self._run(["uv", "venv", "--python", options.python_version], cwd=target_dir)

        return self._ensure_git_and_initial_commit(
            target_dir,
            initial_commit=options.initial_commit,
        )

    def scaffold_web(self, target_dir: Path, options: WebInitOptions) -> ScaffoldResult:
        """Create a zero-build static web project (HTML/CSS/JS)."""
        self._ensure_new_dir(target_dir)
        target_dir.mkdir(parents=True, exist_ok=True)

        index_html = (
            "<!DOCTYPE html>\n"
            '<html lang="zh-Hant">\n'
            "<head>\n"
            '  <meta charset="UTF-8" />\n'
            '  <meta name="viewport" content="width=device-width, initial-scale=1.0" />\n'
            f"  <title>{options.project_name}</title>\n"
            "</head>\n"
            "<body>\n"
            f"  <h1>{options.project_name}</h1>\n"
            "</body>\n"
            "</html>\n"
        )
        (target_dir / "index.html").write_text(index_html, encoding="utf-8")
        if options.create_readme:
            self._ensure_readme(
                target_dir,
                options.project_name,
                body="Zero-build static web project. Open `index.html` directly in a browser.",
            )
        self._ensure_gitignore(target_dir, _BASIC_GITIGNORE)
        self._create_extra_dirs(target_dir, options.extra_dirs)

        return self._ensure_git_and_initial_commit(
            target_dir,
            initial_commit=options.initial_commit,
        )

    def scaffold_react(self, target_dir: Path, options: ReactInitOptions) -> ScaffoldResult:
        """Create a React + Vite project using `npm create vite@latest`."""
        self._ensure_new_dir(target_dir)
        template = "react-ts" if options.typescript else "react"
        self._run(
            ["npm", "create", "vite@latest", target_dir.name, "--", "--template", template],
            cwd=target_dir.parent,
        )
        self._ensure_readme(
            target_dir,
            options.project_name,
            body="React + Vite project.\n\n```bash\nnpm install\nnpm run dev\n```",
        )
        self._ensure_gitignore(target_dir, _REACT_GITIGNORE)
        return self._ensure_git_and_initial_commit(
            target_dir,
            initial_commit=options.initial_commit,
        )

    def scaffold_git(self, target_dir: Path, options: GitInitOptions) -> ScaffoldResult:
        """Create a clean general-purpose Git repository."""
        self._ensure_new_dir(target_dir)
        target_dir.mkdir(parents=True, exist_ok=True)
        if options.create_readme:
            self._ensure_readme(target_dir, options.project_name)
        self._ensure_gitignore(target_dir, _BASIC_GITIGNORE)
        self._create_extra_dirs(target_dir, options.extra_dirs)
        return self._ensure_git_and_initial_commit(
            target_dir,
            initial_commit=options.initial_commit,
        )
