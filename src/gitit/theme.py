"""Pure-Python theme token model, QSS compiler, and Theme Pack loader seam."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

_SAFE_COLOR_RE = re.compile(
    r"^(#[0-9a-fA-F]{3,8}|rgba?\(\s*\d+\s*,\s*\d+\s*,\s*\d+(?:\s*,\s*[0-9.]+)?\s*\))$"
)
_SAFE_FONT_RE = re.compile(r'^[A-Za-z0-9 _,"\'().-]+$')


@dataclass(frozen=True)
class ThemeTokens:
    """Platform-agnostic semantic design tokens compiled into Qt QSS."""

    id: str
    name: str
    mode: str  # "dark" | "light"
    bg_canvas: str
    bg_surface: str
    bg_elevated: str
    bg_input: str
    bg_hover: str
    bg_selected: str
    border_subtle: str
    border_strong: str
    text_primary: str
    text_secondary: str
    text_muted: str
    accent_primary: str
    accent_hover: str
    accent_soft_bg: str
    accent_text: str
    status_success: str
    status_success_bg: str
    status_warning: str
    status_warning_bg: str
    status_danger: str
    status_danger_bg: str
    status_info: str
    diff_add_bg: str
    diff_add_fg: str
    diff_del_bg: str
    diff_del_fg: str
    diff_hunk_bg: str
    diff_hunk_fg: str
    font_ui: str = '"Segoe UI", "Microsoft JhengHei UI", sans-serif'
    font_mono: str = '"Cascadia Code", "JetBrains Mono", Consolas, monospace'
    radius_sm: int = 5
    radius_md: int = 8
    assets: dict[str, Path] = field(default_factory=dict)


WORKBENCH_DARK = ThemeTokens(
    id="workbench-dark",
    name="Workbench Dark",
    mode="dark",
    bg_canvas="#111318",
    bg_surface="#161920",
    bg_elevated="#1c212c",
    bg_input="#101319",
    bg_hover="#212836",
    bg_selected="#1e2738",
    border_subtle="#252b37",
    border_strong="#343e52",
    text_primary="#f0f6fc",
    text_secondary="#c5d0df",
    text_muted="#7c889c",
    accent_primary="#2d63d4",
    accent_hover="#3a74ea",
    accent_soft_bg="#223454",
    accent_text="#ffffff",
    status_success="#56d364",
    status_success_bg="#1b3024",
    status_warning="#e3b341",
    status_warning_bg="#332814",
    status_danger="#f85149",
    status_danger_bg="#3a191e",
    status_info="#6cb0ff",
    diff_add_bg="#132a20",
    diff_add_fg="#7ee787",
    diff_del_bg="#2f161b",
    diff_del_fg="#ffa198",
    diff_hunk_bg="#172233",
    diff_hunk_fg="#79c0ff",
)

WORKBENCH_LIGHT = ThemeTokens(
    id="workbench-light",
    name="Workbench Light",
    mode="light",
    bg_canvas="#f6f8fa",
    bg_surface="#ffffff",
    bg_elevated="#eef2f6",
    bg_input="#ffffff",
    bg_hover="#e7edf4",
    bg_selected="#e5effd",
    border_subtle="#d8dee6",
    border_strong="#b6c2d1",
    text_primary="#111827",
    text_secondary="#374151",
    text_muted="#64748b",
    accent_primary="#2563eb",
    accent_hover="#1d4ed8",
    accent_soft_bg="#dbeafe",
    accent_text="#ffffff",
    status_success="#15803d",
    status_success_bg="#dcfce7",
    status_warning="#b45309",
    status_warning_bg="#fef3c7",
    status_danger="#b91c1c",
    status_danger_bg="#fee2e2",
    status_info="#1d4ed8",
    diff_add_bg="#e6ffec",
    diff_add_fg="#116329",
    diff_del_bg="#ffebe9",
    diff_del_fg="#82071e",
    diff_hunk_bg="#ddf4ff",
    diff_hunk_fg="#0550ae",
)

TWILIGHT_FORGE = ThemeTokens(
    id="twilight-forge",
    name="✦ Twilight Forge",
    mode="dark",
    bg_canvas="#12101B",
    bg_surface="#1B1727",
    bg_elevated="#252036",
    bg_input="#151220",
    bg_hover="#2D2642",
    bg_selected="#31294A",
    border_subtle="#2E2842",
    border_strong="#575068",
    text_primary="#F2EEF9",
    text_secondary="#E1DBEF",
    text_muted="#A39BB8",
    accent_primary="#F29A30",
    accent_hover="#F8B04A",
    accent_soft_bg="#2F2438",
    accent_text="#16111D",
    status_success="#4CC38A",
    status_success_bg="#172B24",
    status_warning="#F29A30",
    status_warning_bg="#312319",
    status_danger="#F16B6F",
    status_danger_bg="#361923",
    status_info="#7CC5F8",
    diff_add_bg="#152B24",
    diff_add_fg="#7EE787",
    diff_del_bg="#311722",
    diff_del_fg="#FFA198",
    diff_hunk_bg="#1D253B",
    diff_hunk_fg="#7CC5F8",
    radius_sm=7,
    radius_md=12,
)

LAVENDER_ATELIER = ThemeTokens(
    id="lavender-atelier",
    name="☀ Lavender Atelier",
    mode="light",
    bg_canvas="#F4F1FA",
    bg_surface="#EFEBF8",
    bg_elevated="#FFFFFF",
    bg_input="#FFFFFF",
    bg_hover="#E6DFF3",
    bg_selected="#E1D6F5",
    border_subtle="#D5CBE8",
    border_strong="#575068",
    text_primary="#1C1726",
    text_secondary="#322A42",
    text_muted="#575068",
    accent_primary="#F29A30",
    accent_hover="#E0861C",
    accent_soft_bg="#FDE8C8",
    accent_text="#16111D",
    status_success="#1A7F54",
    status_success_bg="#DCFCE7",
    status_warning="#B45309",
    status_warning_bg="#FEF3C7",
    status_danger="#B91C1C",
    status_danger_bg="#FEE2E2",
    status_info="#1F689F",
    diff_add_bg="#E6FFEC",
    diff_add_fg="#116329",
    diff_del_bg="#FFEBE9",
    diff_del_fg="#82071E",
    diff_hunk_bg="#E4F0FF",
    diff_hunk_fg="#1F689F",
    radius_sm=7,
    radius_md=12,
)

DEFAULT_THEME_ID = TWILIGHT_FORGE.id

BUILTIN_THEMES: dict[str, ThemeTokens] = {
    TWILIGHT_FORGE.id: TWILIGHT_FORGE,
    LAVENDER_ATELIER.id: LAVENDER_ATELIER,
    WORKBENCH_DARK.id: WORKBENCH_DARK,
    WORKBENCH_LIGHT.id: WORKBENCH_LIGHT,
}

_COLOR_TOKEN_FIELDS = frozenset(
    {
        "bg_canvas",
        "bg_surface",
        "bg_elevated",
        "bg_input",
        "bg_hover",
        "bg_selected",
        "border_subtle",
        "border_strong",
        "text_primary",
        "text_secondary",
        "text_muted",
        "accent_primary",
        "accent_hover",
        "accent_soft_bg",
        "accent_text",
        "status_success",
        "status_success_bg",
        "status_warning",
        "status_warning_bg",
        "status_danger",
        "status_danger_bg",
        "status_info",
        "diff_add_bg",
        "diff_add_fg",
        "diff_del_bg",
        "diff_del_fg",
        "diff_hunk_bg",
        "diff_hunk_fg",
    }
)


def get_builtin_theme(theme_id: str) -> ThemeTokens:
    """Return a built-in ThemeTokens preset, falling back to Twilight Forge."""
    return BUILTIN_THEMES.get(theme_id, TWILIGHT_FORGE)


def _flatten_tokens(raw_tokens: Any) -> dict[str, Any]:
    """Accept either flat snake_case keys or nested dot groups (e.g. bg.canvas)."""
    if not isinstance(raw_tokens, dict):
        return {}
    flat: dict[str, Any] = {}
    for key, value in raw_tokens.items():
        if isinstance(value, dict):
            for sub_key, sub_val in value.items():
                flat[f"{key}_{sub_key}"] = sub_val
        else:
            flat[str(key).replace(".", "_")] = value
    return flat


def _resolve_safe_asset(pack_root: Path, rel_path: str) -> Path | None:
    """Resolve an asset path strictly inside `pack_root` (blocks path traversal)."""
    candidate_raw = Path(rel_path)
    if candidate_raw.is_absolute():
        return None
    try:
        resolved_root = pack_root.resolve()
        resolved_target = (resolved_root / candidate_raw).resolve()
        resolved_target.relative_to(resolved_root)
    except (OSError, ValueError):
        return None
    if not resolved_target.is_file():
        return None
    return resolved_target


def load_theme_pack(pack_dir: Path) -> tuple[ThemeTokens | None, str | None]:
    """Load an external theme pack folder (`theme.json` + optional `assets/`)."""
    root = pack_dir.expanduser()
    manifest = root / "theme.json"
    if not manifest.is_file():
        return None, f"找不到主題描述檔：{manifest}"

    try:
        data = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return None, f"主題檔解析失敗：{exc}"

    if not isinstance(data, dict):
        return None, "theme.json 根層級必須為 JSON 物件。"

    schema_ver = data.get("schemaVersion", 1)
    if schema_ver != 1:
        return None, f"不支援的 Theme Pack schemaVersion：{schema_ver}"

    mode = str(data.get("mode", "dark")).strip().lower()
    base = LAVENDER_ATELIER if mode == "light" else TWILIGHT_FORGE

    updates: dict[str, Any] = {
        "id": str(data.get("id") or root.name).strip() or root.name,
        "name": str(data.get("name") or root.name).strip() or root.name,
        "mode": "light" if mode == "light" else "dark",
    }

    flat = _flatten_tokens(data.get("tokens"))
    for field_name in _COLOR_TOKEN_FIELDS:
        val = flat.get(field_name)
        if isinstance(val, str) and _SAFE_COLOR_RE.match(val.strip()):
            updates[field_name] = val.strip()

    for font_field in ("font_ui", "font_mono"):
        val = flat.get(font_field)
        if isinstance(val, str) and _SAFE_FONT_RE.match(val.strip()):
            updates[font_field] = val.strip()

    for radius_field in ("radius_sm", "radius_md"):
        val = flat.get(radius_field)
        if isinstance(val, int) and 0 <= val <= 20:
            updates[radius_field] = val

    resolved_assets: dict[str, Path] = {}
    raw_assets = data.get("assets")
    if isinstance(raw_assets, dict):
        for slot, rel in raw_assets.items():
            if not isinstance(rel, str) or not rel.strip():
                continue
            safe_path = _resolve_safe_asset(root, rel.strip())
            if safe_path is not None:
                resolved_assets[str(slot)] = safe_path
    updates["assets"] = resolved_assets

    return replace(base, **updates), None


def resolve_theme(
    active_theme_id: str,
    external_pack_path: str | Path | None = None,
) -> tuple[ThemeTokens, str | None]:
    """Resolve active theme from optional external pack with graceful built-in fallback."""
    if external_pack_path:
        pack_tokens, err = load_theme_pack(Path(external_pack_path))
        if pack_tokens is not None:
            return pack_tokens, None
        return get_builtin_theme(active_theme_id), err
    return get_builtin_theme(active_theme_id), None


def compile_qss(tokens: ThemeTokens) -> str:
    """Compile semantic ThemeTokens into the single authoritative Qt stylesheet."""
    t = tokens
    return f"""
QMainWindow, QDialog {{
    background-color: {t.bg_canvas};
    color: {t.text_primary};
    font-family: {t.font_ui};
    font-size: 13px;
}}

QWidget {{
    color: {t.text_primary};
    font-family: {t.font_ui};
}}

QFrame#topBar {{
    background-color: {t.bg_surface};
    border-bottom: 1px solid {t.border_subtle};
}}

QPushButton#winControlBtn, QPushButton#winCloseBtn {{
    background: transparent;
    border: none;
    border-radius: 0px;
    color: {t.text_secondary};
    font-size: 13px;
    padding: 0px;
    min-width: 42px;
    max-width: 42px;
    min-height: 43px;
    max-height: 43px;
}}
QPushButton#winControlBtn:hover {{
    background-color: {t.bg_hover};
    color: {t.text_primary};
}}
QPushButton#winCloseBtn:hover {{
    background-color: #E81123;
    color: #FFFFFF;
}}

QFrame#topBarDivider {{
    background-color: {t.border_subtle};
    min-width: 1px;
    max-width: 1px;
    margin-top: 10px;
    margin-bottom: 10px;
}}

QFrame#portfolioPanel {{
    background-color: {t.bg_surface};
    border-right: 1px solid {t.border_subtle};
}}

QFrame#projectHeader, QFrame#stageHero {{
    background-color: {t.bg_surface};
    border-bottom: 1px solid {t.border_subtle};
}}

QScrollArea#libraryScroll {{
    background-color: transparent;
    border: none;
}}

QWidget#libraryWallHost, QWidget#overviewScrollHost {{
    background-color: transparent;
}}

QFrame#gameCard {{
    background-color: {t.bg_elevated};
    border: 1px solid {t.border_subtle};
    border-radius: {t.radius_md}px;
}}
QFrame#gameCard[pinned="true"] {{
    border: 1px solid {t.border_strong};
    border-top: 2px solid {t.accent_primary};
}}
QFrame#gameCard:hover {{
    background-color: {t.bg_hover};
    border: 1px solid {t.accent_primary};
}}

QFrame#gameFolderCard {{
    background-color: transparent;
    border: none;
}}
QFrame#gameFolderCard QLabel {{
    background-color: transparent;
}}

QFrame#folderIconWell {{
    background-color: {t.bg_canvas};
    border: 1px solid {t.border_subtle};
    border-radius: {t.radius_sm + 2}px;
}}
QFrame#folderIconWell QLabel {{
    background-color: transparent;
}}

QLabel#badgeFolder {{
    font-size: 10px;
    font-weight: 700;
    color: {t.accent_primary};
    background-color: {t.accent_soft_bg};
    border: 1px solid {t.border_strong};
    border-radius: 4px;
    padding: 1px 6px;
}}

QLabel#badgeLaunch {{
    font-size: 10px;
    font-weight: 700;
    color: {t.accent_text};
    background-color: {t.accent_primary};
    border-radius: 4px;
    padding: 1px 6px;
}}

QFrame#dossierCard {{
    background-color: {t.bg_surface};
    border: 1px solid {t.border_subtle};
    border-radius: {t.radius_md}px;
}}

QFrame#dossierHeader {{
    background-color: {t.bg_elevated};
    border-bottom: 1px solid {t.border_subtle};
    border-top-left-radius: {t.radius_md}px;
    border-top-right-radius: {t.radius_md}px;
}}

QTextBrowser#readmeBrowser {{
    background-color: transparent;
    border: none;
    color: {t.text_secondary};
    padding: 6px;
}}

QFrame#card, QFrame#consoleCard, QFrame#composerBox, QFrame#metaCard, QFrame#settingsCard {{
    background-color: {t.bg_surface};
    border: 1px solid {t.border_subtle};
    border-radius: {t.radius_md}px;
}}

QFrame#consoleCard[running="true"] {{
    border: 1.5px solid {t.status_warning};
}}

QFrame#consolePromptBar {{
    background-color: {t.bg_input};
    border: 1px solid {t.border_subtle};
    border-radius: {t.radius_sm}px;
}}

QLabel#consolePromptBadge {{
    font-family: {t.font_mono};
    font-size: 11px;
    font-weight: 700;
    padding: 2px 6px;
    border-radius: 4px;
}}
QLabel#consolePromptBadge[state="idle"] {{
    color: {t.text_secondary};
    background-color: {t.bg_elevated};
}}
QLabel#consolePromptBadge[state="running"] {{
    color: {t.status_warning};
    background-color: {t.status_warning_bg};
}}
QLabel#consolePromptBadge[state="done"] {{
    color: {t.status_success};
    background-color: {t.status_success_bg};
}}
QLabel#consolePromptBadge[state="error"] {{
    color: {t.status_danger};
    background-color: {t.status_danger_bg};
}}

QLineEdit#consolePromptInput {{
    font-family: {t.font_mono};
    font-size: 12px;
    background-color: transparent;
    border: none;
    padding: 3px 4px;
}}

QFrame#previewBox {{
    background-color: {t.bg_input};
    border: 1px solid {t.border_strong};
    border-radius: {t.radius_sm}px;
}}

QFrame#toastPopup {{
    background-color: {t.bg_elevated};
    border: 1.5px solid {t.border_strong};
    border-radius: {t.radius_md}px;
}}
QFrame#toastPopup[tone="error"] {{
    background-color: {t.status_danger_bg};
    border: 1.5px solid {t.status_danger};
}}
QFrame#toastPopup[tone="success"] {{
    background-color: {t.status_success_bg};
    border: 1.5px solid {t.status_success};
}}
QFrame#toastPopup[tone="warning"] {{
    background-color: {t.status_warning_bg};
    border: 1.5px solid {t.status_warning};
}}
QFrame#toastPopup QLabel {{
    background-color: transparent;
    color: {t.text_primary};
}}
QLabel#toastToneGlyph {{
    font-size: 13px;
    font-weight: 700;
}}
QFrame#toastPopup[tone="info"] QLabel#toastToneGlyph {{
    color: {t.accent_primary};
}}
QFrame#toastPopup[tone="success"] QLabel#toastToneGlyph {{
    color: {t.status_success};
}}
QFrame#toastPopup[tone="warning"] QLabel#toastToneGlyph {{
    color: {t.status_warning};
}}
QFrame#toastPopup[tone="error"] QLabel#toastToneGlyph {{
    color: {t.status_danger};
}}
QPushButton#toastCloseBtn {{
    min-width: 26px;
    max-width: 26px;
    min-height: 26px;
    max-height: 26px;
    padding: 0px;
    border-radius: 6px;
    font-size: 13px;
    font-weight: 700;
    background-color: transparent;
    border: 1px solid transparent;
    color: {t.text_secondary};
}}
QPushButton#toastCloseBtn:hover {{
    background-color: {t.bg_hover};
    border-color: {t.border_strong};
    color: {t.text_primary};
}}

QFrame#selectionActionBar {{
    background-color: {t.bg_elevated};
    border: 1.5px solid {t.status_info};
    border-radius: {t.radius_md}px;
}}
QFrame#selectionActionBar QLabel {{
    background-color: transparent;
    color: {t.text_primary};
    font-weight: 700;
}}

QLabel#sectionTitle {{
    color: {t.text_muted};
    font-size: 11px;
    font-weight: 700;
}}

QLabel#brandTitle {{
    color: {t.text_primary};
    font-size: 14px;
    font-weight: 700;
}}

QLabel#cardTitle, QLabel#sectionHeading {{
    color: {t.text_primary};
    font-weight: 600;
}}

QLabel#commitSubject {{
    color: {t.text_primary};
    font-size: 14px;
    font-weight: 700;
}}

QPlainTextEdit#errorDetailViewer {{
    font-family: {t.font_mono};
    font-size: 11px;
    background-color: {t.bg_canvas};
    color: {t.text_secondary};
    border: 1px solid {t.border_subtle};
    border-radius: {t.radius_sm}px;
    padding: 4px 6px;
}}

QLabel#projectTitle {{
    color: {t.text_primary};
    font-size: 19px;
    font-weight: 700;
}}

QLabel#libraryTitle, QLabel#heroTitle {{
    color: {t.text_primary};
    font-size: 24px;
    font-weight: 700;
}}

QLabel#crumbPill {{
    background-color: {t.bg_elevated};
    color: {t.accent_primary};
    border: 1px solid {t.border_strong};
    border-radius: 10px;
    padding: 2px 10px;
    font-size: 11px;
    font-weight: 700;
}}

QToolButton#runningAlertPill {{
    background-color: {t.status_warning_bg};
    color: {t.status_warning};
    border: 1px solid {t.status_warning};
    border-radius: 10px;
    padding: 2px 10px;
    font-size: 11px;
    font-weight: 700;
}}
QToolButton#runningAlertPill:hover {{
    background-color: {t.status_warning};
    color: {t.accent_text};
}}
QToolButton#runningAlertPill::menu-indicator {{
    image: none;
    width: 0px;
}}

QLabel#badgeRemote {{
    font-size: 11px;
    font-weight: 600;
    color: {t.status_info};
    background-color: {t.accent_soft_bg};
    border: 1px solid {t.status_info};
    border-radius: 10px;
    padding: 1px 8px;
}}

QLabel#badgeLocal {{
    font-size: 11px;
    color: {t.text_muted};
    background-color: {t.bg_input};
    border: 1px solid {t.border_strong};
    border-radius: 10px;
    padding: 1px 8px;
}}

QLabel#badgeCrest {{
    font-size: 10px;
    color: {t.text_secondary};
    background-color: {t.bg_input};
    border: 1px dashed {t.border_strong};
    border-radius: 4px;
    padding: 1px 5px;
}}

QLabel#statusPill {{
    font-family: {t.font_mono};
    font-size: 11px;
    color: {t.text_secondary};
    background-color: {t.bg_input};
    border: 1px solid {t.border_subtle};
    border-radius: 11px;
    padding: 2px 9px;
}}

QLabel#mutedText {{
    color: {t.text_muted};
    font-size: 12px;
}}

QLabel#monoText {{
    font-family: {t.font_mono};
    color: {t.text_secondary};
    font-size: 12px;
}}

QLabel#badgeStack {{
    font-family: {t.font_mono};
    font-size: 11px;
    color: {t.status_info};
    background-color: {t.accent_soft_bg};
    border-radius: 4px;
    padding: 2px 7px;
}}

QLabel#badgeDirty {{
    font-size: 11px;
    color: {t.status_warning};
    background-color: {t.status_warning_bg};
    border-radius: 4px;
    padding: 2px 7px;
}}

QLabel#badgeClean {{
    font-size: 11px;
    color: {t.status_success};
    background-color: {t.status_success_bg};
    border-radius: 4px;
    padding: 2px 7px;
}}

QLabel#validationLabel[status="valid"] {{
    color: {t.status_success};
    font-size: 11px;
}}
QLabel#validationLabel[status="invalid"] {{
    color: {t.status_danger};
    font-size: 11px;
}}

QLineEdit, QComboBox, QSpinBox, QPlainTextEdit, QTextEdit {{
    background-color: {t.bg_input};
    color: {t.text_primary};
    border: 1px solid {t.border_subtle};
    border-radius: {t.radius_sm}px;
    padding: 5px 8px;
    selection-background-color: {t.accent_primary};
    selection-color: {t.accent_text};
}}

QLineEdit:focus, QComboBox:focus, QPlainTextEdit:focus, QSpinBox:focus {{
    border: 1px solid {t.accent_primary};
}}

QLineEdit:disabled, QComboBox:disabled, QSpinBox:disabled {{
    background-color: {t.bg_surface};
    color: {t.text_muted};
    border: 1px solid {t.border_subtle};
}}

QPlainTextEdit#diffViewer,
QPlainTextEdit#statViewer,
QPlainTextEdit#filePreviewViewer,
QPlainTextEdit#consoleViewer {{
    font-family: {t.font_mono};
    font-size: 12px;
    background-color: {t.bg_canvas};
    border: 1px solid {t.border_subtle};
    border-radius: {t.radius_sm}px;
    padding: 6px;
}}

QTextEdit#markdownEditor {{
    font-family: {t.font_ui};
    color: {t.text_primary};
    background-color: {t.bg_canvas};
    border: 1px solid {t.border_subtle};
    border-radius: {t.radius_sm}px;
    padding: 12px 16px;
}}

QFrame#scriptRow, QFrame#toolRow {{
    background-color: {t.bg_elevated};
    border: 1px solid {t.border_subtle};
    border-radius: {t.radius_sm}px;
}}

QPushButton[variant="danger"] {{
    background-color: {t.status_danger_bg};
    color: {t.status_danger};
    border: 1px solid {t.status_danger};
    font-weight: 600;
}}
QPushButton[variant="danger"]:hover {{
    background-color: {t.status_danger};
    color: {t.accent_text};
}}
QPushButton[variant="danger"]:disabled {{
    background-color: {t.bg_surface};
    color: {t.text_muted};
    border-color: {t.border_subtle};
}}

QPushButton[variant="accentSoft"] {{
    background-color: {t.status_success_bg};
    color: {t.status_success};
    border: 1px solid {t.status_success};
    font-weight: 600;
}}
QPushButton[variant="accentSoft"]:hover {{
    background-color: {t.bg_hover};
}}

QPushButton, QToolButton {{
    background-color: {t.bg_elevated};
    color: {t.text_primary};
    border: 1px solid {t.border_strong};
    border-radius: {t.radius_sm}px;
    padding: 6px 12px;
    font-weight: 500;
}}
QToolButton[popupMode="1"] {{
    padding-right: 22px;
}}
QToolButton::menu-button {{
    border-left: 1px solid {t.border_strong};
    width: 18px;
}}
QPushButton:hover, QToolButton:hover {{
    background-color: {t.bg_hover};
}}
QPushButton:disabled, QToolButton:disabled {{
    color: {t.text_muted};
    background-color: {t.bg_surface};
    border-color: {t.border_subtle};
}}

QToolButton#heroIconEditBtn {{
    background-color: {t.bg_elevated};
    color: {t.text_primary};
    border: 1.5px solid {t.accent_primary};
    border-radius: 13px;
    padding: 0px;
    font-size: 12px;
    font-weight: 700;
}}
QToolButton#heroIconEditBtn:hover {{
    background-color: {t.accent_primary};
    color: {t.accent_text};
}}
QToolButton#heroIconEditBtn::menu-indicator {{
    image: none;
    width: 0px;
}}

QPushButton[variant="primary"], QToolButton[variant="primary"] {{
    background-color: {t.accent_primary};
    color: {t.accent_text};
    border: 1px solid {t.accent_primary};
    font-weight: 600;
}}
QPushButton[variant="primary"]:hover, QToolButton[variant="primary"]:hover {{
    background-color: {t.accent_hover};
}}
QPushButton[variant="primary"]:disabled, QToolButton[variant="primary"]:disabled {{
    background-color: {t.bg_elevated};
    color: {t.text_muted};
    border-color: {t.border_subtle};
}}

QPushButton[variant="launch"], QToolButton[variant="launch"] {{
    background-color: {t.accent_primary};
    color: {t.accent_text};
    border: 1px solid {t.accent_primary};
    border-radius: {t.radius_sm + 2}px;
    padding: 8px 18px;
    font-size: 13px;
    font-weight: 700;
}}
QToolButton[variant="launch"][popupMode="1"] {{
    padding-right: 26px;
}}
QToolButton[variant="launch"]::menu-button {{
    border-left: 1px solid {t.accent_text};
    width: 22px;
}}
QPushButton[variant="launch"]:hover, QToolButton[variant="launch"]:hover {{
    background-color: {t.accent_hover};
    border-color: {t.accent_hover};
}}
QPushButton[variant="launch"]:disabled, QToolButton[variant="launch"]:disabled {{
    background-color: {t.bg_elevated};
    color: {t.text_muted};
    border-color: {t.border_subtle};
}}

QPushButton[variant="backPill"] {{
    background-color: {t.bg_elevated};
    color: {t.text_secondary};
    border: 1px solid {t.border_strong};
    border-radius: 14px;
    padding: 4px 14px;
    font-size: 12px;
    font-weight: 600;
}}
QPushButton[variant="backPill"]:hover {{
    border-color: {t.accent_primary};
    color: {t.text_primary};
}}

QPushButton[variant="chip"] {{
    background-color: {t.bg_elevated};
    color: {t.text_secondary};
    border: 1px solid {t.border_strong};
    border-radius: 12px;
    padding: 4px 11px;
    font-size: 11px;
    font-weight: 600;
}}
QPushButton[variant="chip"]:checked {{
    background-color: {t.accent_primary};
    color: {t.accent_text};
    border: 1px solid {t.accent_primary};
    font-weight: 700;
}}

QPushButton[variant="link"] {{
    background: transparent;
    border: none;
    color: {t.status_info};
    padding: 2px 6px;
}}
QPushButton[variant="link"]:hover {{
    text-decoration: underline;
}}

QPushButton[variant="icon"] {{
    padding: 5px 9px;
    min-width: 28px;
}}

QFrame#heroActionGroup {{
    background-color: {t.bg_surface};
    border: 1px solid {t.border_subtle};
    border-radius: {t.radius_md}px;
}}

QFrame#heroActionDivider {{
    background-color: {t.border_strong};
    border: none;
    min-width: 1px;
    max-width: 1px;
    min-height: 20px;
    max-height: 20px;
    margin: 0px 4px;
}}

QTreeWidget, QListWidget {{
    background-color: transparent;
    border: none;
    outline: none;
}}
QTreeWidget::item, QListWidget::item {{
    padding: 5px 6px;
    border-radius: {t.radius_sm}px;
}}
QTreeWidget::item:hover, QListWidget::item:hover {{
    background-color: {t.bg_hover};
}}
QTreeWidget::item:selected, QListWidget::item:selected {{
    background-color: {t.bg_selected};
    color: {t.text_primary};
}}
QTreeWidget#portfolioTree::item,
QTreeWidget#portfolioTree::item:hover,
QTreeWidget#portfolioTree::item:selected {{
    background: transparent;
    padding: 0px;
}}

QTabWidget::pane {{
    border: none;
    background-color: {t.bg_canvas};
}}
QTabBar::tab {{
    background: transparent;
    color: {t.text_muted};
    padding: 10px 18px;
    border-bottom: 3px solid transparent;
    font-weight: 600;
}}
QTabBar::tab:selected {{
    color: {t.accent_primary};
    border-bottom: 3px solid {t.accent_primary};
    font-weight: 700;
}}
QTabBar::tab:hover {{
    color: {t.text_primary};
}}

QSplitter::handle {{
    background-color: {t.border_subtle};
}}

QMenu {{
    background-color: {t.bg_elevated};
    color: {t.text_primary};
    border: 1px solid {t.border_strong};
    padding: 4px;
}}
QMenu::item {{
    padding: 6px 18px;
    border-radius: 4px;
}}
QMenu::item:selected {{
    background-color: {t.bg_selected};
}}
QMenu::item:disabled {{
    color: {t.text_muted};
}}

QScrollBar:vertical {{
    background: transparent;
    width: 10px;
    margin: 0px;
}}
QScrollBar::handle:vertical {{
    background: {t.border_strong};
    border-radius: 5px;
    min-height: 24px;
}}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
    height: 0px;
}}
QScrollBar:horizontal {{
    background: transparent;
    height: 10px;
}}
QScrollBar::handle:horizontal {{
    background: {t.border_strong};
    border-radius: 5px;
    min-width: 24px;
}}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{
    width: 0px;
}}
"""
