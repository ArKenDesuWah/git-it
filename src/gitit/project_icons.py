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
_MANIFEST_CANDIDATES: tuple[str, ...] = (
    "manifest.json",
    "public/manifest.json",
    "src/manifest.json",
    "public/manifest.webmanifest",
    "public/site.webmanifest",
    "manifest.webmanifest",
    "site.webmanifest",
)
_ROOT_ICON_CANDIDATES: tuple[str, ...] = (
    "icon.svg",
    "app-icon.svg",
    "logo.svg",
    "favicon.svg",
    "icon.png",
    "app-icon.png",
    "logo.png",
    "apple-touch-icon.png",
    "favicon.png",
    "icon.ico",
    "app.ico",
    "favicon.ico",
    "app/icon.svg",
    "app/icon.png",
    "app/favicon.ico",
)
_DEDICATED_ICON_DIRS: tuple[str, ...] = (
    "public/icons",
    "icons",
    "assets/icons",
    "src/icons",
    "src/assets/icons",
    "static/icons",
    "resources/icons",
    "src-tauri/icons",
)
_GENERAL_ASSET_DIRS: tuple[str, ...] = (
    "assets",
    "resources",
    "images",
    "static",
    "public/images",
    "public/assets",
    "public",
    "src/assets",
    "docs/assets",
    "docs/images",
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
_HTML_CANDIDATES: tuple[str, ...] = ("index.html", "public/index.html")
_ICON_STEM_KEYWORDS: tuple[str, ...] = ("icon", "favicon", "emblem", "badge")
_CAMEL_BOUNDARY_RE = re.compile(r"([a-z0-9])([A-Z])")
_TOKEN_SPLIT_RE = re.compile(r"[-_\s.]+")
_SIZE_NUM_RE = re.compile(r"(?<!\d)(\d{2,4})(?:x\d{2,4})?(?!\d)")
_DRIVE_ABS_RE = re.compile(r"^[a-zA-Z]:")
_LINK_TAG_RE = re.compile(r"<link\b[^>]*>", re.IGNORECASE)
_ATTR_RE = re.compile(
    r"""([a-zA-Z_:][\w:.-]*)\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'=<>`]+))""",
)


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


def _extract_icon_size(text: str) -> int:
    """Extract largest plausible icon resolution (`16..1024`) from a filename stem or `sizes`."""
    lower = text.strip().lower()
    if lower == "any":
        return 1024
    best = 0
    for match in _SIZE_NUM_RE.finditer(lower):
        val = int(match.group(1))
        if 16 <= val <= 1024 and val > best:
            best = val
    return best


def _resolve_contained_file(project_root: Path, rel_path: str) -> Path | None:
    """Resolve `rel_path` strictly inside `project_root`, blocking traversal escapes."""
    clean = rel_path.strip().replace("\\", "/")
    if not clean or clean.startswith("/") or _DRIVE_ABS_RE.match(clean):
        return None
    if Path(clean).is_absolute():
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


def _resolve_contained_from_base(
    project_root: Path,
    base_dir: Path,
    raw_ref: str,
) -> Path | None:
    """Resolve relative or web-root (`/icons/...`) icon refs strictly inside `project_root`."""
    clean = raw_ref.strip().split("?", 1)[0].split("#", 1)[0].replace("\\", "/")
    if not clean or clean.startswith(("http://", "https://", "data:", "//")):
        return None
    if _DRIVE_ABS_RE.match(clean):
        return None

    try:
        root_resolved = project_root.resolve()
    except OSError:
        return None

    if clean.startswith("/"):
        stripped = clean.lstrip("/")
        if not stripped:
            return None
        probes = [
            base_dir / stripped,
            project_root / "public" / stripped,
            project_root / stripped,
        ]
    else:
        if Path(clean).is_absolute():
            return None
        probes = [base_dir / clean, project_root / clean]

    for candidate in probes:
        try:
            target = candidate.resolve()
            target.relative_to(root_resolved)
        except (OSError, ValueError):
            continue
        if target.is_file() and target.suffix.lower() in SUPPORTED_ICON_EXTENSIONS:
            return target
    return None


def _parse_manifest_icon_candidates(data: dict[str, object]) -> list[tuple[int, str]]:
    """Extract `(numeric_size_desc, rel_path)` candidates from extension or PWA manifests."""
    ranked: list[tuple[int, str]] = []

    def _add_dict(icon_map: object) -> None:
        if not isinstance(icon_map, dict):
            return
        for raw_k, rel in icon_map.items():
            if not isinstance(rel, str):
                continue
            key_str = str(raw_k).strip()
            size = int(key_str) if key_str.isdigit() else _extract_icon_size(rel)
            ranked.append((size, rel))

    raw_icons = data.get("icons")
    if isinstance(raw_icons, dict):
        _add_dict(raw_icons)
    elif isinstance(raw_icons, list):
        for item in raw_icons:
            if not isinstance(item, dict):
                continue
            src = item.get("src")
            if not isinstance(src, str) or not src.strip():
                continue
            sizes_str = str(item.get("sizes") or "")
            size = _extract_icon_size(sizes_str) or _extract_icon_size(src)
            ranked.append((size, src))

    for action_key in ("action", "browser_action"):
        action = data.get(action_key)
        if isinstance(action, dict):
            default_icon = action.get("default_icon")
            if isinstance(default_icon, str):
                ranked.append((_extract_icon_size(default_icon), default_icon))
            else:
                _add_dict(default_icon)

    ranked.sort(key=lambda pair: (-pair[0], pair[1].casefold()))
    return ranked


def _pick_manifest_icon(project_dir: Path) -> tuple[Path, str] | None:
    for rel_manifest in _MANIFEST_CANDIDATES:
        manifest = project_dir / rel_manifest
        if not manifest.is_file():
            continue
        try:
            data = json.loads(manifest.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(data, dict):
            continue
        for _size, rel in _parse_manifest_icon_candidates(data):
            resolved = _resolve_contained_from_base(project_dir, manifest.parent, rel)
            if resolved is not None:
                return resolved, f"{rel_manifest} ({rel.strip()})"
    return None


def _pick_package_json_icon(project_dir: Path) -> tuple[Path, str] | None:
    pkg_json = project_dir / "package.json"
    if not pkg_json.is_file():
        return None
    try:
        data = json.loads(pkg_json.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict):
        return None

    refs: list[str] = []
    top_icon = data.get("icon")
    if isinstance(top_icon, str) and top_icon.strip():
        refs.append(top_icon.strip())
    build_sec = data.get("build")
    if isinstance(build_sec, dict):
        b_icon = build_sec.get("icon")
        if isinstance(b_icon, str) and b_icon.strip():
            refs.append(b_icon.strip())
        for os_key in ("win", "mac", "linux"):
            os_sec = build_sec.get(os_key)
            if isinstance(os_sec, dict):
                os_icon = os_sec.get("icon")
                if isinstance(os_icon, str) and os_icon.strip():
                    refs.append(os_icon.strip())

    for rel in refs:
        resolved = _resolve_contained_file(project_dir, rel)
        if resolved is not None:
            return resolved, f"package.json ({rel})"
    return None


def _parse_html_attrs(tag: str) -> dict[str, str]:
    attrs: dict[str, str] = {}
    for match in _ATTR_RE.finditer(tag):
        key = match.group(1).lower()
        val = match.group(2) or match.group(3) or match.group(4) or ""
        attrs[key] = val.strip()
    return attrs


def _pick_html_favicon(project_dir: Path) -> tuple[Path, str] | None:
    candidates: list[tuple[int, int, int, str, Path, str]] = []
    for rel_html in _HTML_CANDIDATES:
        html_path = project_dir / rel_html
        if not html_path.is_file():
            continue
        try:
            content = html_path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for tag_match in _LINK_TAG_RE.finditer(content):
            attrs = _parse_html_attrs(tag_match.group(0))
            rel_val = attrs.get("rel", "").lower()
            href = attrs.get("href", "")
            if not href or "icon" not in rel_val:
                continue
            resolved = _resolve_contained_from_base(project_dir, html_path.parent, href)
            if resolved is None:
                continue
            is_default_vite = 1 if resolved.name.lower() == "vite.svg" else 0
            ext_rank = _EXT_RANK.get(resolved.suffix.lower(), 99)
            size = _extract_icon_size(attrs.get("sizes", "")) or _extract_icon_size(resolved.stem)
            eff_size = size if size > 0 else 128
            candidates.append(
                (is_default_vite, ext_rank, -eff_size, resolved.name.casefold(), resolved, rel_html)
            )

    if not candidates:
        return None
    candidates.sort()
    _, _, _, _, best_path, src_html = candidates[0]
    rel_label = _pick_relative_label(project_dir, best_path)
    return best_path, f"{src_html} ({rel_label})"


def _is_matching_icon_file(
    entry: Path,
    *,
    allow_any_ico: bool,
    allow_any_image: bool,
    name_slug: str,
) -> bool:
    ext = entry.suffix.lower()
    if ext not in SUPPORTED_ICON_EXTENSIONS:
        return False
    if allow_any_image:
        return True
    if allow_any_ico and ext == ".ico":
        return True
    stem = entry.stem.casefold()
    if any(kw in stem for kw in _ICON_STEM_KEYWORDS) or stem.startswith("logo"):
        return True
    if stem == "app":
        return True
    return bool(name_slug and stem == name_slug)


def _scan_asset_folder(
    folder: Path,
    *,
    allow_any_ico: bool = False,
    allow_any_image: bool = False,
    project_name: str = "",
) -> Path | None:
    if not folder.is_dir():
        return None
    try:
        entries = list(folder.iterdir())
    except OSError:
        return None

    name_slug = project_name.strip().casefold()
    candidates: list[Path] = []
    for entry in entries:
        try:
            if not entry.is_file():
                continue
        except OSError:
            continue
        if _is_matching_icon_file(
            entry,
            allow_any_ico=allow_any_ico,
            allow_any_image=allow_any_image,
            name_slug=name_slug,
        ):
            candidates.append(entry)

    if not candidates:
        return None

    def _rank(path: Path) -> tuple[int, int, str]:
        size = _extract_icon_size(path.stem)
        # Treat unsized icons (e.g. `icon.png`) as standard 128px so they beat 16px/32px thumbnails
        effective_size = size if size > 0 else 128
        return (_EXT_RANK.get(path.suffix.lower(), 99), -effective_size, path.name.casefold())

    candidates.sort(key=_rank)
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

    # 2. Explicit manifest icons (Chrome Ext manifest.json, PWA *.webmanifest) & package.json
    manifest_hit = _pick_manifest_icon(project_dir)
    if manifest_hit is not None:
        return ProjectIconResolution(
            kind=IconSourceKind.DETECTED,
            icon_path=manifest_hit[0],
            source_label=manifest_hit[1],
            crest=crest,
        )

    pkg_hit = _pick_package_json_icon(project_dir)
    if pkg_hit is not None:
        return ProjectIconResolution(
            kind=IconSourceKind.DETECTED,
            icon_path=pkg_hit[0],
            source_label=pkg_hit[1],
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

    # 4. Dedicated icons/, Python src/<pkg>, packaging/build, and general asset folders
    asset_probes: list[tuple[Path, bool, bool]] = [
        (project_dir / folder_name, True, True) for folder_name in _DEDICATED_ICON_DIRS
    ]
    src_dir = project_dir / "src"
    if src_dir.is_dir():
        try:
            sub_pkgs = sorted(
                (p for p in src_dir.iterdir() if p.is_dir() and not p.name.startswith(".")),
                key=lambda p: p.name.casefold(),
            )[:6]
        except OSError:
            sub_pkgs = []
        for pkg in sub_pkgs:
            asset_probes.append((pkg / "assets", True, False))
            asset_probes.append((pkg / "icons", True, True))
            asset_probes.append((pkg / "resources", True, False))
    asset_probes.extend(
        (project_dir / build_dir, True, False)
        for build_dir in ("packaging", "build", "build-resources")
    )
    asset_probes.extend(
        (project_dir / folder_name, False, False) for folder_name in _GENERAL_ASSET_DIRS
    )

    for folder, allow_any_ico, allow_any_image in asset_probes:
        hit = _scan_asset_folder(
            folder,
            allow_any_ico=allow_any_ico,
            allow_any_image=allow_any_image,
            project_name=project_dir.name,
        )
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

    # 6. index.html <link rel="icon"> fallback
    html_hit = _pick_html_favicon(project_dir)
    if html_hit is not None:
        return ProjectIconResolution(
            kind=IconSourceKind.DETECTED,
            icon_path=html_hit[0],
            source_label=html_hit[1],
            crest=crest,
        )

    # 7. Stack-differentiated RPG geometric crest fallback
    return ProjectIconResolution(
        kind=IconSourceKind.CREST,
        icon_path=None,
        source_label=f"{crest.stack_label} Crest",
        crest=crest,
    )
