"""Tests for read-only project file browser and safe text/image/binary preview."""

from __future__ import annotations

from pathlib import Path

from gitit.file_browser import (
    PreviewKind,
    copy_or_move_entries,
    create_project_file,
    create_project_folder,
    delete_project_entries,
    find_files,
    format_file_size,
    is_markdown_path,
    list_directory,
    read_file_preview,
    rename_project_entry,
    unique_destination_path,
    write_project_file,
)


def test_list_directory_filters_hidden_and_sorts_dirs_first(tmp_path: Path) -> None:
    (tmp_path / "src").mkdir()
    (tmp_path / "docs").mkdir()
    (tmp_path / ".venv").mkdir()
    (tmp_path / "node_modules").mkdir()
    (tmp_path / ".env").write_text("SECRET=1\n", encoding="utf-8")
    (tmp_path / "README.md").write_text("# hi\n", encoding="utf-8")
    (tmp_path / "app.py").write_text("print(1)\n", encoding="utf-8")

    visible = list_directory(tmp_path, show_hidden=False)
    assert [(n.name, n.is_dir) for n in visible] == [
        ("docs", True),
        ("src", True),
        ("app.py", False),
        ("README.md", False),
    ]

    with_hidden = list_directory(tmp_path, show_hidden=True)
    names = {n.name for n in with_hidden}
    assert {".venv", "node_modules", ".env"}.issubset(names)


def test_find_files_skips_git_internals_and_matches_substrings(tmp_path: Path) -> None:
    (tmp_path / ".git" / "objects").mkdir(parents=True)
    (tmp_path / ".git" / "objects" / "target.txt").write_text("obj", encoding="utf-8")
    (tmp_path / "src" / "pkg").mkdir(parents=True)
    (tmp_path / "src" / "pkg" / "target_mod.py").write_text("x = 1\n", encoding="utf-8")

    hits = find_files(tmp_path, "target", show_hidden=True)
    assert [h.rel_path for h in hits] == ["src/pkg/target_mod.py"]


def test_read_file_preview_handles_text_image_binary_truncation_and_traversal(
    tmp_path: Path,
) -> None:
    outside = tmp_path / "secret.txt"
    outside.write_text("top-secret", encoding="utf-8")

    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "hello.py").write_text("a = 1\nb = 2\n", encoding="utf-8")
    (proj / "logo.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    (proj / "demo.mp4").write_bytes(b"\x00\x00\x00\x18ftypmp42")
    (proj / "data.bin").write_bytes(b"\x00\x01\x02\x03")
    (proj / "large.txt").write_text("x" * 1024, encoding="utf-8")

    txt = read_file_preview(proj, "hello.py")
    assert txt.kind == PreviewKind.TEXT
    assert txt.line_count == 3
    assert "a = 1" in txt.content

    img = read_file_preview(proj, "logo.png")
    assert img.kind == PreviewKind.IMAGE

    vid = read_file_preview(proj, "demo.mp4")
    assert vid.kind == PreviewKind.VIDEO

    binary = read_file_preview(proj, "data.bin")
    assert binary.kind == PreviewKind.BINARY

    trunc = read_file_preview(proj, "large.txt", max_bytes=128)
    assert trunc.kind == PreviewKind.TEXT
    assert trunc.is_truncated is True

    escaped = read_file_preview(proj, "../secret.txt")
    assert escaped.kind == PreviewKind.ERROR

    assert format_file_size(500) == "500 B"
    assert format_file_size(2048) == "2.0 KB"


def test_is_markdown_path_and_write_project_file(tmp_path: Path) -> None:
    import pytest

    assert is_markdown_path("docs/MVP.md") is True
    assert is_markdown_path("NOTES.MARKDOWN") is True
    assert is_markdown_path("src/app.py") is False

    proj = tmp_path / "proj"
    proj.mkdir()
    lf_file = proj / "notes.md"
    lf_file.write_bytes(b"# Hello\nworld\n")
    write_project_file(proj, "notes.md", "# Updated\nline2\n")
    assert lf_file.read_bytes() == b"# Updated\nline2\n"

    # Existing CRLF endings are preserved on save
    crlf_file = proj / "win.md"
    crlf_file.write_bytes(b"# Win\r\nline1\r\n")
    write_project_file(proj, "win.md", "# Win\nline2\n")
    assert crlf_file.read_bytes() == b"# Win\r\nline2\r\n"

    # Path traversal and directories are strictly rejected
    (proj / "sub").mkdir()
    with pytest.raises(ValueError, match="超出專案目錄"):
        write_project_file(proj, "../escape.md", "nope")
    with pytest.raises(ValueError, match="資料夾"):
        write_project_file(proj, "sub", "nope")


def test_explorer_file_operations_and_safety_guards(tmp_path: Path) -> None:
    import pytest

    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / ".git").mkdir()
    (proj / ".git" / "config").write_text("[core]\n", encoding="utf-8")

    external = tmp_path / "external.txt"
    external.write_text("from explorer\n", encoding="utf-8")

    # Create file & folder
    created_dir = create_project_folder(proj, "", "assets")
    assert created_dir.is_dir()
    created_file = create_project_file(proj, "assets", "note.txt", "hello\n")
    assert created_file.read_text(encoding="utf-8") == "hello\n"

    # Duplicate collision naming
    copy1 = copy_or_move_entries(proj, [created_file], "assets", move=False)
    copy2 = copy_or_move_entries(proj, [created_file], "assets", move=False)
    assert copy1[0].name == "note - Copy.txt"
    assert copy2[0].name == "note - Copy (2).txt"
    assert unique_destination_path(proj / "assets", "note.txt").name == "note - Copy (3).txt"

    # Copy external file from outside project root (simulating OS Explorer Ctrl+C -> Ctrl+V)
    pasted_ext = copy_or_move_entries(proj, [external], "", move=False)
    assert pasted_ext[0] == proj / "external.txt"
    assert pasted_ext[0].read_text(encoding="utf-8") == "from explorer\n"
    assert external.is_file()

    # Cut/move into subfolder; same-folder cut is a no-op
    dest = create_project_folder(proj, "", "docs")
    moved = copy_or_move_entries(proj, [pasted_ext[0]], "docs", move=True)
    assert moved[0] == dest / "external.txt"
    assert not (proj / "external.txt").exists()
    assert copy_or_move_entries(proj, [moved[0]], "docs", move=True) == []

    # Rename file and reject collision
    renamed = rename_project_entry(proj, "docs/external.txt", "guide.txt")
    assert renamed == dest / "guide.txt"
    with pytest.raises(ValueError, match="已存在"):
        rename_project_entry(proj, "assets/note - Copy.txt", "note.txt")

    # Reject folder copy into itself, external cut, .git edits, traversal, invalid names
    with pytest.raises(ValueError, match="自身子目錄"):
        copy_or_move_entries(proj, [proj / "assets"], "assets", move=False)
    with pytest.raises(ValueError, match="超出專案目錄"):
        copy_or_move_entries(proj, [external], "", move=True)
    with pytest.raises(ValueError, match=r"\.git"):
        delete_project_entries(proj, [".git/config"])
    with pytest.raises(ValueError, match="不合法字元"):
        create_project_file(proj, "", "bad:name.txt")
    with pytest.raises(ValueError, match="路徑分隔"):
        create_project_folder(proj, "", "a/b")

    # Delete folder + nested file deduplication
    deleted = delete_project_entries(proj, ["assets", "assets/note.txt"])
    assert len(deleted) == 1
    assert not (proj / "assets").exists()
