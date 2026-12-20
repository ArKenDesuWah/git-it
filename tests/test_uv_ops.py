import os
import subprocess

import pytest

from gitit.git_ops import GitCommandError
from gitit.uv_ops import UvClient, build_clean_project_env, inspect_uv_project, parse_uv_tool_list


def test_inspect_uv_project_returns_false_without_pyproject(tmp_path):
    info = inspect_uv_project(tmp_path)
    assert info.is_uv_project is False
    assert info.has_scripts is False
    assert info.dependencies == ()


def test_inspect_uv_project_reads_scripts_venv_and_dependencies(tmp_path):
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "demo"\nversion = "0.1.0"\n'
        'dependencies = ["questionary>=2.1.0", "python-dotenv==1.2.3"]\n'
        '[project.scripts]\ndemo = "demo.cli:main"\n'
        '[dependency-groups]\ndev = ["pytest>=8.3", "ruff"]\n',
        encoding="utf-8",
    )
    (tmp_path / ".venv").mkdir()

    info = inspect_uv_project(tmp_path)
    assert info.is_uv_project is True
    assert info.project_name == "demo"
    assert info.has_scripts is True
    assert info.has_venv is True
    assert info.dependencies == ("questionary", "python-dotenv")
    assert info.dev_dependencies == ("pytest", "ruff")


def test_uv_client_constructs_exact_commands(tmp_path):
    recorded: list[list[str]] = []

    def fake_runner(cmd, **kwargs):
        recorded.append(list(cmd))
        return subprocess.CompletedProcess(cmd, 0, stdout="ok", stderr="")

    client = UvClient(cwd=tmp_path, runner=fake_runner)
    client.add(["httpx", "rich"], dev=False)
    client.add(["pytest"], dev=True)
    client.remove(["rich"], dev=False)
    client.remove(["pytest"], dev=True)
    client.sync(dev=True)
    client.venv(clear=True)
    client.tool_install_editable()
    client.tool_list()

    assert recorded == [
        ["uv", "add", "httpx", "rich"],
        ["uv", "add", "--dev", "pytest"],
        ["uv", "remove", "rich"],
        ["uv", "remove", "--dev", "pytest"],
        ["uv", "sync", "--dev"],
        ["uv", "venv", "--clear"],
        ["uv", "tool", "install", "--editable", ".", "--force"],
        ["uv", "tool", "list"],
    ]


def test_uv_client_raises_git_command_error_on_failure(tmp_path):
    def fake_runner(cmd, **kwargs):
        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="package not found")

    client = UvClient(cwd=tmp_path, runner=fake_runner)
    with pytest.raises(GitCommandError, match="package not found"):
        client.add(["nonexistent-pkg"])


def test_parse_uv_tool_list_and_upgrade_uninstall_commands(tmp_path):
    sample = "gitit v0.2.0\n- gitit\n- gitit-app\nruff v0.17.7\n- ruff\n"
    parsed = parse_uv_tool_list(sample)
    assert len(parsed) == 2
    assert parsed[0].name == "gitit"
    assert parsed[0].version == "v0.2.0"
    assert parsed[0].executables == ("gitit", "gitit-app")
    assert parsed[1].name == "ruff"

    assert parse_uv_tool_list("No tools installed\n") == []

    recorded: list[list[str]] = []

    def fake_runner(cmd, **kwargs):
        recorded.append(list(cmd))
        return subprocess.CompletedProcess(cmd, 0, stdout="ok", stderr="")

    client = UvClient(cwd=tmp_path, runner=fake_runner)
    client.tool_upgrade("ruff")
    client.tool_upgrade_all()
    client.tool_uninstall("ruff")
    assert recorded == [
        ["uv", "tool", "upgrade", "ruff"],
        ["uv", "tool", "upgrade", "--all"],
        ["uv", "tool", "uninstall", "ruff"],
    ]


def test_build_clean_project_env_strips_foreign_venv_but_keeps_matching(tmp_path):
    gitit_dir = tmp_path / "gitit"
    gitit_venv = gitit_dir / ".venv"
    gitit_scripts = gitit_venv / "Scripts"
    scribe_dir = tmp_path / "scribe"
    gitit_scripts.mkdir(parents=True)
    scribe_dir.mkdir(parents=True)

    base_env = {
        "VIRTUAL_ENV": str(gitit_venv),
        "PATH": os.pathsep.join([str(gitit_scripts), r"C:\Windows\System32"]),
        "KEEP_ME": "1",
    }

    # Launching another project strips gitit's VIRTUAL_ENV and Scripts PATH entry
    cleaned_other = build_clean_project_env(scribe_dir, base_env=base_env)
    assert "VIRTUAL_ENV" not in cleaned_other
    assert str(gitit_scripts) not in cleaned_other["PATH"]
    assert r"C:\Windows\System32" in cleaned_other["PATH"]
    assert cleaned_other["KEEP_ME"] == "1"

    # Launching inside the matching project keeps VIRTUAL_ENV untouched
    cleaned_same = build_clean_project_env(gitit_dir, base_env=base_env)
    assert cleaned_same["VIRTUAL_ENV"] == str(gitit_venv)
    assert str(gitit_scripts) in cleaned_same["PATH"]
