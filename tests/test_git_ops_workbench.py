"""Real-repository tests for GitClient workbench methods (summary, ahead/behind, file diff)."""

from __future__ import annotations

import subprocess
from pathlib import Path

from gitit.git_ops import GitClient


def _git(cwd: Path, *args: str) -> str:
    res = subprocess.run(
        ["git", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    return res.stdout.strip()


def _init_repo(path: Path) -> GitClient:
    path.mkdir(parents=True, exist_ok=True)
    _git(path, "init", "-b", "main")
    _git(path, "config", "user.name", "Test User")
    _git(path, "config", "user.email", "test@example.com")
    return GitClient(path)


def test_repo_summary_non_repo_and_empty_repo(tmp_path: Path) -> None:
    non_git = tmp_path / "plain"
    non_git.mkdir()
    assert GitClient(non_git).get_repo_summary().is_repo is False

    empty_repo = tmp_path / "empty"
    git = _init_repo(empty_repo)
    summary = git.get_repo_summary()
    assert summary.is_repo is True
    assert summary.has_commits is False
    assert summary.has_remote is False
    assert summary.ahead == 0
    assert summary.behind == 0


def test_ahead_behind_with_remote_tracking_ref(tmp_path: Path) -> None:
    local = tmp_path / "local"
    git = _init_repo(local)
    _git(local, "remote", "add", "origin", "https://example.com/user/demo.git")

    (local / "a.txt").write_text("v1\n", encoding="utf-8")
    _git(local, "add", "a.txt")
    _git(local, "commit", "-m", "🎉 init(init): initial commit")
    first_sha = _git(local, "rev-parse", "HEAD")

    _git(local, "update-ref", "refs/remotes/origin/main", first_sha)
    _git(local, "branch", "--set-upstream-to=origin/main", "main")
    assert git.get_ahead_behind() == (0, 0)

    (local / "a.txt").write_text("v2\n", encoding="utf-8")
    _git(local, "add", "a.txt")
    _git(local, "commit", "-m", "✨ feat(core): second commit")
    second_sha = _git(local, "rev-parse", "HEAD")

    assert git.get_ahead_behind() == (1, 0)
    summary = git.get_repo_summary()
    assert summary.ahead == 1
    assert summary.behind == 0
    assert summary.upstream == "origin/main"

    # Simulate remote advancing past local HEAD (behind=1)
    _git(local, "update-ref", "refs/remotes/origin/main", second_sha)
    _git(local, "reset", "--hard", first_sha)
    assert git.get_ahead_behind() == (0, 1)


def test_file_diff_staged_unstaged_untracked_binary_and_truncation(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    git = _init_repo(repo)
    f = repo / "app.py"
    f.write_text("line1\nline2\n", encoding="utf-8")
    _git(repo, "add", "app.py")
    _git(repo, "commit", "-m", "🎉 init(init): initial commit")

    # Modify both staged and unstaged (MM)
    f.write_text("line1\nline2-staged\n", encoding="utf-8")
    _git(repo, "add", "app.py")
    f.write_text("line1\nline2-staged\nline3-unstaged\n", encoding="utf-8")

    # Untracked text + untracked binary + huge text
    (repo / "notes.txt").write_text("hello\nworld\n", encoding="utf-8")
    (repo / "image.bin").write_bytes(b"\x89PNG\x00\x01\x02")
    (repo / "big.txt").write_text("x" * 2048, encoding="utf-8")

    changed = {c.path: c for c in git.get_changed_files()}

    mm_diff = git.get_file_diff(changed["app.py"])
    assert "Staged Changes" in mm_diff.content
    assert "Unstaged Changes" in mm_diff.content
    assert "+line2-staged" in mm_diff.content
    assert "+line3-unstaged" in mm_diff.content

    untracked_diff = git.get_file_diff(changed["notes.txt"])
    assert untracked_diff.is_untracked is True
    assert "+hello" in untracked_diff.content

    bin_diff = git.get_file_diff(changed["image.bin"])
    assert bin_diff.is_binary is True

    trunc_diff = git.get_file_diff(changed["big.txt"], max_bytes=256)
    assert trunc_diff.is_truncated is True


def test_append_to_gitignore_is_idempotent_and_preserves_newlines(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    git = _init_repo(repo)

    path1, added1 = git.append_to_gitignore("scratch\\notes.tmp")
    assert added1 is True
    assert path1.read_text(encoding="utf-8") == "scratch/notes.tmp\n"

    # Duplicate entry is ignored cleanly
    _path2, added2 = git.append_to_gitignore("scratch/notes.tmp")
    assert added2 is False
    assert path1.read_text(encoding="utf-8") == "scratch/notes.tmp\n"

    # File without trailing newline gets one before new rule
    path1.write_text("*.log", encoding="utf-8")
    _path3, added3 = git.append_to_gitignore("dist/")
    assert added3 is True
    assert path1.read_text(encoding="utf-8") == "*.log\ndist/\n"
