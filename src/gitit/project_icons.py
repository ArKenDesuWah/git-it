"""Pure-Python project icon detection and stack-differentiated RPG crest specs."""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

SUPPORTED_ICON_EXTENSIONS: frozenset[str] = frozenset(
    {".svg", ".png", ".ico", ".webp", ".jpg", ".jpeg"}
)
_EXT_RANK: dict[str, int] = {
    ".svg": 0,
    ".png": 1,
    ".webp": 2,
    ".ico": 3,
    ".jpg": 4,
    ".jpeg": 5,
}
_ROOT_ICON_CANDIDATES: tuple[str, ...] = (
    "icon.svg",
    "app-icon.svg",
    "logo.svg",
    "icon.png",
    "app-icon.png",
    "logo.png",
    "icon.ico",
    "app.ico",
)
_WEB_ICON_CANDIDATES: tuple[str, ...] = (
    "public/icon.svg",
    "public/logo.svg",
    "public/favicon.svg",
    "public/icon.png",
    "public/apple-touch-icon.png",
    "public/favicon.png",
    "public/favicon.ico",
    "src/assets/icon.svg",
    "src/assets/logo.svg",
    "src/assets/icon.png",
    "src/assets/logo.png",
)
_TOP_ASSET_DIRS: tuple[str, ...] = ("assets", "resources", "images")
_CAMEL_BOUNDARY_RE = re.compile(r"([a-z0-9])([A-Z])")
_TOKEN_SPLIT_RE = re.compile(r"[-_\s.]+")


class StackCrestStyle(StrEnum):
    """Outer geometric frame and vector glyph theme matched to a project's tech stack."""

    PYTHON = "python"
    WEB = "web"
    EXTENSION = "extension"
    SYSTEMS = "systems"
    GENERIC = "generic"


class IconSourceKind(StrEnum):
    """Origin of a resolved project icon."""

    CUSTOM = "custom"
    DETECTED = "detected"
    CREST = "crest"


@dataclass(frozen=True)
class CrestSpec:
    """Stack-differentiated fallback emblem specification."""

    monogram: str
    style: StackCrestStyle
    stack_label: str
    bg_start: str
    bg_end: str
    rim_color: str
    accent_color: str


@dataclass(frozen=True)
class ProjectIconResolution:
    """Resolved icon file or fallback RPG crest specification for a project."""

    kind: IconSourceKind
    icon_path: Path | None
    source_label: str
    crest: CrestSpec


def derive_monogram(project_name: str) -> str:
    """Derive a concise 1-2 character uppercase monogram from a project name."""
    cleaned = project_name.strip()
    if not cleaned:
        return "✦"

    expanded = _CAMEL_BOUNDARY_RE.sub(r"\1 \2", cleaned)
    tokens = [
        "".join(ch for ch in part if ch.isalnum()) for part in _TOKEN_SPLIT_RE.split(expanded)
    ]
    tokens = [tok for tok in tokens if tok]

    if len(tokens) >= 2:
        return (tokens[0][0] + tokens[1][0]).upper()
    if len(tokens) == 1:
        token = tokens[0]
        return token[:2].upper()
    return "✦"


def build_fallback_crest(project_name: str, stack_tags: Sequence[str] = ()) -> CrestSpec:
    """Build a stack-differentiated RPG crest spec for projects without an icon file."""
    monogram = derive_monogram(project_name)
    tag_set = {t.strip() for t in stack_tags if t.strip()}

    if "Chrome Ext" in tag_set:
        return CrestSpec(
            monogram=monogram,
            style=StackCrestStyle.EXTENSION,
            stack_label="Chrome Ext",
            bg_start="#2C2140",
            bg_end="#191427",
            rim_color="#C9B8F5",
            accent_color="#F29A30",
        )
    if "Python/uv" in tag_set or "Python" in tag_set:
        label = "Python/uv" if "Python/uv" in tag_set else "Python"
        return CrestSpec(
            monogram=monogram,
            style=StackCrestStyle.PYTHON,
            stack_label=label,
            bg_start="#1E2840",
            bg_end="#141827",
            rim_color="#7CC5F8",
            accent_color="#F29A30",
        )
    for web_tag in ("React/Vite", "Vite", "Web", "Node"):
        if web_tag in tag_set:
            return CrestSpec(
                monogram=monogram,
                style=StackCrestStyle.WEB,
                stack_label=web_tag,
                bg_start="#172E38",
                bg_end="#121E28",
                rim_color="#6FE3D2",
                accent_color="#7CC5F8",
            )
    for sys_tag in ("Rust", "Go"):
        if sys_tag in tag_set:
            return CrestSpec(
                monogram=monogram,
                style=StackCrestStyle.SYSTEMS,
                stack_label=sys_tag,
                bg_start="#2F2126",
                bg_end="#1A1318",
                rim_color="#F29A30",
                accent_color="#F16B6F",
            )

    fallback_label = next(iter(stack_tags), "Git") if stack_tags else "Git"
    return CrestSpec(
        monogram=monogram,
        style=StackCrestStyle.GENERIC,
        stack_label=fallback_label,
        bg_start="#271F37",
        bg_end="#161222",
        rim_color="#F29A30",
        accent_color="#E1DBEF",
    )


def _resolve_contained_file(project_root: Path, rel_path: str) -> Path | None:
    """Resolve `rel_path` strictly inside `project_root`, blocking traversal escapes."""
    clean = rel_path.strip().replace("\\", "/")
    if not clean or Path(clean).is_absolute():
        return None
    try:
        root_resolved = project_root.resolve()
        target = (root_resolved / clean).resolve()
        target.relative_to(root_resolved)
    except (OSError, ValueError):
        return None
    if not target.is_file() or target.suffix.lower() not in SUPPORTED_ICON_EXTENSIONS:
        return None
    return target


def _pick_manifest_icon(project_dir: Path) -> tuple[Path, str] | None:
    manifest = project_dir / "manifest.json"
    if not manifest.is_file():
        return None
    try:
        data = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    icons = data.get("icons")
    if not isinstance(icons, dict):
        return None

    def _sort_key(item: tuple[object, object]) -> tuple[int, str]:
        raw_k = str(item[0])
        return (-(int(raw_k)) if raw_k.isdigit() else 0, raw_k)

    for _size_key, rel in sorted(icons.items(), key=_sort_key):
        if not isinstance(rel, str):
            continue
        resolved = _resolve_contained_file(project_dir, rel)
        if resolved is not None:
            return resolved, f"manifest.json ({rel.strip()})"
    return None


def _scan_asset_folder(folder: Path, *, allow_any_ico: bool = False) -> Path | None:
    if not folder.is_dir():
        return None
    try:
        entries = list(folder.iterdir())
    except OSError:
        return None

    candidates: list[Path] = []
    for entry in entries:
        try:
            if not entry.is_file():
                continue
        except OSError:
            continue
        ext = entry.suffix.lower()
        if ext not in SUPPORTED_ICON_EXTENSIONS:
            continue
        stem = entry.stem.casefold()
        if "icon" in stem or stem.startswith("logo") or (allow_any_ico and ext == ".ico"):
            candidates.append(entry)

    if not candidates:
        return None
    candidates.sort(key=lambda p: (_EXT_RANK.get(p.suffix.lower(), 99), p.name.casefold()))
    return candidates[0]


def _pick_relative_label(project_root: Path, icon_path: Path) -> str:
    try:
        return icon_path.resolve().relative_to(project_root.resolve()).as_posix()
    except (OSError, ValueError):
        return icon_path.name


def resolve_project_icon(
    project_dir: Path,
    stack_tags: Sequence[str] = (),
    *,
    custom_icon: str | None = None,
) -> ProjectIconResolution:
    """Resolve custom override, auto-detected icon file, or stack-differentiated crest."""
    crest = build_fallback_crest(project_dir.name, stack_tags)

    # 1. Local custom override (never mutates repo)
    if custom_icon and custom_icon.strip():
        raw_path = Path(custom_icon.strip()).expanduser()
        candidates = [raw_path] if raw_path.is_absolute() else [project_dir / raw_path, raw_path]
        for candidate in candidates:
            try:
                if candidate.is_file() and candidate.suffix.lower() in SUPPORTED_ICON_EXTENSIONS:
                    return ProjectIconResolution(
                        kind=IconSourceKind.CUSTOM,
                        icon_path=candidate.resolve(),
                        source_label="Custom icon",
                        crest=crest,
                    )
            except OSError:
                continue

    # 2. Chrome Extension manifest.json icons (highest numeric resolution)
    manifest_hit = _pick_manifest_icon(project_dir)
    if manifest_hit is not None:
        return ProjectIconResolution(
            kind=IconSourceKind.DETECTED,
            icon_path=manifest_hit[0],
            source_label=manifest_hit[1],
            crest=crest,
        )

    # 3. Root well-known icon files
    for rel in _ROOT_ICON_CANDIDATES:
        resolved = _resolve_contained_file(project_dir, rel)
        if resolved is not None:
            return ProjectIconResolution(
                kind=IconSourceKind.DETECTED,
                icon_path=resolved,
                source_label=rel,
                crest=crest,
            )

    # 4. Asset folders: src/<pkg>/assets, packaging/, assets/, resources/, images/
    asset_probes: list[tuple[Path, bool]] = []
    src_dir = project_dir / "src"
    if src_dir.is_dir():
        try:
            sub_pkgs = sorted(
                (p for p in src_dir.iterdir() if p.is_dir() and not p.name.startswith(".")),
                key=lambda p: p.name.casefold(),
            )[:6]
        except OSError:
            sub_pkgs = []
        asset_probes.extend((pkg / "assets", True) for pkg in sub_pkgs)
    asset_probes.append((project_dir / "packaging", True))
    asset_probes.extend((project_dir / folder_name, False) for folder_name in _TOP_ASSET_DIRS)

    for folder, allow_any_ico in asset_probes:
        hit = _scan_asset_folder(folder, allow_any_ico=allow_any_ico)
        if hit is not None:
            rel_label = _pick_relative_label(project_dir, hit)
            contained = _resolve_contained_file(project_dir, rel_label)
            if contained is not None:
                return ProjectIconResolution(
                    kind=IconSourceKind.DETECTED,
                    icon_path=contained,
                    source_label=rel_label,
                    crest=crest,
                )

    # 5. Web / Vite standard favicon & src/assets paths
    for rel in _WEB_ICON_CANDIDATES:
        resolved = _resolve_contained_file(project_dir, rel)
        if resolved is not None:
            return ProjectIconResolution(
                kind=IconSourceKind.DETECTED,
                icon_path=resolved,
                source_label=rel,
                crest=crest,
            )

    # 6. Stack-differentiated RPG geometric crest fallback
    return ProjectIconResolution(
        kind=IconSourceKind.CREST,
        icon_path=None,
        source_label=f"{crest.stack_label} Crest",
        crest=crest,
    )
