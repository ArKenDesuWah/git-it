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

BUILTIN_THEMES: dict[str, ThemeTokens] = {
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
    """Return a built-in ThemeTokens preset, falling back to Workbench Dark."""
    return BUILTIN_THEMES.get(theme_id, WORKBENCH_DARK)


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
    base = WORKBENCH_LIGHT if mode == "light" else WORKBENCH_DARK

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

QFrame#projectHeader {{
    background-color: {t.bg_surface};
    border-bottom: 1px solid {t.border_subtle};
}}

QFrame#card, QFrame#composerBox, QFrame#metaCard, QFrame#settingsCard {{
    background-color: {t.bg_surface};
    border: 1px solid {t.border_subtle};
    border-radius: {t.radius_md}px;
}}

QFrame#previewBox {{
    background-color: {t.bg_input};
    border: 1px solid {t.border_strong};
    border-radius: {t.radius_sm}px;
}}

QFrame#statusBanner {{
    background-color: {t.bg_elevated};
    border-bottom: 1px solid {t.border_subtle};
}}
QFrame#statusBanner[tone="error"] {{
    background-color: {t.status_danger_bg};
    border-bottom: 1px solid {t.status_danger};
}}
QFrame#statusBanner[tone="success"] {{
    background-color: {t.status_success_bg};
    border-bottom: 1px solid {t.status_success};
}}
QFrame#statusBanner[tone="warning"] {{
    background-color: {t.status_warning_bg};
    border-bottom: 1px solid {t.status_warning};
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

QPushButton[variant="primary"] {{
    background-color: {t.accent_primary};
    color: {t.accent_text};
    border: 1px solid {t.accent_primary};
    font-weight: 600;
}}
QPushButton[variant="primary"]:hover {{
    background-color: {t.accent_hover};
}}
QPushButton[variant="primary"]:disabled {{
    background-color: {t.bg_elevated};
    color: {t.text_muted};
    border-color: {t.border_subtle};
}}

QPushButton[variant="chip"] {{
    background-color: {t.bg_elevated};
    color: {t.text_secondary};
    border: 1px solid {t.border_subtle};
    border-radius: 11px;
    padding: 3px 10px;
    font-size: 11px;
}}
QPushButton[variant="chip"]:checked {{
    background-color: {t.accent_soft_bg};
    color: {t.status_info};
    border: 1px solid {t.accent_primary};
    font-weight: 600;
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
    padding: 9px 18px;
    border-bottom: 2px solid transparent;
    font-weight: 500;
}}
QTabBar::tab:selected {{
    color: {t.text_primary};
    border-bottom: 2px solid {t.accent_primary};
    font-weight: 600;
}}
QTabBar::tab:hover {{
    color: {t.text_primary};
}}

QSplitter::handle {{
    background-color: {t.border_subtle};
}}

QMenu {{
    background-color: {t.bg_elevated};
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
