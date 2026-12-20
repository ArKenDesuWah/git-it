"""Flexible workspace portfolio discovery, stack detection, and JSON persistence."""

from __future__ import annotations

import contextlib
import fnmatch
import json
import os
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from enum import StrEnum
from pathlib import Path
from typing import Any

from gitit.git_ops import RepoSummary

WORKSPACE_SCHEMA_VERSION = 1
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

    category: str | None = None
    pinned: bool = False
    hidden: bool = False
    custom_scripts: tuple[CustomScriptDef, ...] = ()
    script_order: tuple[str, ...] = ()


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
    """Theme and refresh behavior settings."""

    active_theme_id: str = "workbench-dark"
    external_theme_pack_path: str | None = None
    refresh_on_focus: bool = True
    sync_portfolio_on_startup: bool = False


@dataclass(frozen=True)
class UiState:
    """Non-critical persisted UI convenience state."""

    last_selected_project: str | None = None
    collapsed_categories: tuple[str, ...] = ()
    recent_projects: tuple[str, ...] = ()
    pinned_order: tuple[str, ...] = ()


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
            normalize_project_key(item) for item in config.ui_state.pinned_order if item.strip()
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
    """Persist custom display order for pinned projects without losing hidden/offline pins."""
    seen: set[str] = set()
    merged: list[str] = []
    for raw in ordered_keys:
        if not raw.strip():
            continue
        key = normalize_project_key(raw)
        if key not in seen:
            seen.add(key)
            merged.append(key)

    for raw in config.ui_state.pinned_order:
        if not raw.strip():
            continue
        key = normalize_project_key(raw)
        if key not in seen and config.project_overrides.get(key, ProjectOverride()).pinned:
            seen.add(key)
            merged.append(key)

    for raw_key, ov in sorted(config.project_overrides.items()):
        key = normalize_project_key(raw_key)
        if ov.pinned and key not in seen:
            seen.add(key)
            merged.append(key)

    return replace(
        config,
        ui_state=replace(config.ui_state, pinned_order=tuple(merged)),
    )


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
                name=proj_path.name,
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
            name=manual_path.name,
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
            overrides[key] = ProjectOverride(
                category=clean_cat,
                pinned=bool(item.get("pinned", False)),
                hidden=bool(item.get("hidden", False)),
                custom_scripts=tuple(custom_scripts),
                script_order=_str_list_allow_empty(item.get("scriptOrder"), ()),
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
    appearance = AppearanceConfig(
        active_theme_id=str(raw_app.get("activeThemeId") or "workbench-dark").strip()
        or "workbench-dark",
        external_theme_pack_path=clean_pack,
        refresh_on_focus=bool(raw_app.get("refreshOnFocus", True)),
        sync_portfolio_on_startup=bool(raw_app.get("syncPortfolioOnStartup", False)),
    )

    raw_ui = data.get("uiState") if isinstance(data.get("uiState"), dict) else {}
    last_sel = raw_ui.get("lastSelectedProject")
    clean_last = str(last_sel).strip() if isinstance(last_sel, str) and last_sel.strip() else None
    ui_state = UiState(
        last_selected_project=clean_last,
        collapsed_categories=_str_list_allow_empty(raw_ui.get("collapsedCategories"), ()),
        recent_projects=_str_list_allow_empty(raw_ui.get("recentProjects"), ()),
        pinned_order=tuple(
            dict.fromkeys(
                normalize_project_key(item)
                for item in _str_list_allow_empty(raw_ui.get("pinnedOrder"), ())
            )
        ),
    )

    return WorkspaceConfig(
        roots=tuple(roots),
        categories=tuple(categories),
        manual_projects=manual_projects,
        project_overrides=overrides,
        tools=tools,
        appearance=appearance,
        ui_state=ui_state,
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
                "category": ov.category,
                "pinned": ov.pinned,
                "hidden": ov.hidden,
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
            "activeThemeId": config.appearance.active_theme_id,
            "externalThemePackPath": config.appearance.external_theme_pack_path,
            "refreshOnFocus": config.appearance.refresh_on_focus,
            "syncPortfolioOnStartup": config.appearance.sync_portfolio_on_startup,
        },
        "uiState": {
            "lastSelectedProject": config.ui_state.last_selected_project,
            "collapsedCategories": list(config.ui_state.collapsed_categories),
            "recentProjects": list(config.ui_state.recent_projects),
            "pinnedOrder": list(config.ui_state.pinned_order),
        },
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
