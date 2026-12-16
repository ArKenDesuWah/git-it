"""Configuration and credential loading for gitit."""

from __future__ import annotations

import os
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from dotenv import dotenv_values

ENV_TEMPLATE = (
    "# gitit GitHub 認證設定檔\n"
    "# GitHub Personal Access Token 需具備 repo 權限（供私有倉庫 Clone 與一鍵 Publish 使用）\n"
    "GITHUB_USERNAME=your_username_here\n"
    "GITHUB_TOKEN=your_token_here\n"
)

PREFS_TEMPLATE = """# gitit 個人專案初始化偏好設定（不會加入專案 Git）
# 調整後，透過 `gitit` 建立新專案時會自動以此設定作為預選值。

[python]
# 預設使用的 CPython 版本（需要相容舊套件時可在初始化當下改選）
version = "3.13"
# 專案結構："src" 建立 src/<package>/ 並移除根目錄 main.py；"flat" 保留根目錄 main.py
layout = "src"
# 建構後端（目前支援 hatchling）
build_backend = "hatchling"
# 建立 Python 專案時預設勾選的額外資料夾（可選：tests, docs, scripts）
extra_dirs = ["tests", "docs"]
create_venv = true
create_readme = true
initial_commit = true

[web]
# Zero-build 靜態網頁預設勾選的額外資料夾（可選：assets, styles, scripts）
extra_dirs = []
create_readme = true
initial_commit = true

[react]
# 預設使用 JavaScript/JSX（設為 true 則預設 TypeScript）
typescript = false
initial_commit = true

[git]
# 通用空白 Git 專案預設勾選的額外資料夾（可選：docs, scripts, tests）
extra_dirs = []
create_readme = true
initial_commit = true
"""

_PLACEHOLDER_VALUES = frozenset({"your_username_here", "your_token_here"})


def get_global_config_path(home: Path | None = None) -> Path:
    """Return the canonical global `.env` path (`~/.config/gitit/.env`)."""
    base_home = home if home is not None else Path.home()
    return base_home / ".config" / "gitit" / ".env"


def get_global_prefs_path(home: Path | None = None) -> Path:
    """Return the canonical global `config.toml` path (`~/.config/gitit/config.toml`)."""
    base_home = home if home is not None else Path.home()
    return base_home / ".config" / "gitit" / "config.toml"


def mask_secret(value: str | None) -> str:
    """Return a display-safe masked representation of a secret or token."""
    if not value:
        return "未設定"
    if len(value) <= 4:
        return "****"
    return f"{value[:4]}****"


def _clean_value(raw: str | None) -> str | None:
    if raw is None:
        return None
    cleaned = raw.strip()
    if not cleaned or cleaned in _PLACEHOLDER_VALUES:
        return None
    return cleaned


def _safe_is_file(path: Path) -> bool:
    try:
        return path.is_file()
    except OSError:
        return False


def _safe_exists(path: Path) -> bool:
    try:
        return path.exists()
    except OSError:
        return False


@dataclass(frozen=True)
class ConfigSnapshot:
    """Resolved gitit configuration without mutating process environment."""

    username: str | None
    token: str | None
    global_config_path: Path
    loaded_from: tuple[Path, ...]
    legacy_env_path: Path | None = None

    @property
    def has_github_username(self) -> bool:
        return self.username is not None

    @property
    def has_github_token(self) -> bool:
        return self.token is not None


def load_config(
    *,
    cwd: Path | None = None,
    home: Path | None = None,
    environ: Mapping[str, str] | None = None,
) -> ConfigSnapshot:
    """Load config in priority order: process env > local .env > global .env > legacy ~/.env."""
    base_cwd = cwd if cwd is not None else Path.cwd()
    base_home = home if home is not None else Path.home()
    env_map = environ if environ is not None else os.environ

    local_env = base_cwd / ".env"
    global_env = get_global_config_path(base_home)
    legacy_env = base_home / ".env"

    merged: dict[str, str | None] = {
        "GITHUB_USERNAME": _clean_value(env_map.get("GITHUB_USERNAME")),
        "GITHUB_TOKEN": _clean_value(env_map.get("GITHUB_TOKEN")),
    }
    loaded_from: list[Path] = []
    used_legacy_path: Path | None = None

    candidate_files: list[tuple[Path, bool]] = [
        (local_env, False),
        (global_env, False),
    ]
    if not _safe_exists(global_env) and legacy_env != local_env:
        candidate_files.append((legacy_env, True))

    for file_path, is_legacy in candidate_files:
        if not _safe_is_file(file_path):
            continue
        try:
            parsed = dotenv_values(file_path, encoding="utf-8")
        except OSError:
            continue
        loaded_from.append(file_path)
        contributed = False
        for key in ("GITHUB_USERNAME", "GITHUB_TOKEN"):
            if merged[key] is None:
                val = _clean_value(parsed.get(key))
                if val is not None:
                    merged[key] = val
                    contributed = True
        if is_legacy and contributed:
            used_legacy_path = file_path

    return ConfigSnapshot(
        username=merged["GITHUB_USERNAME"],
        token=merged["GITHUB_TOKEN"],
        global_config_path=global_env,
        loaded_from=tuple(loaded_from),
        legacy_env_path=used_legacy_path,
    )


def write_env_template(
    config_path: Path | None = None,
    *,
    home: Path | None = None,
    overwrite: bool = False,
) -> tuple[Path, bool]:
    """Create the `.env` template at `~/.config/gitit/.env` (or given path).

    Returns `(path, created)` where `created` is False if the file already existed
    and `overwrite` was False.
    """
    target = config_path if config_path is not None else get_global_config_path(home)
    if target.exists() and not overwrite:
        return target, False

    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(ENV_TEMPLATE, encoding="utf-8")
    return target, True


@dataclass(frozen=True)
class InitPreferences:
    """User-configurable default preferences for project initialization."""

    python_version: str = "3.13"
    python_layout: str = "src"
    python_build_backend: str = "hatchling"
    python_extra_dirs: tuple[str, ...] = ("tests", "docs")
    python_create_venv: bool = True
    python_create_readme: bool = True
    python_initial_commit: bool = True

    web_extra_dirs: tuple[str, ...] = ()
    web_create_readme: bool = True
    web_initial_commit: bool = True

    react_typescript: bool = False
    react_initial_commit: bool = True

    git_extra_dirs: tuple[str, ...] = ()
    git_create_readme: bool = True
    git_initial_commit: bool = True


def _as_str_tuple(raw: Any, fallback: tuple[str, ...]) -> tuple[str, ...]:
    if isinstance(raw, list):
        return tuple(str(item).strip() for item in raw if str(item).strip())
    return fallback


def _as_bool(raw: Any, fallback: bool) -> bool:
    return raw if isinstance(raw, bool) else fallback


def _as_str(raw: Any, fallback: str) -> str:
    if isinstance(raw, str) and raw.strip():
        return raw.strip()
    return fallback


def load_init_preferences(
    *,
    home: Path | None = None,
) -> tuple[InitPreferences, Path | None]:
    """Load user init preferences from `~/.config/gitit/config.toml` with safe defaults."""
    prefs_path = get_global_prefs_path(home)
    if not _safe_is_file(prefs_path):
        return InitPreferences(), None

    try:
        data = tomllib.loads(prefs_path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        return InitPreferences(), None

    defaults = InitPreferences()
    py = data.get("python") if isinstance(data.get("python"), dict) else {}
    web = data.get("web") if isinstance(data.get("web"), dict) else {}
    react = data.get("react") if isinstance(data.get("react"), dict) else {}
    git_sec = data.get("git") if isinstance(data.get("git"), dict) else {}

    layout = _as_str(py.get("layout"), defaults.python_layout)
    if layout not in ("src", "flat"):
        layout = defaults.python_layout

    prefs = InitPreferences(
        python_version=_as_str(py.get("version"), defaults.python_version),
        python_layout=layout,
        python_build_backend=_as_str(py.get("build_backend"), defaults.python_build_backend),
        python_extra_dirs=_as_str_tuple(py.get("extra_dirs"), defaults.python_extra_dirs),
        python_create_venv=_as_bool(py.get("create_venv"), defaults.python_create_venv),
        python_create_readme=_as_bool(py.get("create_readme"), defaults.python_create_readme),
        python_initial_commit=_as_bool(py.get("initial_commit"), defaults.python_initial_commit),
        web_extra_dirs=_as_str_tuple(web.get("extra_dirs"), defaults.web_extra_dirs),
        web_create_readme=_as_bool(web.get("create_readme"), defaults.web_create_readme),
        web_initial_commit=_as_bool(web.get("initial_commit"), defaults.web_initial_commit),
        react_typescript=_as_bool(react.get("typescript"), defaults.react_typescript),
        react_initial_commit=_as_bool(react.get("initial_commit"), defaults.react_initial_commit),
        git_extra_dirs=_as_str_tuple(git_sec.get("extra_dirs"), defaults.git_extra_dirs),
        git_create_readme=_as_bool(git_sec.get("create_readme"), defaults.git_create_readme),
        git_initial_commit=_as_bool(git_sec.get("initial_commit"), defaults.git_initial_commit),
    )
    return prefs, prefs_path


def write_prefs_template(
    config_path: Path | None = None,
    *,
    home: Path | None = None,
    overwrite: bool = False,
) -> tuple[Path, bool]:
    """Create the personal `config.toml` template at `~/.config/gitit/config.toml`."""
    target = config_path if config_path is not None else get_global_prefs_path(home)
    if _safe_exists(target) and not overwrite:
        return target, False

    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(PREFS_TEMPLATE, encoding="utf-8")
    return target, True
