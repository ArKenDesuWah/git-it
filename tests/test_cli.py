from gitit import __version__
from gitit.cli import build_parser, main


def test_cli_version_flag_outputs_package_version(capsys):
    parser = build_parser()
    try:
        parser.parse_args(["--version"])
    except SystemExit as exc:
        assert exc.code == 0
    captured = capsys.readouterr()
    assert __version__ in captured.out


def test_cli_config_init_creates_global_template(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr("pathlib.Path.home", lambda: home)

    exit_code = main(["config", "--init"])

    assert exit_code == 0
    assert (home / ".config" / "gitit" / ".env").is_file()
