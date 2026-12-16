import subprocess
from pathlib import Path

import pytest

from gitit.git_ops import GitClient, GitCommandError, parse_porcelain_z


def _git(cwd: Path, *args: str) -> str:
    res = subprocess.run(
        ["git", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    return res.stdout


def _init_repo(path: Path) -> GitClient:
    path.mkdir(parents=True, exist_ok=True)
    _git(path, "init", "-b", "main")
    _git(path, "config", "user.name", "Test User")
    _git(path, "config", "user.email", "test@example.com")
    return GitClient(cwd=path)


def test_parse_porcelain_z_handles_unicode_spaces_and_renames():
    raw = "?? 說明 文件.md\0M  src/app.py\0R  new name.txt\0old name.txt\0"
    parsed = parse_porcelain_z(raw)

    assert len(parsed) == 3
    assert parsed[0].code == "??"
    assert parsed[0].path == "說明 文件.md"
    assert parsed[0].is_untracked is True
    assert parsed[0].is_staged is False

    assert parsed[1].code == "M "
    assert parsed[1].path == "src/app.py"
    assert parsed[1].is_staged is True
    assert parsed[1].is_unstaged is False

    assert parsed[2].code == "R "
    assert parsed[2].path == "new name.txt"
    assert parsed[2].orig_path == "old name.txt"
    assert parsed[2].display_path == "old name.txt -> new name.txt"


def test_is_repository_and_has_commits_lifecycle(tmp_path):
    plain_dir = tmp_path / "plain"
    plain_dir.mkdir()
    assert GitClient(cwd=plain_dir).is_repository() is False

    repo = tmp_path / "repo"
    client = _init_repo(repo)
    assert client.is_repository() is True
    assert client.has_commits() is False

    (repo / "README.md").write_text("hello\n", encoding="utf-8")
    _git(repo, "add", "README.md")
    client.commit("🎉 init(init): initial commit")
    assert client.has_commits() is True


def test_get_changed_files_real_repo_with_unicode_nested_and_rename(tmp_path):
    repo = tmp_path / "repo"
    client = _init_repo(repo)

    (repo / "old.txt").write_text("content\n", encoding="utf-8")
    _git(repo, "add", "old.txt")
    client.commit("🎉 init(init): initial commit")

    _git(repo, "mv", "old.txt", "renamed file.txt")
    (repo / "nested").mkdir()
    (repo / "nested" / "中文 檔案.txt").write_text("hi\n", encoding="utf-8")

    files = client.get_changed_files()
    by_path = {f.path: f for f in files}

    assert "renamed file.txt" in by_path
    assert by_path["renamed file.txt"].index_status == "R"
    assert by_path["renamed file.txt"].orig_path == "old.txt"

    assert "nested/中文 檔案.txt" in by_path
    assert by_path["nested/中文 檔案.txt"].is_untracked is True


def test_sync_staging_unstages_unchecked_files_in_existing_repo(tmp_path):
    repo = tmp_path / "repo"
    client = _init_repo(repo)

    (repo / "a.txt").write_text("v1\n", encoding="utf-8")
    (repo / "b.txt").write_text("v1\n", encoding="utf-8")
    _git(repo, "add", "a.txt", "b.txt")
    client.commit("🎉 init(init): initial commit")

    (repo / "a.txt").write_text("v2\n", encoding="utf-8")
    (repo / "b.txt").write_text("v2\n", encoding="utf-8")
    _git(repo, "add", "a.txt")  # Pre-staged before running gitit

    changed = client.get_changed_files()
    # User unchecks a.txt and selects only b.txt
    client.sync_staging(changed, selected_paths=["b.txt"])

    staged = _git(repo, "diff", "--cached", "--name-only").strip().splitlines()
    assert staged == ["b.txt"]


def test_sync_staging_unstages_unchecked_files_in_zero_commit_repo(tmp_path):
    repo = tmp_path / "repo"
    client = _init_repo(repo)

    (repo / "keep.txt").write_text("1\n", encoding="utf-8")
    (repo / "drop.txt").write_text("2\n", encoding="utf-8")
    _git(repo, "add", "drop.txt")

    changed = client.get_changed_files()
    client.sync_staging(changed, selected_paths=["keep.txt"])

    staged = _git(repo, "diff", "--cached", "--name-only").strip().splitlines()
    assert staged == ["keep.txt"]


def test_add_remote_and_publish_refuses_empty_repo_without_commits(tmp_path):
    repo = tmp_path / "repo"
    client = _init_repo(repo)

    with pytest.raises(GitCommandError):
        client.add_remote_and_publish("https://example.com/repo.git")


def test_upstream_and_unpushed_commits_in_real_repo(tmp_path):
    repo = tmp_path / "repo"
    client = _init_repo(repo)
    _git(repo, "remote", "add", "origin", "https://example.com/user/repo.git")

    (repo / "a.txt").write_text("v1\n", encoding="utf-8")
    _git(repo, "add", "a.txt")
    client.commit("🎉 init(init): initial commit")

    # No upstream tracking branch yet -> reports local commit as unpushed
    assert client.has_remote("origin") is True
    assert client.get_upstream_branch() is None
    assert len(client.get_unpushed_commits()) == 1

    # Simulate remote-tracking ref at HEAD and configure upstream tracking
    head_sha = _git(repo, "rev-parse", "HEAD").strip()
    _git(repo, "update-ref", "refs/remotes/origin/main", head_sha)
    _git(repo, "branch", "--set-upstream-to=origin/main", "main")

    assert client.get_upstream_branch() == "origin/main"
    assert client.get_unpushed_commits() == []

    # Second local commit shows up as unpushed relative to upstream
    (repo / "a.txt").write_text("v2\n", encoding="utf-8")
    _git(repo, "add", "a.txt")
    client.commit("✨ feat(core): update file")
    unpushed = client.get_unpushed_commits()
    assert len(unpushed) == 1
    assert "update file" in unpushed[0]


def test_push_command_and_non_fast_forward_detection(tmp_path, monkeypatch):
    client = GitClient(cwd=tmp_path)
    recorded_cmds: list[list[str]] = []

    def fake_run(cmd, **kwargs):
        recorded_cmds.append(list(cmd))
        if cmd == ["git", "push", "-u", "origin", "feature/demo"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="Branch set up", stderr="")
        return subprocess.CompletedProcess(
            cmd,
            1,
            stdout="",
            stderr="! [rejected] main -> main (fetch first)\nerror: failed to push some refs",
        )

    monkeypatch.setattr("gitit.git_ops.subprocess.run", fake_run)

    ok_res = client.push(branch="feature/demo", set_upstream=True)
    assert ok_res.ok is True
    assert ok_res.used_set_upstream is True
    assert recorded_cmds[0] == ["git", "push", "-u", "origin", "feature/demo"]

    rej_res = client.push()
    assert rej_res.ok is False
    assert rej_res.rejected_non_fast_forward is True
    assert recorded_cmds[1] == ["git", "push"]


def test_get_commit_log_empty_repo_returns_empty_list(tmp_path):
    repo = tmp_path / "empty"
    client = _init_repo(repo)
    assert client.get_commit_log() == []


def test_get_commit_log_filtering_all_branches_and_detail_diff(tmp_path):
    repo = tmp_path / "repo"
    client = _init_repo(repo)

    (repo / "app.py").write_text("x = 1\n", encoding="utf-8")
    _git(repo, "add", "app.py")
    client.commit("🎉 init(init): initial commit | with pipe")

    (repo / "app.py").write_text("x = 2\n", encoding="utf-8")
    _git(repo, "add", "app.py")
    client.commit("✨ feat(cli): add search support")

    (repo / "notes.md").write_text("mentions feat(cli): in docs\n", encoding="utf-8")
    _git(repo, "add", "notes.md")
    client.commit("📝 docs(readme): mention feat(cli): in text")

    # Create a side branch with its own commit
    _git(repo, "checkout", "-b", "side-branch")
    (repo / "side.txt").write_text("side\n", encoding="utf-8")
    _git(repo, "add", "side.txt")
    client.commit("🐛 fix(side): fix side issue")
    _git(repo, "checkout", "main")

    # Default log on main has 3 commits, newest first
    main_log = client.get_commit_log(limit=10)
    assert len(main_log) == 3
    assert main_log[0].subject == "📝 docs(readme): mention feat(cli): in text"
    assert main_log[2].subject == "🎉 init(init): initial commit | with pipe"
    assert "main" in main_log[0].refs

    # --all includes side-branch commit
    all_log = client.get_commit_log(limit=10, all_branches=True)
    assert len(all_log) == 4
    assert any("side-branch" in entry.refs for entry in all_log)

    # --type feat matches only the actual feat commit, not docs mentioning feat(cli):
    feat_log = client.get_commit_log(limit=10, commit_type="feat")
    assert [e.subject for e in feat_log] == ["✨ feat(cli): add search support"]

    # --search finds keyword case-insensitively
    search_log = client.get_commit_log(limit=10, search="SEARCH")
    assert [e.subject for e in search_log] == ["✨ feat(cli): add search support"]

    # Detail and diff inspection on the feat commit
    target_sha = feat_log[0].full_hash
    detail = client.get_commit_detail(target_sha)
    assert detail.full_hash == target_sha
    assert detail.author == "Test User"
    assert "✨ feat(cli): add search support" in detail.body
    assert "app.py" in detail.stat

    diff = client.get_commit_diff(target_sha)
    assert "-x = 1" in diff
    assert "+x = 2" in diff
