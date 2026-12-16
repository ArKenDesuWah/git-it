from gitit.config import (
    InitPreferences,
    load_config,
    load_init_preferences,
    write_env_template,
    write_prefs_template,
)


def test_load_config_respects_priority_env_over_local_over_global_over_legacy(tmp_path):
    cwd = tmp_path / "repo"
    home = tmp_path / "home"
    cwd.mkdir()
    (home / ".config" / "gitit").mkdir(parents=True)

    (home / ".env").write_text(
        "GITHUB_USERNAME=legacy_user\nGITHUB_TOKEN=legacy_token\n",
        encoding="utf-8",
    )
    (home / ".config" / "gitit" / ".env").write_text(
        "GITHUB_USERNAME=global_user\nGITHUB_TOKEN=global_token\n",
        encoding="utf-8",
    )
    (cwd / ".env").write_text(
        "GITHUB_USERNAME=local_user\n",
        encoding="utf-8",
    )

    # Process env overrides local; local overrides global; global supplies token
    snapshot = load_config(
        cwd=cwd,
        home=home,
        environ={"GITHUB_USERNAME": "env_user"},
    )
    assert snapshot.username == "env_user"
    assert snapshot.token == "global_token"
    assert snapshot.has_github_username is True
    assert snapshot.has_github_token is True
    assert snapshot.legacy_env_path is None

    # Without process env, local .env wins over global .env
    snapshot_local = load_config(cwd=cwd, home=home, environ={})
    assert snapshot_local.username == "local_user"
    assert snapshot_local.token == "global_token"


def test_load_config_reads_legacy_home_env_and_flags_migration(tmp_path):
    cwd = tmp_path / "repo"
    home = tmp_path / "home"
    cwd.mkdir()
    home.mkdir()

    legacy = home / ".env"
    legacy.write_text(
        "GITHUB_USERNAME=legacy_user\nGITHUB_TOKEN=ghp_legacy123\n",
        encoding="utf-8",
    )

    snapshot = load_config(cwd=cwd, home=home, environ={})
    assert snapshot.username == "legacy_user"
    assert snapshot.token == "ghp_legacy123"
    assert snapshot.legacy_env_path == legacy
    assert snapshot.global_config_path == home / ".config" / "gitit" / ".env"


def test_load_config_treats_template_placeholders_as_unset(tmp_path):
    cwd = tmp_path / "repo"
    home = tmp_path / "home"
    cwd.mkdir()
    home.mkdir()

    write_env_template(home=home)
    snapshot = load_config(cwd=cwd, home=home, environ={})

    assert snapshot.has_github_username is False
    assert snapshot.has_github_token is False
    assert snapshot.username is None
    assert snapshot.token is None


def test_write_env_template_does_not_overwrite_existing_by_default(tmp_path):
    home = tmp_path / "home"
    home.mkdir()

    path, created = write_env_template(home=home)
    assert created is True
    assert path == home / ".config" / "gitit" / ".env"

    path.write_text("GITHUB_TOKEN=real_secret\n", encoding="utf-8")
    path2, created2 = write_env_template(home=home, overwrite=False)
    assert path2 == path
    assert created2 is False
    assert path.read_text(encoding="utf-8") == "GITHUB_TOKEN=real_secret\n"


def test_load_config_ignores_unreadable_env_files(tmp_path, monkeypatch):
    cwd = tmp_path / "repo"
    home = tmp_path / "home"
    cwd.mkdir()
    home.mkdir()

    def raise_perm(_self):
        raise PermissionError("access denied")

    monkeypatch.setattr("pathlib.Path.exists", raise_perm)
    monkeypatch.setattr("pathlib.Path.is_file", raise_perm)

    snapshot = load_config(cwd=cwd, home=home, environ={"GITHUB_USERNAME": "env_user"})
    assert snapshot.username == "env_user"
    assert snapshot.token is None
    assert snapshot.loaded_from == ()


def test_load_init_preferences_defaults_when_missing(tmp_path):
    prefs, loaded_path = load_init_preferences(home=tmp_path)
    assert loaded_path is None
    assert prefs == InitPreferences()
    assert prefs.python_version == "3.13"
    assert prefs.python_layout == "src"
    assert prefs.python_extra_dirs == ("tests", "docs")
    assert prefs.python_create_readme is True


def test_write_and_load_init_preferences_toml(tmp_path):
    path, created = write_prefs_template(home=tmp_path)
    assert created is True
    assert path == tmp_path / ".config" / "gitit" / "config.toml"

    # Writing again without overwrite preserves user edits
    path.write_text(
        '[python]\nversion = "3.12"\nlayout = "flat"\nextra_dirs = ["tests", "scripts"]\n'
        "create_venv = false\ncreate_readme = false\ninitial_commit = false\n"
        "[react]\ntypescript = true\n",
        encoding="utf-8",
    )
    _, created_again = write_prefs_template(home=tmp_path, overwrite=False)
    assert created_again is False

    prefs, loaded_path = load_init_preferences(home=tmp_path)
    assert loaded_path == path
    assert prefs.python_version == "3.12"
    assert prefs.python_layout == "flat"
    assert prefs.python_extra_dirs == ("tests", "scripts")
    assert prefs.python_create_venv is False
    assert prefs.python_create_readme is False
    assert prefs.python_initial_commit is False
    assert prefs.react_typescript is True
