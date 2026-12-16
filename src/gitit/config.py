"""Configuration and credential loading for gitit."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from dotenv import dotenv_values

ENV_TEMPLATE = (
    "# gitit 設定檔\n"
    "# GitHub Personal Access Token 需具備 repo 權限（供私有倉庫 Clone 與一鍵 Publish 使用）\n"
    "GITHUB_USERNAME=your_username_here\n"
    "GITHUB_TOKEN=your_token_here\n"
)

_PLACEHOLDER_VALUES = frozenset({"your_username_here", "your_token_here"})


def get_global_config_path(home: Path | None = None) -> Path:
    """Return the canonical global `.env` path (`~/.config/gitit/.env`)."""
    base_home = home if home is not None else Path.home()
    return base_home / ".config" / "gitit" / ".env"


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
