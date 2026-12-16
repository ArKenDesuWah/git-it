import subprocess
from pathlib import Path

import pytest

from gitit.project_init import (
    GitInitOptions,
    ProjectScaffolder,
    PythonInitOptions,
    ReactInitOptions,
    WebInitOptions,
    configure_pyproject_toml,
    derive_package_name,
    validate_package_name,
    validate_project_name,
)


def test_derive_and_validate_package_name():
    assert derive_package_name("my-awesome-app") == "my_awesome_app"
    assert derive_package_name("GitIt Tool!") == "gitit_tool"
    assert derive_package_name("123app") == "pkg_123app"
    assert derive_package_name("import") == "pkg_import"

    assert validate_package_name("my_app") is None
    assert validate_package_name("my-app") is not None
    assert validate_package_name("MyApp") is not None
    assert validate_package_name("class") is not None
    assert validate_package_name("") is not None


def test_validate_project_name():
    assert validate_project_name("my-app") is None
    assert validate_project_name("") is not None
    assert validate_project_name("..") is not None
    assert validate_project_name("bad/name") is not None


def test_configure_pyproject_toml_adds_uv_scripts_and_hatchling():
    base = (
        '[project]\nname = "demo-tool"\nversion = "0.1.0"\n'
        'requires-python = ">=3.13"\ndependencies = []\n'
    )
    updated = configure_pyproject_toml(
        base,
        package_name="demo_tool",
        cli_command="demo",
        layout="src",
    )

    assert "[tool.uv]\npackage = true" in updated
    assert '[project.scripts]\ndemo = "demo_tool.cli:main"' in updated
    assert 'build-backend = "hatchling.build"' in updated
    assert 'packages = ["src/demo_tool"]' in updated


def test_scaffold_python_src_layout_removes_main_py_and_creates_structure(tmp_path, monkeypatch):
    monkeypatch.setenv("GIT_AUTHOR_NAME", "Test User")
    monkeypatch.setenv("GIT_AUTHOR_EMAIL", "test@example.com")
    monkeypatch.setenv("GIT_COMMITTER_NAME", "Test User")
    monkeypatch.setenv("GIT_COMMITTER_EMAIL", "test@example.com")

    recorded_cmds: list[list[str]] = []

    def fake_runner(cmd, **kwargs):
        recorded_cmds.append(list(cmd))
        if cmd[:2] == ["uv", "init"]:
            target = Path(cmd[-1])
            target.mkdir(parents=True, exist_ok=True)
            (target / "main.py").write_text("print('hello')\n", encoding="utf-8")
            (target / "pyproject.toml").write_text(
                '[project]\nname = "my-tool"\nversion = "0.1.0"\n'
                'requires-python = ">=3.13"\ndependencies = []\n',
                encoding="utf-8",
            )
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        if cmd[:2] == ["uv", "venv"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        return subprocess.run(cmd, **kwargs)

    scaffolder = ProjectScaffolder(runner=fake_runner)
    target = tmp_path / "my-tool"
    options = PythonInitOptions(
        project_name="my-tool",
        package_name="my_tool",
        python_version="3.13",
        layout="src",
        cli_command="mytool",
        extra_dirs=("tests", "docs"),
        create_readme=True,
        create_venv=True,
        initial_commit=True,
    )

    scaffolder.scaffold_python(target, options)

    assert not (target / "main.py").exists()
    assert (target / "src" / "my_tool" / "__init__.py").is_file()
    assert (target / "src" / "my_tool" / "cli.py").is_file()
    assert (target / ".python-version").read_text(encoding="utf-8").strip() == "3.13"
    assert (target / "README.md").is_file()
    assert (target / "tests").is_dir()
    assert (target / "docs").is_dir()
    assert not (target / "scripts").exists()

    pyproject = (target / "pyproject.toml").read_text(encoding="utf-8")
    assert 'mytool = "my_tool.cli:main"' in pyproject
    assert 'build-backend = "hatchling.build"' in pyproject

    # Initial local commit created cleanly
    log = subprocess.run(
        ["git", "log", "-1", "--pretty=%s"],
        cwd=target,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    ).stdout.strip()
    assert log == "🎉 init(project): initialize project baseline"
    assert any(cmd[:2] == ["uv", "venv"] for cmd in recorded_cmds)


def test_scaffold_python_flat_layout_keeps_main_py(tmp_path):
    def fake_runner(cmd, **kwargs):
        if cmd[:2] == ["uv", "init"]:
            target = Path(cmd[-1])
            target.mkdir(parents=True, exist_ok=True)
            (target / "main.py").write_text("print('hi')\n", encoding="utf-8")
            (target / "pyproject.toml").write_text(
                '[project]\nname = "quick-script"\nversion = "0.1.0"\n',
                encoding="utf-8",
            )
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        return subprocess.run(cmd, **kwargs)

    scaffolder = ProjectScaffolder(runner=fake_runner)
    target = tmp_path / "quick-script"
    scaffolder.scaffold_python(
        target,
        PythonInitOptions(
            project_name="quick-script",
            package_name="quick_script",
            layout="flat",
            extra_dirs=(),
            create_venv=False,
            initial_commit=False,
        ),
    )

    assert (target / "main.py").is_file()
    assert not (target / "src").exists()


def test_scaffold_web_and_git_projects(tmp_path):
    scaffolder = ProjectScaffolder()

    web_dir = tmp_path / "landing-page"
    scaffolder.scaffold_web(
        web_dir,
        WebInitOptions(
            project_name="landing-page",
            extra_dirs=("assets", "styles"),
            create_readme=True,
            initial_commit=False,
        ),
    )
    assert (web_dir / "index.html").is_file()
    assert (web_dir / "README.md").is_file()
    assert (web_dir / "assets").is_dir()
    assert (web_dir / "styles").is_dir()
    assert (web_dir / ".git").is_dir()

    git_dir = tmp_path / "notes-repo"
    scaffolder.scaffold_git(
        git_dir,
        GitInitOptions(
            project_name="notes-repo",
            extra_dirs=("docs",),
            create_readme=True,
            initial_commit=False,
        ),
    )
    assert (git_dir / "README.md").is_file()
    assert (git_dir / "docs").is_dir()
    assert (git_dir / ".git").is_dir()


def test_scaffold_react_invokes_vite_with_selected_template(tmp_path):
    recorded: list[list[str]] = []

    def fake_runner(cmd, **kwargs):
        recorded.append(list(cmd))
        if cmd[:3] == ["npm", "create", "vite@latest"]:
            project_dir = Path(kwargs["cwd"]) / cmd[3]
            project_dir.mkdir(parents=True, exist_ok=True)
            (project_dir / "package.json").write_text('{"name":"ui"}\n', encoding="utf-8")
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        return subprocess.run(cmd, **kwargs)

    scaffolder = ProjectScaffolder(runner=fake_runner)
    target = tmp_path / "my-react-app"
    scaffolder.scaffold_react(
        target,
        ReactInitOptions(project_name="my-react-app", typescript=False, initial_commit=False),
    )

    assert recorded[0] == [
        "npm",
        "create",
        "vite@latest",
        "my-react-app",
        "--",
        "--template",
        "react",
    ]
    assert (target / ".git").is_dir()
    assert (target / "README.md").is_file()


def test_scaffold_refuses_existing_directory(tmp_path):
    existing = tmp_path / "already-here"
    existing.mkdir()
    scaffolder = ProjectScaffolder()

    with pytest.raises(FileExistsError):
        scaffolder.scaffold_git(existing, GitInitOptions(project_name="already-here"))
