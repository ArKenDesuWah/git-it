"""Tests for pure-Python project icon detection and stack-differentiated RPG crests."""

from __future__ import annotations

import json
from pathlib import Path

from gitit.project_icons import (
    IconSourceKind,
    StackCrestStyle,
    build_fallback_crest,
    derive_monogram,
    resolve_project_icon,
)


def test_derive_monogram_and_stack_differentiated_crests() -> None:
    assert derive_monogram("routine-trigger") == "RT"
    assert derive_monogram("dir-ls") == "DL"
    assert derive_monogram("aov-tactical-compass") == "AT"
    assert derive_monogram("story") == "ST"
    assert derive_monogram("myAwesomeApp") == "MA"
    assert derive_monogram("---") == "✦"

    py_crest = build_fallback_crest("routine-trigger", ("Python/uv",))
    web_crest = build_fallback_crest("pixel-plan", ("React/Vite",))
    ext_crest = build_fallback_crest("preset", ("Chrome Ext",))
    sys_crest = build_fallback_crest("forge-cli", ("Rust",))
    gen_crest = build_fallback_crest("story", ("Git",))

    assert py_crest.style == StackCrestStyle.PYTHON
    assert web_crest.style == StackCrestStyle.WEB
    assert ext_crest.style == StackCrestStyle.EXTENSION
    assert sys_crest.style == StackCrestStyle.SYSTEMS
    assert gen_crest.style == StackCrestStyle.GENERIC

    # Every stack style uses a distinct outer rim / background identity
    styles = {c.style for c in (py_crest, web_crest, ext_crest, sys_crest, gen_crest)}
    bgs = {c.bg_start for c in (py_crest, web_crest, ext_crest, sys_crest, gen_crest)}
    assert len(styles) == 5
    assert len(bgs) == 5


def test_manifest_icons_picks_highest_res_and_blocks_traversal(tmp_path: Path) -> None:
    outside = tmp_path / "secret.png"
    outside.write_bytes(b"\x89PNG")

    ext_dir = tmp_path / "my-ext"
    icons_dir = ext_dir / "icons"
    icons_dir.mkdir(parents=True)
    icon_48 = icons_dir / "icon48.png"
    icon_128 = icons_dir / "icon128.png"
    icon_48.write_bytes(b"\x89PNG")
    icon_128.write_bytes(b"\x89PNG")

    (ext_dir / "manifest.json").write_text(
        json.dumps(
            {
                "manifest_version": 3,
                "icons": {
                    "256": "../secret.png",
                    "48": "icons/icon48.png",
                    "128": "icons/icon128.png",
                },
            }
        ),
        encoding="utf-8",
    )

    res = resolve_project_icon(ext_dir, ("Chrome Ext",))
    assert res.kind == IconSourceKind.DETECTED
    assert res.icon_path == icon_128.resolve()
    assert "manifest.json" in res.source_label


def test_detects_python_pkg_assets_root_icon_and_vite_favicon(tmp_path: Path) -> None:
    # Python src/<pkg>/assets/*icon*.svg
    py_proj = tmp_path / "py-app"
    pkg_assets = py_proj / "src" / "py_app" / "assets"
    pkg_assets.mkdir(parents=True)
    svg_icon = pkg_assets / "py-app-icon.svg"
    svg_icon.write_text("<svg xmlns='http://www.w3.org/2000/svg'></svg>", encoding="utf-8")

    res_py = resolve_project_icon(py_proj, ("Python/uv",))
    assert res_py.kind == IconSourceKind.DETECTED
    assert res_py.icon_path == svg_icon.resolve()
    assert res_py.source_label == "src/py_app/assets/py-app-icon.svg"

    # Root icon.png
    root_proj = tmp_path / "root-app"
    root_proj.mkdir()
    root_png = root_proj / "icon.png"
    root_png.write_bytes(b"\x89PNG")
    res_root = resolve_project_icon(root_proj, ("Python",))
    assert res_root.kind == IconSourceKind.DETECTED
    assert res_root.icon_path == root_png.resolve()

    # Vite public/favicon.svg
    web_proj = tmp_path / "web-app"
    pub = web_proj / "public"
    pub.mkdir(parents=True)
    fav = pub / "favicon.svg"
    fav.write_text("<svg xmlns='http://www.w3.org/2000/svg'></svg>", encoding="utf-8")
    res_web = resolve_project_icon(web_proj, ("React/Vite",))
    assert res_web.kind == IconSourceKind.DETECTED
    assert res_web.icon_path == fav.resolve()


def test_custom_icon_override_and_missing_fallback(tmp_path: Path) -> None:
    proj = tmp_path / "demo"
    proj.mkdir()
    custom = tmp_path / "override.png"
    custom.write_bytes(b"\x89PNG")

    res_custom = resolve_project_icon(proj, ("Rust",), custom_icon=str(custom))
    assert res_custom.kind == IconSourceKind.CUSTOM
    assert res_custom.icon_path == custom.resolve()

    # Missing custom icon falls back cleanly to stack-differentiated crest
    res_missing = resolve_project_icon(proj, ("Rust",), custom_icon=str(tmp_path / "nope.png"))
    assert res_missing.kind == IconSourceKind.CREST
    assert res_missing.icon_path is None
    assert res_missing.crest.style == StackCrestStyle.SYSTEMS
