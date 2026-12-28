"""Tests for ThemeTokens, QSS compilation, and Theme Pack seam."""

from __future__ import annotations

import json
from pathlib import Path

from gitit.theme import (
    BUILTIN_THEMES,
    LAVENDER_ATELIER,
    TWILIGHT_FORGE,
    WORKBENCH_DARK,
    WORKBENCH_LIGHT,
    compile_qss,
    get_builtin_theme,
    load_theme_pack,
    resolve_theme,
)


def test_builtin_themes_compile_clean_qss() -> None:
    assert "twilight-forge" in BUILTIN_THEMES
    assert "lavender-atelier" in BUILTIN_THEMES
    assert "workbench-dark" in BUILTIN_THEMES
    assert "workbench-light" in BUILTIN_THEMES

    for tokens in BUILTIN_THEMES.values():
        qss = compile_qss(tokens)
        assert tokens.bg_canvas in qss
        assert tokens.accent_primary in qss
        assert "QMainWindow" in qss
        assert 'QPushButton[variant="primary"]' in qss
        assert 'QToolButton[variant="launch"]' in qss
        assert "QFrame#gameCard" in qss

    assert get_builtin_theme("unknown-id") == TWILIGHT_FORGE
    assert get_builtin_theme("lavender-atelier") == LAVENDER_ATELIER
    assert get_builtin_theme("workbench-dark") == WORKBENCH_DARK


def test_load_theme_pack_merges_tokens_and_blocks_path_traversal(tmp_path: Path) -> None:
    outside_secret = tmp_path / "secret.png"
    outside_secret.write_bytes(b"\x89PNG")

    pack = tmp_path / "arcane-pack"
    assets_dir = pack / "assets"
    assets_dir.mkdir(parents=True)
    badge = assets_dir / "badge.png"
    badge.write_bytes(b"\x89PNG")

    manifest = {
        "schemaVersion": 1,
        "id": "arcane-pack",
        "name": "Arcane Pack",
        "mode": "dark",
        "tokens": {
            "bg": {"canvas": "#1e1b24", "surface": "#2a2533"},
            "accent.primary": "#6a3fa0",
            "text_primary": "not-a-color; injection",
        },
        "assets": {
            "badge": "assets/badge.png",
            "escape_rel": "../secret.png",
            "escape_abs": str(outside_secret),
            "missing": "assets/nope.png",
        },
    }
    (pack / "theme.json").write_text(json.dumps(manifest), encoding="utf-8")

    tokens, err = load_theme_pack(pack)
    assert err is None
    assert tokens is not None
    assert tokens.id == "arcane-pack"
    assert tokens.bg_canvas == "#1e1b24"
    assert tokens.bg_surface == "#2a2533"
    assert tokens.accent_primary == "#6a3fa0"
    # Invalid color value was safely ignored (kept base Twilight Forge dark token)
    assert tokens.text_primary == TWILIGHT_FORGE.text_primary
    # Only safe in-pack asset survived
    assert set(tokens.assets) == {"badge"}
    assert tokens.assets["badge"] == badge.resolve()


def test_resolve_theme_falls_back_gracefully_on_bad_pack(tmp_path: Path) -> None:
    missing_pack = tmp_path / "does-not-exist"
    tokens, warn = resolve_theme("workbench-light", missing_pack)
    assert tokens == WORKBENCH_LIGHT
    assert warn is not None
