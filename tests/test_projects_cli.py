"""Tests for CLI multi-project switcher and `gitit open` fast-path launcher."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from gitit.cli import build_parser
from gitit.git_ops import RepoSummary
from gitit.platform.launcher import LaunchResult
from gitit.projects_cli import run_projects_workflow
from gitit.ui import Choice
from gitit.workspace import (
    RootScanMode,
    TerminalProfile,
    WorkspaceConfig,
    WorkspaceRoot,
    load_workspace_config,
    save_workspace_config,
)


class _ScriptedUI:
    """Minimal fake Prompter verifying interactive project picker flows."""

    def __init__(self, *, selects: list[Any] | None = None, texts: list[str] | None = None):
        self._selects = list(selects or [])
        self._texts = list(texts or [])
        self.messages: list[tuple[str, str]] = []
        self.select_prompts: list[tuple[str, list[Choice]]] = []

    def info(self, message: str) -> None:
        self.messages.append(("info", message))

    def success(self, message: str) -> None:
        self.messages.append(("success", message))

    def warning(self, message: str) -> None:
        self.messages.append(("warning", message))

    def error(self, message: str) -> None:
        self.messages.append(("error", message))

    def select(self, message: str, choices: list[Choice], default: Any = None) -> Any:
        self.select_prompts.append((message, list(choices)))
        return self._selects.pop(0) if self._selects else None

    def checkbox(self, message: str, choices: list[Choice]) -> list[Any] | None:
        return []

    def text(self, message: str, default: str = "", validate: Any = None) -> str | None:
        return self._texts.pop(0) if self._texts else default

    def confirm(self, message: str, default: bool = True) -> bool:
        return default


class _FakeGit:
    def __init__(self, cwd: Path) -> None:
        self.cwd = cwd

    def get_repo_summary(self) -> RepoSummary:
        return RepoSummary(
            is_repo=True,
            has_commits=True,
            branch="main",
            has_remote=True,
            upstream="origin/main",
            ahead=1,
            behind=0,
            changed_count=2,
            staged_count=0,
        )


def _seed_workspace(tmp_path: Path) -> tuple[Path, Path, Path]:
    root = tmp_path / "projects"
    proj_a = root / "tool-utilities" / "scribe"
    proj_b = root / "tool-devops" / "gitit"
    (proj_a / ".git").mkdir(parents=True)
    (proj_b / ".git").mkdir(parents=True)

    ws_file = tmp_path / "workspace.json"
    save_workspace_config(
        WorkspaceConfig(
            roots=(WorkspaceRoot(id="r1", path=str(root), mode=RootScanMode.CATEGORIZED),)
        ),
        ws_file,
    )
    return ws_file, proj_a, proj_b


def test_gitit_open_parser_flags_and_mutual_exclusion() -> None:
    parser = build_parser()
    args = parser.parse_args(["open", "scribe", "--cmd"])
    assert args.command == "open"
    assert args.query == "scribe"
    assert args.open_action == "cmd"

    with pytest.raises(SystemExit):
        parser.parse_args(["open", "scribe", "--cmd", "--folder"])


def test_projects_workflow_zero_prompt_fast_path_records_mru(tmp_path: Path) -> None:
    ws_file, proj_a, _proj_b = _seed_workspace(tmp_path)
    ui = _ScriptedUI()
    opened: list[tuple[str, Path, Any]] = []

    code = run_projects_workflow(
        ui,
        query="scribe",
        action="cmd",
        workspace_path=ws_file,
        terminal_opener=lambda p, _t, profile=None: (
            opened.append(("term", p, profile)) or LaunchResult(ok=True)
        ),
    )

    assert code == 0
    assert ui.select_prompts == []  # Zero interactive prompts!
    assert opened == [("term", proj_a, TerminalProfile.CMD)]

    reloaded, _ = load_workspace_config(ws_file)
    assert reloaded.ui_state.recent_projects == (str(proj_a),)


def test_projects_workflow_interactive_shows_git_summary_and_enters_git_workflow(
    tmp_path: Path,
) -> None:
    ws_file, _proj_a, proj_b = _seed_workspace(tmp_path)
    entered: list[Path] = []

    ui = _ScriptedUI(selects=["git"])
    code = run_projects_workflow(
        ui,
        query="gitit",
        action=None,
        workspace_path=ws_file,
        git_factory=_FakeGit,  # type: ignore[arg-type]
        enter_project_workflow=lambda p: entered.append(p) or 0,
    )

    assert code == 0
    assert entered == [proj_b]
    info_msgs = [msg for kind, msg in ui.messages if kind == "info"]
    assert any("分支：main" in msg and "異動 2 檔" in msg for msg in info_msgs)


def test_projects_workflow_onboards_first_root_when_workspace_empty(tmp_path: Path) -> None:
    root = tmp_path / "my-repos"
    demo = root / "demo-app"
    (demo / ".git").mkdir(parents=True)
    ws_file = tmp_path / "workspace.json"
    opened_folders: list[Path] = []

    ui = _ScriptedUI(
        texts=[str(root)],
        selects=[RootScanMode.FLAT, None],
    )
    # First select picks scan mode; second select picks demo-app? Let's just pick back cleanly
    code = run_projects_workflow(
        ui,
        workspace_path=ws_file,
        explorer_opener=lambda p: opened_folders.append(p) or LaunchResult(ok=True),
    )
    assert code == 0
    loaded, _ = load_workspace_config(ws_file)
    assert len(loaded.roots) == 1
    assert loaded.roots[0].mode == RootScanMode.FLAT
