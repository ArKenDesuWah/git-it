"""Project file browser and safe Explorer-style file operations core."""

from __future__ import annotations

import shutil
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

DEFAULT_HIDDEN_DIRS: frozenset[str] = frozenset(
    {
        ".git",
        ".venv",
        "venv",
        "node_modules",
        "__pycache__",
        ".pytest_cache",
        ".ruff_cache",
        ".mypy_cache",
        "dist",
        "build",
        "target",
    }
)

IMAGE_EXTENSIONS: frozenset[str] = frozenset(
    {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".ico", ".svg"}
)
VIDEO_EXTENSIONS: frozenset[str] = frozenset({".mp4", ".webm", ".mov", ".m4v", ".avi", ".mkv"})
MARKDOWN_EXTENSIONS: frozenset[str] = frozenset({".md", ".markdown", ".mdx", ".mdown", ".mkd"})
README_CANDIDATES: tuple[str, ...] = (
    "README.md",
    "README.zh-TW.md",
    "README.zh-Hant.md",
    "readme.md",
    "README.MD",
    "README.txt",
)


class PreviewKind(StrEnum):
    """Classification of a read-only file preview."""

    TEXT = "text"
    IMAGE = "image"
    VIDEO = "video"
    BINARY = "binary"
    ERROR = "error"


@dataclass(frozen=True)
class FileNode:
    """Single file or directory entry inside a project root."""

    rel_path: str
    name: str
    is_dir: bool
    size_bytes: int = 0
    is_hidden: bool = False


@dataclass(frozen=True)
class FilePreview:
    """Read-only preview payload for a project file."""

    rel_path: str
    abs_path: Path
    kind: PreviewKind
    size_bytes: int = 0
    line_count: int = 0
    content: str = ""
    is_truncated: bool = False


def is_markdown_path(path: str | Path) -> bool:
    """Return True if `path` has a recognized Markdown file extension."""
    return Path(path).suffix.lower() in MARKDOWN_EXTENSIONS


def format_file_size(size_bytes: int) -> str:
    """Format byte size into a compact human-readable label."""
    if size_bytes < 1024:
        return f"{size_bytes} B"
    if size_bytes < 1024 * 1024:
        return f"{size_bytes / 1024:.1f} KB"
    return f"{size_bytes / (1024 * 1024):.1f} MB"


def _resolve_contained(project_root: Path, rel_path: str) -> Path | None:
    """Resolve `rel_path` strictly inside `project_root`, blocking traversal escapes."""
    clean = rel_path.strip().replace("\\", "/").lstrip("/")
    try:
        root_resolved = project_root.resolve()
        target = (root_resolved / clean).resolve() if clean else root_resolved
        target.relative_to(root_resolved)
    except (OSError, ValueError):
        return None
    return target


def _is_hidden_entry(name: str, is_dir: bool) -> bool:
    if name.startswith("."):
        return True
    return bool(is_dir and name in DEFAULT_HIDDEN_DIRS)


def list_directory(
    project_root: Path,
    rel_dir: str = "",
    *,
    show_hidden: bool = False,
) -> list[FileNode]:
    """Return one-level children under `rel_dir`, folders first then files alphabetically."""
    target = _resolve_contained(project_root, rel_dir)
    if target is None or not target.is_dir():
        return []

    root_resolved = project_root.resolve()
    nodes: list[FileNode] = []
    try:
        children = list(target.iterdir())
    except OSError:
        return []

    for child in children:
        try:
            is_dir = child.is_dir()
        except OSError:
            continue
        hidden = _is_hidden_entry(child.name, is_dir)
        if hidden and not show_hidden:
            continue
        try:
            rel = child.resolve().relative_to(root_resolved).as_posix()
        except (OSError, ValueError):
            continue
        size = 0
        if not is_dir:
            try:
                size = child.stat().st_size
            except OSError:
                size = 0
        nodes.append(
            FileNode(
                rel_path=rel,
                name=child.name,
                is_dir=is_dir,
                size_bytes=size,
                is_hidden=hidden,
            )
        )

    nodes.sort(key=lambda n: (0 if n.is_dir else 1, n.name.casefold()))
    return nodes


def find_files(
    project_root: Path,
    query: str,
    *,
    show_hidden: bool = False,
    limit: int = 200,
) -> list[FileNode]:
    """Return flat matching files under `project_root` (bounded for fast UI filtering)."""
    needle = query.strip().casefold()
    if not needle or not project_root.is_dir():
        return []

    root_resolved = project_root.resolve()
    matches: list[FileNode] = []
    stack: list[Path] = [root_resolved]

    while stack and len(matches) < limit:
        current = stack.pop()
        try:
            entries = sorted(current.iterdir(), key=lambda p: p.name.casefold(), reverse=True)
        except OSError:
            continue

        for child in entries:
            try:
                is_dir = child.is_dir()
            except OSError:
                continue
            hidden = _is_hidden_entry(child.name, is_dir)
            if hidden and not show_hidden:
                continue
            if is_dir:
                # Never descend into .git object store even when show_hidden=True
                if child.name == ".git":
                    continue
                stack.append(child)
                continue
            try:
                rel = child.resolve().relative_to(root_resolved).as_posix()
            except (OSError, ValueError):
                continue
            if needle in rel.casefold():
                try:
                    size = child.stat().st_size
                except OSError:
                    size = 0
                matches.append(
                    FileNode(
                        rel_path=rel,
                        name=child.name,
                        is_dir=False,
                        size_bytes=size,
                        is_hidden=hidden,
                    )
                )
                if len(matches) >= limit:
                    break

    matches.sort(key=lambda n: n.rel_path.casefold())
    return matches


def read_file_preview(
    project_root: Path,
    rel_path: str,
    *,
    max_bytes: int = 1_048_576,
) -> FilePreview:
    """Safely read a text/image/binary preview without loading huge files into memory."""
    target = _resolve_contained(project_root, rel_path)
    if target is None or not target.is_file():
        return FilePreview(
            rel_path=rel_path,
            abs_path=project_root / rel_path,
            kind=PreviewKind.ERROR,
            content="找不到檔案或路徑超出專案目錄範圍。",
        )

    try:
        size_bytes = target.stat().st_size
    except OSError as exc:
        return FilePreview(
            rel_path=rel_path,
            abs_path=target,
            kind=PreviewKind.ERROR,
            content=f"無法讀取檔案資訊：{exc}",
        )

    if target.suffix.lower() in IMAGE_EXTENSIONS:
        return FilePreview(
            rel_path=rel_path,
            abs_path=target,
            kind=PreviewKind.IMAGE,
            size_bytes=size_bytes,
        )

    if target.suffix.lower() in VIDEO_EXTENSIONS:
        return FilePreview(
            rel_path=rel_path,
            abs_path=target,
            kind=PreviewKind.VIDEO,
            size_bytes=size_bytes,
        )

    try:
        with target.open("rb") as handle:
            raw = handle.read(max_bytes + 1)
    except OSError as exc:
        return FilePreview(
            rel_path=rel_path,
            abs_path=target,
            kind=PreviewKind.ERROR,
            size_bytes=size_bytes,
            content=f"無法讀取檔案內容：{exc}",
        )

    is_truncated = len(raw) > max_bytes
    sample = raw[:max_bytes]
    if b"\x00" in sample:
        return FilePreview(
            rel_path=rel_path,
            abs_path=target,
            kind=PreviewKind.BINARY,
            size_bytes=size_bytes,
            content=f"二進位檔案（{format_file_size(size_bytes)}）— 不顯示純文字預覽。",
        )

    text = sample.decode("utf-8", errors="replace")
    return FilePreview(
        rel_path=rel_path,
        abs_path=target,
        kind=PreviewKind.TEXT,
        size_bytes=size_bytes,
        line_count=text.count("\n") + (1 if text else 0),
        content=text,
        is_truncated=is_truncated,
    )


def write_project_file(
    project_root: Path,
    rel_path: str,
    content: str,
) -> Path:
    """Safely write UTF-8 text to a contained project file, preserving existing CRLF endings."""
    target = _resolve_contained(project_root, rel_path)
    if target is None:
        raise ValueError(f"路徑超出專案目錄範圍：{rel_path}")
    if target.exists() and target.is_dir():
        raise ValueError(f"目標路徑為資料夾，無法寫入：{rel_path}")

    use_crlf = False
    if target.is_file():
        try:
            with target.open("rb") as handle:
                sample = handle.read(65_536)
            use_crlf = b"\r\n" in sample
        except OSError:
            use_crlf = False

    normalized = content.replace("\r\n", "\n")
    if use_crlf:
        normalized = normalized.replace("\n", "\r\n")
    target.write_bytes(normalized.encode("utf-8"))
    return target


def read_project_readme(
    project_root: Path,
    *,
    max_bytes: int = 131_072,
) -> tuple[str | None, str]:
    """Read the first available README file inside `project_root` safely."""
    for name in README_CANDIDATES:
        resolved = _resolve_contained(project_root, name)
        if resolved is None or not resolved.is_file():
            continue
        preview = read_file_preview(project_root, name, max_bytes=max_bytes)
        if preview.kind == PreviewKind.TEXT and preview.content.strip():
            return name, preview.content
    return None, ""


_INVALID_NAME_CHARS = frozenset('<>:"|?*\x00')


def _validate_entry_name(name: str) -> str:
    """Validate a single file or folder name for cross-platform/Windows safety."""
    clean = name.strip() if isinstance(name, str) else ""
    if not clean or clean in (".", ".."):
        raise ValueError("名稱不可為空白、`.` 或 `..`。")
    if "/" in clean or "\\" in clean:
        raise ValueError(f"名稱不可包含路徑分隔符號：{clean}")
    if any(ch in _INVALID_NAME_CHARS or ord(ch) < 32 for ch in clean):
        raise ValueError(f"名稱包含不合法字元：{clean}")
    if clean.endswith((".", " ")):
        raise ValueError(f"名稱不可結尾於句點或空白：{clean}")
    if clean.casefold() == ".git":
        raise ValueError("拒絕操作 `.git` 內部目錄。")
    return clean


def _assert_not_git_internal(project_root: Path, target: Path) -> Path:
    """Ensure `target` is strictly inside `project_root` and never inside `.git`."""
    root_resolved = project_root.resolve()
    target_resolved = target.resolve()
    try:
        rel = target_resolved.relative_to(root_resolved)
    except ValueError as exc:
        raise ValueError(f"路徑超出專案目錄範圍：{target}") from exc
    if not rel.parts:
        raise ValueError("拒絕直接修改或刪除專案根目錄。")
    if rel.parts[0].casefold() == ".git":
        raise ValueError("拒絕修改 Git 內部目錄 `.git`。")
    return target_resolved


def _resolve_dest_dir(project_root: Path, rel_dir: str) -> Path:
    """Resolve destination directory strictly inside `project_root` and outside `.git`."""
    root_resolved = project_root.resolve()
    target = _resolve_contained(project_root, rel_dir)
    if target is None or not target.is_dir():
        raise ValueError(f"目標資料夾不存在或超出專案範圍：{rel_dir}")
    if target != root_resolved:
        rel = target.relative_to(root_resolved)
        if rel.parts and rel.parts[0].casefold() == ".git":
            raise ValueError("拒絕寫入 Git 內部目錄 `.git`。")
    return target


def unique_destination_path(dest_dir: Path, name: str, *, is_dir: bool = False) -> Path:
    """Generate a non-colliding Explorer-style copy name (`foo - Copy.txt`)."""
    candidate = dest_dir / name
    if not candidate.exists() and not candidate.is_symlink():
        return candidate

    if is_dir:
        stem, suffix = name, ""
    else:
        p = Path(name)
        if p.name.startswith(".") and (p.suffix == "" or p.name.count(".") == 1):
            stem, suffix = name, ""
        else:
            stem, suffix = p.stem, p.suffix

    first = dest_dir / f"{stem} - Copy{suffix}"
    if not first.exists() and not first.is_symlink():
        return first

    counter = 2
    while True:
        next_candidate = dest_dir / f"{stem} - Copy ({counter}){suffix}"
        if not next_candidate.exists() and not next_candidate.is_symlink():
            return next_candidate
        counter += 1


def create_project_file(
    project_root: Path,
    parent_rel_dir: str,
    name: str,
    content: str = "",
) -> Path:
    """Create a new UTF-8 file inside a contained project folder."""
    clean_name = _validate_entry_name(name)
    parent_dir = _resolve_dest_dir(project_root, parent_rel_dir)
    target = parent_dir / clean_name
    if target.exists() or target.is_symlink():
        raise ValueError(f"檔案或資料夾已存在：{clean_name}")
    target.write_text(content, encoding="utf-8")
    return target


def create_project_folder(
    project_root: Path,
    parent_rel_dir: str,
    name: str,
) -> Path:
    """Create a new subfolder inside a contained project folder."""
    clean_name = _validate_entry_name(name)
    parent_dir = _resolve_dest_dir(project_root, parent_rel_dir)
    target = parent_dir / clean_name
    if target.exists() or target.is_symlink():
        raise ValueError(f"檔案或資料夾已存在：{clean_name}")
    target.mkdir()
    return target


def rename_project_entry(
    project_root: Path,
    rel_path: str,
    new_name: str,
) -> Path:
    """Rename a file or directory strictly inside `project_root`."""
    clean_name = _validate_entry_name(new_name)
    raw_target = _resolve_contained(project_root, rel_path)
    if raw_target is None or not (raw_target.exists() or raw_target.is_symlink()):
        raise ValueError(f"找不到要重新命名的項目：{rel_path}")
    src = _assert_not_git_internal(project_root, raw_target)
    dst = src.parent / clean_name
    if src == dst:
        return dst
    case_only = src.name.casefold() == clean_name.casefold()
    if (dst.exists() or dst.is_symlink()) and not case_only:
        raise ValueError(f"目標名稱已存在：{clean_name}")
    src.rename(dst)
    return dst


def _prune_nested_paths(paths: Sequence[Path]) -> list[Path]:
    """Deduplicate paths and drop descendants whose ancestor directory is already included."""
    unique: list[Path] = []
    seen: set[Path] = set()
    for p in paths:
        try:
            resolved = p.resolve()
        except OSError:
            continue
        if resolved in seen:
            continue
        seen.add(resolved)
        unique.append(resolved)

    unique.sort(key=lambda item: len(item.parts))
    kept: list[Path] = []
    for candidate in unique:
        if any(ancestor in candidate.parents for ancestor in kept if ancestor.is_dir()):
            continue
        kept.append(candidate)
    return kept


def delete_project_entries(
    project_root: Path,
    rel_paths: Sequence[str],
) -> list[Path]:
    """Safely delete contained files or folders (never root or `.git`)."""
    targets: list[Path] = []
    for rel_path in rel_paths:
        resolved = _resolve_contained(project_root, rel_path)
        if resolved is None or not (resolved.exists() or resolved.is_symlink()):
            continue
        targets.append(_assert_not_git_internal(project_root, resolved))

    deleted: list[Path] = []
    for target in _prune_nested_paths(targets):
        if target.is_symlink() or target.is_file():
            target.unlink(missing_ok=True)
            deleted.append(target)
        elif target.is_dir():
            shutil.rmtree(target)
            deleted.append(target)
    return deleted


def copy_or_move_entries(
    project_root: Path,
    source_paths: Sequence[Path],
    dest_rel_dir: str,
    *,
    move: bool = False,
) -> list[Path]:
    """Copy or move files/folders into `dest_rel_dir` with Explorer-style collision handling."""
    dest_dir = _resolve_dest_dir(project_root, dest_rel_dir)
    root_resolved = project_root.resolve()

    existing_sources: list[Path] = []
    for raw in source_paths:
        candidate = Path(raw)
        if candidate.exists() or candidate.is_symlink():
            existing_sources.append(candidate)

    pruned = _prune_nested_paths(existing_sources)
    results: list[Path] = []
    for src in pruned:
        if src.name.casefold() == ".git":
            raise ValueError("拒絕複製或移動 `.git` 內部目錄。")
        if move:
            _assert_not_git_internal(root_resolved, src)
            if src.parent.resolve() == dest_dir.resolve():
                continue
        if src.is_dir():
            dest_resolved = dest_dir.resolve()
            if dest_resolved == src or src in dest_resolved.parents:
                raise ValueError("無法將資料夾複製或移動到自身子目錄中。")

        dst = unique_destination_path(dest_dir, src.name, is_dir=src.is_dir())
        if move:
            shutil.move(str(src), str(dst))
        elif src.is_dir():
            shutil.copytree(src, dst)
        else:
            shutil.copy2(src, dst)
        results.append(dst)
    return results
