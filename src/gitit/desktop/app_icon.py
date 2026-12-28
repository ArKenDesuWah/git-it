"""Multi-resolution vector-rendered application icon for gitit Master Dev Manager."""

from __future__ import annotations

import struct
import tempfile
from collections.abc import Sequence
from pathlib import Path

from PySide6.QtCore import QBuffer, QIODevice, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap

_ICON_SIZES: tuple[int, ...] = (16, 20, 24, 32, 48, 64, 128, 256)
_ASSETS_DIR = Path(__file__).resolve().parent.parent / "assets"
_BUNDLED_ICO_PATH = _ASSETS_DIR / "gitit.ico"


def get_app_icon_ico_path() -> Path:
    """Return the path to the bundled multi-size `gitit.ico` asset."""
    return _BUNDLED_ICO_PATH


def render_app_icon_pixmap(size: int) -> QPixmap:
    """Render the geometric gitit Atelier brand mark at exact pixel resolution."""
    px = max(16, int(size))
    compact = px <= 24
    pixmap = QPixmap(px, px)
    pixmap.fill(Qt.GlobalColor.transparent)

    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    scale = px / 256.0
    painter.scale(scale, scale)

    # Rounded squircle dark-violet surface with warm amber-gold rim
    bg_grad = QLinearGradient(12, 12, 244, 244)
    bg_grad.setColorAt(0.0, QColor("#2B2440"))
    bg_grad.setColorAt(1.0, QColor("#161223"))
    painter.setBrush(bg_grad)
    if compact:
        rim_color = QColor("#F29A30")
        painter.setPen(QPen(rim_color, 14.0))
        painter.drawRoundedRect(QRectF(6, 6, 244, 244), 56, 56)
    else:
        rim_color = QColor("#F29A30")
        rim_color.setAlpha(224)
        painter.setPen(QPen(rim_color, 7.0))
        painter.drawRoundedRect(QRectF(14, 14, 228, 228), 54, 54)

        # Subtle inner arcane border (omitted at 16–24px to avoid sub-pixel muddiness)
        inner_rim = QColor("#575068")
        inner_rim.setAlpha(180)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(inner_rim, 3.0))
        painter.drawRoundedRect(QRectF(28, 28, 200, 200), 42, 42)

    stroke_w = 24.0 if compact else 20.0
    ring_w = 14.0 if compact else 12.0

    # Main Git trunk in warm amber gold
    trunk_pen = QPen(QColor("#F29A30"), stroke_w)
    trunk_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    painter.setPen(trunk_pen)
    painter.drawLine(QPointF(86, 76), QPointF(86, 180))

    # Feature branch curving into emerald "done" node
    branch_grad = QLinearGradient(86, 164, 170, 82)
    branch_grad.setColorAt(0.0, QColor("#F29A30"))
    branch_grad.setColorAt(0.65, QColor("#F8B04A"))
    branch_grad.setColorAt(1.0, QColor("#4CC38A"))
    branch_pen = QPen(branch_grad, stroke_w)
    branch_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    painter.setPen(branch_pen)
    branch_path = QPainterPath(QPointF(86, 164))
    branch_path.cubicTo(QPointF(86, 124), QPointF(170, 132), QPointF(170, 86))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawPath(branch_path)

    # Top trunk hollow node (starry cyan)
    painter.setBrush(QColor("#161223"))
    painter.setPen(QPen(QColor("#7CC5F8"), ring_w))
    painter.drawEllipse(QPointF(86, 74), 22, 22)

    # Bottom root solid emerald node
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor("#4CC38A"))
    painter.drawEllipse(QPointF(86, 182), 22, 22)

    # Top-right emerald "get it done" node (+ dark-ink checkmark at >= 32px)
    painter.setBrush(QColor("#4CC38A"))
    painter.drawEllipse(QPointF(170, 82), 25, 25)

    if not compact:
        check_pen = QPen(QColor("#16111D"), 9.0)
        check_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        check_pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(check_pen)
        check_path = QPainterPath(QPointF(158, 82))
        check_path.lineTo(QPointF(167, 91))
        check_path.lineTo(QPointF(183, 73))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(check_path)

    painter.end()
    return pixmap


def encode_multi_size_ico(sizes: Sequence[int] = _ICON_SIZES) -> bytes:
    """Encode a PNG-compressed multi-resolution Windows `.ico` file in memory."""
    png_blobs: list[tuple[int, bytes]] = []
    for size in sizes:
        px = max(16, int(size))
        pixmap = render_app_icon_pixmap(px)
        buf = QBuffer()
        buf.open(QIODevice.OpenModeFlag.WriteOnly)
        pixmap.save(buf, "PNG")
        blob = bytes(buf.data())
        buf.close()
        png_blobs.append((px, blob))

    header = struct.pack("<HHH", 0, 1, len(png_blobs))
    offset = 6 + 16 * len(png_blobs)
    entries: list[bytes] = []
    for px, blob in png_blobs:
        w_byte = 0 if px >= 256 else px
        h_byte = 0 if px >= 256 else px
        entries.append(struct.pack("<BBBBHHII", w_byte, h_byte, 0, 0, 1, 32, len(blob), offset))
        offset += len(blob)

    return header + b"".join(entries) + b"".join(blob for _, blob in png_blobs)


def ensure_app_icon_ico_file() -> Path:
    """Return the bundled `gitit.ico` path, or write a temp fallback if missing."""
    if _BUNDLED_ICO_PATH.is_file():
        return _BUNDLED_ICO_PATH
    fallback = Path(tempfile.gettempdir()) / "gitit-dev-manager.ico"
    fallback.write_bytes(encode_multi_size_ico())
    return fallback


def build_app_icon() -> QIcon:
    """Return a crisp multi-size QIcon for taskbar, Alt+Tab, and merged title bar."""
    icon = QIcon()
    for size in _ICON_SIZES:
        icon.addPixmap(render_app_icon_pixmap(size))
    return icon
