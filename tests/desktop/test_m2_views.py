"""pytest-qt tests for Milestone 2: Files, Scripts & Env, Init/uv dialogs & Non-Git tabs."""

from __future__ import annotations

import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage

from gitit.config import InitPreferences
from gitit.desktop.app_icon import build_app_icon
from gitit.desktop.files_view import FilesView
from gitit.desktop.m2_dialogs import GlobalUvToolsDialog, ProjectInitWizardDialog
from gitit.desktop.main_window import DevManagerWindow
from gitit.desktop.portfolio_panel import format_sync_freshness
from gitit.desktop.scripts_env_view import CustomScriptDialog, ScriptsEnvView
from gitit.file_browser import PreviewKind
from gitit.uv_ops import UvClient
from gitit.workspace import (
    CustomScriptDef,
    RootScanMode,
    WorkspaceConfig,
    WorkspaceRoot,
    get_project_custom_scripts,
    load_workspace_config,
    normalize_project_key,
)


def test_files_view_lazy_tree_text_image_preview_and_hidden_toggle(
    qtbot: Any,
    tmp_path: Path,
) -> None:
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "app.py").write_text("print('hello m2')\n", encoding="utf-8")
    (tmp_path / ".venv").mkdir()
    img_path = tmp_path / "icon.png"
    img = QImage(16, 16, QImage.Format.Format_ARGB32)
    img.fill(0xFF4F8CFF)
    assert img.save(str(img_path), "PNG") is True

    view = FilesView()
    qtbot.addWidget(view)
    view.set_project(tmp_path)

    # Top level hides .venv by default
    top_labels = [view.tree.topLevelItem(i).text(0) for i in range(view.tree.topLevelItemCount())]
    assert any("src/" in lbl for lbl in top_labels)
    assert not any(".venv" in lbl for lbl in top_labels)

    # Expanding src/ lazily loads app.py
    src_item = view.tree.topLevelItem(0)
    assert src_item is not None
    src_item.setExpanded(True)
    qtbot.waitUntil(lambda: src_item.childCount() == 1, timeout=2000)
    assert "app.py" in src_item.child(0).text(0)

    # Preview text file
    view.preview_file("src/app.py")
    qtbot.waitUntil(lambda: "hello m2" in view.text_viewer.toPlainText(), timeout=3000)
    assert view.current_preview is not None
    assert view.current_preview.kind == PreviewKind.TEXT

    # Preview image file
    view.preview_file("icon.png")
    qtbot.waitUntil(
        lambda: view.current_preview is not None and view.current_preview.kind == PreviewKind.IMAGE,
        timeout=3000,
    )

    # Toggling show_hidden reveals .venv
    view.show_hidden_check.setChecked(True)
    all_labels = [view.tree.topLevelItem(i).text(0) for i in range(view.tree.topLevelItemCount())]
    assert any(".venv" in lbl for lbl in all_labels)
    view.shutdown()


def test_scripts_env_view_discovers_and_runs_inline_command(
    qtbot: Any,
    tmp_path: Path,
) -> None:
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "demo"\nversion = "0.1.0"\ndependencies = ["httpx>=0.27"]\n'
        '[tool.gitit.scripts]\nhello = "python -c \\"print(12345)\\""\n',
        encoding="utf-8",
    )

    view = ScriptsEnvView()
    qtbot.addWidget(view)
    view.set_project(tmp_path)

    assert any(s.name == "hello" for s in view.scripts)
    assert view.deps_list.count() == 1

    # Run a fast real Python command via QProcess and verify live console streaming
    assert view.run_command_inline([sys.executable, "-c", "print('LIVE_M2_OUTPUT')"]) is True
    qtbot.waitUntil(lambda: "LIVE_M2_OUTPUT" in view.console_viewer.toPlainText(), timeout=5000)
    qtbot.waitUntil(lambda: not view.is_process_running, timeout=5000)
    view.shutdown()


def test_non_git_project_routes_directly_to_files_tab_in_main_window(
    qtbot: Any,
    tmp_path: Path,
) -> None:
    ws_root = tmp_path / "projects"
    non_git = ws_root / "notes" / "plain-node"
    non_git.mkdir(parents=True)
    (non_git / "package.json").write_text(
        '{"name": "plain-node", "scripts": {"dev": "node index.js"}}',
        encoding="utf-8",
    )
    (non_git / "index.js").write_text("console.log('ok');\n", encoding="utf-8")

    cfg = WorkspaceConfig(
        roots=(WorkspaceRoot(id="r1", path=str(ws_root), mode=RootScanMode.CATEGORIZED),)
    )
    window = DevManagerWindow(config=cfg, config_path=tmp_path / "workspace.json")
    qtbot.addWidget(window)

    # Non-Git project lands on Overview by default and populates Files + Scripts tabs
    qtbot.waitUntil(
        lambda: window.tabs.currentWidget() is window.overview_view,
        timeout=4000,
    )
    assert window.files_view.tree.topLevelItemCount() >= 2
    assert any(s.name == "dev" for s in window.scripts_env_view.scripts)

    # Attempting to leave a Git-only tab on a Non-Git snapshot redirects to Overview
    window.tabs.setCurrentWidget(window._changes_stack)
    window._last_snapshot = None
    window.refresh_active_project()
    qtbot.waitUntil(
        lambda: window.tabs.currentWidget() is window.overview_view,
        timeout=4000,
    )

    window.close()


def test_init_wizard_and_global_uv_tools_dialogs(qtbot: Any, tmp_path: Path) -> None:
    prefs = InitPreferences(python_version="3.13", python_layout="src")
    wizard = ProjectInitWizardDialog(default_parent_dir=tmp_path, prefs=prefs)
    qtbot.addWidget(wizard)

    wizard.name_edit.setText("cool-cli")
    assert wizard.pkg_edit.text() == "cool_cli"
    req, err = wizard.build_request()
    assert err is None
    assert req is not None
    assert req.stack == "python"
    assert req.target_dir == tmp_path / "cool-cli"

    # Global uv Tools dialog parses injected UvClient output cleanly
    fake_uv = UvClient(
        cwd=tmp_path,
        runner=lambda cmd, **_kw: subprocess.CompletedProcess(
            cmd, 0, stdout="gitit v0.2.0\n- gitit\n- gitit-app\n", stderr=""
        ),
    )
    uv_dlg = GlobalUvToolsDialog(uv_client=fake_uv)
    qtbot.addWidget(uv_dlg)
    qtbot.waitUntil(lambda: len(uv_dlg.tools) == 1, timeout=3000)
    assert uv_dlg.tools[0].name == "gitit"
    assert uv_dlg.tools_list.count() == 1


def test_custom_scripts_crud_extra_args_and_persistence(
    qtbot: Any,
    tmp_path: Path,
) -> None:
    ws_root = tmp_path / "projects"
    proj = ws_root / "tool-utilities" / "scribe"
    proj.mkdir(parents=True)
    (proj / "pyproject.toml").write_text(
        '[project]\nname = "scribe"\nversion = "0.1.0"\n'
        '[project.scripts]\nscribe = "scribe.cli:main"\n',
        encoding="utf-8",
    )

    # CustomScriptDialog parses command line safely
    dlg = CustomScriptDialog(project_name="scribe")
    qtbot.addWidget(dlg)
    dlg.name_input.setText("dev")
    dlg.command_input.setText("uv run scribe --dev")
    parsed = dlg.result_script()
    assert parsed == CustomScriptDef(
        name="dev",
        command=("uv", "run", "scribe", "--dev"),
        prefer_terminal=False,
    )

    cfg_path = tmp_path / "workspace.json"
    cfg = WorkspaceConfig(
        roots=(WorkspaceRoot(id="r1", path=str(ws_root), mode=RootScanMode.CATEGORIZED),)
    )
    window = DevManagerWindow(config=cfg, config_path=cfg_path)
    qtbot.addWidget(window)

    # Adding a custom script updates ScriptsEnvView immediately and persists to workspace.json
    window.scripts_env_view.add_custom_script(parsed)
    assert window.scripts_env_view.scripts[0].name == "dev"
    assert window.scripts_env_view.scripts[0].is_custom is True

    # Extra args input cleanly appends flags to composed commands
    window.scripts_env_view.extra_args_input.setText("--verbose --port 9000")
    assert window.scripts_env_view._compose_command(("uv", "run", "scribe")) == [
        "uv",
        "run",
        "scribe",
        "--verbose",
        "--port",
        "9000",
    ]

    # Updating custom script persists updated command
    updated = CustomScriptDef(
        name="dev-debug",
        command=("uv", "run", "scribe", "--dev", "--debug"),
        prefer_terminal=True,
    )
    assert window.scripts_env_view.update_custom_script(0, updated) is True
    assert window.scripts_env_view.scripts[0].name == "dev-debug"
    window.close()

    reloaded, warn = load_workspace_config(cfg_path)
    assert warn is None
    assert get_project_custom_scripts(reloaded, normalize_project_key(proj)) == (updated,)

    # Re-opening window loads persisted custom script back into Scripts & Env
    window2 = DevManagerWindow(config=reloaded, config_path=cfg_path)
    qtbot.addWidget(window2)
    assert window2.scripts_env_view.scripts[0].name == "dev-debug"

    # Reorder scripts (drag-and-drop & move_script) and verify persistence
    scribe_id = next(s.script_id for s in window2.scripts_env_view.scripts if s.name == "scribe")
    assert window2.scripts_env_view.reorder_script_drop(scribe_id, 0) is True
    assert [s.name for s in window2.scripts_env_view.scripts[:2]] == ["scribe", "dev-debug"]
    assert window2.scripts_env_view.move_script(scribe_id, "down") is True
    assert [s.name for s in window2.scripts_env_view.scripts[:2]] == ["dev-debug", "scribe"]

    assert window2.scripts_env_view.delete_custom_script(0) is True
    assert all(not s.is_custom for s in window2.scripts_env_view.scripts)
    window2.close()


def test_app_icon_frameless_title_bar_and_sync_freshness(
    qtbot: Any,
    tmp_path: Path,
) -> None:
    icon = build_app_icon()
    assert not icon.isNull()
    assert not icon.pixmap(32, 32).isNull()

    # Sync freshness labels accurately communicate cache age vs unsynced count
    now = datetime(2026, 12, 20, 20, 30, 0, tzinfo=timezone(timedelta(hours=8)))
    lbl_never, _tip = format_sync_freshness(None, unsynced_count=10, total_count=12, now=now)
    assert "未全庫同步" in lbl_never
    assert "10/12" in lbl_never

    lbl_recent, tip_recent = format_sync_freshness(
        "2026-12-20T20:25:00+08:00",
        unsynced_count=0,
        total_count=12,
        now=now,
    )
    assert "5 分鐘前" in lbl_recent
    assert "2026-12-20 20:25:00" in tip_recent

    # DevManagerWindow uses merged frameless title bar with window icon and controls
    window = DevManagerWindow(config=WorkspaceConfig(), config_path=tmp_path / "workspace.json")
    qtbot.addWidget(window)
    assert bool(window.windowFlags() & Qt.WindowType.FramelessWindowHint) is True
    assert not window.windowIcon().isNull()
    assert window.minimize_btn is not None
    assert window.maximize_btn is not None
    assert window.close_btn is not None
    window.close()


def test_files_view_markdown_edit_mode_roundtrip_save_and_zoom(
    qtbot: Any,
    tmp_path: Path,
) -> None:
    from PySide6.QtGui import QTextCursor, QTextTable

    ws = tmp_path / "projects"
    proj = ws / "docs-cat" / "sample-proj"
    docs = proj / "docs"
    docs.mkdir(parents=True)
    (proj / "pyproject.toml").write_text("[project]\nname = 'sample-proj'\n", encoding="utf-8")
    md_path = docs / "SPEC.md"
    original_md = (
        "# Sample Spec\n\n"
        "- **Item**: `Win+Shift+B`\n\n"
        "| Action | Key |\n"
        "| --- | --- |\n"
        "| Toggle | `F5` |\n"
    )
    md_path.write_text(original_md, encoding="utf-8")

    cfg_path = tmp_path / "workspace.json"
    cfg = WorkspaceConfig(
        roots=(WorkspaceRoot(id="r1", path=str(ws), mode=RootScanMode.CATEGORIZED),)
    )
    window = DevManagerWindow(config=cfg, config_path=cfg_path)
    qtbot.addWidget(window)
    window.show()
    assert window.select_project_by_path(proj) is True
    qtbot.waitUntil(lambda: window._body_stack.currentIndex() == 1, timeout=3000)
    window.tabs.setCurrentWidget(window.files_view)
    qtbot.wait(20)

    fv = window.files_view
    fv.preview_file("docs/SPEC.md")
    qtbot.waitUntil(
        lambda: fv.current_preview is not None and fv.current_preview.rel_path == "docs/SPEC.md",
        timeout=3000,
    )

    # Markdown opens in rich editable Markdown mode with styled table and clean dirty state
    assert fv.view_mode == "markdown"
    assert fv.is_dirty is False
    assert fv.markdown_editor.isReadOnly() is False
    assert fv.markdown_mode_btn.isVisible() is True
    assert fv.text_mode_btn.isVisible() is True
    tables = [
        f
        for f in fv.markdown_editor.document().rootFrame().childFrames()
        if isinstance(f, QTextTable)
    ]
    assert len(tables) == 1
    assert tables[0].format().border() == 1.0

    # Switching Markdown -> Text without editing preserves exact original source bytes
    fv.set_view_mode("text")
    assert fv.view_mode == "text"
    assert fv.is_dirty is False
    assert fv.text_viewer.toPlainText() == original_md

    # Edit directly inside Markdown mode, switch back to Text mode, and save to disk
    fv.set_view_mode("markdown")
    cursor = fv.markdown_editor.textCursor()
    cursor.movePosition(QTextCursor.MoveOperation.End)
    cursor.insertText("\n\nAdded from Markdown mode.\n")
    assert fv.is_dirty is True

    fv.set_view_mode("text")
    assert "Added from Markdown mode." in fv.text_viewer.toPlainText()
    assert fv.save_current_file() is True
    assert fv.is_dirty is False
    assert "Added from Markdown mode." in md_path.read_text(encoding="utf-8")

    # Zoom controls scale both Markdown and Text editors and persist textZoomPercent
    base_md_px = fv.markdown_editor.fontInfo().pixelSize()
    base_txt_px = fv.text_viewer.fontInfo().pixelSize()
    assert window.zoom_in_text() == 110
    assert window.zoom_in_text() == 120
    qtbot.wait(20)
    assert fv.zoom_percent == 120
    assert fv.zoom_reset_btn.text() == "120%"
    assert fv.markdown_editor.fontInfo().pixelSize() > base_md_px
    assert fv.text_viewer.fontInfo().pixelSize() > base_txt_px

    saved_cfg, warn = load_workspace_config(cfg_path)
    assert warn is None
    assert saved_cfg.ui_state.text_zoom_percent == 120

    assert window.zoom_out_text() == 110
    assert window.reset_text_zoom() == 100
    assert fv.zoom_reset_btn.text() == "100%"
    window.close()


def test_markdown_code_areas_inline_code_and_blockquotes_render_in_overview_and_files(
    qtbot: Any,
    tmp_path: Path,
) -> None:
    from PySide6.QtGui import QColor, QTextCursor

    from gitit.desktop.markdown_rich import (
        code_block_language,
        code_surface_colors,
        is_code_block_format,
        quote_block_level,
    )
    from gitit.theme import TWILIGHT_FORGE

    ws = tmp_path / "projects"
    proj = ws / "tools" / "code-demo"
    proj.mkdir(parents=True)
    (proj / "pyproject.toml").write_text("[project]\nname = 'code-demo'\n", encoding="utf-8")
    readme_md = (
        "# Code Demo\n\n"
        "> Status ready\n\n"
        "Use `uv run demo` to launch.\n\n"
        "```bash\n"
        "uv sync\n"
        "uv run demo\n"
        "```\n"
    )
    (proj / "README.md").write_text(readme_md, encoding="utf-8")

    cfg = WorkspaceConfig(
        roots=(WorkspaceRoot(id="r1", path=str(ws), mode=RootScanMode.CATEGORIZED),)
    )
    window = DevManagerWindow(config=cfg, config_path=tmp_path / "workspace.json")
    qtbot.addWidget(window)
    window.resize(1280, 820)
    window.show()
    assert window.select_project_by_path(proj) is True
    qtbot.waitUntil(lambda: window._body_stack.currentIndex() == 1, timeout=3000)
    qtbot.wait(50)

    expected_code_bg, expected_inline_bg, _fg, _border = code_surface_colors(TWILIGHT_FORGE)

    def _assert_styled(widget: Any) -> None:
        doc = widget.document()
        code_blocks = []
        quote_blocks = []
        inline_code_bgs = []
        blk = doc.begin()
        while blk.isValid():
            bf = blk.blockFormat()
            if is_code_block_format(bf):
                code_blocks.append(blk)
                assert bf.leftMargin() == 14.0
                assert bf.rightMargin() == 14.0
                assert code_block_language(bf) == "bash"
            if quote_block_level(bf) > 0:
                quote_blocks.append(blk)
            it = blk.begin()
            while not it.atEnd():
                frag = it.fragment()
                if (
                    frag.isValid()
                    and frag.charFormat().fontFixedPitch()
                    and not is_code_block_format(bf)
                ):
                    inline_code_bgs.append(frag.charFormat().background().color())
                it += 1
            blk = blk.next()
        assert len(code_blocks) == 2
        assert len(quote_blocks) == 1
        assert expected_inline_bg in inline_code_bgs

        # Confirm the recessed code area background card is actually painted on the viewport
        first_rect = doc.documentLayout().blockBoundingRect(code_blocks[0])
        sample_y = int(first_rect.top() - 8)
        img = widget.viewport().grab().toImage()
        assert 0 <= sample_y < img.height()
        assert img.pixelColor(24, sample_y) == QColor(expected_code_bg)

    # Check Overview README viewer
    _assert_styled(window.overview_view.readme_browser)

    # Check Files Markdown editor + lossless code block round-trip on save
    window.tabs.setCurrentWidget(window.files_view)
    fv = window.files_view
    fv.preview_file("README.md")
    qtbot.waitUntil(
        lambda: fv.current_preview is not None and fv.current_preview.rel_path == "README.md",
        timeout=3000,
    )
    qtbot.wait(50)
    _assert_styled(fv.markdown_editor)

    cur = fv.markdown_editor.textCursor()
    cur.movePosition(QTextCursor.MoveOperation.Start)
    cur.movePosition(QTextCursor.MoveOperation.EndOfBlock)
    cur.insertText(" (Edited)")
    fv.set_view_mode("text")
    exported = fv.text_viewer.toPlainText()
    assert "# Code Demo (Edited)" in exported
    assert "```bash\nuv sync\nuv run demo\n```" in exported
    assert "`uv run demo`" in exported
    window.close()


def test_markdown_online_svg_badges_centered_html_img_local_assets_and_video_links(
    qtbot: Any,
    tmp_path: Path,
) -> None:
    from PySide6.QtCore import QTimer, QUrl
    from PySide6.QtGui import QTextDocument

    from gitit.desktop.markdown_rich import (
        MarkdownRichBrowser,
        clear_online_image_cache,
        decode_downloaded_image,
    )
    from gitit.theme import TWILIGHT_FORGE

    clear_online_image_cache()
    proj = tmp_path / "demo-repo"
    docs = proj / "docs"
    docs.mkdir(parents=True)
    local_img = QImage(32, 32, QImage.Format.Format_ARGB32)
    local_img.fill(0xFF4CC38A)
    assert local_img.save(str(docs / "local_box.png"), "PNG") is True

    badge_url = "https://img.shields.io/badge/CI-passing-green"
    hero_url = "https://github.com/user-attachments/assets/1e1b2ef5-0000"
    video_url = "https://github.com/user-attachments/assets/fa61ff7f-1111"

    readme_md = (
        f"[![CI]({badge_url})](https://example.com)\n\n"
        "<!-- Hero GIF -->\n"
        '<p align="center">\n'
        '  <a href="https://example.com">\n'
        f'    <img width="240" height="220" alt="Hero" src="{hero_url}" />\n'
        "  </a>\n"
        "</p>\n\n"
        "![Local](docs/local_box.png)\n\n"
        "<!-- Demo PV: Demo-PV.mp4 -->\n\n"
        f"{video_url}\n"
    )
    (proj / "README.md").write_text(readme_md, encoding="utf-8")

    svg_bytes = (
        b'<svg xmlns="http://www.w3.org/2000/svg" width="120" height="28">'
        b'<rect width="120" height="28" fill="#4cc38a"/></svg>'
    )
    hero_png = QImage(240, 220, QImage.Format.Format_ARGB32)
    hero_png.fill(0xFFF3B85E)

    requested_urls: list[str] = []

    def fake_fetcher(url: str, cb: Any) -> None:
        requested_urls.append(url)
        if url == badge_url:
            img = decode_downloaded_image(svg_bytes, "image/svg+xml")
            QTimer.singleShot(10, lambda: cb(img))
        elif url == hero_url:
            QTimer.singleShot(10, lambda: cb(hero_png))
        else:
            QTimer.singleShot(10, lambda: cb(None))

    browser = MarkdownRichBrowser(TWILIGHT_FORGE)
    qtbot.addWidget(browser)
    browser.resize(640, 560)
    browser.set_rich_markdown(
        readme_md,
        TWILIGHT_FORGE,
        base_dir=proj,
        fetcher=fake_fetcher,
        media_fetcher=lambda _u, cb: QTimer.singleShot(10, lambda: cb(None, "", "offline-test")),
    )
    qtbot.waitUntil(lambda: len(requested_urls) == 2, timeout=2000)
    qtbot.wait(60)

    doc = browser.document()
    res_type = QTextDocument.ResourceType.ImageResource
    badge_res = doc.resource(res_type, QUrl(badge_url))
    hero_res = doc.resource(res_type, QUrl(hero_url))
    assert isinstance(badge_res, QImage)
    assert not badge_res.isNull()
    assert badge_res.devicePixelRatio() == 2.0
    assert isinstance(hero_res, QImage)
    assert not hero_res.isNull()
    assert doc.baseUrl().toLocalFile().endswith("/demo-repo/")

    # Centered HTML <img width="240" height="220"> renders on its own centered block
    hero_found = False
    blk = doc.begin()
    while blk.isValid():
        it = blk.begin()
        while not it.atEnd():
            frag = it.fragment()
            if frag.isValid() and frag.charFormat().isImageFormat():
                im = frag.charFormat().toImageFormat()
                if im.name() == hero_url:
                    assert im.width() == 240.0
                    assert im.height() == 220.0
                    assert bool(blk.blockFormat().alignment() & Qt.AlignmentFlag.AlignHCenter)
                    hero_found = True
            it += 1
        blk = blk.next()
    assert hero_found is True
    video_cards = browser.embedded_video_cards()
    assert len(video_cards) == 1
    assert video_cards[0].title == "Demo-PV.mp4"
    assert video_cards[0].external_url == video_url
    browser.cleanup_media()

    # FilesView Markdown mode also loads online images without marking file dirty
    fv = FilesView(tokens=TWILIGHT_FORGE)
    qtbot.addWidget(fv)
    fv._image_fetcher = fake_fetcher
    fv._media_fetcher = lambda _u, cb: QTimer.singleShot(10, lambda: cb(None, "", "offline-test"))
    fv.set_project(proj)
    fv.preview_file("README.md")
    qtbot.waitUntil(
        lambda: fv.current_preview is not None and fv.current_preview.rel_path == "README.md",
        timeout=3000,
    )
    qtbot.wait(60)
    assert fv.view_mode == "markdown"
    assert fv.is_dirty is False
    fv.set_view_mode("text")
    assert fv.text_viewer.toPlainText() == readme_md
    assert fv.is_dirty is False
    fv.shutdown()
    clear_online_image_cache()


def test_animated_gif_and_video_preview_in_markdown_and_files_view(
    qtbot: Any,
    tmp_path: Path,
) -> None:
    from PySide6.QtCore import QTimer, QUrl
    from PySide6.QtGui import QPixmap, QTextDocument

    from gitit.desktop.markdown_rich import MarkdownRichBrowser, clear_online_image_cache
    from gitit.theme import TWILIGHT_FORGE

    clear_online_image_cache()
    anim_gif = bytes.fromhex(
        "47494638396102000200800000ff000000ff00"
        "21f90400050000002c0000000002000200000202845100"
        "21f90400050000002c00000000020002000002028c51003b"
    )
    proj = tmp_path / "media-repo"
    docs = proj / "docs"
    docs.mkdir(parents=True)
    (docs / "anim.gif").write_bytes(anim_gif)
    (docs / "clip.mp4").write_bytes(b"\x00\x00\x00\x18ftypmp42")
    video_url = "https://github.com/user-attachments/assets/fa61ff7f-1111"
    md_text = f"![Anim](docs/anim.gif)\n\n{video_url}\n"
    (proj / "README.md").write_text(md_text, encoding="utf-8")

    # 1. MarkdownRichBrowser animates local GIF live & mounts InlineVideoCard
    browser = MarkdownRichBrowser(TWILIGHT_FORGE)
    qtbot.addWidget(browser)
    browser.resize(640, 480)
    browser.show()
    browser.set_rich_markdown(
        md_text,
        TWILIGHT_FORGE,
        base_dir=proj,
        media_fetcher=lambda _u, cb: QTimer.singleShot(10, lambda: cb(None, "", "offline-test")),
    )
    qtbot.wait(120)
    gif_res = browser.document().resource(
        QTextDocument.ResourceType.ImageResource,
        QUrl("docs/anim.gif"),
    )
    assert isinstance(gif_res, (QImage, QPixmap))
    assert not gif_res.isNull()
    assert len(browser.embedded_video_cards()) == 1
    assert "docs/anim.gif" in browser._md_anim_ctrl._movies  # type: ignore[attr-defined]
    _ba, _buf, movie = browser._md_anim_ctrl._movies["docs/anim.gif"]  # type: ignore[attr-defined]
    assert movie.frameCount() == 2
    assert movie.currentFrameNumber() in (0, 1)
    browser.cleanup_media()

    # 2. FilesView direct animated GIF preview + direct VIDEO preview + Markdown mode
    fv = FilesView(tokens=TWILIGHT_FORGE)
    qtbot.addWidget(fv)
    fv._media_fetcher = lambda _u, cb: QTimer.singleShot(10, lambda: cb(None, "", "offline-test"))
    fv.set_project(proj)

    fv.preview_file("docs/anim.gif")
    qtbot.waitUntil(
        lambda: fv.current_preview is not None and fv.current_preview.rel_path == "docs/anim.gif",
        timeout=3000,
    )
    assert fv._image_label.movie() is not None
    assert "Animated GIF" in fv._meta_badge.text()

    # Intercept setSource so a tiny fake MP4 header isn't fed to native FFmpeg threads
    recorded_sources: list[QUrl] = []
    orig_set_source = fv.video_preview_card._player.setSource
    fv.video_preview_card._player.setSource = lambda u: recorded_sources.append(u)  # type: ignore[method-assign]
    try:
        fv.preview_file("docs/clip.mp4")
        qtbot.waitUntil(
            lambda: fv.current_preview is not None and fv.current_preview.kind == PreviewKind.VIDEO,
            timeout=3000,
        )
        assert fv._preview_stack.currentIndex() == 4
        assert fv.video_preview_card.title == "clip.mp4"
        assert recorded_sources
        assert recorded_sources[-1].toLocalFile().endswith("clip.mp4")
    finally:
        fv.video_preview_card._player.setSource = orig_set_source  # type: ignore[method-assign]

    fv.preview_file("README.md")
    qtbot.waitUntil(
        lambda: fv.current_preview is not None and fv.current_preview.rel_path == "README.md",
        timeout=3000,
    )
    qtbot.wait(60)
    assert fv.view_mode == "markdown"
    assert fv.is_dirty is False
    assert len(fv.markdown_editor.embedded_video_cards()) == 1
    fv.set_view_mode("text")
    assert fv.text_viewer.toPlainText() == md_text
    assert fv.is_dirty is False
    assert fv.markdown_editor.embedded_video_cards() == []
    fv.shutdown()


def test_rename_project_and_script_display_names_persist_without_touching_disk(
    qtbot: Any,
    tmp_path: Path,
) -> None:
    from gitit.desktop.main_window import DevManagerWindow
    from gitit.workspace import AppearanceConfig, RootScanMode, WorkspaceConfig, WorkspaceRoot

    root_dir = tmp_path / "workspace"
    proj_dir = root_dir / "sample-ep0"
    scripts_dir = proj_dir / "scripts"
    scripts_dir.mkdir(parents=True)
    (proj_dir / ".git").mkdir()
    script_file = scripts_dir / "push.ps1"
    script_file.write_text("Write-Output 'ok'\n", encoding="utf-8")

    cfg_path = tmp_path / "workspace.json"
    cfg = WorkspaceConfig(
        roots=(WorkspaceRoot(id="r1", path=str(root_dir), mode=RootScanMode.FLAT, max_depth=1),),
        appearance=AppearanceConfig(refresh_on_focus=False, sync_portfolio_on_startup=False),
    )

    win = DevManagerWindow(config=cfg, config_path=cfg_path)
    qtbot.addWidget(win)
    assert win.select_project_by_path(proj_dir) is True

    # Rename discovered script display name — script_id stays unchanged
    orig_script = win.scripts_env_view.scripts[0]
    assert orig_script.name == "scripts/push.ps1"
    orig_id = orig_script.script_id
    assert win.scripts_env_view.set_script_label(orig_id, "Deploy Episode 0") is True

    renamed_script = win.scripts_env_view.scripts[0]
    assert renamed_script.script_id == orig_id
    assert renamed_script.name == "scripts/push.ps1"
    assert renamed_script.display_name == "Deploy Episode 0"
    assert "Deploy Episode 0" in win.launch_btn.text()
    assert script_file.is_file()

    # Toggle highlight from ▶ Run to ↗ Terminal and verify persistence
    assert orig_script.prefer_terminal is False
    assert win.scripts_env_view.set_script_prefer_terminal(orig_id, True) is True
    assert win.scripts_env_view.scripts[0].prefer_terminal is True

    # Rename project display name — disk folder stays intact
    win.set_project_display_name(proj_dir, "Sample Episode Zero")
    assert win._project_title.text() == "Sample Episode Zero"
    assert win._crumb_label.text() == "Sample Episode Zero"
    assert proj_dir.is_dir()
    win.close()

    # Reload from workspace.json and verify display names and highlight preference persist
    win2 = DevManagerWindow(config_path=cfg_path)
    qtbot.addWidget(win2)
    assert win2.projects[0].name == "Sample Episode Zero"
    assert win2.select_project_by_path(proj_dir) is True
    assert win2._project_title.text() == "Sample Episode Zero"
    assert win2.scripts_env_view.scripts[0].display_name == "Deploy Episode 0"
    assert win2.scripts_env_view.scripts[0].prefer_terminal is True
    assert "Deploy Episode 0" in win2.launch_btn.text()

    # Resetting restores original folder name, script name, and ▶ Run highlight
    assert win2.scripts_env_view.set_script_prefer_terminal(orig_id, False) is True
    assert win2.scripts_env_view.scripts[0].prefer_terminal is False
    assert win2.scripts_env_view.set_script_label(orig_id, None) is True
    assert win2.scripts_env_view.scripts[0].display_name == "scripts/push.ps1"
    win2.set_project_display_name(proj_dir, None)
    assert win2._project_title.text() == "sample-ep0"
    win2.close()


def test_scripts_env_view_node_environment_panel_status_and_install_buttons(
    qtbot: Any,
    tmp_path: Path,
) -> None:
    proj = tmp_path / "web-demo"
    proj.mkdir()
    (proj / "package.json").write_text(
        '{"name":"web-demo","scripts":{"build":"tsc"},'
        '"dependencies":{"react":"^19.0.0"},'
        '"devDependencies":{"typescript":"^5.8.0"}}',
        encoding="utf-8",
    )
    (proj / "package-lock.json").write_text("{}", encoding="utf-8")

    view = ScriptsEnvView()
    qtbot.addWidget(view)
    view.set_project(proj)

    assert view._node_card.isVisibleTo(view) is True or not view._node_card.isHidden()
    assert not view._env_panel_host.isHidden()
    assert view._uv_card.isHidden()
    assert view._node_modules_badge.text() == "無 node_modules"
    assert view._node_modules_badge.objectName() == "badgeDirty"
    assert view._node_install_btn.text() == "↻ npm install"
    assert not view._node_ci_btn.isHidden()
    assert view._node_ci_btn.text() == "↻ npm ci"
    assert view.node_deps_list.count() == 2

    (proj / "node_modules").mkdir()
    view.refresh_project()
    assert view._node_modules_badge.text() == "node_modules OK"
    assert view._node_modules_badge.objectName() == "badgeClean"
    view.shutdown()


def test_dev_ports_dialog_lists_opens_and_releases_ports(qtbot: Any) -> None:
    from gitit.desktop.m2_dialogs import DevPortsDialog
    from gitit.routines_ops import DevPortEntry

    state = [
        DevPortEntry(
            port=4173,
            pid=1111,
            process_name="node.exe",
            address="127.0.0.1",
            url="http://localhost:4173/",
            command_line="node vite preview --port 4173",
        ),
        DevPortEntry(
            port=5173,
            pid=2222,
            process_name="python.exe",
            address="::1",
            url="http://localhost:5173/",
            command_line="python -m http.server 5173",
        ),
    ]
    opened: list[str] = []
    killed: list[int] = []

    def _lister() -> list[DevPortEntry]:
        return list(state)

    def _releaser(pid: int) -> tuple[bool, str]:
        killed.append(pid)
        state[:] = [item for item in state if item.pid != pid]
        return True, f"已釋放 PID {pid}"

    dlg = DevPortsDialog(
        port_lister=_lister,
        port_releaser=_releaser,
        url_opener=opened.append,
    )
    qtbot.addWidget(dlg)
    qtbot.waitUntil(lambda: len(dlg.entries) == 2 and not dlg._busy, timeout=5000)
    assert dlg.ports_tree.topLevelItemCount() == 2

    dlg.open_url_btn.click()
    assert opened == ["http://localhost:4173/"]

    dlg.release_btn.click()
    qtbot.waitUntil(lambda: len(dlg.entries) == 1 and not dlg._busy, timeout=5000)
    assert killed == [1111]
    assert dlg.ports_tree.topLevelItem(0).text(0) == "5173"
    dlg.close()


def test_files_view_explorer_copy_cut_paste_create_rename_delete(
    qtbot: Any,
    tmp_path: Path,
) -> None:
    from PySide6.QtCore import QMimeData, QUrl

    from gitit.desktop.files_view import FilesView

    proj = tmp_path / "proj"
    proj.mkdir()
    external = tmp_path / "from-os.txt"
    external.write_text("os clipboard\n", encoding="utf-8")

    delete_decisions: list[bool] = [False, True]
    changed_count = 0
    mime_slot: list[QMimeData | None] = [None]

    def _set_mime(mime: QMimeData | None) -> None:
        mime_slot[0] = mime

    view = FilesView(
        confirm_delete=lambda _nodes: delete_decisions.pop(0),
        clipboard_mime_getter=lambda: mime_slot[0],
        clipboard_mime_setter=_set_mime,
    )

    def _on_changed() -> None:
        nonlocal changed_count
        changed_count += 1

    view.files_changed.connect(_on_changed)
    qtbot.addWidget(view)
    view.set_project(proj)

    # Create folder and file
    folder = view.create_new_folder("", name="docs")
    assert folder is not None
    assert folder.is_dir()
    created = view.create_new_file("docs", name="intro.md")
    assert created is not None
    assert created.is_file()
    qtbot.waitUntil(
        lambda: (
            view.current_preview is not None and view.current_preview.rel_path == "docs/intro.md"
        ),
        timeout=4000,
    )

    # Copy selected file and paste in same folder -> intro - Copy.md
    assert view.copy_selected() == [created.resolve()]
    pasted = view.paste_into_target("docs")
    assert len(pasted) == 1
    assert pasted[0].name == "intro - Copy.md"

    # Paste an external file placed on the OS clipboard (like Explorer Ctrl+C)
    ext_mime = QMimeData()
    ext_mime.setUrls([QUrl.fromLocalFile(str(external))])
    mime_slot[0] = ext_mime
    pasted_ext = view.paste_into_target("")
    assert pasted_ext == [proj / "from-os.txt"]
    assert (proj / "from-os.txt").read_text(encoding="utf-8") == "os clipboard\n"

    # Simulate Windows Explorer Cut via Preferred DropEffect only (move inside project)
    win_cut_mime = QMimeData()
    win_cut_mime.setUrls([QUrl.fromLocalFile(str(proj / "from-os.txt"))])
    win_cut_mime.setData("Preferred DropEffect", b"\x02\x00\x00\x00")
    mime_slot[0] = win_cut_mime
    moved_win = view.paste_into_target("docs")
    assert moved_win == [(proj / "docs" / "from-os.txt").resolve()]
    assert not (proj / "from-os.txt").exists()
    assert mime_slot[0] is None

    # Select moved file, cut via gitit, and move back to project root
    view.reload_tree(preserve_expanded=True, select_rel_path="docs/from-os.txt")
    assert view.cut_selected() == [(proj / "docs" / "from-os.txt").resolve()]
    moved_back = view.paste_into_target("")
    assert moved_back == [(proj / "from-os.txt").resolve()]
    assert not (proj / "docs" / "from-os.txt").exists()

    # Rename selected file
    renamed = view.rename_selected("guide.txt")
    assert renamed == (proj / "guide.txt").resolve()

    # Delete respects Cancel first, then deletes on Confirm
    assert view.delete_selected() == []
    assert (proj / "guide.txt").is_file()
    deleted = view.delete_selected()
    assert deleted == [(proj / "guide.txt").resolve()]
    assert not (proj / "guide.txt").exists()
    assert changed_count >= 6
    view.shutdown()
