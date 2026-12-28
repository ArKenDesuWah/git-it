"""Tests for desktop Qt Multimedia / FFmpeg logging defaults."""

from __future__ import annotations

import pytest

from gitit.desktop.entry import _configure_desktop_multimedia_logging
from gitit.platform.app_identity import set_bundled_ffmpeg_log_level


def test_configure_multimedia_logging_sets_default_rule_on_empty_env() -> None:
    env: dict[str, str] = {}
    assert _configure_desktop_multimedia_logging(env, apply_ffmpeg_level=False) is True
    assert env["QT_LOGGING_RULES"] == "qt.multimedia.ffmpeg*=false"


def test_configure_multimedia_logging_appends_without_clobbering_existing_rules() -> None:
    env = {"QT_LOGGING_RULES": "qt.qpa.*=false"}
    assert _configure_desktop_multimedia_logging(env, apply_ffmpeg_level=False) is True
    assert env["QT_LOGGING_RULES"] == "qt.qpa.*=false;qt.multimedia.ffmpeg*=false"


def test_configure_multimedia_logging_preserves_explicit_ffmpeg_rule() -> None:
    env = {"QT_LOGGING_RULES": "qt.multimedia.ffmpeg*=true"}
    assert _configure_desktop_multimedia_logging(env, apply_ffmpeg_level=False) is True
    assert env["QT_LOGGING_RULES"] == "qt.multimedia.ffmpeg*=true"


@pytest.mark.parametrize("flag", ["1", "true", "YES", "on"])
def test_configure_multimedia_logging_respects_qt_ffmpeg_debug(flag: str) -> None:
    env = {"QT_FFMPEG_DEBUG": flag, "QT_LOGGING_RULES": "qt.qpa.*=false"}
    assert _configure_desktop_multimedia_logging(env, apply_ffmpeg_level=False) is False
    assert env["QT_LOGGING_RULES"] == "qt.qpa.*=false"


def test_set_bundled_ffmpeg_log_level_succeeds_with_qt_multimedia(qtbot) -> None:  # noqa: ANN001
    import sys

    from PySide6.QtMultimedia import QMediaFormat, QMediaPlayer

    res = set_bundled_ffmpeg_log_level()
    if sys.platform == "win32":
        assert res is True
    else:
        assert isinstance(res, bool)
    player = QMediaPlayer()
    media_format = QMediaFormat()
    codecs = media_format.supportedVideoCodecs(QMediaFormat.ConversionMode.Decode)
    assert len(codecs) >= 1
    assert player is not None
