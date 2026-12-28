"""Reusable embedded inline video/GIF player card using QMediaPlayer + QVideoSink."""

from __future__ import annotations

import hashlib
import tempfile
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QPointF, QRectF, Qt, QUrl, Signal
from PySide6.QtGui import (
    QColor,
    QDesktopServices,
    QHideEvent,
    QImage,
    QImageReader,
    QMouseEvent,
    QMovie,
    QPainter,
    QPaintEvent,
    QPen,
    QPolygonF,
)
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer, QVideoFrame, QVideoSink
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from gitit.theme import TWILIGHT_FORGE, ThemeTokens

_MAX_MEDIA_DOWNLOAD_BYTES = 64 * 1024 * 1024
_CACHE_DIR = Path(tempfile.gettempdir()) / "gitit_media_cache"
MediaCallback = Callable[[Path | None, str, str], None]
ProgressCallback = Callable[[int, int], None]
MediaFetcher = Callable[[str, MediaCallback], None]


def detect_animated_format(raw: bytes) -> bytes:
    """Return `b'gif'` or `b'webp'` when `raw` holds a multi-frame animation, else `b''`."""
    if not raw or len(raw) < 12:
        return b""
    ba = QByteArray(raw)
    buf = QBuffer(ba)
    if not buf.open(QIODevice.OpenModeFlag.ReadOnly):
        return b""
    try:
        reader = QImageReader(buf)
        fmt = bytes(reader.format()).lower()
        if fmt in (b"gif", b"webp") and reader.supportsAnimation() and reader.imageCount() > 1:
            return fmt
    finally:
        buf.close()
    return b""


def _infer_extension(content_type: str, raw_head: bytes, url: str) -> str:
    ct = content_type.lower()
    if "mp4" in ct:
        return ".mp4"
    if "webm" in ct:
        return ".webm"
    if "quicktime" in ct or "mov" in ct:
        return ".mov"
    if "gif" in ct:
        return ".gif"
    if "webp" in ct:
        return ".webp"
    if "png" in ct:
        return ".png"
    if "jpeg" in ct or "jpg" in ct:
        return ".jpg"

    if raw_head[:6] in (b"GIF87a", b"GIF89a"):
        return ".gif"
    if raw_head[:8] == b"\x89PNG\r\n\x1a\n":
        return ".png"
    if raw_head[4:8] == b"ftyp":
        return ".mp4"
    if raw_head[:4] == b"\x1a\x45\xdf\xa3":
        return ".webm"
    if raw_head[:4] == b"RIFF" and raw_head[8:12] == b"WEBP":
        return ".webp"

    suffix = Path(QUrl(url).path()).suffix.lower()
    if suffix in (".mp4", ".webm", ".mov", ".m4v", ".gif", ".png", ".webp", ".jpg", ".jpeg"):
        return suffix
    return ".mp4"


def _format_ms(ms: int) -> str:
    total_sec = max(0, ms // 1000)
    mins, secs = divmod(total_sec, 60)
    return f"{mins}:{secs:02d}"


class _SharedMediaDownloader:
    """Coalescing async downloader storing cached online video/media files in temp cache."""

    _inst: _SharedMediaDownloader | None = None

    def __init__(self) -> None:
        self._nam: QNetworkAccessManager | None = None
        self._inflight: dict[str, list[tuple[MediaCallback, ProgressCallback | None]]] = {}
        self._cached_meta: dict[str, tuple[Path, str]] = {}

    @classmethod
    def instance(cls) -> _SharedMediaDownloader:
        if cls._inst is None:
            cls._inst = cls()
        return cls._inst

    def _manager(self) -> QNetworkAccessManager:
        if self._nam is None:
            self._nam = QNetworkAccessManager()
        return self._nam

    def fetch(
        self,
        url: str,
        callback: MediaCallback,
        on_progress: ProgressCallback | None = None,
    ) -> None:
        cached = self._cached_meta.get(url)
        if cached is not None and cached[0].is_file():
            callback(cached[0], cached[1], "")
            return

        # Reuse on-disk cache across app restarts
        digest = hashlib.sha256(url.encode("utf-8")).hexdigest()[:24]
        if _CACHE_DIR.is_dir():
            for existing in _CACHE_DIR.glob(f"{digest}.*"):
                if existing.is_file() and existing.stat().st_size > 0:
                    ext = existing.suffix.lower()
                    ctype = (
                        "image/gif"
                        if ext == ".gif"
                        else f"image/{ext.lstrip('.')}"
                        if ext in (".png", ".webp", ".jpg", ".jpeg")
                        else f"video/{ext.lstrip('.')}"
                    )
                    self._cached_meta[url] = (existing, ctype)
                    callback(existing, ctype, "")
                    return

        if url in self._inflight:
            self._inflight[url].append((callback, on_progress))
            return

        self._inflight[url] = [(callback, on_progress)]
        req = QNetworkRequest(QUrl(url))
        req.setRawHeader(b"User-Agent", b"gitit-desktop/0.2")
        req.setAttribute(
            QNetworkRequest.Attribute.RedirectPolicyAttribute,
            QNetworkRequest.RedirectPolicy.NoLessSafeRedirectPolicy,
        )
        req.setTransferTimeout(30_000)
        reply = self._manager().get(req)
        reply.downloadProgress.connect(lambda recv, total, u=url: self._on_progress(u, recv, total))
        reply.finished.connect(lambda u=url, r=reply: self._on_finished(u, r))

    def _on_progress(self, url: str, received: int, total: int) -> None:
        for _cb, prog_cb in self._inflight.get(url, ()):
            if prog_cb is not None:
                try:
                    prog_cb(received, total)
                except RuntimeError:
                    continue

    def _on_finished(self, url: str, reply: QNetworkReply) -> None:
        waiters = self._inflight.pop(url, [])
        path: Path | None = None
        content_type = ""
        error = ""
        try:
            if reply.error() != QNetworkReply.NetworkError.NoError:
                error = reply.errorString() or "下載失敗"
            else:
                raw = bytes(reply.read(_MAX_MEDIA_DOWNLOAD_BYTES + 1))
                if not raw:
                    error = "檔案內容為空"
                elif len(raw) > _MAX_MEDIA_DOWNLOAD_BYTES:
                    error = "影片超過 64 MB 內嵌上限，請點右上角開啟"
                else:
                    content_type = str(
                        reply.header(QNetworkRequest.KnownHeaders.ContentTypeHeader) or ""
                    )
                    ext = _infer_extension(content_type, raw[:32], url)
                    _CACHE_DIR.mkdir(parents=True, exist_ok=True)
                    digest = hashlib.sha256(url.encode("utf-8")).hexdigest()[:24]
                    target = _CACHE_DIR / f"{digest}{ext}"
                    target.write_bytes(raw)
                    path = target
                    if not content_type:
                        content_type = (
                            "image/gif"
                            if ext == ".gif"
                            else f"image/{ext.lstrip('.')}"
                            if ext in (".png", ".webp", ".jpg", ".jpeg")
                            else f"video/{ext.lstrip('.')}"
                        )
                    self._cached_meta[url] = (target, content_type)
        except OSError as exc:
            error = str(exc)
        finally:
            reply.deleteLater()

        for cb, _prog_cb in waiters:
            try:
                cb(path, content_type, error)
            except RuntimeError:
                continue


class _VideoSurfaceWidget(QWidget):
    """Software-rendered video frame surface (no native HWND, safe inside scroll areas)."""

    clicked = Signal()

    def __init__(self, tokens: ThemeTokens = TWILIGHT_FORGE, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._tokens = tokens
        self._frame = QImage()
        self._status_text = ""
        self._show_play_overlay = False
        self.setMinimumHeight(180)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    def set_tokens(self, tokens: ThemeTokens) -> None:
        self._tokens = tokens
        self.update()

    def set_frame(self, image: QImage, *, show_play_overlay: bool) -> None:
        self._frame = image
        self._status_text = ""
        self._show_play_overlay = show_play_overlay
        self.update()

    def set_status(self, text: str, *, show_play_overlay: bool = False) -> None:
        self._status_text = text
        self._show_play_overlay = show_play_overlay
        self.update()

    def set_play_overlay(self, visible: bool) -> None:
        if self._show_play_overlay != visible:
            self._show_play_overlay = visible
            self.update()

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
            event.accept()
            return
        super().mousePressEvent(event)

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        bg = QColor("#090B10") if self._tokens.mode == "dark" else QColor("#16131F")
        painter.fillRect(self.rect(), bg)

        if not self._frame.isNull():
            fw = float(self._frame.width())
            fh = float(self._frame.height())
            if fw > 0 and fh > 0:
                scale = min(self.width() / fw, self.height() / fh)
                dw = fw * scale
                dh = fh * scale
                dx = (self.width() - dw) / 2.0
                dy = (self.height() - dh) / 2.0
                painter.drawImage(QRectF(dx, dy, dw, dh), self._frame)
        elif self._status_text:
            painter.setPen(QColor("#A9B1C6"))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self._status_text)

        if self._show_play_overlay:
            cx = self.width() / 2.0
            cy = self.height() / 2.0
            radius = 24.0
            circle = QRectF(cx - radius, cy - radius, radius * 2, radius * 2)
            painter.setBrush(QColor(15, 18, 28, 195))
            painter.setPen(QPen(QColor(self._tokens.accent_primary), 1.8))
            painter.drawEllipse(circle)
            tri = QPolygonF(
                [
                    QPointF(cx - 6.0, cy - 9.0),
                    QPointF(cx - 6.0, cy + 9.0),
                    QPointF(cx + 10.0, cy),
                ]
            )
            painter.setBrush(QColor(self._tokens.accent_primary))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawPolygon(tri)

        painter.end()


class InlineVideoCard(QFrame):
    """GitHub-style inline video player card supporting local & online MP4/WebM/GIF."""

    def __init__(
        self,
        tokens: ThemeTokens = TWILIGHT_FORGE,
        *,
        media_fetcher: MediaFetcher | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._tokens = tokens
        self._media_fetcher = media_fetcher
        self._title = "Video Preview"
        self._external_url = ""
        self._local_path: Path | None = None
        self._load_gen = 0
        self._is_image_fallback = False
        self._priming_poster = False
        self._slider_dragging = False
        self._duration_ms = 0
        self._fallback_ba: QByteArray | None = None
        self._fallback_buf: QBuffer | None = None
        self._fallback_movie: QMovie | None = None

        self.setObjectName("dossierCard")
        self._audio = QAudioOutput(self)
        self._audio.setMuted(False)
        self._audio.setVolume(0.75)

        self._sink = QVideoSink(self)
        self._sink.videoFrameChanged.connect(self._on_video_frame)

        self._player = QMediaPlayer(self)
        self._player.setAudioOutput(self._audio)
        self._player.setVideoSink(self._sink)
        self._player.playbackStateChanged.connect(self._on_playback_state_changed)
        self._player.mediaStatusChanged.connect(self._on_media_status_changed)
        self._player.positionChanged.connect(self._on_position_changed)
        self._player.durationChanged.connect(self._on_duration_changed)
        self._player.errorOccurred.connect(self._on_player_error)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        # Header
        head = QFrame()
        head.setObjectName("dossierHeader")
        hl = QHBoxLayout(head)
        hl.setContentsMargins(10, 6, 8, 6)
        hl.setSpacing(8)
        self._title_lbl = QLabel("🎥 Video Preview")
        self._title_lbl.setObjectName("monoText")
        self._status_lbl = QLabel("")
        self._status_lbl.setObjectName("mutedText")
        self.open_external_btn = QPushButton("↗")
        self.open_external_btn.setProperty("variant", "icon")
        self.open_external_btn.setFixedSize(26, 22)
        self.open_external_btn.setToolTip("以瀏覽器或系統預設程式開啟")
        self.open_external_btn.clicked.connect(self._open_external)
        hl.addWidget(self._title_lbl, 1)
        hl.addWidget(self._status_lbl)
        hl.addWidget(self.open_external_btn)
        layout.addWidget(head)

        # Video Surface
        self.surface = _VideoSurfaceWidget(tokens)
        self.surface.clicked.connect(self.toggle_play_pause)
        layout.addWidget(self.surface, 1)

        # Controls Bar
        self._controls_bar = QFrame()
        self._controls_bar.setObjectName("dossierHeader")
        cl = QHBoxLayout(self._controls_bar)
        cl.setContentsMargins(8, 5, 8, 5)
        cl.setSpacing(8)
        self.play_btn = QPushButton("▶")
        self.play_btn.setFixedWidth(32)
        self.play_btn.clicked.connect(self.toggle_play_pause)

        self.position_slider = QSlider(Qt.Orientation.Horizontal)
        self.position_slider.setRange(0, 0)
        self.position_slider.sliderPressed.connect(self._on_slider_pressed)
        self.position_slider.sliderReleased.connect(self._on_slider_released)

        self.time_label = QLabel("0:00 / 0:00")
        self.time_label.setObjectName("monoText")

        self.mute_btn = QPushButton("🔊")
        self.mute_btn.setFixedWidth(32)
        self.mute_btn.clicked.connect(self.toggle_mute)

        cl.addWidget(self.play_btn)
        cl.addWidget(self.position_slider, 1)
        cl.addWidget(self.time_label)
        cl.addWidget(self.mute_btn)
        layout.addWidget(self._controls_bar)

    @property
    def title(self) -> str:
        return self._title

    @property
    def external_url(self) -> str:
        return self._external_url

    def apply_theme(self, tokens: ThemeTokens) -> None:
        self._tokens = tokens
        self.surface.set_tokens(tokens)

    def set_media_source(
        self,
        source: str,
        *,
        title: str = "",
        base_dir: Path | None = None,
    ) -> None:
        """Load a local video path or online media URL (MP4/WebM/GIF) into the card."""
        self.cleanup()
        self._load_gen += 1
        gen = self._load_gen
        clean_src = source.strip()
        self._title = title.strip() or Path(QUrl(clean_src).path()).name or "Video Preview"
        self._title_lbl.setText(f"🎥 {self._title}")
        self._external_url = clean_src
        self._status_lbl.setText("")
        self._duration_ms = 0
        self.time_label.setText("0:00 / 0:00")
        self.position_slider.setRange(0, 0)
        self._controls_bar.setVisible(True)
        self._is_image_fallback = False

        if not clean_src:
            self.surface.set_status("無效的媒體來源")
            return

        lowered = clean_src.lower()
        if lowered.startswith(("https://", "http://")):
            self.surface.set_status("載入媒體中…")
            if self._media_fetcher is not None:
                self._media_fetcher(
                    clean_src,
                    lambda p, ct, err, g=gen: self._on_downloaded(g, p, ct, err),
                )
            else:
                _SharedMediaDownloader.instance().fetch(
                    clean_src,
                    lambda p, ct, err, g=gen: self._on_downloaded(g, p, ct, err),
                    on_progress=lambda recv, total, g=gen: self._on_download_progress(
                        g, recv, total
                    ),
                )
            return

        candidate = Path(clean_src)
        if not candidate.is_absolute() and base_dir is not None:
            candidate = (base_dir / clean_src).resolve()
        if candidate.is_file():
            self._attach_local_file(candidate, content_type="")
        else:
            self.surface.set_status("找不到媒體檔案")

    def _on_download_progress(self, gen: int, received: int, total: int) -> None:
        if gen != self._load_gen:
            return
        if total > 0:
            pct = min(100, round(received * 100 / total))
            self._status_lbl.setText(f"{pct}%")
            self.surface.set_status(f"載入媒體中… {pct}%")
        elif received > 0:
            mb = received / (1024 * 1024)
            self._status_lbl.setText(f"{mb:.1f} MB")

    def _on_downloaded(
        self,
        gen: int,
        local_path: Path | None,
        content_type: str,
        error: str,
    ) -> None:
        if gen != self._load_gen:
            return
        if local_path is None or not local_path.is_file():
            self._status_lbl.setText("離線")
            self.surface.set_status(
                f"無法內嵌載入（{error or '請點右上角 ↗ 開啟'}）",
                show_play_overlay=False,
            )
            return
        self._status_lbl.setText("")
        self._attach_local_file(local_path, content_type=content_type)

    def _attach_local_file(self, path: Path, *, content_type: str) -> None:
        self._local_path = path
        if not self._external_url.lower().startswith(("https://", "http://")):
            self._external_url = QUrl.fromLocalFile(str(path)).toString()

        # Fallback animated GIF / image rendering if URL turned out to be an image
        if content_type.lower().startswith("image/") or path.suffix.lower() in (
            ".gif",
            ".png",
            ".webp",
            ".jpg",
            ".jpeg",
        ):
            try:
                raw = path.read_bytes()
            except OSError:
                self.surface.set_status("無法讀取媒體檔案")
                return
            self._is_image_fallback = True
            self._controls_bar.setVisible(False)
            anim_fmt = detect_animated_format(raw)
            if anim_fmt:
                self._fallback_ba = QByteArray(raw)
                self._fallback_buf = QBuffer(self._fallback_ba)
                self._fallback_buf.open(QIODevice.OpenModeFlag.ReadOnly)
                movie = QMovie(self._fallback_buf, QByteArray(anim_fmt))
                movie.frameChanged.connect(self._on_fallback_frame)
                self._fallback_movie = movie
                movie.start()
                self._on_fallback_frame(0)
            else:
                img = QImage.fromData(raw)
                if not img.isNull():
                    self.surface.set_frame(img, show_play_overlay=False)
                else:
                    self.surface.set_status("無法解碼此媒體")
            return

        # Video file via QMediaPlayer + QVideoSink
        self.surface.set_status("點擊 ▶ 播放預覽", show_play_overlay=True)
        self._priming_poster = True
        self._player.setSource(QUrl.fromLocalFile(str(path)))

    def _on_fallback_frame(self, _frame_idx: int) -> None:
        if self._fallback_movie is not None:
            img = self._fallback_movie.currentImage()
            if not img.isNull():
                self.surface.set_frame(img, show_play_overlay=False)

    def _on_video_frame(self, frame: QVideoFrame) -> None:
        if not frame.isValid():
            return
        img = frame.toImage()
        if img.isNull():
            return
        is_playing = self._player.playbackState() == QMediaPlayer.PlaybackState.PlayingState
        self.surface.set_frame(img, show_play_overlay=not is_playing)
        if self._priming_poster:
            self._priming_poster = False
            self._player.pause()
            self._player.setPosition(0)
            self._audio.setMuted(False)
            self.surface.set_play_overlay(True)

    def _on_media_status_changed(self, status: QMediaPlayer.MediaStatus) -> None:
        if (
            self._priming_poster
            and status
            in (QMediaPlayer.MediaStatus.LoadedMedia, QMediaPlayer.MediaStatus.BufferedMedia)
            and self._player.playbackState() == QMediaPlayer.PlaybackState.StoppedState
        ):
            self._audio.setMuted(True)
            self._player.play()
        elif status == QMediaPlayer.MediaStatus.EndOfMedia:
            self._player.setPosition(0)
            self._player.pause()
            self.surface.set_play_overlay(True)

    def _on_playback_state_changed(self, state: QMediaPlayer.PlaybackState) -> None:
        playing = state == QMediaPlayer.PlaybackState.PlayingState
        self.play_btn.setText("⏸" if playing else "▶")
        if not self._priming_poster:
            self.surface.set_play_overlay(not playing)

    def _on_position_changed(self, pos_ms: int) -> None:
        if not self._slider_dragging:
            self.position_slider.setValue(pos_ms)
        self.time_label.setText(f"{_format_ms(pos_ms)} / {_format_ms(self._duration_ms)}")

    def _on_duration_changed(self, dur_ms: int) -> None:
        self._duration_ms = max(0, dur_ms)
        self.position_slider.setRange(0, self._duration_ms)
        self.time_label.setText(
            f"{_format_ms(self._player.position())} / {_format_ms(self._duration_ms)}"
        )

    def _on_player_error(self, _error: QMediaPlayer.Error, msg: str) -> None:
        self._priming_poster = False
        self._audio.setMuted(False)
        self.surface.set_status(
            f"無法播放影片：{msg or '請點右上角 ↗ 開啟'}",
            show_play_overlay=False,
        )

    def _on_slider_pressed(self) -> None:
        self._slider_dragging = True

    def _on_slider_released(self) -> None:
        self._slider_dragging = False
        self._player.setPosition(self.position_slider.value())

    def toggle_play_pause(self) -> None:
        if self._is_image_fallback:
            return
        if self._player.source().isEmpty():
            return
        self._priming_poster = False
        if self._player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self._player.pause()
        else:
            if self._audio.isMuted() and self.mute_btn.text() == "🔊":
                self._audio.setMuted(False)
            self._player.play()

    def toggle_mute(self) -> None:
        muted = not self._audio.isMuted()
        self._audio.setMuted(muted)
        self.mute_btn.setText("🔇" if muted else "🔊")

    def _open_external(self) -> None:
        if self._external_url:
            QDesktopServices.openUrl(QUrl(self._external_url))

    def hideEvent(self, event: QHideEvent) -> None:  # noqa: N802
        if self._player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self._player.pause()
        super().hideEvent(event)

    def cleanup(self) -> None:
        """Stop playback and release OS file locks and animation buffers."""
        self._load_gen += 1
        self._priming_poster = False
        if self._player.playbackState() != QMediaPlayer.PlaybackState.StoppedState:
            self._player.stop()
        if not self._player.source().isEmpty():
            self._player.setSource(QUrl())
        if self._fallback_movie is not None:
            self._fallback_movie.stop()
            self._fallback_movie.deleteLater()
            self._fallback_movie = None
        if self._fallback_buf is not None:
            self._fallback_buf.close()
            self._fallback_buf = None
        self._fallback_ba = None
