from gitit.config import load_config, write_env_template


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
