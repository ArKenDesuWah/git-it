"""Shared rich Markdown styling & decoration painter for QTextBrowser / QTextEdit."""

from __future__ import annotations

import re
from collections import OrderedDict
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QRectF, Qt, QUrl, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QImage,
    QMovie,
    QPainter,
    QPaintEvent,
    QPen,
    QResizeEvent,
    QTextBlock,
    QTextBlockFormat,
    QTextCharFormat,
    QTextCursor,
    QTextDocument,
    QTextFormat,
    QTextFrameFormat,
    QTextTable,
    QWheelEvent,
)
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QTextBrowser, QTextEdit, QWidget

from gitit.desktop.media_player_card import (
    InlineVideoCard,
    MediaFetcher,
    detect_animated_format,
)
from gitit.theme import TWILIGHT_FORGE, ThemeTokens

_MAX_IMAGE_CACHE_ENTRIES = 128
_MAX_ANIM_CACHE_ENTRIES = 48
_MAX_DOWNLOAD_BYTES = 8 * 1024 * 1024
_INLINE_VIDEO_HEIGHT = 284
_ONLINE_IMAGE_CACHE: OrderedDict[str, QImage] = OrderedDict()
_ONLINE_ANIM_CACHE: OrderedDict[str, tuple[bytes, bytes]] = OrderedDict()

_HTML_ALIGN_IMG_RE = re.compile(
    r"<(?P<tag>p|div)\b[^>]*align\s*=\s*['\"]?(?P<align>center|right|left)['\"]?[^>]*>"
    r"(?P<body>.*?)</(?P=tag)>",
    re.IGNORECASE | re.DOTALL,
)
_HTML_VIDEO_RE = re.compile(
    r"<video\b(?P<attrs>[^>]*)>(?P<body>.*?)</video>",
    re.IGNORECASE | re.DOTALL,
)
_HTML_SOURCE_RE = re.compile(r"<source\b(?P<attrs>[^>]*)>", re.IGNORECASE | re.DOTALL)
_HTML_A_TAG_RE = re.compile(
    r"<a\b[^>]*href\s*=\s*['\"](?P<href>[^'\"]+)['\"][^>]*>(?P<inner>.*?)</a>",
    re.IGNORECASE | re.DOTALL,
)
_HTML_IMG_TAG_RE = re.compile(r"<img\b(?P<attrs>[^>]*)>", re.IGNORECASE | re.DOTALL)
_HTML_ATTR_RE = re.compile(
    r"(?P<name>[a-zA-Z_:][\w:.-]*)\s*=\s*(?:\"([^\"]*)\"|'([^']*)'|([^\s>]+))"
)
_COMMENT_MEDIA_NAME_RE = re.compile(
    r"<!--[^>]*?\b([\w.-]+\.(?:mp4|webm|mov|m4v))\b[^>]*?-->",
    re.IGNORECASE,
)
_BARE_MEDIA_URL_RE = re.compile(
    r"^(https://(?:github\.com/user-attachments/assets/[^\s<>]+|[^\s<>]+\.(?:mp4|webm|mov)))\s*$",
    re.IGNORECASE,
)
_MD_VIDEO_LINE_RE = re.compile(
    r"^!?\[([^\]]*)\]\(([^)\s]+\.(?:mp4|webm|mov|m4v))\)\s*$",
    re.IGNORECASE,
)
_VIDEO_TOKEN_PREFIX = "⟦GITIT_VIDEO_"
_VIDEO_TOKEN_SUFFIX = "⟧"
_FENCE_LINE_RE = re.compile(r"^\s*(`{3,}|~{3,})")


def clear_online_image_cache() -> None:
    """Clear the in-memory caches of downloaded online Markdown images and animations."""
    _ONLINE_IMAGE_CACHE.clear()
    _ONLINE_ANIM_CACHE.clear()


def _cache_put_image(url: str, image: QImage) -> None:
    _ONLINE_IMAGE_CACHE[url] = image
    _ONLINE_IMAGE_CACHE.move_to_end(url)
    while len(_ONLINE_IMAGE_CACHE) > _MAX_IMAGE_CACHE_ENTRIES:
        _ONLINE_IMAGE_CACHE.popitem(last=False)


def _cache_put_anim(url: str, raw: bytes, fmt: bytes) -> None:
    _ONLINE_ANIM_CACHE[url] = (raw, fmt)
    _ONLINE_ANIM_CACHE.move_to_end(url)
    while len(_ONLINE_ANIM_CACHE) > _MAX_ANIM_CACHE_ENTRIES:
        _ONLINE_ANIM_CACHE.popitem(last=False)


def _is_online_url(url: str) -> bool:
    lowered = url.strip().lower()
    return lowered.startswith(("https://", "http://"))


def decode_downloaded_image(
    raw: bytes,
    content_type: str = "",
    *,
    max_width: int = 720,
) -> QImage | None:
    """Decode downloaded SVG (2x HiDPI) or raster bytes into a valid QImage."""
    if not raw or len(raw) > _MAX_DOWNLOAD_BYTES:
        return None
    head = raw[:512].lstrip().lower()
    is_svg = "svg" in content_type.lower() or head.startswith(b"<svg") or b"<svg" in head
    if is_svg:
        renderer = QSvgRenderer(QByteArray(raw))
        if not renderer.isValid():
            return None
        size = renderer.defaultSize()
        w = size.width() if size.width() > 0 else 120
        h = size.height() if size.height() > 0 else 28
        if max_width > 0 and w > max_width:
            scale = max_width / float(w)
            w = max_width
            h = max(1, round(h * scale))
        img = QImage(w * 2, h * 2, QImage.Format.Format_ARGB32_Premultiplied)
        img.fill(Qt.GlobalColor.transparent)
        painter = QPainter(img)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        renderer.render(painter)
        painter.end()
        img.setDevicePixelRatio(2.0)
        return img

    img = QImage.fromData(raw)
    if img.isNull():
        return None
    if max_width > 0 and img.width() > max_width:
        img = img.scaledToWidth(max_width, Qt.TransformationMode.SmoothTransformation)
    return img


def render_placeholder_image(
    width: int,
    height: int,
    label: str,
    tokens: ThemeTokens,
) -> QImage:
    """Render a subtle themed placeholder box for loading or offline Markdown images."""
    w = max(68, min(360, width if width > 0 else 104))
    h = max(22, min(220, height if height > 0 else 24))
    img = QImage(w, h, QImage.Format.Format_ARGB32_Premultiplied)
    img.fill(Qt.GlobalColor.transparent)
    painter = QPainter(img)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setBrush(QColor(tokens.bg_elevated))
    painter.setPen(QPen(QColor(tokens.border_subtle), 1.0))
    painter.drawRoundedRect(QRectF(0.5, 0.5, w - 1.0, h - 1.0), 4.0, 4.0)
    font = QFont()
    font.setPointSize(8)
    painter.setFont(font)
    painter.setPen(QColor(tokens.text_muted))
    painter.drawText(QRectF(4.0, 0.0, w - 8.0, float(h)), Qt.AlignmentFlag.AlignCenter, label)
    painter.end()
    return img


class _SharedImageFetcher:
    """Coalescing async QNetworkAccessManager fetcher for online Markdown images."""

    _inst: _SharedImageFetcher | None = None

    def __init__(self) -> None:
        self._nam: QNetworkAccessManager | None = None
        self._inflight: dict[str, list[Callable[[QImage | None], None]]] = {}

    @classmethod
    def instance(cls) -> _SharedImageFetcher:
        if cls._inst is None:
            cls._inst = cls()
        return cls._inst

    def _manager(self) -> QNetworkAccessManager:
        if self._nam is None:
            self._nam = QNetworkAccessManager()
        return self._nam

    def fetch(self, url: str, callback: Callable[[QImage | None], None]) -> None:
        cached = _ONLINE_IMAGE_CACHE.get(url)
        if cached is not None:
            _ONLINE_IMAGE_CACHE.move_to_end(url)
            callback(cached)
            return

        if url in self._inflight:
            self._inflight[url].append(callback)
            return

        self._inflight[url] = [callback]
        req = QNetworkRequest(QUrl(url))
        req.setRawHeader(b"User-Agent", b"gitit-desktop/0.2")
        req.setRawHeader(
            b"Accept",
            b"image/svg+xml,image/webp,image/apng,image/*,*/*;q=0.8",
        )
        req.setAttribute(
            QNetworkRequest.Attribute.RedirectPolicyAttribute,
            QNetworkRequest.RedirectPolicy.NoLessSafeRedirectPolicy,
        )
        req.setTransferTimeout(10_000)
        reply = self._manager().get(req)
        reply.finished.connect(lambda u=url, r=reply: self._on_finished(u, r))

    def _on_finished(self, url: str, reply: QNetworkReply) -> None:
        callbacks = self._inflight.pop(url, [])
        image: QImage | None = None
        try:
            if reply.error() == QNetworkReply.NetworkError.NoError:
                raw = bytes(reply.read(_MAX_DOWNLOAD_BYTES + 1))
                if len(raw) <= _MAX_DOWNLOAD_BYTES:
                    ctype = str(reply.header(QNetworkRequest.KnownHeaders.ContentTypeHeader) or "")
                    anim_fmt = detect_animated_format(raw)
                    if anim_fmt:
                        _cache_put_anim(url, raw, anim_fmt)
                    image = decode_downloaded_image(raw, ctype)
        finally:
            reply.deleteLater()

        if image is not None and not image.isNull():
            _cache_put_image(url, image)

        for cb in callbacks:
            cb(image)


def _parse_html_attrs(attr_str: str) -> dict[str, str]:
    attrs: dict[str, str] = {}
    for match in _HTML_ATTR_RE.finditer(attr_str):
        key = match.group("name").lower()
        val = match.group(2) if match.group(2) is not None else match.group(3)
        if val is None:
            val = match.group(4) or ""
        attrs[key] = val.strip()
    return attrs


def _parse_dim(raw: str) -> float:
    clean = raw.strip().lower().removesuffix("px").strip()
    try:
        val = float(clean)
        return val if val > 0 else 0.0
    except ValueError:
        return 0.0


class _DocumentAnimationController:
    """Manages live in-place QMovie playback inside a QTextDocument without relayout."""

    def __init__(self, editor: QTextEdit) -> None:
        self._editor = editor
        self._movies: dict[str, tuple[QByteArray, QBuffer, QMovie]] = {}

    def start_animation(
        self,
        resource_key: str,
        raw: bytes,
        fmt: bytes,
        *,
        max_width: int = 720,
    ) -> bool:
        if resource_key in self._movies:
            return True
        ba = QByteArray(raw)
        buf = QBuffer(ba)
        if not buf.open(QIODevice.OpenModeFlag.ReadOnly):
            return False
        movie = QMovie(buf, QByteArray(fmt))
        if not movie.isValid():
            buf.close()
            return False
        movie.frameChanged.connect(
            lambda _idx, k=resource_key, mv=movie, mw=max_width: self._on_frame(k, mv, mw)
        )
        self._movies[resource_key] = (ba, buf, movie)
        movie.start()
        self._on_frame(resource_key, movie, max_width)
        return True

    def _on_frame(self, resource_key: str, movie: QMovie, max_width: int) -> None:
        try:
            if not self._editor.isVisible() and movie.currentFrameNumber() > 0:
                return
            img = movie.currentImage()
            if img.isNull():
                return
            if max_width > 0 and img.width() > max_width:
                img = img.scaledToWidth(max_width, Qt.TransformationMode.SmoothTransformation)
            doc = self._editor.document()
            qurl = QUrl(resource_key)
            doc.addResource(
                QTextDocument.ResourceType.ImageResource,
                qurl,
                img,
            )
            if not _is_online_url(resource_key) and not doc.baseUrl().isEmpty():
                doc.addResource(
                    QTextDocument.ResourceType.ImageResource,
                    doc.baseUrl().resolved(qurl),
                    img,
                )
            self._editor.viewport().update()
        except RuntimeError:
            self.clear()

    def clear(self) -> None:
        for _ba, buf, movie in self._movies.values():
            movie.stop()
            movie.deleteLater()
            buf.close()
        self._movies.clear()


class _DocumentVideoController:
    """Manages embedded InlineVideoCard widgets positioned beneath document anchor blocks."""

    def __init__(self, editor: QTextEdit) -> None:
        self._editor = editor
        self._items: list[tuple[int, InlineVideoCard]] = []

    def cards(self) -> list[InlineVideoCard]:
        return [card for _bnum, card in self._items]

    def mount_card(
        self,
        block_number: int,
        source: str,
        title: str,
        tokens: ThemeTokens,
        *,
        base_dir: Path | None = None,
        media_fetcher: MediaFetcher | None = None,
    ) -> InlineVideoCard:
        card = InlineVideoCard(tokens, media_fetcher=media_fetcher, parent=self._editor.viewport())
        card.set_media_source(source, title=title, base_dir=base_dir)
        card.show()
        self._items.append((block_number, card))
        self.reposition()
        return card

    def apply_theme(self, tokens: ThemeTokens) -> None:
        for _bnum, card in self._items:
            card.apply_theme(tokens)

    def reposition(self) -> None:
        if not self._items:
            return
        try:
            doc = self._editor.document()
            layout = doc.documentLayout()
            vp = self._editor.viewport()
            sx = self._editor.horizontalScrollBar().value()
            sy = self._editor.verticalScrollBar().value()
            avail_w = max(240, vp.width() - 16)
            card_w = min(680, avail_w)
            x = max(8, (vp.width() - card_w) // 2) if vp.width() > 720 else 8
            for bnum, card in self._items:
                blk = doc.findBlockByNumber(bnum)
                if not blk.isValid():
                    card.hide()
                    continue
                rect = layout.blockBoundingRect(blk).translated(-sx, -sy)
                y = int(rect.bottom() + 6)
                card.setGeometry(x, y, card_w, _INLINE_VIDEO_HEIGHT)
                visible = (y + _INLINE_VIDEO_HEIGHT) >= -40 and y <= vp.height() + 40
                card.setVisible(visible)
        except RuntimeError:
            self.clear()

    def clear(self) -> None:
        for _bnum, card in self._items:
            try:
                card.cleanup()
                card.hide()
                card.setParent(None)
                card.deleteLater()
            except RuntimeError:
                continue
        self._items.clear()


def _get_anim_controller(editor: QTextEdit) -> _DocumentAnimationController:
    ctrl = getattr(editor, "_md_anim_ctrl", None)
    if ctrl is None:
        ctrl = _DocumentAnimationController(editor)
        editor._md_anim_ctrl = ctrl  # type: ignore[attr-defined]
    return ctrl


def _get_video_controller(editor: QTextEdit) -> _DocumentVideoController:
    ctrl = getattr(editor, "_md_video_ctrl", None)
    if ctrl is None:
        ctrl = _DocumentVideoController(editor)
        editor._md_video_ctrl = ctrl  # type: ignore[attr-defined]
    return ctrl


def preprocess_display_markdown(
    md_text: str,
) -> tuple[str, dict[str, tuple[float, float, bool]], dict[str, tuple[str, str]]]:
    """Normalize centered HTML images and bare video embeds for read-only Markdown display."""
    overrides: dict[str, tuple[float, float, bool]] = {}
    video_specs: dict[str, tuple[str, str]] = {}

    def _register_video(src: str, title: str) -> str:
        token = f"{_VIDEO_TOKEN_PREFIX}{len(video_specs)}{_VIDEO_TOKEN_SUFFIX}"
        clean_title = title.strip() or Path(QUrl(src).path()).name or "Video Preview"
        video_specs[token] = (src.strip(), clean_title)
        return f"\n\n{token}\n\n"

    def _convert_aligned_block(chunk: str) -> str:
        def _video_repl(match: re.Match[str]) -> str:
            attrs = _parse_html_attrs(match.group("attrs"))
            src = attrs.get("src", "")
            if not src:
                src_tag = _HTML_SOURCE_RE.search(match.group("body"))
                if src_tag is not None:
                    src = _parse_html_attrs(src_tag.group("attrs")).get("src", "")
            if not src:
                return match.group(0)
            return _register_video(src, attrs.get("title", ""))

        def _repl(match: re.Match[str]) -> str:
            align = match.group("align").lower()
            centered = align == "center"
            body = match.group("body")
            a_match = _HTML_A_TAG_RE.search(body)
            href = a_match.group("href").strip() if a_match else ""
            search_target = a_match.group("inner") if a_match else body
            img_match = _HTML_IMG_TAG_RE.search(search_target)
            if img_match is None:
                return match.group(0)
            attrs = _parse_html_attrs(img_match.group("attrs"))
            src = attrs.get("src", "")
            if not src:
                return match.group(0)
            alt = attrs.get("alt", "")
            w = _parse_dim(attrs.get("width", ""))
            h = _parse_dim(attrs.get("height", ""))
            overrides[src] = (w, h, centered)
            md_img = f"![{alt}]({src})"
            if href:
                md_img = f"[{md_img}]({href})"
            return f"\n\n{md_img}\n\n"

        converted = _HTML_VIDEO_RE.sub(_video_repl, chunk)
        converted = _HTML_ALIGN_IMG_RE.sub(_repl, converted)
        lines = converted.splitlines()
        out_lines: list[str] = []
        last_media_hint = ""
        for line in lines:
            comment_hit = _COMMENT_MEDIA_NAME_RE.search(line)
            if comment_hit:
                last_media_hint = comment_hit.group(1)
                out_lines.append(line)
                continue
            media_hit = _BARE_MEDIA_URL_RE.match(line.strip())
            if media_hit:
                out_lines.append(_register_video(media_hit.group(1), last_media_hint).strip())
                last_media_hint = ""
                continue
            md_vid_hit = _MD_VIDEO_LINE_RE.match(line.strip())
            if md_vid_hit:
                out_lines.append(
                    _register_video(
                        md_vid_hit.group(2),
                        md_vid_hit.group(1) or last_media_hint,
                    ).strip()
                )
                last_media_hint = ""
                continue
            if line.strip():
                last_media_hint = ""
            out_lines.append(line)
        return "\n".join(out_lines)

    # Split outside fenced code blocks so code samples are never rewritten
    segments: list[str] = []
    buffer: list[str] = []
    in_fence = False
    fence_marker = ""
    for line in md_text.splitlines():
        fence_hit = _FENCE_LINE_RE.match(line)
        if fence_hit:
            marker = fence_hit.group(1)
            if not in_fence:
                if buffer:
                    segments.append(_convert_aligned_block("\n".join(buffer)))
                    buffer = []
                in_fence = True
                fence_marker = marker[0] * len(marker)
                buffer.append(line)
                continue
            if line.strip().startswith(fence_marker):
                buffer.append(line)
                segments.append("\n".join(buffer))
                buffer = []
                in_fence = False
                fence_marker = ""
                continue
        buffer.append(line)
    if buffer:
        chunk = "\n".join(buffer)
        segments.append(chunk if in_fence else _convert_aligned_block(chunk))

    return "\n".join(segments), overrides, video_specs


def mount_document_videos(
    editor: QTextEdit,
    tokens: ThemeTokens,
    *,
    base_dir: Path | None = None,
    video_tokens: dict[str, tuple[str, str]] | None = None,
    media_fetcher: MediaFetcher | None = None,
    on_before_apply: Callable[[], None] | None = None,
    on_after_apply: Callable[[], None] | None = None,
) -> list[InlineVideoCard]:
    """Attach InlineVideoCard widgets beneath display tokens or editable video URL lines."""
    vctrl = _get_video_controller(editor)
    vctrl.clear()
    doc = editor.document()
    was_modified = doc.isModified()
    anchors: list[tuple[int, str, str, bool]] = []

    if video_tokens:
        blk = doc.begin()
        while blk.isValid():
            txt = blk.text().strip()
            if txt in video_tokens:
                src, title = video_tokens[txt]
                anchors.append((blk.blockNumber(), src, title, True))
            blk = blk.next()
    else:
        blk = doc.begin()
        while blk.isValid():
            if not is_code_block_format(blk.blockFormat()):
                txt = blk.text().strip()
                hit = _BARE_MEDIA_URL_RE.match(txt)
                if hit:
                    anchors.append((blk.blockNumber(), hit.group(1), "", False))
                else:
                    md_hit = _MD_VIDEO_LINE_RE.match(txt)
                    if md_hit:
                        anchors.append((blk.blockNumber(), md_hit.group(2), md_hit.group(1), False))
            blk = blk.next()

    if not anchors:
        return []

    if on_before_apply is not None:
        on_before_apply()
    try:
        cursor = QTextCursor(doc)
        for bnum, _src, _title, hide_token in anchors:
            blk = doc.findBlockByNumber(bnum)
            if not blk.isValid():
                continue
            if hide_token and blk.length() > 1:
                cursor.setPosition(blk.position())
                cursor.setPosition(
                    blk.position() + blk.length() - 1,
                    QTextCursor.MoveMode.KeepAnchor,
                )
                cursor.removeSelectedText()
            bf = QTextBlockFormat(blk.blockFormat())
            bf.setTopMargin(4.0)
            bf.setBottomMargin(float(_INLINE_VIDEO_HEIGHT + 14))
            cursor.setPosition(blk.position())
            cursor.setBlockFormat(bf)
        doc.setModified(was_modified)
    finally:
        if on_after_apply is not None:
            on_after_apply()

    mounted: list[InlineVideoCard] = []
    for bnum, src, title, _hide_token in anchors:
        mounted.append(
            vctrl.mount_card(
                bnum,
                src,
                title,
                tokens,
                base_dir=base_dir,
                media_fetcher=media_fetcher,
            )
        )
    return mounted


def load_document_images(
    editor: QTextEdit,
    tokens: ThemeTokens,
    *,
    base_dir: Path | None = None,
    image_overrides: dict[str, tuple[float, float, bool]] | None = None,
    fetcher: Callable[[str, Callable[[QImage | None], None]], None] | None = None,
    on_before_apply: Callable[[], None] | None = None,
    on_after_apply: Callable[[], None] | None = None,
) -> None:
    """Resolve local/online images AND start live QMovie playback for animated GIF/WebP."""
    doc = editor.document()
    gen = int(getattr(editor, "_md_img_gen", 0)) + 1
    editor._md_img_gen = gen  # type: ignore[attr-defined]
    anim_ctrl = _get_anim_controller(editor)
    anim_ctrl.clear()
    was_modified = doc.isModified()

    if on_before_apply is not None:
        on_before_apply()
    try:
        if base_dir is not None and base_dir.is_dir():
            base_url = QUrl.fromLocalFile(base_dir.resolve().as_posix().rstrip("/") + "/")
            doc.setBaseUrl(base_url)

        overrides = image_overrides or {}
        cursor = QTextCursor(doc)
        urls_to_fetch: dict[str, tuple[int, int]] = {}

        blk = doc.begin()
        while blk.isValid():
            it = blk.begin()
            while not it.atEnd():
                frag = it.fragment()
                if frag.isValid() and frag.charFormat().isImageFormat():
                    im_fmt = frag.charFormat().toImageFormat()
                    src = im_fmt.name().strip()
                    ov = overrides.get(src)
                    if ov is not None:
                        ov_w, ov_h, centered = ov
                        changed_fmt = False
                        if ov_w > 0 and im_fmt.width() != ov_w:
                            im_fmt.setWidth(ov_w)
                            changed_fmt = True
                        if ov_h > 0 and im_fmt.height() != ov_h:
                            im_fmt.setHeight(ov_h)
                            changed_fmt = True
                        if changed_fmt:
                            cursor.setPosition(frag.position())
                            cursor.setPosition(
                                frag.position() + frag.length(),
                                QTextCursor.MoveMode.KeepAnchor,
                            )
                            cursor.setCharFormat(im_fmt)
                        if centered:
                            bf = QTextBlockFormat(blk.blockFormat())
                            bf.setAlignment(Qt.AlignmentFlag.AlignHCenter)
                            bf.setTopMargin(8.0)
                            bf.setBottomMargin(10.0)
                            cursor.setPosition(blk.position())
                            cursor.setBlockFormat(bf)

                    if _is_online_url(src):
                        cached_anim = _ONLINE_ANIM_CACHE.get(src)
                        cached = _ONLINE_IMAGE_CACHE.get(src)
                        if cached_anim is not None:
                            _ONLINE_ANIM_CACHE.move_to_end(src)
                            if cached is not None:
                                doc.addResource(
                                    QTextDocument.ResourceType.ImageResource,
                                    QUrl(src),
                                    cached,
                                )
                            anim_ctrl.start_animation(src, cached_anim[0], cached_anim[1])
                        elif cached is not None:
                            _ONLINE_IMAGE_CACHE.move_to_end(src)
                            doc.addResource(
                                QTextDocument.ResourceType.ImageResource,
                                QUrl(src),
                                cached,
                            )
                        else:
                            pw = round(im_fmt.width()) if im_fmt.width() > 0 else 104
                            ph = round(im_fmt.height()) if im_fmt.height() > 0 else 24
                            urls_to_fetch.setdefault(src, (pw, ph))
                            doc.addResource(
                                QTextDocument.ResourceType.ImageResource,
                                QUrl(src),
                                render_placeholder_image(pw, ph, "Loading…", tokens),
                            )
                    elif base_dir is not None and src:
                        # Local relative/absolute animated GIF / WebP buffered in RAM
                        local_candidate = Path(src)
                        if not local_candidate.is_absolute():
                            local_candidate = (base_dir / src).resolve()
                        if local_candidate.is_file() and local_candidate.suffix.lower() in (
                            ".gif",
                            ".webp",
                        ):
                            try:
                                raw = local_candidate.read_bytes()
                            except OSError:
                                raw = b""
                            anim_fmt = detect_animated_format(raw)
                            if anim_fmt:
                                anim_ctrl.start_animation(src, raw, anim_fmt)
                it += 1
            blk = blk.next()

        doc.markContentsDirty(0, doc.characterCount())
        doc.setModified(was_modified)
    finally:
        if on_after_apply is not None:
            on_after_apply()

    if not urls_to_fetch:
        return

    fetch_fn = fetcher if fetcher is not None else _SharedImageFetcher.instance().fetch
    for url, (pw, ph) in urls_to_fetch.items():

        def _deliver(
            image: QImage | None,
            *,
            target_url: str = url,
            placeholder_size: tuple[int, int] = (pw, ph),
        ) -> None:
            try:
                cur_doc = editor.document()
                if getattr(editor, "_md_img_gen", -1) != gen:
                    return
                cur_mod = cur_doc.isModified()
                if on_before_apply is not None:
                    on_before_apply()
                try:
                    final_img = (
                        image
                        if image is not None and not image.isNull()
                        else render_placeholder_image(
                            placeholder_size[0],
                            placeholder_size[1],
                            "Offline",
                            tokens,
                        )
                    )
                    cur_doc.addResource(
                        QTextDocument.ResourceType.ImageResource,
                        QUrl(target_url),
                        final_img,
                    )
                    cur_doc.markContentsDirty(0, cur_doc.characterCount())
                    cur_doc.setModified(cur_mod)
                finally:
                    if on_after_apply is not None:
                        on_after_apply()
                cached_anim = _ONLINE_ANIM_CACHE.get(target_url)
                if cached_anim is not None:
                    _get_anim_controller(editor).start_animation(
                        target_url,
                        cached_anim[0],
                        cached_anim[1],
                    )
                editor.viewport().update()
            except RuntimeError:
                return

        fetch_fn(url, _deliver)


def is_code_block_format(bf: QTextBlockFormat) -> bool:
    """Return True when a QTextBlockFormat represents a fenced or indented code block line."""
    return bool(bf.nonBreakableLines() or bf.hasProperty(QTextFormat.Property.BlockCodeFence))


def code_block_language(bf: QTextBlockFormat) -> str:
    """Return the fenced code block language label (e.g. `bash`, `python`) if present."""
    raw = bf.stringProperty(QTextFormat.Property.BlockCodeLanguage)
    return str(raw).strip() if raw else ""


def quote_block_level(bf: QTextBlockFormat) -> int:
    """Return the Markdown blockquote nesting level (0 for non-quote blocks)."""
    return int(bf.intProperty(QTextFormat.Property.BlockQuoteLevel))


def _primary_mono_family(tokens: ThemeTokens) -> str:
    first = tokens.font_mono.split(",")[0].strip().strip('"').strip("'")
    return first or "Consolas"


def code_surface_colors(tokens: ThemeTokens) -> tuple[QColor, QColor, QColor, QColor]:
    """Return `(code_bg, inline_bg, inline_fg, border)` colors tuned for the active theme."""
    if tokens.mode == "dark":
        return (
            QColor("#0D0F16"),
            QColor("#252A3A"),
            QColor(tokens.accent_hover),
            QColor(tokens.border_strong),
        )
    return (
        QColor("#EFEBF8"),
        QColor("#E3DCF2"),
        QColor("#8A4500"),
        QColor(tokens.border_strong),
    )


def apply_markdown_default_stylesheet(
    doc: QTextDocument,
    tokens: ThemeTokens,
    *,
    zoom_percent: int = 100,
) -> None:
    """Apply baseline hyperlink/heading CSS rules for Qt rich text documents."""
    code_px = max(8, round(13 * zoom_percent / 100))
    doc.setDefaultStyleSheet(
        f"a {{ color: {tokens.status_info}; text-decoration: none; }}"
        f" code, pre {{ background-color: {tokens.bg_input}; color: {tokens.text_primary};"
        f" font-family: {tokens.font_mono}; font-size: {code_px}px; }}"
        f" blockquote {{ color: {tokens.text_secondary}; }}"
        f" h1, h2, h3, h4 {{ color: {tokens.text_primary}; }}"
        f" table {{ border-color: {tokens.border_strong}; }}"
    )


def _group_blocks(
    doc: QTextDocument,
) -> tuple[list[tuple[list[QTextBlock], str]], list[list[QTextBlock]]]:
    """Group consecutive code-block lines and consecutive blockquote lines."""
    code_groups: list[tuple[list[QTextBlock], str]] = []
    quote_groups: list[list[QTextBlock]] = []

    cur_code: list[QTextBlock] = []
    cur_code_key: tuple[str, str] | None = None
    cur_code_lang = ""
    cur_quote: list[QTextBlock] = []

    block = doc.begin()
    while block.isValid():
        bf = block.blockFormat()
        if is_code_block_format(bf):
            lang = code_block_language(bf)
            fence = str(bf.stringProperty(QTextFormat.Property.BlockCodeFence) or "")
            key = (lang, fence)
            if cur_code and key == cur_code_key:
                cur_code.append(block)
            else:
                if cur_code:
                    code_groups.append((cur_code, cur_code_lang))
                cur_code = [block]
                cur_code_key = key
                cur_code_lang = lang
        else:
            if cur_code:
                code_groups.append((cur_code, cur_code_lang))
                cur_code = []
                cur_code_key = None
                cur_code_lang = ""

        if quote_block_level(bf) > 0:
            cur_quote.append(block)
        elif cur_quote:
            quote_groups.append(cur_quote)
            cur_quote = []

        block = block.next()

    if cur_code:
        code_groups.append((cur_code, cur_code_lang))
    if cur_quote:
        quote_groups.append(cur_quote)
    return code_groups, quote_groups


def style_markdown_document(
    doc: QTextDocument,
    tokens: ThemeTokens,
    *,
    zoom_percent: int = 100,
) -> None:
    """Style code areas, inline code spans, blockquotes, headings, and tables cleanly."""
    mono_family = _primary_mono_family(tokens)
    mono_families = [mono_family, "Consolas", "monospace"]
    code_bg, inline_bg, inline_fg, border_color = code_surface_colors(tokens)
    code_px = max(8, round(13 * zoom_percent / 100))
    primary_fg = QColor(tokens.text_primary)
    secondary_fg = QColor(tokens.text_secondary)

    apply_markdown_default_stylesheet(doc, tokens, zoom_percent=zoom_percent)
    code_groups, quote_groups = _group_blocks(doc)
    cursor = QTextCursor(doc)

    # Clear background hints inside code groups; card frame is painted in viewport paintEvent
    code_block_nums: set[int] = set()
    for group, lang in code_groups:
        top_pad = 22.0 if lang else 12.0
        for idx, blk in enumerate(group):
            code_block_nums.add(blk.blockNumber())
            bf = QTextBlockFormat(blk.blockFormat())
            bf.setLeftMargin(14.0)
            bf.setRightMargin(14.0)
            bf.setTopMargin(top_pad if idx == 0 else 0.0)
            bf.setBottomMargin(12.0 if idx == len(group) - 1 else 0.0)
            bf.setBackground(QColor(Qt.GlobalColor.transparent))
            cursor.setPosition(blk.position())
            cursor.setBlockFormat(bf)

            # Style monospace run across entire block text while keeping fixedPitch intact
            if blk.length() > 1:
                cursor.setPosition(blk.position())
                cursor.setPosition(
                    blk.position() + blk.length() - 1, QTextCursor.MoveMode.KeepAnchor
                )
                cf = QTextCharFormat()
                cf.setFontFamilies(mono_families)
                cf.setFontFixedPitch(True)
                cf.setFontPointSize(max(7.0, code_px * 0.75))
                cf.setForeground(primary_fg)
                cf.setBackground(QColor(Qt.GlobalColor.transparent))
                cursor.mergeCharFormat(cf)

    # Ensure crisp blockquote spacing & readable secondary text
    quote_block_nums: set[int] = set()
    for qgroup in quote_groups:
        for idx, blk in enumerate(qgroup):
            quote_block_nums.add(blk.blockNumber())
            bf = QTextBlockFormat(blk.blockFormat())
            lvl = max(1, quote_block_level(bf))
            bf.setLeftMargin(18.0 * lvl)
            bf.setRightMargin(12.0)
            bf.setTopMargin(8.0 if idx == 0 else 2.0)
            bf.setBottomMargin(8.0 if idx == len(qgroup) - 1 else 2.0)
            cursor.setPosition(blk.position())
            cursor.setBlockFormat(bf)
            if blk.length() > 1:
                cursor.setPosition(blk.position())
                cursor.setPosition(
                    blk.position() + blk.length() - 1, QTextCursor.MoveMode.KeepAnchor
                )
                cf = QTextCharFormat()
                cf.setForeground(secondary_fg)
                cursor.mergeCharFormat(cf)

    # Headings, normal paragraphs, and inline code pill highlights
    blk = doc.begin()
    while blk.isValid():
        bnum = blk.blockNumber()
        if bnum not in code_block_nums:
            bf = blk.blockFormat()
            heading_lvl = bf.headingLevel()
            if heading_lvl > 0:
                nbf = QTextBlockFormat(bf)
                nbf.setTopMargin(14.0 if bnum > 0 else 4.0)
                nbf.setBottomMargin(10.0)
                cursor.setPosition(blk.position())
                cursor.setBlockFormat(nbf)
            elif bnum not in quote_block_nums and bf.topMargin() < 4.0 and bf.bottomMargin() < 4.0:
                nbf = QTextBlockFormat(bf)
                nbf.setTopMargin(4.0)
                nbf.setBottomMargin(4.0)
                cursor.setPosition(blk.position())
                cursor.setBlockFormat(nbf)

            # Inline code fragments (`code`)
            it = blk.begin()
            while not it.atEnd():
                frag = it.fragment()
                if frag.isValid() and frag.charFormat().fontFixedPitch():
                    cf = QTextCharFormat(frag.charFormat())
                    cf.setFontFamilies(mono_families)
                    cf.setFontFixedPitch(True)
                    cf.setBackground(inline_bg)
                    cf.setForeground(inline_fg)
                    cursor.setPosition(frag.position())
                    cursor.setPosition(
                        frag.position() + frag.length(),
                        QTextCursor.MoveMode.KeepAnchor,
                    )
                    cursor.setCharFormat(cf)
                it += 1
        blk = blk.next()

    # Crisp table borders & padding
    for frame in doc.rootFrame().childFrames():
        if isinstance(frame, QTextTable):
            fmt = frame.format()
            fmt.setCellPadding(6)
            fmt.setCellSpacing(0)
            fmt.setBorder(1)
            fmt.setBorderStyle(QTextFrameFormat.BorderStyle.BorderStyle_Solid)
            fmt.setBorderBrush(border_color)
            frame.setFormat(fmt)

    doc.setModified(False)


def paint_markdown_decorations(
    viewport: QWidget,
    doc: QTextDocument,
    tokens: ThemeTokens,
    *,
    scroll_x: int = 0,
    scroll_y: int = 0,
) -> None:
    """Paint rounded code-area cards, blockquote callouts, and heading rules behind text."""
    vp_h = viewport.height()
    vp_w = viewport.width()
    if vp_w <= 20 or vp_h <= 10:
        return

    layout = doc.documentLayout()
    code_groups, quote_groups = _group_blocks(doc)
    code_bg, _inline_bg, _inline_fg, border_color = code_surface_colors(tokens)

    painter = QPainter(viewport)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

    # 1. Code Area Cards (fenced / indented code blocks)
    mono_family = _primary_mono_family(tokens)
    lang_font = QFont(mono_family)
    lang_font.setPointSize(8)
    lang_font.setBold(True)
    muted_color = QColor(tokens.text_muted)
    accent_color = QColor(tokens.accent_primary)

    for group, lang in code_groups:
        first_rect = layout.blockBoundingRect(group[0]).translated(-scroll_x, -scroll_y)
        last_rect = layout.blockBoundingRect(group[-1]).translated(-scroll_x, -scroll_y)
        top = first_rect.top() - (18.0 if lang else 8.0)
        bottom = last_rect.bottom() + 8.0
        if bottom < -80.0 or top > vp_h + 80.0:
            continue
        card_rect = QRectF(4.0, top, max(40.0, vp_w - 8.0), max(24.0, bottom - top))
        painter.setBrush(code_bg)
        painter.setPen(QPen(border_color, 1.1))
        painter.drawRoundedRect(card_rect, float(tokens.radius_sm), float(tokens.radius_sm))

        if lang:
            painter.setFont(lang_font)
            painter.setPen(muted_color)
            badge_rect = QRectF(card_rect.right() - 120.0, card_rect.top() + 3.0, 110.0, 16.0)
            painter.drawText(
                badge_rect,
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                lang,
            )

    # 2. Blockquote Callout Tints + Left Accent Bar
    quote_bg = QColor(tokens.accent_primary)
    quote_bg.setAlpha(18 if tokens.mode == "dark" else 22)
    for qgroup in quote_groups:
        first_rect = layout.blockBoundingRect(qgroup[0]).translated(-scroll_x, -scroll_y)
        last_rect = layout.blockBoundingRect(qgroup[-1]).translated(-scroll_x, -scroll_y)
        top = first_rect.top() - 4.0
        bottom = last_rect.bottom() + 4.0
        if bottom < -80.0 or top > vp_h + 80.0:
            continue
        qrect = QRectF(4.0, top, max(40.0, vp_w - 8.0), max(18.0, bottom - top))
        painter.setBrush(quote_bg)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawRoundedRect(qrect, 4.0, 4.0)
        bar = QRectF(4.0, top, 3.5, max(18.0, bottom - top))
        painter.setBrush(accent_color)
        painter.drawRoundedRect(bar, 1.75, 1.75)

    # 3. Subtle rule beneath H1 / H2 headings
    rule_pen = QPen(QColor(tokens.border_subtle), 1.0)
    painter.setPen(rule_pen)
    blk = doc.begin()
    while blk.isValid():
        lvl = blk.blockFormat().headingLevel()
        if lvl in (1, 2):
            rect = layout.blockBoundingRect(blk).translated(-scroll_x, -scroll_y)
            y = rect.bottom() + 3.0
            if -20.0 <= y <= vp_h + 20.0:
                painter.drawLine(4, int(y), max(40, vp_w - 6), int(y))
        blk = blk.next()

    painter.end()


def toggle_code_block_on_cursor(
    cursor: QTextCursor,
    tokens: ThemeTokens,
    *,
    zoom_percent: int = 100,
) -> None:
    """Toggle selected paragraph(s) into or out of a Markdown fenced code block."""
    doc = cursor.document()
    start_pos = cursor.selectionStart()
    end_pos = cursor.selectionEnd()
    start_blk = doc.findBlock(start_pos)
    end_blk = doc.findBlock(end_pos)
    mono_family = _primary_mono_family(tokens)
    mono_families = [mono_family, "Consolas", "monospace"]
    code_px = max(8, round(13 * zoom_percent / 100))

    converting_to_code = not is_code_block_format(start_blk.blockFormat())
    cur = QTextCursor(doc)
    cur.beginEditBlock()
    blk = start_blk
    while blk.isValid():
        bf = QTextBlockFormat(blk.blockFormat())
        if converting_to_code:
            bf.setNonBreakableLines(True)
            bf.setProperty(QTextFormat.Property.BlockCodeFence, "`")
            bf.setLeftMargin(14.0)
            bf.setRightMargin(14.0)
        else:
            bf.setNonBreakableLines(False)
            bf.clearProperty(QTextFormat.Property.BlockCodeFence)
            bf.clearProperty(QTextFormat.Property.BlockCodeLanguage)
            bf.setLeftMargin(0.0)
            bf.setRightMargin(0.0)
        cur.setPosition(blk.position())
        cur.setBlockFormat(bf)

        if blk.length() > 1:
            cur.setPosition(blk.position())
            cur.setPosition(blk.position() + blk.length() - 1, QTextCursor.MoveMode.KeepAnchor)
            cf = QTextCharFormat()
            if converting_to_code:
                cf.setFontFamilies(mono_families)
                cf.setFontFixedPitch(True)
                cf.setFontPointSize(max(7.0, code_px * 0.75))
                cf.setForeground(QColor(tokens.text_primary))
            else:
                cf.setFontFixedPitch(False)
                cf.setBackground(QColor(Qt.GlobalColor.transparent))
            cur.mergeCharFormat(cf)

        if blk == end_blk:
            break
        blk = blk.next()
    cur.endEditBlock()


def toggle_inline_code_on_cursor(cursor: QTextCursor, tokens: ThemeTokens) -> None:
    """Toggle inline monospace code formatting on the current selection or word."""
    mono_family = _primary_mono_family(tokens)
    _code_bg, inline_bg, inline_fg, _border = code_surface_colors(tokens)
    if cursor.charFormat().fontFixedPitch():
        cf = QTextCharFormat()
        cf.setFontFixedPitch(False)
        cf.setBackground(QColor(Qt.GlobalColor.transparent))
        cf.setForeground(QColor(tokens.text_primary))
    else:
        cf = QTextCharFormat()
        cf.setFontFamilies([mono_family, "Consolas", "monospace"])
        cf.setFontFixedPitch(True)
        cf.setBackground(inline_bg)
        cf.setForeground(inline_fg)
    cursor.mergeCharFormat(cf)


class MarkdownRichBrowser(QTextBrowser):
    """Read-only QTextBrowser with styled code areas, animated GIFs, and inline video cards."""

    zoom_step_requested = Signal(int)

    def __init__(
        self,
        tokens: ThemeTokens = TWILIGHT_FORGE,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._tokens = tokens
        self._zoom_percent = 100
        self.verticalScrollBar().valueChanged.connect(self._on_scroll_or_layout)
        self.horizontalScrollBar().valueChanged.connect(self._on_scroll_or_layout)
        self.document().documentLayout().documentSizeChanged.connect(
            lambda _sz: self._reposition_videos()
        )

    def _on_scroll_or_layout(self, _value: int = 0) -> None:
        self._reposition_videos()
        self.viewport().update()

    def _reposition_videos(self) -> None:
        _get_video_controller(self).reposition()

    def embedded_video_cards(self) -> list[InlineVideoCard]:
        """Return currently mounted inline video player cards."""
        return _get_video_controller(self).cards()

    def cleanup_media(self) -> None:
        """Stop all live GIF animations and release any embedded video player sources."""
        _get_anim_controller(self).clear()
        _get_video_controller(self).clear()

    def set_tokens(self, tokens: ThemeTokens, *, zoom_percent: int | None = None) -> None:
        self._tokens = tokens
        if zoom_percent is not None:
            self._zoom_percent = zoom_percent
        style_markdown_document(self.document(), self._tokens, zoom_percent=self._zoom_percent)
        _get_video_controller(self).apply_theme(self._tokens)
        self._reposition_videos()
        self.viewport().update()

    def set_rich_markdown(
        self,
        md_text: str,
        tokens: ThemeTokens | None = None,
        *,
        zoom_percent: int | None = None,
        base_dir: Path | None = None,
        fetcher: Callable[[str, Callable[[QImage | None], None]], None] | None = None,
        media_fetcher: MediaFetcher | None = None,
    ) -> None:
        self.cleanup_media()
        if tokens is not None:
            self._tokens = tokens
        if zoom_percent is not None:
            self._zoom_percent = zoom_percent
        display_md, overrides, video_specs = preprocess_display_markdown(md_text)
        self.document().setMarkdown(
            display_md,
            QTextDocument.MarkdownFeature.MarkdownDialectGitHub,
        )
        style_markdown_document(self.document(), self._tokens, zoom_percent=self._zoom_percent)
        load_document_images(
            self,
            self._tokens,
            base_dir=base_dir,
            image_overrides=overrides,
            fetcher=fetcher,
        )
        mount_document_videos(
            self,
            self._tokens,
            base_dir=base_dir,
            video_tokens=video_specs,
            media_fetcher=media_fetcher,
        )
        self._reposition_videos()
        self.viewport().update()

    def resizeEvent(self, event: QResizeEvent) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._reposition_videos()

    def wheelEvent(self, event: QWheelEvent) -> None:  # noqa: N802
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            delta = event.angleDelta().y()
            if delta != 0:
                self.zoom_step_requested.emit(1 if delta > 0 else -1)
            event.accept()
            return
        super().wheelEvent(event)

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        paint_markdown_decorations(
            self.viewport(),
            self.document(),
            self._tokens,
            scroll_x=self.horizontalScrollBar().value(),
            scroll_y=self.verticalScrollBar().value(),
        )
        super().paintEvent(event)
