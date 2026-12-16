import pytest

from gitit import __version__
from gitit.cli import build_parser, main


def test_cli_version_flag_outputs_package_version(capsys):
    parser = build_parser()
    with pytest.raises(SystemExit) as exc_info:
        parser.parse_args(["--version"])
    assert exc_info.value.code == 0
    captured = capsys.readouterr()
    assert __version__ in captured.out


def test_cli_config_init_creates_global_template(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr("pathlib.Path.home", lambda: home)

    exit_code = main(["config", "--init"])

    assert exit_code == 0
    assert (home / ".config" / "gitit" / ".env").is_file()
    assert (home / ".config" / "gitit" / "config.toml").is_file()


def test_cli_log_parser_accepts_filters_and_rejects_non_positive_limit():
    parser = build_parser()
    args = parser.parse_args(
        ["log", "-n", "15", "--all", "--type", "feat", "--search", "cli", "--plain"]
    )
    assert args.command == "log"
    assert args.limit == 15
    assert args.all is True
    assert args.commit_type == "feat"
    assert args.search == "cli"
    assert args.plain is True

    with pytest.raises(SystemExit):
        parser.parse_args(["log", "-n", "0"])
