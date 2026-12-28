"""Flexible workspace portfolio discovery, stack detection, and JSON persistence."""

from __future__ import annotations

import contextlib
import fnmatch
import json
import os
import re
import tempfile
from collections.abc import Collection, Sequence
from dataclasses import dataclass, field, replace
from enum import StrEnum
from pathlib import Path
from typing import Any

from gitit.git_ops import RepoSummary

WORKSPACE_SCHEMA_VERSION = 1
FOLDER_PIN_PREFIX = "folder:"
DEFAULT_CATEGORY = "General"
DEFAULT_EXCLUDE_PATTERNS: tuple[str, ...] = (
    ".*",
    "_*",
    ".venv",
    "node_modules",
    "__pycache__",
    "dist",
    "build",
    "target",
)
DEFAULT_PROJECT_MARKERS: tuple[str, ...] = (
    ".git",
    "pyproject.toml",
    "package.json",
    "Cargo.toml",
    "go.mod",
)
DEFAULT_EDITOR_COMMAND: tuple[str, ...] = ("code", "{path}")
DEFAULT_TERMINAL_COMMAND: tuple[str, ...] = ("wt", "-d", "{path}")
DEFAULT_TERMINAL_FALLBACK: tuple[str, ...] = ("pwsh", "-NoExit", "-WorkingDirectory", "{path}")
DEFAULT_CMD_COMMAND: tuple[str, ...] = ("cmd.exe", "/k")
DEFAULT_PWSH_COMMAND: tuple[str, ...] = DEFAULT_TERMINAL_FALLBACK
DEFAULT_PWSH_FALLBACK: tuple[str, ...] = ("powershell.exe", "-NoExit")
MAX_RECENT_PROJECTS = 20
MIN_TEXT_ZOOM = 60
MAX_TEXT_ZOOM = 240
DEFAULT_TEXT_ZOOM = 100
TEXT_ZOOM_STEP = 10


def clamp_text_zoom(percent: int) -> int:
    """Clamp editor/reader zoom percentage to the supported safe range."""
    return max(MIN_TEXT_ZOOM, min(MAX_TEXT_ZOOM, int(percent)))


class TerminalProfile(StrEnum):
    """Supported interactive shell profiles for Quick Open."""

    WT = "wt"
    CMD = "cmd"
    PWSH = "pwsh"


class RootScanMode(StrEnum):
    """Folder structure strategy for scanning a workspace root directory."""

    CATEGORIZED = "categorized"
    FLAT = "flat"
    RECURSIVE = "recursive"


@dataclass(frozen=True)
class WorkspaceRoot:
    """Single configured directory root to scan for projects."""

    id: str
    path: str
    mode: RootScanMode = RootScanMode.CATEGORIZED
    max_depth: int = 2
    default_category: str = DEFAULT_CATEGORY
    exclude_patterns: tuple[str, ...] = DEFAULT_EXCLUDE_PATTERNS
    project_markers: tuple[str, ...] = DEFAULT_PROJECT_MARKERS


@dataclass(frozen=True)
class CategoryDef:
    """User-defined category metadata and display order."""

    id: str
    label: str
    order: int = 0


@dataclass(frozen=True)
class CustomScriptDef:
    """User-defined per-project runnable script persisted in workspace.json."""

    name: str
    command: tuple[str, ...]
    prefer_terminal: bool = False


@dataclass(frozen=True)
class ProjectOverride:
    """Non-destructive per-project UI overrides (never moves files on disk)."""

    display_name: str | None = None
    category: str | None = None
    pinned: bool = False
    hidden: bool = False
    custom_icon: str | None = None
    custom_scripts: tuple[CustomScriptDef, ...] = ()
    script_order: tuple[str, ...] = ()
    script_labels: tuple[tuple[str, str], ...] = ()
    script_prefer_terminal: tuple[tuple[str, bool], ...] = ()
    last_launch_script_id: str | None = None
    last_launch_in_terminal: bool = False


@dataclass(frozen=True)
class ToolsConfig:
    """Configurable Quick Open command templates (always executed as list args)."""

    default_terminal: TerminalProfile = TerminalProfile.WT
    editor_command: tuple[str, ...] = DEFAULT_EDITOR_COMMAND
    terminal_command: tuple[str, ...] = DEFAULT_TERMINAL_COMMAND
    terminal_fallback: tuple[str, ...] = DEFAULT_TERMINAL_FALLBACK
    cmd_command: tuple[str, ...] = DEFAULT_CMD_COMMAND
    pwsh_command: tuple[str, ...] = DEFAULT_PWSH_COMMAND
    pwsh_fallback: tuple[str, ...] = DEFAULT_PWSH_FALLBACK


@dataclass(frozen=True)
class AppearanceConfig:
    """Theme, refresh, and opt-in system tray behavior settings."""

    active_theme_id: str = "twilight-forge"
    external_theme_pack_path: str | None = None
    refresh_on_focus: bool = True
    sync_portfolio_on_startup: bool = False
    close_to_tray: bool = False


@dataclass(frozen=True)
class RoutineScriptStep:
    """Reference to a discovered project script executed inside a Routine."""

    script_id: str
    label: str = ""
    expected_command: tuple[str, ...] = ()


_VALID_LAUNCH_MODES = frozenset({"live_output", "terminal", "dock"})


@dataclass(frozen=True)
class RoutineItemDef:
    """Single project entry inside a named Application Dock Routine."""

    project_key: str
    sync_git: bool = True
    launch_enabled: bool = False
    launch_command: tuple[str, ...] = ()
    launch_in_terminal: bool = False
    alive_match: str = ""
    launch_mode: str = ""
    launch_scripts: tuple[RoutineScriptStep, ...] = ()

    @property
    def effective_launch_mode(self) -> str:
        """Normalize launch mode (`live_output` | `terminal` | `dock`) with legacy compat."""
        if self.launch_mode in _VALID_LAUNCH_MODES:
            return self.launch_mode
        return "terminal" if self.launch_in_terminal else "dock"


@dataclass(frozen=True)
class RoutineDef:
    """Named batch workflow grouping project syncs, app launches, and sub-routines."""

    id: str
    name: str
    items: tuple[RoutineItemDef, ...] = ()
    include_routines: tuple[str, ...] = ()


@dataclass(frozen=True)
class ProjectFolderDef:
    """Virtual App-Dock folder grouping multiple projects without moving files on disk."""

    id: str
    name: str
    project_keys: tuple[str, ...] = ()
    category: str | None = None
    pinned: bool = False


@dataclass(frozen=True)
class UiState:
    """Non-critical persisted UI convenience state."""

    last_selected_project: str | None = None
    collapsed_categories: tuple[str, ...] = ()
    recent_projects: tuple[str, ...] = ()
    pinned_order: tuple[str, ...] = ()
    text_zoom_percent: int = DEFAULT_TEXT_ZOOM


@dataclass(frozen=True)
class WorkspaceConfig:
    """Complete GUI-persisted workspace and appearance configuration."""

    roots: tuple[WorkspaceRoot, ...] = ()
    categories: tuple[CategoryDef, ...] = ()
    manual_projects: tuple[str, ...] = ()
    project_overrides: dict[str, ProjectOverride] = field(default_factory=dict)
    tools: ToolsConfig = field(default_factory=ToolsConfig)
    appearance: AppearanceConfig = field(default_factory=AppearanceConfig)
    ui_state: UiState = field(default_factory=UiState)
    routines: tuple[RoutineDef, ...] = ()
    folders: tuple[ProjectFolderDef, ...] = ()


@dataclass(frozen=True)
class ProjectEntry:
    """Resolved project discovered from a root or added manually."""

    path: Path
    name: str
    category: str
    detected_category: str
    stack_tags: tuple[str, ...]
    pinned: bool = False
    hidden: bool = False
    is_manual: bool = False
    root_id: str | None = None

    @property
    def key(self) -> str:
        return normalize_project_key(self.path)


@dataclass(frozen=True)
class WorkspaceScanResult:
    """Outcome of discovering all projects across configured roots."""

    projects: tuple[ProjectEntry, ...]
    warnings: tuple[str, ...] = ()


def get_workspace_config_path(home: Path | None = None) -> Path:
    """Return the canonical path for GUI-managed workspace settings."""
    base_home = home if home is not None else Path.home()
    return base_home / ".config" / "gitit" / "workspace.json"


def normalize_project_key(path: Path | str) -> str:
    """Return a canonical, stable string key for a project directory path."""
    raw = Path(path).expanduser()
    try:
        resolved = raw.resolve()
    except OSError:
        resolved = raw
    text = resolved.as_posix()
    if os.name == "nt":
        return text.lower()
    return text


def _is_excluded(name: str, patterns: Sequence[str]) -> bool:
    return any(fnmatch.fnmatch(name, pattern) for pattern in patterns)


def _has_project_marker(directory: Path, markers: Sequence[str]) -> bool:
    for marker in markers:
        try:
            if (directory / marker).exists():
                return True
        except OSError:
            continue
    return False


def _safe_subdirs(directory: Path) -> list[Path]:
    try:
        children = [child for child in directory.iterdir() if child.is_dir()]
    except OSError:
        return []
    return sorted(children, key=lambda p: p.name.casefold())


def detect_stack_tags(project_dir: Path) -> tuple[str, ...]:
    """Detect high-signal technology stack tags using filesystem markers only."""
    tags: list[str] = []

    pyproject = project_dir / "pyproject.toml"
    uv_lock = project_dir / "uv.lock"
    if pyproject.is_file():
        tags.append("Python/uv" if uv_lock.is_file() or _pyproject_uses_uv(pyproject) else "Python")

    manifest = project_dir / "manifest.json"
    if manifest.is_file() and _is_chrome_extension_manifest(manifest):
        tags.append("Chrome Ext")

    package_json = project_dir / "package.json"
    if package_json.is_file():
        tags.append(_detect_js_stack(package_json))
    elif (project_dir / "index.html").is_file() and "Chrome Ext" not in tags:
        tags.append("Web")

    if (project_dir / "Cargo.toml").is_file():
        tags.append("Rust")
    if (project_dir / "go.mod").is_file():
        tags.append("Go")

    if not tags and (project_dir / ".git").exists():
        tags.append("Git")

    return tuple(tags)


def _pyproject_uses_uv(pyproject: Path) -> bool:
    try:
        text = pyproject.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return False
    return "[tool.uv]" in text or "uv_build" in text


def _is_chrome_extension_manifest(manifest: Path) -> bool:
    try:
        data = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False
    return isinstance(data, dict) and isinstance(data.get("manifest_version"), int)


def _detect_js_stack(package_json: Path) -> str:
    try:
        data = json.loads(package_json.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return "Node"
    if not isinstance(data, dict):
        return "Node"
    deps: set[str] = set()
    for section in ("dependencies", "devDependencies"):
        raw = data.get(section)
        if isinstance(raw, dict):
            deps.update(str(k).lower() for k in raw)
    if "react" in deps and "vite" in deps:
        return "React/Vite"
    if "vite" in deps:
        return "Vite"
    return "Node"


def _scan_root(root: WorkspaceRoot) -> tuple[list[tuple[Path, str]], list[str]]:
    """Return discovered `(project_path, detected_category)` pairs and warnings."""
    root_path = Path(root.path).expanduser()
    if not root_path.is_dir():
        return [], [f"工作區根目錄不存在或無法讀取：{root.path}"]

    found: list[tuple[Path, str]] = []
    markers = root.project_markers or DEFAULT_PROJECT_MARKERS
    excludes = root.exclude_patterns

    if root.mode == RootScanMode.FLAT:
        for child in _safe_subdirs(root_path):
            if _is_excluded(child.name, excludes):
                continue
            if _has_project_marker(child, markers):
                found.append((child, root.default_category or DEFAULT_CATEGORY))
        return found, []

    if root.mode == RootScanMode.CATEGORIZED:
        for cat_dir in _safe_subdirs(root_path):
            if _is_excluded(cat_dir.name, excludes):
                continue
            if _has_project_marker(cat_dir, markers):
                found.append((cat_dir, root.default_category or DEFAULT_CATEGORY))
                continue
            for proj_dir in _safe_subdirs(cat_dir):
                if _is_excluded(proj_dir.name, excludes):
                    continue
                if _has_project_marker(proj_dir, markers):
                    found.append((proj_dir, cat_dir.name))
        return found, []

    # RootScanMode.RECURSIVE
    max_depth = max(1, min(root.max_depth, 8))

    def _walk(current: Path, depth: int, top_group: str | None) -> None:
        if depth > max_depth:
            return
        for child in _safe_subdirs(current):
            if _is_excluded(child.name, excludes):
                continue
            if _has_project_marker(child, markers):
                category = top_group or root.default_category or DEFAULT_CATEGORY
                found.append((child, category))
                # Stop descending once a project root is matched
                continue
            if depth < max_depth:
                next_group = top_group if top_group is not None else child.name
                _walk(child, depth + 1, next_group)

    _walk(root_path, 1, None)
    return found, []


def record_recent_project(
    config: WorkspaceConfig,
    project_path: Path | str,
    *,
    max_items: int = MAX_RECENT_PROJECTS,
) -> WorkspaceConfig:
    """Record a project at the top of the MRU list (deduplicated by normalized key)."""
    raw_str = str(Path(project_path).expanduser())
    target_key = normalize_project_key(project_path)
    remaining = [
        item
        for item in config.ui_state.recent_projects
        if normalize_project_key(item) != target_key
    ]
    updated = (raw_str, *remaining)[: max(1, max_items)]
    return replace(config, ui_state=replace(config.ui_state, recent_projects=updated))


def make_folder_pin_token(folder_id: str) -> str:
    """Return the canonical `pinned_order` token for a virtual project folder."""
    return f"{FOLDER_PIN_PREFIX}{folder_id.strip()}"


def parse_folder_pin_token(token: str) -> str | None:
    """Extract folder id from a `folder:<id>` pin token, or return None for project keys."""
    clean = token.strip()
    if clean.casefold().startswith(FOLDER_PIN_PREFIX):
        folder_id = clean[len(FOLDER_PIN_PREFIX) :].strip()
        return folder_id or None
    return None


def normalize_pinned_token(raw: str) -> str:
    """Normalize either a `folder:<id>` pin token or a filesystem project path key."""
    folder_id = parse_folder_pin_token(raw)
    if folder_id is not None:
        return make_folder_pin_token(folder_id)
    return normalize_project_key(raw)


def set_project_pinned(
    config: WorkspaceConfig,
    project_key: str,
    pinned: bool,
) -> WorkspaceConfig:
    """Pin or unpin a project while maintaining deterministic `pinned_order`."""
    key = normalize_project_key(project_key)
    overrides = dict(config.project_overrides)
    existing = overrides.get(key, ProjectOverride())
    overrides[key] = replace(existing, pinned=pinned)

    deduped = list(
        dict.fromkeys(
            normalize_pinned_token(item) for item in config.ui_state.pinned_order if item.strip()
        )
    )
    if pinned:
        if key not in deduped:
            deduped.append(key)
    else:
        deduped = [item for item in deduped if item != key]

    return replace(
        config,
        project_overrides=overrides,
        ui_state=replace(config.ui_state, pinned_order=tuple(deduped)),
    )


def reorder_pinned_projects(
    config: WorkspaceConfig,
    ordered_keys: Sequence[str],
) -> WorkspaceConfig:
    """Persist custom display order for pinned projects and pinned folders."""
    seen: set[str] = set()
    merged: list[str] = []
    for raw in ordered_keys:
        if not raw.strip():
            continue
        token = normalize_pinned_token(raw)
        if token not in seen:
            seen.add(token)
            merged.append(token)

    pinned_folder_tokens = {make_folder_pin_token(f.id) for f in config.folders if f.pinned}
    for raw in config.ui_state.pinned_order:
        if not raw.strip():
            continue
        token = normalize_pinned_token(raw)
        if token in seen:
            continue
        if token in pinned_folder_tokens or (
            parse_folder_pin_token(token) is None
            and config.project_overrides.get(token, ProjectOverride()).pinned
        ):
            seen.add(token)
            merged.append(token)

    for folder in config.folders:
        if folder.pinned:
            f_token = make_folder_pin_token(folder.id)
            if f_token not in seen:
                seen.add(f_token)
                merged.append(f_token)

    for raw_key, ov in sorted(config.project_overrides.items()):
        key = normalize_project_key(raw_key)
        if ov.pinned and key not in seen:
            seen.add(key)
            merged.append(key)

    return replace(
        config,
        ui_state=replace(config.ui_state, pinned_order=tuple(merged)),
    )


def slugify_folder_id(name: str, existing_ids: Collection[str] = ()) -> str:
    """Build a unique slug id for a virtual project folder."""
    lowered = name.strip().casefold()
    base = re.sub(r"[^a-z0-9]+", "-", lowered).strip("-") or "folder"
    if base not in existing_ids:
        return base
    suffix = 2
    while f"{base}-{suffix}" in existing_ids:
        suffix += 1
    return f"{base}-{suffix}"


def suggest_folder_name(project_names: Sequence[str]) -> str:
    """Suggest a sensible folder name from shared prefix tokens of project names."""
    cleaned = [n.strip() for n in project_names if n.strip()]
    if not cleaned:
        return "New Folder"
    if len(cleaned) == 1:
        return f"{cleaned[0]} Group"
    split_names = [[tok for tok in re.split(r"[-_\s.]+", n) if tok] for n in cleaned]
    shared: list[str] = []
    min_len = min((len(parts) for parts in split_names), default=0)
    for idx in range(min_len):
        first = split_names[0][idx]
        if all(parts[idx].casefold() == first.casefold() for parts in split_names[1:]):
            shared.append(first)
        else:
            break
    if shared:
        return "-".join(shared)
    return f"{cleaned[0]} Group"


def get_project_folder(
    config: WorkspaceConfig,
    project_key: str,
) -> ProjectFolderDef | None:
    """Return the virtual folder containing `project_key`, if any."""
    target = normalize_project_key(project_key)
    for folder in config.folders:
        if target in folder.project_keys:
            return folder
    return None


def create_project_folder(
    config: WorkspaceConfig,
    name: str,
    project_keys: Sequence[str] = (),
    *,
    category: str | None = None,
    pinned: bool | None = None,
) -> tuple[WorkspaceConfig, ProjectFolderDef]:
    """Create a virtual folder, enforcing single-folder membership and optional auto-pin."""
    clean_name = name.strip() or suggest_folder_name(list(project_keys))
    norm_keys = tuple(
        dict.fromkeys(normalize_project_key(k) for k in project_keys if str(k).strip())
    )
    move_set = set(norm_keys)

    updated_folders = [
        replace(f, project_keys=tuple(k for k in f.project_keys if k not in move_set))
        for f in config.folders
    ]
    existing_ids = {f.id for f in updated_folders}
    folder_id = slugify_folder_id(clean_name, existing_ids)

    resolved_pinned = (
        bool(pinned)
        if pinned is not None
        else any(config.project_overrides.get(k, ProjectOverride()).pinned for k in norm_keys)
    )
    clean_cat = category.strip() if isinstance(category, str) and category.strip() else None
    new_folder = ProjectFolderDef(
        id=folder_id,
        name=clean_name,
        project_keys=norm_keys,
        category=clean_cat,
        pinned=resolved_pinned,
    )
    updated_folders.append(new_folder)

    pinned_order = list(
        dict.fromkeys(
            normalize_pinned_token(item) for item in config.ui_state.pinned_order if item.strip()
        )
    )
    if resolved_pinned:
        folder_token = make_folder_pin_token(folder_id)
        positions = [pinned_order.index(k) for k in norm_keys if k in pinned_order]
        if positions:
            pinned_order.insert(min(positions), folder_token)
        elif folder_token not in pinned_order:
            pinned_order.append(folder_token)

    next_cfg = replace(
        config,
        folders=tuple(updated_folders),
        ui_state=replace(config.ui_state, pinned_order=tuple(pinned_order)),
    )
    return next_cfg, new_folder


def rename_project_folder(
    config: WorkspaceConfig,
    folder_id: str,
    new_name: str,
) -> WorkspaceConfig:
    """Rename a virtual folder without changing its id or membership."""
    clean = new_name.strip()
    if not clean:
        return config
    updated = tuple(replace(f, name=clean) if f.id == folder_id else f for f in config.folders)
    return replace(config, folders=updated)


def delete_project_folder(
    config: WorkspaceConfig,
    folder_id: str,
) -> WorkspaceConfig:
    """Dissolve a virtual folder while keeping all member projects intact."""
    folder_token = make_folder_pin_token(folder_id)
    remaining_folders = tuple(f for f in config.folders if f.id != folder_id)
    remaining_pins = tuple(
        item
        for item in config.ui_state.pinned_order
        if normalize_pinned_token(item) != folder_token
    )
    return replace(
        config,
        folders=remaining_folders,
        ui_state=replace(config.ui_state, pinned_order=remaining_pins),
    )


def assign_project_to_folder(
    config: WorkspaceConfig,
    project_key: str,
    folder_id: str | None,
) -> WorkspaceConfig:
    """Move `project_key` into `folder_id` (or remove from any folder when `folder_id` is None)."""
    target_key = normalize_project_key(project_key)
    updated: list[ProjectFolderDef] = []
    for folder in config.folders:
        members = tuple(k for k in folder.project_keys if k != target_key)
        if folder_id is not None and folder.id == folder_id:
            members = (*members, target_key)
        updated.append(replace(folder, project_keys=members))
    return replace(config, folders=tuple(updated))


def reorder_folder_projects(
    config: WorkspaceConfig,
    folder_id: str,
    ordered_keys: Sequence[str],
) -> WorkspaceConfig:
    """Persist custom display order for member projects inside a virtual folder."""
    updated: list[ProjectFolderDef] = []
    for folder in config.folders:
        if folder.id != folder_id:
            updated.append(folder)
            continue
        member_set = set(folder.project_keys)
        reordered: list[str] = []
        seen: set[str] = set()
        for raw in ordered_keys:
            if not raw.strip():
                continue
            key = normalize_project_key(raw)
            if key in member_set and key not in seen:
                seen.add(key)
                reordered.append(key)
        for key in folder.project_keys:
            if key not in seen:
                seen.add(key)
                reordered.append(key)
        updated.append(replace(folder, project_keys=tuple(reordered)))
    return replace(config, folders=tuple(updated))


def set_folder_pinned(
    config: WorkspaceConfig,
    folder_id: str,
    pinned: bool,
) -> WorkspaceConfig:
    """Pin or unpin a virtual folder in `ui_state.pinned_order`."""
    if not any(f.id == folder_id for f in config.folders):
        return config
    updated = tuple(replace(f, pinned=pinned) if f.id == folder_id else f for f in config.folders)
    folder_token = make_folder_pin_token(folder_id)
    deduped = list(
        dict.fromkeys(
            normalize_pinned_token(item) for item in config.ui_state.pinned_order if item.strip()
        )
    )
    if pinned:
        if folder_token not in deduped:
            deduped.append(folder_token)
    else:
        deduped = [item for item in deduped if item != folder_token]
    return replace(
        config,
        folders=updated,
        ui_state=replace(config.ui_state, pinned_order=tuple(deduped)),
    )


def set_folder_category(
    config: WorkspaceConfig,
    folder_id: str,
    category: str | None,
) -> WorkspaceConfig:
    """Assign a display category to a virtual folder."""
    clean_cat = category.strip() if isinstance(category, str) and category.strip() else None
    updated = tuple(
        replace(f, category=clean_cat) if f.id == folder_id else f for f in config.folders
    )
    return replace(config, folders=updated)


def assign_projects_to_folder(
    config: WorkspaceConfig,
    project_keys: Sequence[str],
    folder_id: str | None,
) -> WorkspaceConfig:
    """Atomically move multiple projects into `folder_id` (or out of all folders if None)."""
    norm_keys = list(
        dict.fromkeys(normalize_project_key(k) for k in project_keys if str(k).strip())
    )
    if not norm_keys:
        return config
    move_set = set(norm_keys)
    updated: list[ProjectFolderDef] = []
    for folder in config.folders:
        members = [k for k in folder.project_keys if k not in move_set]
        if folder_id is not None and folder.id == folder_id:
            members.extend(norm_keys)
        updated.append(replace(folder, project_keys=tuple(members)))
    return replace(config, folders=tuple(updated))


def set_items_pinned(
    config: WorkspaceConfig,
    item_tokens: Sequence[str],
    pinned: bool,
) -> WorkspaceConfig:
    """Atomically pin or unpin a mixed batch of project keys and `folder:<id>` tokens."""
    norm_tokens = list(dict.fromkeys(normalize_pinned_token(t) for t in item_tokens if t.strip()))
    if not norm_tokens:
        return config

    overrides = dict(config.project_overrides)
    folder_targets: set[str] = set()
    for tok in norm_tokens:
        fid = parse_folder_pin_token(tok)
        if fid is not None:
            folder_targets.add(fid)
        else:
            existing = overrides.get(tok, ProjectOverride())
            overrides[tok] = replace(existing, pinned=pinned)

    updated_folders = (
        tuple(replace(f, pinned=pinned) if f.id in folder_targets else f for f in config.folders)
        if folder_targets
        else config.folders
    )

    pinned_order = list(
        dict.fromkeys(
            normalize_pinned_token(item) for item in config.ui_state.pinned_order if item.strip()
        )
    )
    if pinned:
        for tok in norm_tokens:
            if tok not in pinned_order:
                pinned_order.append(tok)
    else:
        remove_set = set(norm_tokens)
        pinned_order = [item for item in pinned_order if item not in remove_set]

    return replace(
        config,
        project_overrides=overrides,
        folders=updated_folders,
        ui_state=replace(config.ui_state, pinned_order=tuple(pinned_order)),
    )


def set_projects_category(
    config: WorkspaceConfig,
    project_keys: Sequence[str],
    category: str,
) -> WorkspaceConfig:
    """Atomically assign a category override to multiple projects."""
    clean_cat = category.strip()
    norm_keys = list(
        dict.fromkeys(normalize_project_key(k) for k in project_keys if str(k).strip())
    )
    if not clean_cat or not norm_keys:
        return config

    overrides = dict(config.project_overrides)
    for key in norm_keys:
        existing = overrides.get(key, ProjectOverride())
        overrides[key] = replace(existing, category=clean_cat)

    cats = list(config.categories)
    if not any(c.label == clean_cat for c in cats):
        cats.append(CategoryDef(id=clean_cat, label=clean_cat, order=len(cats)))

    return replace(config, categories=tuple(cats), project_overrides=overrides)


def set_projects_hidden(
    config: WorkspaceConfig,
    project_keys: Sequence[str],
    hidden: bool = True,
) -> WorkspaceConfig:
    """Atomically hide or unhide multiple projects from the library view."""
    norm_keys = list(
        dict.fromkeys(normalize_project_key(k) for k in project_keys if str(k).strip())
    )
    if not norm_keys:
        return config

    overrides = dict(config.project_overrides)
    for key in norm_keys:
        existing = overrides.get(key, ProjectOverride())
        overrides[key] = replace(existing, hidden=hidden)
    return replace(config, project_overrides=overrides)


def get_project_custom_scripts(
    config: WorkspaceConfig,
    project_key: str,
) -> tuple[CustomScriptDef, ...]:
    """Return user-defined custom scripts persisted for a specific project."""
    key = normalize_project_key(project_key)
    ov = config.project_overrides.get(key)
    return ov.custom_scripts if ov is not None else ()


def set_project_custom_scripts(
    config: WorkspaceConfig,
    project_key: str,
    scripts: Sequence[CustomScriptDef],
) -> WorkspaceConfig:
    """Replace the user-defined custom scripts for a project without modifying project files."""
    key = normalize_project_key(project_key)
    cleaned = tuple(
        CustomScriptDef(
            name=s.name.strip(),
            command=tuple(tok for tok in s.command if tok.strip()),
            prefer_terminal=bool(s.prefer_terminal),
        )
        for s in scripts
        if s.name.strip() and any(tok.strip() for tok in s.command)
    )
    overrides = dict(config.project_overrides)
    existing = overrides.get(key, ProjectOverride())
    overrides[key] = replace(existing, custom_scripts=cleaned)
    return replace(config, project_overrides=overrides)


def get_project_custom_icon(
    config: WorkspaceConfig,
    project_key: str,
) -> str | None:
    """Return user-overridden local icon path for a project, if configured."""
    key = normalize_project_key(project_key)
    ov = config.project_overrides.get(key)
    return ov.custom_icon if ov is not None else None


def set_project_custom_icon(
    config: WorkspaceConfig,
    project_key: str,
    icon_path: str | None,
) -> WorkspaceConfig:
    """Set or clear a per-project custom icon override without modifying project files."""
    key = normalize_project_key(project_key)
    clean_icon = icon_path.strip() if isinstance(icon_path, str) and icon_path.strip() else None
    overrides = dict(config.project_overrides)
    existing = overrides.get(key, ProjectOverride())
    overrides[key] = replace(existing, custom_icon=clean_icon)
    return replace(config, project_overrides=overrides)


def get_project_script_order(
    config: WorkspaceConfig,
    project_key: str,
) -> tuple[str, ...]:
    """Return user-customized display order of script IDs for a project."""
    key = normalize_project_key(project_key)
    ov = config.project_overrides.get(key)
    return ov.script_order if ov is not None else ()


def set_project_script_order(
    config: WorkspaceConfig,
    project_key: str,
    ordered_ids: Sequence[str],
) -> WorkspaceConfig:
    """Persist custom display order of script IDs for a project."""
    key = normalize_project_key(project_key)
    deduped = tuple(dict.fromkeys(str(item).strip() for item in ordered_ids if str(item).strip()))
    overrides = dict(config.project_overrides)
    existing = overrides.get(key, ProjectOverride())
    overrides[key] = replace(existing, script_order=deduped)
    return replace(config, project_overrides=overrides)


def get_project_display_name(
    config: WorkspaceConfig,
    project_key: str,
) -> str | None:
    """Return user-customized display name for a project, if configured."""
    key = normalize_project_key(project_key)
    ov = config.project_overrides.get(key)
    return ov.display_name if ov is not None else None


def set_project_display_name(
    config: WorkspaceConfig,
    project_key: str,
    display_name: str | None,
) -> WorkspaceConfig:
    """Set or clear a per-project display name override without renaming disk folders."""
    key = normalize_project_key(project_key)
    clean_name = (
        display_name.strip() if isinstance(display_name, str) and display_name.strip() else None
    )
    overrides = dict(config.project_overrides)
    existing = overrides.get(key, ProjectOverride())
    overrides[key] = replace(existing, display_name=clean_name)
    return replace(config, project_overrides=overrides)


def get_project_script_labels(
    config: WorkspaceConfig,
    project_key: str,
) -> dict[str, str]:
    """Return mapping of `script_id -> custom display label` for a project."""
    key = normalize_project_key(project_key)
    ov = config.project_overrides.get(key)
    return dict(ov.script_labels) if ov is not None else {}


def set_project_script_label(
    config: WorkspaceConfig,
    project_key: str,
    script_id: str,
    label: str | None,
) -> WorkspaceConfig:
    """Set or clear a custom display label for a single script id."""
    clean_id = script_id.strip()
    if not clean_id:
        return config
    key = normalize_project_key(project_key)
    overrides = dict(config.project_overrides)
    existing = overrides.get(key, ProjectOverride())
    labels = dict(existing.script_labels)
    clean_label = label.strip() if isinstance(label, str) and label.strip() else None
    if clean_label is None:
        labels.pop(clean_id, None)
    else:
        labels[clean_id] = clean_label
    overrides[key] = replace(existing, script_labels=tuple(sorted(labels.items())))
    return replace(config, project_overrides=overrides)


def get_project_script_prefer_terminal(
    config: WorkspaceConfig,
    project_key: str,
) -> dict[str, bool]:
    """Return mapping of `script_id -> prefer_terminal` highlight overrides for a project."""
    key = normalize_project_key(project_key)
    ov = config.project_overrides.get(key)
    return dict(ov.script_prefer_terminal) if ov is not None else {}


def set_project_script_prefer_terminal(
    config: WorkspaceConfig,
    project_key: str,
    script_id: str,
    prefer_terminal: bool | None,
) -> WorkspaceConfig:
    """Set or clear whether `script_id` highlights `↗ Terminal` over `▶ Run`."""
    clean_id = script_id.strip()
    if not clean_id:
        return config
    key = normalize_project_key(project_key)
    overrides = dict(config.project_overrides)
    existing = overrides.get(key, ProjectOverride())
    prefs = dict(existing.script_prefer_terminal)
    if prefer_terminal is None:
        prefs.pop(clean_id, None)
    else:
        prefs[clean_id] = bool(prefer_terminal)
    overrides[key] = replace(existing, script_prefer_terminal=tuple(sorted(prefs.items())))
    return replace(config, project_overrides=overrides)


def get_project_launch_pref(
    config: WorkspaceConfig,
    project_key: str,
) -> tuple[str | None, bool]:
    """Return `(script_id, in_terminal)` remembered for the Hero LAUNCH button."""
    key = normalize_project_key(project_key)
    ov = config.project_overrides.get(key)
    if ov is None:
        return None, False
    return ov.last_launch_script_id, bool(ov.last_launch_in_terminal)


def set_project_launch_pref(
    config: WorkspaceConfig,
    project_key: str,
    *,
    script_id: str | None,
    in_terminal: bool = False,
) -> WorkspaceConfig:
    """Persist the last selected Hero LAUNCH target and mode for a project."""
    key = normalize_project_key(project_key)
    clean_id = script_id.strip() if isinstance(script_id, str) and script_id.strip() else None
    overrides = dict(config.project_overrides)
    existing = overrides.get(key, ProjectOverride())
    overrides[key] = replace(
        existing,
        last_launch_script_id=clean_id,
        last_launch_in_terminal=bool(in_terminal),
    )
    return replace(config, project_overrides=overrides)


def slugify_routine_id(name: str) -> str:
    """Convert a human-readable routine name into a stable CLI-friendly slug."""
    lowered = name.strip().casefold()
    slug = re.sub(r"[^a-z0-9]+", "-", lowered).strip("-")
    return slug or "routine"


def find_routine(config: WorkspaceConfig, query: str) -> RoutineDef | None:
    """Match a routine by exact id first, then case-insensitive display name."""
    clean = query.strip()
    if not clean:
        return None
    for routine in config.routines:
        if routine.id == clean:
            return routine
    lowered = clean.casefold()
    for routine in config.routines:
        if routine.id.casefold() == lowered or routine.name.casefold() == lowered:
            return routine
    return None


def upsert_routine(config: WorkspaceConfig, routine: RoutineDef) -> WorkspaceConfig:
    """Insert or replace a named RoutineDef by id."""
    items = list(config.routines)
    for idx, existing in enumerate(items):
        if existing.id == routine.id:
            items[idx] = routine
            return replace(config, routines=tuple(items))
    items.append(routine)
    return replace(config, routines=tuple(items))


def delete_routine(config: WorkspaceConfig, routine_id: str) -> WorkspaceConfig:
    """Remove a RoutineDef matching `routine_id` and prune dangling sub-routine links."""
    remaining = tuple(
        replace(
            r,
            include_routines=tuple(ref for ref in r.include_routines if ref != routine_id),
        )
        for r in config.routines
        if r.id != routine_id
    )
    return replace(config, routines=remaining)


def get_running_pids_path(
    config_path: Path | None = None,
    *,
    home: Path | None = None,
) -> Path:
    """Return local path storing PIDs spawned by gitit's Application Dock."""
    base_dir = (
        config_path.parent if config_path is not None else get_workspace_config_path(home).parent
    )
    return base_dir / "running_pids.json"


def _sort_projects(entries: Sequence[ProjectEntry], config: WorkspaceConfig) -> list[ProjectEntry]:
    cat_rank = {
        cat.label: idx
        for idx, cat in enumerate(
            sorted(config.categories, key=lambda c: (c.order, c.label.casefold()))
        )
    }
    pinned_rank = {
        normalize_project_key(raw): idx
        for idx, raw in enumerate(config.ui_state.pinned_order)
        if raw.strip()
    }
    recent_rank = {
        normalize_project_key(raw): idx for idx, raw in enumerate(config.ui_state.recent_projects)
    }

    return sorted(
        entries,
        key=lambda e: (
            0 if e.pinned else 1,
            pinned_rank.get(e.key, 10_000) if e.pinned else 0,
            0 if (not e.pinned and e.key in recent_rank) else 1,
            recent_rank.get(e.key, 10_000) if not e.pinned else 0,
            cat_rank.get(e.category, 10_000),
            e.category.casefold(),
            e.name.casefold(),
        ),
    )


def apply_config_to_projects(
    projects: Sequence[ProjectEntry],
    config: WorkspaceConfig,
    *,
    include_hidden: bool = False,
) -> tuple[ProjectEntry, ...]:
    """Re-apply overrides and ordering to discovered projects without rescanning disk."""
    updated: list[ProjectEntry] = []
    for entry in projects:
        override = config.project_overrides.get(entry.key, ProjectOverride())
        category = override.category or entry.detected_category or DEFAULT_CATEGORY
        candidate = replace(
            entry,
            name=override.display_name or entry.path.name,
            category=category,
            pinned=override.pinned,
            hidden=override.hidden,
        )
        if include_hidden or not candidate.hidden:
            updated.append(candidate)
    return tuple(_sort_projects(updated, config))


def find_matching_projects(
    projects: Sequence[ProjectEntry],
    query: str,
) -> list[ProjectEntry]:
    """Match projects by exact path/name first, falling back to substring match."""
    clean = query.strip()
    if not clean:
        return list(projects)

    norm_query_path = normalize_project_key(clean)
    lowered = clean.casefold()

    exact = [
        entry
        for entry in projects
        if entry.key == norm_query_path or entry.name.casefold() == lowered
    ]
    if exact:
        return exact

    return [
        entry
        for entry in projects
        if lowered in entry.name.casefold()
        or lowered in f"{entry.category}/{entry.name}".casefold()
        or lowered in str(entry.path).casefold()
    ]


def list_effective_categories(
    config: WorkspaceConfig,
    projects: Sequence[ProjectEntry],
) -> list[CategoryDef]:
    """Combine configured category definitions with any dynamically discovered ones."""
    ordered = sorted(config.categories, key=lambda c: (c.order, c.label.casefold()))
    seen = {cat.label for cat in ordered}
    result = list(ordered)
    next_order = (max((c.order for c in ordered), default=-1)) + 1

    extra_labels = sorted(
        {proj.category for proj in projects if proj.category and proj.category not in seen},
        key=str.casefold,
    )
    for label in extra_labels:
        result.append(CategoryDef(id=label, label=label, order=next_order))
        next_order += 1
    return result


def discover_workspace(
    config: WorkspaceConfig,
    *,
    include_hidden: bool = False,
) -> WorkspaceScanResult:
    """Scan all configured roots + manual projects and apply user overrides."""
    discovered: dict[str, ProjectEntry] = {}
    warnings: list[str] = []

    for root in config.roots:
        items, root_warnings = _scan_root(root)
        warnings.extend(root_warnings)
        for proj_path, detected_cat in items:
            key = normalize_project_key(proj_path)
            if key in discovered:
                continue
            override = config.project_overrides.get(key, ProjectOverride())
            category = override.category or detected_cat or DEFAULT_CATEGORY
            discovered[key] = ProjectEntry(
                path=proj_path,
                name=override.display_name or proj_path.name,
                category=category,
                detected_category=detected_cat,
                stack_tags=detect_stack_tags(proj_path),
                pinned=override.pinned,
                hidden=override.hidden,
                is_manual=False,
                root_id=root.id,
            )

    for manual_raw in config.manual_projects:
        manual_path = Path(manual_raw).expanduser()
        if not manual_path.is_dir():
            warnings.append(f"手動加入的專案目錄不存在：{manual_raw}")
            continue
        key = normalize_project_key(manual_path)
        override = config.project_overrides.get(key, ProjectOverride())
        if key in discovered:
            existing = discovered[key]
            discovered[key] = replace(existing, is_manual=True)
            continue
        category = override.category or DEFAULT_CATEGORY
        discovered[key] = ProjectEntry(
            path=manual_path,
            name=override.display_name or manual_path.name,
            category=category,
            detected_category=DEFAULT_CATEGORY,
            stack_tags=detect_stack_tags(manual_path),
            pinned=override.pinned,
            hidden=override.hidden,
            is_manual=True,
            root_id=None,
        )

    entries = [entry for entry in discovered.values() if include_hidden or not entry.hidden]
    sorted_entries = _sort_projects(entries, config)
    return WorkspaceScanResult(projects=tuple(sorted_entries), warnings=tuple(warnings))


def _str_tuple(raw: Any, fallback: tuple[str, ...]) -> tuple[str, ...]:
    if isinstance(raw, list):
        items = tuple(str(item).strip() for item in raw if str(item).strip())
        if items:
            return items
    return fallback


def _str_list_allow_empty(raw: Any, fallback: tuple[str, ...]) -> tuple[str, ...]:
    if isinstance(raw, list):
        return tuple(str(item).strip() for item in raw if str(item).strip())
    return fallback


def workspace_config_from_dict(data: dict[str, Any]) -> WorkspaceConfig:
    """Deserialize a WorkspaceConfig from parsed JSON dictionary with safe fallbacks."""
    roots: list[WorkspaceRoot] = []
    raw_roots = data.get("roots")
    if isinstance(raw_roots, list):
        for idx, item in enumerate(raw_roots):
            if not isinstance(item, dict):
                continue
            path_val = str(item.get("path", "")).strip()
            if not path_val:
                continue
            mode_raw = str(item.get("mode", RootScanMode.CATEGORIZED.value)).strip().lower()
            try:
                mode = RootScanMode(mode_raw)
            except ValueError:
                mode = RootScanMode.CATEGORIZED
            raw_depth = item.get("maxDepth", 2)
            max_depth = raw_depth if isinstance(raw_depth, int) and raw_depth >= 1 else 2
            roots.append(
                WorkspaceRoot(
                    id=str(item.get("id") or f"root-{idx + 1}"),
                    path=path_val,
                    mode=mode,
                    max_depth=max_depth,
                    default_category=str(item.get("defaultCategory") or DEFAULT_CATEGORY).strip()
                    or DEFAULT_CATEGORY,
                    exclude_patterns=_str_list_allow_empty(
                        item.get("excludePatterns"), DEFAULT_EXCLUDE_PATTERNS
                    ),
                    project_markers=_str_tuple(item.get("projectMarkers"), DEFAULT_PROJECT_MARKERS),
                )
            )

    categories: list[CategoryDef] = []
    raw_cats = data.get("categories")
    if isinstance(raw_cats, list):
        for idx, item in enumerate(raw_cats):
            if not isinstance(item, dict):
                continue
            label = str(item.get("label", "")).strip()
            if not label:
                continue
            cat_id = str(item.get("id") or label).strip() or label
            order = item.get("order") if isinstance(item.get("order"), int) else idx
            categories.append(CategoryDef(id=cat_id, label=label, order=order))

    manual_projects = _str_list_allow_empty(data.get("manualProjects"), ())

    overrides: dict[str, ProjectOverride] = {}
    raw_overrides = data.get("projectOverrides")
    if isinstance(raw_overrides, dict):
        for raw_key, item in raw_overrides.items():
            if not isinstance(item, dict):
                continue
            key = normalize_project_key(str(raw_key))
            cat_val = item.get("category")
            clean_cat = (
                str(cat_val).strip() if isinstance(cat_val, str) and cat_val.strip() else None
            )
            raw_scripts = item.get("customScripts")
            custom_scripts: list[CustomScriptDef] = []
            if isinstance(raw_scripts, list):
                for s_item in raw_scripts:
                    if not isinstance(s_item, dict):
                        continue
                    s_name = str(s_item.get("name") or "").strip()
                    s_cmd = _str_list_allow_empty(s_item.get("command"), ())
                    if s_name and s_cmd:
                        custom_scripts.append(
                            CustomScriptDef(
                                name=s_name,
                                command=s_cmd,
                                prefer_terminal=bool(s_item.get("preferTerminal", False)),
                            )
                        )
            raw_icon = item.get("customIcon")
            clean_icon = (
                str(raw_icon).strip() if isinstance(raw_icon, str) and raw_icon.strip() else None
            )
            raw_display_name = item.get("displayName")
            clean_display_name = (
                str(raw_display_name).strip()
                if isinstance(raw_display_name, str) and raw_display_name.strip()
                else None
            )
            raw_labels = item.get("scriptLabels")
            script_labels_map: dict[str, str] = {}
            if isinstance(raw_labels, dict):
                for s_id, s_label in raw_labels.items():
                    clean_sid = str(s_id).strip()
                    clean_lbl = str(s_label).strip() if isinstance(s_label, str) else ""
                    if clean_sid and clean_lbl:
                        script_labels_map[clean_sid] = clean_lbl
            raw_prefer_term = item.get("scriptPreferTerminal")
            script_prefer_term_map: dict[str, bool] = {}
            if isinstance(raw_prefer_term, dict):
                for s_id, s_flag in raw_prefer_term.items():
                    clean_sid = str(s_id).strip()
                    if clean_sid and isinstance(s_flag, bool):
                        script_prefer_term_map[clean_sid] = s_flag
            raw_launch_id = item.get("lastLaunchScriptId")
            clean_launch_id = (
                str(raw_launch_id).strip()
                if isinstance(raw_launch_id, str) and raw_launch_id.strip()
                else None
            )
            overrides[key] = ProjectOverride(
                display_name=clean_display_name,
                category=clean_cat,
                pinned=bool(item.get("pinned", False)),
                hidden=bool(item.get("hidden", False)),
                custom_icon=clean_icon,
                custom_scripts=tuple(custom_scripts),
                script_order=_str_list_allow_empty(item.get("scriptOrder"), ()),
                script_labels=tuple(sorted(script_labels_map.items())),
                script_prefer_terminal=tuple(sorted(script_prefer_term_map.items())),
                last_launch_script_id=clean_launch_id,
                last_launch_in_terminal=bool(item.get("lastLaunchInTerminal", False)),
            )

    raw_tools = data.get("tools") if isinstance(data.get("tools"), dict) else {}
    raw_default_term = str(raw_tools.get("defaultTerminal") or TerminalProfile.WT.value).strip()
    try:
        default_term = TerminalProfile(raw_default_term.lower())
    except ValueError:
        default_term = TerminalProfile.WT
    tools = ToolsConfig(
        default_terminal=default_term,
        editor_command=_str_tuple(raw_tools.get("editorCommand"), DEFAULT_EDITOR_COMMAND),
        terminal_command=_str_tuple(raw_tools.get("terminalCommand"), DEFAULT_TERMINAL_COMMAND),
        terminal_fallback=_str_tuple(raw_tools.get("terminalFallback"), DEFAULT_TERMINAL_FALLBACK),
        cmd_command=_str_tuple(raw_tools.get("cmdCommand"), DEFAULT_CMD_COMMAND),
        pwsh_command=_str_tuple(raw_tools.get("pwshCommand"), DEFAULT_PWSH_COMMAND),
        pwsh_fallback=_str_tuple(raw_tools.get("pwshFallback"), DEFAULT_PWSH_FALLBACK),
    )

    raw_app = data.get("appearance") if isinstance(data.get("appearance"), dict) else {}
    ext_pack = raw_app.get("externalThemePackPath")
    clean_pack = str(ext_pack).strip() if isinstance(ext_pack, str) and ext_pack.strip() else None
    raw_theme_id = raw_app.get("activeThemeId")
    clean_theme_id = (
        str(raw_theme_id).strip() if isinstance(raw_theme_id, str) and raw_theme_id.strip() else ""
    )
    theme_gen = raw_app.get("themeGeneration")
    if not isinstance(theme_gen, int) or theme_gen < 3:
        if not clean_theme_id or clean_theme_id == "workbench-dark":
            active_theme_id = "twilight-forge"
        else:
            active_theme_id = clean_theme_id
    else:
        active_theme_id = clean_theme_id or "twilight-forge"
    appearance = AppearanceConfig(
        active_theme_id=active_theme_id,
        external_theme_pack_path=clean_pack,
        refresh_on_focus=bool(raw_app.get("refreshOnFocus", True)),
        sync_portfolio_on_startup=bool(raw_app.get("syncPortfolioOnStartup", False)),
        close_to_tray=bool(raw_app.get("closeToTray", False)),
    )

    raw_ui = data.get("uiState") if isinstance(data.get("uiState"), dict) else {}
    last_sel = raw_ui.get("lastSelectedProject")
    clean_last = str(last_sel).strip() if isinstance(last_sel, str) and last_sel.strip() else None
    raw_zoom = raw_ui.get("textZoomPercent")
    text_zoom = (
        clamp_text_zoom(raw_zoom)
        if isinstance(raw_zoom, int) and not isinstance(raw_zoom, bool)
        else DEFAULT_TEXT_ZOOM
    )
    ui_state = UiState(
        last_selected_project=clean_last,
        collapsed_categories=_str_list_allow_empty(raw_ui.get("collapsedCategories"), ()),
        recent_projects=_str_list_allow_empty(raw_ui.get("recentProjects"), ()),
        pinned_order=tuple(
            dict.fromkeys(
                normalize_pinned_token(item)
                for item in _str_list_allow_empty(raw_ui.get("pinnedOrder"), ())
            )
        ),
        text_zoom_percent=text_zoom,
    )

    routines: list[RoutineDef] = []
    raw_routines = data.get("routines")
    if isinstance(raw_routines, list):
        for idx, r_item in enumerate(raw_routines):
            if not isinstance(r_item, dict):
                continue
            r_name = str(r_item.get("name") or "").strip()
            r_id = str(
                r_item.get("id") or slugify_routine_id(r_name or f"routine-{idx + 1}")
            ).strip()
            if not r_name:
                r_name = r_id
            parsed_items: list[RoutineItemDef] = []
            raw_items = r_item.get("items")
            if isinstance(raw_items, list):
                for entry_obj in raw_items:
                    if not isinstance(entry_obj, dict):
                        continue
                    raw_pk = str(entry_obj.get("projectKey") or "").strip()
                    if not raw_pk:
                        continue
                    raw_mode = str(entry_obj.get("launchMode") or "").strip()
                    launch_mode = raw_mode if raw_mode in _VALID_LAUNCH_MODES else ""
                    parsed_steps: list[RoutineScriptStep] = []
                    raw_steps = entry_obj.get("launchScripts")
                    if isinstance(raw_steps, list):
                        for step_obj in raw_steps:
                            if not isinstance(step_obj, dict):
                                continue
                            sid = str(step_obj.get("scriptId") or "").strip()
                            if not sid:
                                continue
                            parsed_steps.append(
                                RoutineScriptStep(
                                    script_id=sid,
                                    label=str(step_obj.get("label") or "").strip(),
                                    expected_command=_str_list_allow_empty(
                                        step_obj.get("expectedCommand"), ()
                                    ),
                                )
                            )
                    parsed_items.append(
                        RoutineItemDef(
                            project_key=normalize_project_key(raw_pk),
                            sync_git=bool(entry_obj.get("syncGit", True)),
                            launch_enabled=bool(entry_obj.get("launchEnabled", False)),
                            launch_command=_str_list_allow_empty(
                                entry_obj.get("launchCommand"), ()
                            ),
                            launch_in_terminal=bool(entry_obj.get("launchInTerminal", False)),
                            alive_match=str(entry_obj.get("aliveMatch") or "").strip(),
                            launch_mode=launch_mode,
                            launch_scripts=tuple(parsed_steps),
                        )
                    )
            include_routines = tuple(
                dict.fromkeys(
                    ref
                    for ref in _str_list_allow_empty(r_item.get("includeRoutines"), ())
                    if ref != r_id
                )
            )
            routines.append(
                RoutineDef(
                    id=r_id,
                    name=r_name,
                    items=tuple(parsed_items),
                    include_routines=include_routines,
                )
            )

    folders: list[ProjectFolderDef] = []
    raw_folders = data.get("folders")
    seen_folder_ids: set[str] = set()
    assigned_member_keys: set[str] = set()
    if isinstance(raw_folders, list):
        for idx, f_item in enumerate(raw_folders):
            if not isinstance(f_item, dict):
                continue
            f_name = str(f_item.get("name") or "").strip()
            raw_id = str(f_item.get("id") or "").strip()
            f_id = (
                raw_id
                if raw_id and raw_id not in seen_folder_ids
                else slugify_folder_id(
                    f_name or f"folder-{idx + 1}",
                    seen_folder_ids,
                )
            )
            seen_folder_ids.add(f_id)
            if not f_name:
                f_name = f_id
            members: list[str] = []
            for raw_pk in _str_list_allow_empty(f_item.get("projectKeys"), ()):
                norm_pk = normalize_project_key(raw_pk)
                if norm_pk not in assigned_member_keys:
                    assigned_member_keys.add(norm_pk)
                    members.append(norm_pk)
            raw_cat = f_item.get("category")
            clean_cat = (
                str(raw_cat).strip() if isinstance(raw_cat, str) and raw_cat.strip() else None
            )
            folders.append(
                ProjectFolderDef(
                    id=f_id,
                    name=f_name,
                    project_keys=tuple(members),
                    category=clean_cat,
                    pinned=bool(f_item.get("pinned", False)),
                )
            )

    return WorkspaceConfig(
        roots=tuple(roots),
        categories=tuple(categories),
        manual_projects=manual_projects,
        project_overrides=overrides,
        tools=tools,
        appearance=appearance,
        ui_state=ui_state,
        routines=tuple(routines),
        folders=tuple(folders),
    )


def workspace_config_to_dict(config: WorkspaceConfig) -> dict[str, Any]:
    """Serialize WorkspaceConfig into the versioned workspace.json structure."""
    return {
        "schemaVersion": WORKSPACE_SCHEMA_VERSION,
        "roots": [
            {
                "id": root.id,
                "path": root.path,
                "mode": root.mode.value,
                "maxDepth": root.max_depth,
                "defaultCategory": root.default_category,
                "excludePatterns": list(root.exclude_patterns),
                "projectMarkers": list(root.project_markers),
            }
            for root in config.roots
        ],
        "categories": [
            {"id": cat.id, "label": cat.label, "order": cat.order} for cat in config.categories
        ],
        "manualProjects": list(config.manual_projects),
        "projectOverrides": {
            key: {
                **({"displayName": ov.display_name} if ov.display_name else {}),
                "category": ov.category,
                "pinned": ov.pinned,
                "hidden": ov.hidden,
                **({"customIcon": ov.custom_icon} if ov.custom_icon else {}),
                **(
                    {
                        "customScripts": [
                            {
                                "name": s.name,
                                "command": list(s.command),
                                "preferTerminal": s.prefer_terminal,
                            }
                            for s in ov.custom_scripts
                        ]
                    }
                    if ov.custom_scripts
                    else {}
                ),
                **({"scriptOrder": list(ov.script_order)} if ov.script_order else {}),
                **({"scriptLabels": dict(ov.script_labels)} if ov.script_labels else {}),
                **(
                    {"scriptPreferTerminal": dict(ov.script_prefer_terminal)}
                    if ov.script_prefer_terminal
                    else {}
                ),
                **(
                    {"lastLaunchScriptId": ov.last_launch_script_id}
                    if ov.last_launch_script_id
                    else {}
                ),
                **({"lastLaunchInTerminal": True} if ov.last_launch_in_terminal else {}),
            }
            for key, ov in sorted(config.project_overrides.items())
        },
        "tools": {
            "defaultTerminal": config.tools.default_terminal.value,
            "editorCommand": list(config.tools.editor_command),
            "terminalCommand": list(config.tools.terminal_command),
            "terminalFallback": list(config.tools.terminal_fallback),
            "cmdCommand": list(config.tools.cmd_command),
            "pwshCommand": list(config.tools.pwsh_command),
            "pwshFallback": list(config.tools.pwsh_fallback),
        },
        "appearance": {
            "themeGeneration": 3,
            "activeThemeId": config.appearance.active_theme_id,
            "externalThemePackPath": config.appearance.external_theme_pack_path,
            "refreshOnFocus": config.appearance.refresh_on_focus,
            "syncPortfolioOnStartup": config.appearance.sync_portfolio_on_startup,
            "closeToTray": config.appearance.close_to_tray,
        },
        "uiState": {
            "lastSelectedProject": config.ui_state.last_selected_project,
            "collapsedCategories": list(config.ui_state.collapsed_categories),
            "recentProjects": list(config.ui_state.recent_projects),
            "pinnedOrder": list(config.ui_state.pinned_order),
            **(
                {"textZoomPercent": config.ui_state.text_zoom_percent}
                if config.ui_state.text_zoom_percent != DEFAULT_TEXT_ZOOM
                else {}
            ),
        },
        **(
            {
                "routines": [
                    {
                        "id": routine.id,
                        "name": routine.name,
                        "items": [
                            {
                                "projectKey": item.project_key,
                                "syncGit": item.sync_git,
                                "launchEnabled": item.launch_enabled,
                                "launchCommand": list(item.launch_command),
                                "launchInTerminal": item.launch_in_terminal,
                                "aliveMatch": item.alive_match,
                                **(
                                    {"launchMode": item.launch_mode}
                                    if item.launch_mode in _VALID_LAUNCH_MODES
                                    else {}
                                ),
                                **(
                                    {
                                        "launchScripts": [
                                            {
                                                "scriptId": st.script_id,
                                                "label": st.label,
                                                "expectedCommand": list(st.expected_command),
                                            }
                                            for st in item.launch_scripts
                                        ]
                                    }
                                    if item.launch_scripts
                                    else {}
                                ),
                            }
                            for item in routine.items
                        ],
                        **(
                            {"includeRoutines": list(routine.include_routines)}
                            if routine.include_routines
                            else {}
                        ),
                    }
                    for routine in config.routines
                ]
            }
            if config.routines
            else {}
        ),
        **(
            {
                "folders": [
                    {
                        "id": folder.id,
                        "name": folder.name,
                        "projectKeys": list(folder.project_keys),
                        **({"category": folder.category} if folder.category else {}),
                        "pinned": folder.pinned,
                    }
                    for folder in config.folders
                ]
            }
            if config.folders
            else {}
        ),
    }


def load_workspace_config(
    path: Path | None = None,
    *,
    home: Path | None = None,
) -> tuple[WorkspaceConfig, str | None]:
    """Load `~/.config/gitit/workspace.json`, degrading safely on missing or corrupt files."""
    target = path if path is not None else get_workspace_config_path(home)
    if not target.is_file():
        return WorkspaceConfig(), None

    try:
        parsed = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return WorkspaceConfig(), f"無法讀取 {target}（已套用預設值）：{exc}"

    if not isinstance(parsed, dict):
        return WorkspaceConfig(), f"{target} 格式無效（已套用預設值）。"

    return workspace_config_from_dict(parsed), None


def save_workspace_config(
    config: WorkspaceConfig,
    path: Path | None = None,
    *,
    home: Path | None = None,
) -> Path:
    """Persist WorkspaceConfig atomically via temp file + `os.replace`."""
    target = path if path is not None else get_workspace_config_path(home)
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(workspace_config_to_dict(config), ensure_ascii=False, indent=2) + "\n"

    fd, tmp_name = tempfile.mkstemp(prefix=".workspace-", suffix=".tmp", dir=target.parent)
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(payload)
        os.replace(tmp_path, target)
    except Exception:
        with contextlib.suppress(OSError):
            tmp_path.unlink(missing_ok=True)
        raise
    return target


@dataclass(frozen=True)
class StatusCacheSnapshot:
    """Loaded status cache with optional ISO-8601 timestamp of last full library sync."""

    summaries: dict[str, RepoSummary]
    last_synced_at: str | None = None


def get_status_cache_path(
    config_path: Path | None = None,
    *,
    home: Path | None = None,
) -> Path:
    """Return the disposable local cache path for last-synced Portfolio Git summaries."""
    base_dir = (
        config_path.parent if config_path is not None else get_workspace_config_path(home).parent
    )
    return base_dir / "status_cache.json"


def load_status_cache_snapshot(path: Path) -> StatusCacheSnapshot:
    """Load cached RepoSummary entries + last full sync timestamp, degrading silently on error."""
    if not path.is_file():
        return StatusCacheSnapshot(summaries={}, last_synced_at=None)
    try:
        parsed = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return StatusCacheSnapshot(summaries={}, last_synced_at=None)
    if not isinstance(parsed, dict):
        return StatusCacheSnapshot(summaries={}, last_synced_at=None)

    raw_ts = parsed.get("lastSyncedAt")
    last_synced_at = str(raw_ts).strip() if isinstance(raw_ts, str) and raw_ts.strip() else None

    raw_items = parsed.get("summaries")
    if not isinstance(raw_items, dict):
        return StatusCacheSnapshot(summaries={}, last_synced_at=last_synced_at)

    result: dict[str, RepoSummary] = {}
    for raw_key, item in raw_items.items():
        if not isinstance(raw_key, str) or not isinstance(item, dict):
            continue
        upstream = item.get("upstream")
        clean_upstream = (
            str(upstream).strip() if isinstance(upstream, str) and upstream.strip() else None
        )
        try:
            result[normalize_project_key(raw_key)] = RepoSummary(
                is_repo=bool(item.get("isRepo", False)),
                has_commits=bool(item.get("hasCommits", False)),
                branch=str(item.get("branch") or ""),
                has_remote=bool(item.get("hasRemote", False)),
                upstream=clean_upstream,
                ahead=int(item.get("ahead", 0)),
                behind=int(item.get("behind", 0)),
                changed_count=int(item.get("changedCount", 0)),
                staged_count=int(item.get("stagedCount", 0)),
            )
        except (TypeError, ValueError):
            continue
    return StatusCacheSnapshot(summaries=result, last_synced_at=last_synced_at)


def load_status_cache(path: Path) -> dict[str, RepoSummary]:
    """Load cached RepoSummary entries, degrading silently to an empty dict on any error."""
    return load_status_cache_snapshot(path).summaries


def save_status_cache(
    summaries: dict[str, RepoSummary],
    path: Path,
    *,
    last_synced_at: str | None = None,
) -> Path:
    """Persist Portfolio Git summaries atomically for instant Playnite-style startup."""
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = (
        json.dumps(
            {
                "schemaVersion": WORKSPACE_SCHEMA_VERSION,
                "lastSyncedAt": last_synced_at,
                "summaries": {
                    key: {
                        "isRepo": s.is_repo,
                        "hasCommits": s.has_commits,
                        "branch": s.branch,
                        "hasRemote": s.has_remote,
                        "upstream": s.upstream,
                        "ahead": s.ahead,
                        "behind": s.behind,
                        "changedCount": s.changed_count,
                        "stagedCount": s.staged_count,
                    }
                    for key, s in sorted(summaries.items())
                },
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n"
    )
    fd, tmp_name = tempfile.mkstemp(prefix=".status-cache-", suffix=".tmp", dir=path.parent)
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(payload)
        os.replace(tmp_path, path)
    except Exception:
        with contextlib.suppress(OSError):
            tmp_path.unlink(missing_ok=True)
        raise
    return path
