"""Tests for side-effect-free desktop `--self-test` verification."""

from __future__ import annotations

from pathlib import Path

from gitit.cli import main
from gitit.desktop.self_test import run_self_test


def test_run_self_test_writes_pass_report(tmp_path: Path) -> None:
    report_file = tmp_path / "self-test-report.txt"
    exit_code = run_self_test(report_file)

    assert exit_code == 0
    content = report_file.read_text(encoding="utf-8")
    assert "gitit desktop self-test: PASS" in content
    assert "[OK] core_imports" in content
    assert "[OK] theme_qss" in content
    assert "[OK] pyside6_runtime" in content


def test_cli_app_self_test_subcommand(tmp_path: Path) -> None:
    report_file = tmp_path / "cli-self-test.txt"
    exit_code = main(["app", "--self-test", str(report_file)])

    assert exit_code == 0
    assert report_file.is_file()
    assert "PASS" in report_file.read_text(encoding="utf-8")
