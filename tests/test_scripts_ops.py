"""Tests for cross-ecosystem project script discovery (`scripts_ops.py`)."""

from __future__ import annotations

import json
from pathlib import Path

from gitit.scripts_ops import (
    append_extra_args,
    discover_project_scripts,
    inspect_node_project,
    parse_command_args,
    resolve_project_executable,
)
from gitit.workspace import CustomScriptDef


def test_discover_pyproject_scripts_custom_aliases_and_dev_shortcuts(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text(
        """
[project]
name = "demo"
version = "0.1.0"
dependencies = []

[project.scripts]
demo-cli = "demo.cli:main"

[project.gui-scripts]
demo-app = "demo.gui:main"

[dependency-groups]
dev = ["pytest>=9.0", "ruff>=0.8", "pyinstaller>=6.0"]

[tool.gitit.scripts]
dev = "python -m demo --dev"
build = ["uv", "build"]
""".strip()
        + "\n",
        encoding="utf-8",
    )
    packaging = tmp_path / "packaging"
    packaging.mkdir()
    (packaging / "demo.spec").write_text("# spec\n", encoding="utf-8")

    scripts_dir = tmp_path / "scripts"
    scripts_dir.mkdir()
    (scripts_dir / "release.py").write_text("print('ok')\n", encoding="utf-8")

    found = {s.name: s for s in discover_project_scripts(tmp_path)}

    assert found["dev"].command == ("uv", "run", "python", "-m", "demo", "--dev")
    assert found["dev"].prefer_terminal is False
    assert found["build"].command == ("uv", "build")
    assert found["demo-cli"].command == ("uv", "run", "demo-cli")
    assert found["demo-cli"].prefer_terminal is False
    assert found["demo-app"].command == ("uv", "run", "demo-app")
    assert found["demo-app"].prefer_terminal is False

    # Explicit per-script override can still highlight ↗ Terminal
    overridden = {
        s.name: s
        for s in discover_project_scripts(
            tmp_path,
            script_prefer_terminal={found["dev"].script_id: True},
        )
    }
    assert overridden["dev"].prefer_terminal is True
    assert found["test"].command == ("uv", "run", "pytest", "-v")
    assert found["lint"].command == ("uv", "run", "ruff", "check", ".")
    assert found["format-check"].command == ("uv", "run", "ruff", "format", "--check", ".")
    assert found["build:demo"].command == (
        "uv",
        "run",
        "pyinstaller",
        "--noconfirm",
        "packaging/demo.spec",
    )
    assert found["scripts/release.py"].command == ("uv", "run", "python", "scripts/release.py")


def test_discover_package_json_respects_pnpm_and_npm_lockfiles(tmp_path: Path) -> None:
    npm_proj = tmp_path / "npm-app"
    npm_proj.mkdir()
    (npm_proj / "package.json").write_text(
        json.dumps({"name": "npm-app", "scripts": {"dev": "vite", "build": "vite build"}}),
        encoding="utf-8",
    )
    npm_scripts = {s.name: s for s in discover_project_scripts(npm_proj)}
    assert npm_scripts["dev"].command == ("npm", "run", "dev")
    assert npm_scripts["dev"].prefer_terminal is False
    assert npm_scripts["build"].command == ("npm", "run", "build")
    assert npm_scripts["build"].prefer_terminal is False

    pnpm_proj = tmp_path / "pnpm-app"
    pnpm_proj.mkdir()
    (pnpm_proj / "pnpm-lock.yaml").write_text("lockfileVersion: 9\n", encoding="utf-8")
    (pnpm_proj / "package.json").write_text(
        json.dumps({"name": "pnpm-app", "scripts": {"test": "vitest run"}}),
        encoding="utf-8",
    )
    pnpm_scripts = {s.name: s for s in discover_project_scripts(pnpm_proj)}
    assert pnpm_scripts["test"].command == ("pnpm", "run", "test")
    assert pnpm_scripts["test"].source == "pnpm"


def test_parse_command_args_extra_args_and_custom_scripts_priority(tmp_path: Path) -> None:
    assert parse_command_args('uv run scribe --dev --name "my book"') == (
        "uv",
        "run",
        "scribe",
        "--dev",
        "--name",
        "my book",
    )
    assert append_extra_args(("uv", "run", "scribe"), "--dev --port 8080") == [
        "uv",
        "run",
        "scribe",
        "--dev",
        "--port",
        "8080",
    ]
    assert append_extra_args(("npm", "run", "dev"), "--port 3000") == [
        "npm",
        "run",
        "dev",
        "--",
        "--port",
        "3000",
    ]

    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "scribe"\nversion = "0.1.0"\n'
        '[project.scripts]\nscribe = "scribe.cli:main"\n',
        encoding="utf-8",
    )
    custom = (
        CustomScriptDef(
            name="dev",
            command=("uv", "run", "scribe", "--dev"),
            prefer_terminal=True,
        ),
    )
    cfg_path = tmp_path / "workspace.json"
    found = discover_project_scripts(tmp_path, custom_scripts=custom, config_path=cfg_path)
    assert found[0].name == "dev"
    assert found[0].source == "custom"
    assert found[0].is_custom is True
    assert found[0].custom_index == 0
    assert found[0].source_file == cfg_path
    assert found[0].command == ("uv", "run", "scribe", "--dev")
    scribe_entry = next(s for s in found if s.name == "scribe" and not s.is_custom)
    assert scribe_entry.source_file == tmp_path / "pyproject.toml"

    # Custom script_order can reorder auto-discovered and custom scripts freely
    reordered = discover_project_scripts(
        tmp_path,
        custom_scripts=custom,
        script_order=(scribe_entry.script_id, found[0].script_id),
        config_path=cfg_path,
    )
    assert [s.name for s in reordered[:2]] == ["scribe", "dev"]


def test_discover_executables_and_resolve_relative_exe(tmp_path: Path) -> None:
    root_exe = tmp_path / "demo.exe"
    root_exe.write_bytes(b"MZ")
    (tmp_path / "unins000.exe").write_bytes(b"MZ")

    dist_app = tmp_path / "dist" / "DemoApp"
    dist_app.mkdir(parents=True)
    app_exe = dist_app / "DemoApp.exe"
    app_exe.write_bytes(b"MZ")

    internal_dir = tmp_path / "dist" / "_internal"
    internal_dir.mkdir(parents=True)
    (internal_dir / "helper.exe").write_bytes(b"MZ")

    found = {s.name: s for s in discover_project_scripts(tmp_path)}
    assert "demo.exe" in found
    assert found["demo.exe"].source == "exe"
    assert found["demo.exe"].command == ("demo.exe",)
    assert found["demo.exe"].prefer_terminal is False
    assert "dist/DemoApp/DemoApp.exe" in found
    assert "unins000.exe" not in found
    assert "dist/_internal/helper.exe" not in found

    resolved = resolve_project_executable(tmp_path, "dist/DemoApp/DemoApp.exe")
    assert Path(resolved) == app_exe.resolve()
    assert resolve_project_executable(tmp_path, "missing-tool", which=lambda _n: None) == (
        "missing-tool"
    )


def test_inspect_node_project_detects_runner_lockfile_and_node_modules(tmp_path: Path) -> None:
    empty_dir = tmp_path / "plain"
    empty_dir.mkdir()
    assert inspect_node_project(empty_dir).is_node_project is False

    npm_dir = tmp_path / "npm-proj"
    npm_dir.mkdir()
    (npm_dir / "package.json").write_text(
        json.dumps(
            {
                "name": "npm-proj",
                "dependencies": {"react": "^19.0.0"},
                "devDependencies": {"typescript": "^5.8.0", "vite": "^6.0.0"},
            }
        ),
        encoding="utf-8",
    )
    (npm_dir / "package-lock.json").write_text("{}", encoding="utf-8")
    info_npm = inspect_node_project(npm_dir)
    assert info_npm.is_node_project is True
    assert info_npm.runner == "npm"
    assert info_npm.has_lockfile is True
    assert info_npm.has_node_modules is False
    assert info_npm.dependencies == ("react",)
    assert info_npm.dev_dependencies == ("typescript", "vite")

    pnpm_dir = tmp_path / "pnpm-proj"
    (pnpm_dir / "node_modules").mkdir(parents=True)
    (pnpm_dir / "package.json").write_text(json.dumps({"name": "pnpm-proj"}), encoding="utf-8")
    (pnpm_dir / "pnpm-lock.yaml").write_text("lockfileVersion: 9\n", encoding="utf-8")
    info_pnpm = inspect_node_project(pnpm_dir)
    assert info_pnpm.runner == "pnpm"
    assert info_pnpm.has_lockfile is True
    assert info_pnpm.has_node_modules is True
