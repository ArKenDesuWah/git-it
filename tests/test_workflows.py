import subprocess
from collections import deque
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from gitit.config import ConfigSnapshot, load_config
from gitit.git_ops import GitClient, PushResult
from gitit.github_api import CreateRepoResult, FetchReposResult, GitHubRepo
from gitit.ui import Choice
from gitit.workflows import run_config_workflow, run_log_workflow, run_smart_workflow


class FakeUI:
    """Deterministic in-memory Prompter adapter for end-to-end workflow tests."""

    def __init__(
        self,
        *,
        selects: Sequence[Any] = (),
        checkboxes: Sequence[list[Any] | None] = (),
        texts: Sequence[str | None] = (),
        confirms: Sequence[bool | None] = (),
    ) -> None:
        self._selects = deque(selects)
        self._checkboxes = deque(checkboxes)
        self._texts = deque(texts)
        self._confirms = deque(confirms)
        self.messages: list[str] = []
        self.select_prompts: list[tuple[str, list[Choice], Any]] = []
        self.checkbox_prompts: list[tuple[str, list[Choice]]] = []

    def info(self, message: str) -> None:
        self.messages.append(message)

    def success(self, message: str) -> None:
        self.messages.append(message)

    def warning(self, message: str) -> None:
        self.messages.append(message)

    def error(self, message: str) -> None:
        self.messages.append(message)

    def select(
        self,
        message: str,
        choices: Sequence[Choice],
        *,
        default: Any = None,
    ) -> Any | None:
        self.select_prompts.append((message, list(choices), default))
        return self._selects.popleft() if self._selects else None

    def checkbox(
        self,
        message: str,
        choices: Sequence[Choice],
    ) -> list[Any] | None:
        self.checkbox_prompts.append((message, list(choices)))
        return self._checkboxes.popleft() if self._checkboxes else None

    def text(
        self,
        message: str,
        *,
        default: str = "",
        validate: Callable[[str], str | None] | None = None,
    ) -> str | None:
        value = self._texts.popleft() if self._texts else default
        if value is not None and validate is not None:
            err = validate(value)
            assert err is None, f"FakeUI provided invalid text {value!r}: {err}"
        return value

    def confirm(self, message: str, *, default: bool = True) -> bool | None:
        return self._confirms.popleft() if self._confirms else default


class FakeGitHub:
    def __init__(
        self,
        *,
        fetch_result: FetchReposResult | None = None,
        create_result: CreateRepoResult | None = None,
    ) -> None:
        self.fetch_result = fetch_result or FetchReposResult(repos=[], used_token=False)
        self.create_result = create_result or CreateRepoResult(ok=False, error="not configured")
        self.created_calls: list[tuple[str, str, bool]] = []

    def fetch_repos(self, *, username: str | None, token: str | None) -> FetchReposResult:
        return self.fetch_result

    def create_repo(
        self,
        name: str,
        *,
        token: str,
        private: bool = True,
        description: str = "Initialized by gitit",
    ) -> CreateRepoResult:
        self.created_calls.append((name, token, private))
        return self.create_result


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


def test_zero_commit_clean_repo_does_not_offer_publish(tmp_path):
    repo = tmp_path / "empty-repo"
    git = _init_repo(repo)
    ui = FakeUI()
    cfg = load_config(cwd=repo, home=tmp_path / "home", environ={})

    code = run_smart_workflow(ui=ui, git=git, github=FakeGitHub(), config=cfg)

    assert code == 0
    assert ui.select_prompts == []
    assert any("尚未有任何 Commit" in msg for msg in ui.messages)


def test_first_commit_offers_all_types_with_init_default_and_normalizes_scope(tmp_path):
    repo = tmp_path / "new-repo"
    git = _init_repo(repo)
    (repo / "app.py").write_text("print('hi')\n", encoding="utf-8")

    # User picks a non-init type on first commit, types uppercase scope, and skips publish
    ui = FakeUI(
        checkboxes=[["app.py"]],
        selects=["✨ feat", "skip"],
        texts=["  Core  ", "bootstrap application"],
    )
    cfg = load_config(cwd=repo, home=tmp_path / "home", environ={})

    code = run_smart_workflow(ui=ui, git=git, github=FakeGitHub(), config=cfg)

    assert code == 0
    # First select is commit type: all choices available, default is 🎉 init
    _, choices, default = ui.select_prompts[0]
    assert len(choices) > 1
    assert default == "🎉 init"

    log_line = _git(repo, "log", "-1", "--pretty=%s").strip()
    assert log_line == "✨ feat(core): bootstrap application"


def test_unchecking_previously_staged_file_unstages_it_before_commit(tmp_path):
    repo = tmp_path / "repo"
    git = _init_repo(repo)
    (repo / "keep.txt").write_text("v1\n", encoding="utf-8")
    (repo / "skip.txt").write_text("v1\n", encoding="utf-8")
    _git(repo, "add", ".")
    git.commit("🎉 init(init): initial commit")

    (repo / "keep.txt").write_text("v2\n", encoding="utf-8")
    (repo / "skip.txt").write_text("v2\n", encoding="utf-8")
    _git(repo, "add", "skip.txt")  # Already staged before running gitit
    _git(repo, "remote", "add", "origin", "https://example.com/u/repo.git")

    # User selects only keep.txt (unchecks skip.txt) and chooses to keep commit local
    ui = FakeUI(
        checkboxes=[["keep.txt"]],
        selects=["🐛 fix", "keep"],
        texts=["core", "update keep only"],
    )
    cfg = load_config(cwd=repo, home=tmp_path / "home", environ={})

    code = run_smart_workflow(ui=ui, git=git, github=FakeGitHub(), config=cfg)

    assert code == 0
    committed_files = (
        _git(repo, "show", "--name-only", "--pretty=format:", "HEAD").strip().splitlines()
    )
    assert committed_files == ["keep.txt"]
    # skip.txt should still have unstaged modification in working tree
    remaining = git.get_changed_files()
    assert [f.path for f in remaining] == ["skip.txt"]
    assert remaining[0].is_staged is False


def test_publish_prompts_template_creation_when_token_missing(tmp_path):
    repo = tmp_path / "unpublished"
    home = tmp_path / "home"
    git = _init_repo(repo)
    (repo / "README.md").write_text("# hi\n", encoding="utf-8")
    _git(repo, "add", ".")
    git.commit("🎉 init(init): initial commit")

    # Clean tree, no origin -> private publish -> missing token -> create template
    ui = FakeUI(selects=["private"], confirms=[True])
    cfg = load_config(cwd=repo, home=home, environ={})

    code = run_smart_workflow(ui=ui, git=git, github=FakeGitHub(), config=cfg)

    assert code == 0
    assert (home / ".config" / "gitit" / ".env").is_file()
    assert any("GITHUB_TOKEN" in msg for msg in ui.messages)


def test_push_without_upstream_uses_set_upstream(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    git = _init_repo(repo)
    (repo / "a.txt").write_text("1\n", encoding="utf-8")
    _git(repo, "add", ".")
    git.commit("🎉 init(init): initial commit")
    _git(repo, "remote", "add", "origin", "https://example.com/u/repo.git")

    push_calls: list[tuple[str | None, bool]] = []

    def fake_push(*, branch=None, set_upstream=False):
        push_calls.append((branch, set_upstream))
        return PushResult(ok=True, used_set_upstream=set_upstream)

    monkeypatch.setattr(git, "push", fake_push)

    ui = FakeUI(selects=["push"])
    cfg = load_config(cwd=repo, home=tmp_path / "home", environ={})

    code = run_smart_workflow(ui=ui, git=git, github=FakeGitHub(), config=cfg)

    assert code == 0
    assert push_calls == [("main", True)]


def test_config_workflow_masks_token_and_can_create_template(tmp_path):
    home = tmp_path / "home"
    cfg = ConfigSnapshot(
        username="alice",
        token="ghp_secret123456",
        global_config_path=home / ".config" / "gitit" / ".env",
        loaded_from=(),
    )
    ui = FakeUI(confirms=[True])

    code = run_config_workflow(ui=ui, config=cfg, init_only=False)

    assert code == 0
    assert (home / ".config" / "gitit" / ".env").is_file()
    joined = "\n".join(ui.messages)
    assert "ghp_secret123456" not in joined
    assert "ghp_****" in joined


def test_non_repo_clone_reports_401_downgrade_and_clones(tmp_path, monkeypatch):
    workdir = tmp_path / "workspace"
    workdir.mkdir()
    git = GitClient(cwd=workdir)
    cloned: list[tuple[str, Path]] = []

    def fake_clone(url: str, target: Path) -> None:
        cloned.append((url, target))

    monkeypatch.setattr(git, "clone", fake_clone)

    github = FakeGitHub(
        fetch_result=FetchReposResult(
            repos=[
                GitHubRepo(
                    name="demo-repo",
                    clone_url="https://github.com/alice/demo-repo.git",
                    private=False,
                    description="Demo",
                )
            ],
            used_token=False,
            token_invalid_downgraded=True,
        )
    )
    cfg = load_config(
        cwd=workdir,
        home=tmp_path / "home",
        environ={"GITHUB_USERNAME": "alice", "GITHUB_TOKEN": "expired"},
    )
    ui = FakeUI(selects=["clone", ("demo-repo", "https://github.com/alice/demo-repo.git")])

    code = run_smart_workflow(ui=ui, git=git, github=github, config=cfg)

    assert code == 0
    assert cloned == [("https://github.com/alice/demo-repo.git", workdir / "demo-repo")]
    assert any("降級" in msg for msg in ui.messages)


def test_log_workflow_warns_outside_git_repo(tmp_path):
    plain_dir = tmp_path / "not-a-repo"
    plain_dir.mkdir()
    ui = FakeUI()

    code = run_log_workflow(ui=ui, git=GitClient(cwd=plain_dir))

    assert code == 1
    assert any("不是 Git 倉庫" in msg for msg in ui.messages)


def test_log_workflow_handles_empty_repo_gracefully(tmp_path):
    repo = tmp_path / "empty"
    git = _init_repo(repo)
    ui = FakeUI()

    code = run_log_workflow(ui=ui, git=git)

    assert code == 0
    assert ui.select_prompts == []
    assert any("尚未有任何 Commit" in msg for msg in ui.messages)


def test_log_workflow_plain_mode_prints_without_prompts(tmp_path):
    repo = tmp_path / "repo"
    git = _init_repo(repo)
    (repo / "a.txt").write_text("1\n", encoding="utf-8")
    _git(repo, "add", "a.txt")
    git.commit("🎉 init(init): initial commit")

    ui = FakeUI()
    code = run_log_workflow(ui=ui, git=git, plain=True)

    assert code == 0
    assert ui.select_prompts == []
    assert len(ui.messages) == 1
    assert "🎉 init(init): initial commit" in ui.messages[0]
    assert "main" in ui.messages[0]


def test_log_workflow_interactive_detail_diff_and_back_loop(tmp_path):
    repo = tmp_path / "repo"
    git = _init_repo(repo)
    (repo / "app.py").write_text("v = 1\n", encoding="utf-8")
    _git(repo, "add", "app.py")
    git.commit("🎉 init(init): initial commit")

    (repo / "app.py").write_text("v = 2\n", encoding="utf-8")
    _git(repo, "add", "app.py")
    git.commit("✨ feat(core): bump value")

    latest_hash = git.get_commit_log(limit=1)[0].full_hash
    # Select latest commit -> inspect diff -> return to list -> exit
    ui = FakeUI(selects=[latest_hash, "diff", "back", "__exit__"])

    code = run_log_workflow(ui=ui, git=git, plain=False)

    assert code == 0
    output = "\n".join(ui.messages)
    assert latest_hash in output
    assert "app.py" in output
    assert "-v = 1" in output
    assert "+v = 2" in output
