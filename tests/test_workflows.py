import subprocess
from collections import deque
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from gitit.config import ConfigSnapshot, InitPreferences, load_config
from gitit.git_ops import GitClient, PushResult
from gitit.github_api import CreateRepoResult, FetchReposResult, GitHubRepo
from gitit.project_init import ProjectScaffolder
from gitit.ui import Choice
from gitit.uv_ops import UvClient
from gitit.workflows import (
    run_config_workflow,
    run_log_workflow,
    run_smart_workflow,
    run_uv_workflow,
)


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
    ui = FakeUI(selects=["exit"])
    cfg = load_config(cwd=repo, home=tmp_path / "home", environ={})

    code = run_smart_workflow(ui=ui, git=git, github=FakeGitHub(), config=cfg)

    assert code == 0
    assert len(ui.select_prompts) == 1
    _, choices, _ = ui.select_prompts[0]
    option_values = [c.value for c in choices]
    assert "publish" not in option_values
    assert "config" in option_values
    assert any("尚未有任何 Commit" in msg for msg in ui.messages)


def test_first_commit_offers_all_types_with_init_default_and_normalizes_scope(tmp_path):
    repo = tmp_path / "new-repo"
    git = _init_repo(repo)
    (repo / "app.py").write_text("print('hi')\n", encoding="utf-8")

    # Hub defaults to commit -> pick non-init type -> uppercase scope -> skip publish
    ui = FakeUI(
        checkboxes=[["app.py"]],
        selects=["commit", "✨ feat", "skip"],
        texts=["  Core  ", "bootstrap application"],
    )
    cfg = load_config(cwd=repo, home=tmp_path / "home", environ={})

    code = run_smart_workflow(ui=ui, git=git, github=FakeGitHub(), config=cfg)

    assert code == 0
    # First select is hub menu (default=commit); second is commit type (default=🎉 init)
    _, _, hub_default = ui.select_prompts[0]
    assert hub_default == "commit"
    _, type_choices, type_default = ui.select_prompts[1]
    assert len(type_choices) > 1
    assert type_default == "🎉 init"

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

    # Hub -> commit -> select only keep.txt -> keep commit local
    ui = FakeUI(
        checkboxes=[["keep.txt"]],
        selects=["commit", "🐛 fix", "keep"],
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

    # Clean tree, no origin -> hub default is publish -> private -> missing token -> create template
    ui = FakeUI(selects=["publish", "private"], confirms=[True])
    cfg = load_config(cwd=repo, home=home, environ={})

    code = run_smart_workflow(ui=ui, git=git, github=FakeGitHub(), config=cfg)

    assert code == 0
    assert ui.select_prompts[0][2] == "publish"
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

    # Selecting push directly from hub runs push without a redundant confirmation prompt
    ui = FakeUI(selects=["push"])
    cfg = load_config(cwd=repo, home=tmp_path / "home", environ={})

    code = run_smart_workflow(ui=ui, git=git, github=FakeGitHub(), config=cfg)

    assert code == 0
    assert ui.select_prompts[0][2] == "push"
    assert push_calls == [("main", True)]


def test_clean_synced_repo_hub_defaults_to_log_and_reaches_log(tmp_path):
    repo = tmp_path / "synced"
    git = _init_repo(repo)
    (repo / "a.txt").write_text("1\n", encoding="utf-8")
    _git(repo, "add", ".")
    git.commit("🎉 init(init): initial commit")
    _git(repo, "remote", "add", "origin", "https://example.com/u/synced.git")
    head_sha = _git(repo, "rev-parse", "HEAD").strip()
    _git(repo, "update-ref", "refs/remotes/origin/main", head_sha)
    _git(repo, "branch", "--set-upstream-to=origin/main", "main")

    # Hub defaults to log -> enter log -> exit log
    ui = FakeUI(selects=["log", "__exit__"])
    cfg = load_config(cwd=repo, home=tmp_path / "home", environ={})

    code = run_smart_workflow(ui=ui, git=git, github=FakeGitHub(), config=cfg)

    assert code == 0
    assert ui.select_prompts[0][2] == "log"
    assert any("Commit 歷史紀錄" in msg for msg in ui.messages)


def test_hub_with_changes_allows_opening_config_without_committing(tmp_path):
    repo = tmp_path / "dirty"
    home = tmp_path / "home"
    git = _init_repo(repo)
    (repo / "draft.txt").write_text("wip\n", encoding="utf-8")

    # Even with dirty working tree, user can open config from the main hub
    ui = FakeUI(selects=["config"], confirms=[True])
    cfg = load_config(cwd=repo, home=home, environ={})

    code = run_smart_workflow(ui=ui, git=git, github=FakeGitHub(), config=cfg)

    assert code == 0
    assert ui.select_prompts[0][2] == "commit"
    assert (home / ".config" / "gitit" / ".env").is_file()


def test_non_repo_hub_allows_opening_config(tmp_path):
    workdir = tmp_path / "empty-dir"
    home = tmp_path / "home"
    workdir.mkdir()

    ui = FakeUI(selects=["config"], confirms=[True])
    cfg = load_config(cwd=workdir, home=home, environ={})

    code = run_smart_workflow(ui=ui, git=GitClient(cwd=workdir), github=FakeGitHub(), config=cfg)

    assert code == 0
    _, choices, _ = ui.select_prompts[0]
    assert "config" in [c.value for c in choices]
    assert (home / ".config" / "gitit" / ".env").is_file()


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


def test_log_workflow_interactive_filter_by_type_and_clear(tmp_path):
    repo = tmp_path / "repo"
    git = _init_repo(repo)
    (repo / "a.py").write_text("1\n", encoding="utf-8")
    _git(repo, "add", "a.py")
    git.commit("🎉 init(init): initial commit")

    (repo / "a.py").write_text("2\n", encoding="utf-8")
    _git(repo, "add", "a.py")
    git.commit("✨ feat(cli): add interactive menu")

    (repo / "a.py").write_text("3\n", encoding="utf-8")
    _git(repo, "add", "a.py")
    git.commit("🐛 fix(core): fix edge case")

    # Open filter -> choose type -> pick "feat" -> open filter -> clear -> exit
    ui = FakeUI(selects=["__filter__", "type", "feat", "__filter__", "clear", "__exit__"])

    code = run_log_workflow(ui=ui, git=git, plain=False)

    assert code == 0
    # After filtering by "feat", the log list prompt (index 3) should contain only the feat commit
    _, filtered_choices, _ = ui.select_prompts[3]
    commit_labels = [c.label for c in filtered_choices if c.value not in ("__filter__", "__exit__")]
    assert len(commit_labels) == 1
    assert "✨ feat(cli): add interactive menu" in commit_labels[0]

    # After clearing filters, the log list prompt (index 5) should restore all 3 commits
    _, restored_choices, _ = ui.select_prompts[5]
    restored_labels = [
        c.label for c in restored_choices if c.value not in ("__filter__", "__exit__")
    ]
    assert len(restored_labels) == 3


def test_hub_exposes_uv_menu_and_requires_confirm_on_dangerous_remove(tmp_path):
    repo = tmp_path / "py-repo"
    git = _init_repo(repo)
    (repo / "pyproject.toml").write_text(
        '[project]\nname = "py-repo"\nversion = "0.1.0"\ndependencies = ["httpx>=0.27"]\n'
        '[project.scripts]\npyrepo = "py_repo.cli:main"\n',
        encoding="utf-8",
    )
    _git(repo, "add", "pyproject.toml")
    git.commit("🎉 init(init): initial commit")

    uv_cmds: list[list[str]] = []

    def fake_uv_runner(cmd, **kwargs):
        uv_cmds.append(list(cmd))
        return subprocess.CompletedProcess(cmd, 0, stdout="done", stderr="")

    uv_client = UvClient(cwd=repo, runner=fake_uv_runner)
    cfg = load_config(cwd=repo, home=tmp_path / "home", environ={})

    # 1. User chooses uv -> remove -> httpx -> declines danger confirm (False) -> no uv call
    ui_cancel = FakeUI(selects=["uv", "remove", ("httpx", False)], confirms=[False])
    code = run_smart_workflow(
        ui=ui_cancel,
        git=git,
        github=FakeGitHub(),
        config=cfg,
        uv_client=uv_client,
    )
    assert code == 0
    assert uv_cmds == []
    assert "uv" in [c.value for c in ui_cancel.select_prompts[0][1]]

    # 2. User confirms danger prompt (True) -> executes uv remove
    ui_ok = FakeUI(selects=["uv", "remove", ("httpx", False)], confirms=[True])
    code2 = run_smart_workflow(
        ui=ui_ok,
        git=git,
        github=FakeGitHub(),
        config=cfg,
        uv_client=uv_client,
    )
    assert code2 == 0
    assert uv_cmds == [["uv", "remove", "httpx"]]


def test_uv_workflow_requires_confirm_for_existing_venv_and_force_tool_install(tmp_path):
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "cli-app"\nversion = "0.1.0"\n'
        '[project.scripts]\ncliapp = "cli_app.cli:main"\n',
        encoding="utf-8",
    )
    (tmp_path / ".venv").mkdir()

    from gitit.uv_ops import inspect_uv_project

    info = inspect_uv_project(tmp_path)
    uv_cmds: list[list[str]] = []

    def fake_runner(cmd, **kwargs):
        uv_cmds.append(list(cmd))
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    uv_client = UvClient(cwd=tmp_path, runner=fake_runner)

    # Decline rebuilding existing .venv -> aborted
    run_uv_workflow(FakeUI(selects=["venv"], confirms=[False]), uv_client, info)
    assert uv_cmds == []

    # Confirm force editable tool install -> runs command
    run_uv_workflow(FakeUI(selects=["tool_install"], confirms=[True]), uv_client, info)
    assert uv_cmds == [["uv", "tool", "install", "--editable", ".", "--force"]]


def test_non_repo_create_web_project_and_python_prefs_defaults(tmp_path):
    workdir = tmp_path / "workspace"
    workdir.mkdir()
    git = GitClient(cwd=workdir)
    cfg = load_config(cwd=workdir, home=tmp_path / "home", environ={})

    # 1. Create a Zero-build Web project from plain `gitit` hub
    ui_web = FakeUI(
        selects=["create", "web"],
        texts=["my-site"],
        checkboxes=[["assets"]],
        confirms=[False],
    )
    code = run_smart_workflow(ui=ui_web, git=git, github=FakeGitHub(), config=cfg)
    assert code == 0
    assert (workdir / "my-site" / "index.html").is_file()
    assert (workdir / "my-site" / "assets").is_dir()

    # 2. Create a Python project honoring InitPreferences (3.13, src, tests + docs pre-checked)
    def fake_py_runner(cmd, **kwargs):
        if cmd[:2] == ["uv", "init"]:
            target = Path(cmd[-1])
            target.mkdir(parents=True, exist_ok=True)
            (target / "main.py").write_text("print('hi')\n", encoding="utf-8")
            (target / "pyproject.toml").write_text(
                '[project]\nname = "demo-py"\nversion = "0.1.0"\n',
                encoding="utf-8",
            )
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        return subprocess.run(cmd, **kwargs)

    scaffolder = ProjectScaffolder(runner=fake_py_runner)
    prefs = InitPreferences(python_version="3.13", python_extra_dirs=("tests", "docs"))
    ui_py = FakeUI(
        selects=["create", "python", "3.13", "src"],
        texts=["demo-py", "demo_py"],
        checkboxes=[["tests", "docs"]],
        confirms=[False, False, False],  # cli=False, venv=False, initial_commit=False
    )
    code_py = run_smart_workflow(
        ui=ui_py,
        git=git,
        github=FakeGitHub(),
        config=cfg,
        scaffolder=scaffolder,
        prefs=prefs,
    )
    assert code_py == 0
    # Verify checkbox pre-checked tests & docs from prefs, leaving scripts unchecked
    _, extra_choices = ui_py.checkbox_prompts[0]
    checked_map = {c.value: c.checked for c in extra_choices}
    assert checked_map == {"tests": True, "docs": True, "scripts": False}
    assert not (workdir / "demo-py" / "main.py").exists()
    assert (workdir / "demo-py" / "src" / "demo_py" / "__init__.py").is_file()


def test_hub_loop_returns_from_uv_and_log_submenus_to_main_menu(tmp_path):
    repo = tmp_path / "py-repo"
    git = _init_repo(repo)
    (repo / "pyproject.toml").write_text(
        '[project]\nname = "py-repo"\nversion = "0.1.0"\n',
        encoding="utf-8",
    )
    _git(repo, "add", "pyproject.toml")
    git.commit("🎉 init(init): initial commit")

    def fake_uv_runner(cmd, **kwargs):
        return subprocess.CompletedProcess(cmd, 0, stdout="gitit v0.2.0\n- gitit", stderr="")

    uv_client = UvClient(cwd=repo, runner=fake_uv_runner)
    cfg = load_config(cwd=repo, home=tmp_path / "home", environ={})

    # Hub -> uv -> tool_list -> back to hub -> log -> back to hub -> exit
    ui = FakeUI(selects=["uv", "tool_list", "back", "log", "__exit__", "exit"])
    code = run_smart_workflow(
        ui=ui,
        git=git,
        github=FakeGitHub(),
        config=cfg,
        uv_client=uv_client,
    )

    assert code == 0
    assert any("gitit v0.2.0" in msg for msg in ui.messages)
    # Main hub was shown 3 times (initial, after uv back, after log back)
    hub_prompts = [p for p in ui.select_prompts if p[0] == "請選擇要執行的操作"]
    assert len(hub_prompts) == 3


def test_non_repo_hub_can_list_uv_tools_and_return_to_menu(tmp_path):
    workdir = tmp_path / "empty-dir"
    workdir.mkdir()

    def fake_uv_runner(cmd, **kwargs):
        return subprocess.CompletedProcess(cmd, 0, stdout="ruff v0.17.7\n- ruff", stderr="")

    uv_client = UvClient(cwd=workdir, runner=fake_uv_runner)
    cfg = load_config(cwd=workdir, home=tmp_path / "home", environ={})

    ui = FakeUI(selects=["tool_list", "exit"])
    code = run_smart_workflow(
        ui=ui,
        git=GitClient(cwd=workdir),
        github=FakeGitHub(),
        config=cfg,
        uv_client=uv_client,
    )

    assert code == 0
    assert any("ruff v0.17.7" in msg for msg in ui.messages)
    hub_prompts = [p for p in ui.select_prompts if p[0] == "請選擇要執行的操作"]
    assert len(hub_prompts) == 2
