"""Qt pixmap renderer for real project icons and stack-differentiated RPG fallback crests."""

from __future__ import annotations

import math
from collections import OrderedDict
from collections.abc import Sequence
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QIcon,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QPolygonF,
)
from PySide6.QtSvg import QSvgRenderer

from gitit.project_icons import CrestSpec, ProjectIconResolution, StackCrestStyle
from gitit.theme import ThemeTokens

_MAX_CACHE_ENTRIES = 256
_PIXMAP_CACHE: OrderedDict[tuple[object, ...], QPixmap] = OrderedDict()


def clear_icon_cache() -> None:
    """Clear cached rendered project icon pixmaps."""
    _PIXMAP_CACHE.clear()


def _cache_put(key: tuple[object, ...], pixmap: QPixmap) -> QPixmap:
    _PIXMAP_CACHE[key] = pixmap
    _PIXMAP_CACHE.move_to_end(key)
    while len(_PIXMAP_CACHE) > _MAX_CACHE_ENTRIES:
        _PIXMAP_CACHE.popitem(last=False)
    return pixmap


def _draw_four_point_star(
    painter: QPainter,
    cx: float,
    cy: float,
    outer_r: float,
    inner_r: float,
    color: QColor,
) -> None:
    pts: list[QPointF] = []
    for i in range(8):
        angle = math.radians(i * 45 - 90)
        r = outer_r if i % 2 == 0 else inner_r
        pts.append(QPointF(cx + math.cos(angle) * r, cy + math.sin(angle) * r))
    painter.save()
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(color)
    painter.drawPolygon(QPolygonF(pts))
    painter.restore()


def _draw_python_frame_and_glyph(painter: QPainter, crest: CrestSpec) -> None:
    """Arcane rotated diamond frame + terminal `>_` dual-node glyph."""
    frame = QPolygonF(
        [
            QPointF(50, 9),
            QPointF(91, 50),
            QPointF(50, 91),
            QPointF(9, 50),
        ]
    )
    frame_pen = QPen(QColor(crest.rim_color), 2.2)
    frame_pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.setPen(frame_pen)
    painter.drawPolygon(frame)

    # Top `>_` serpent-terminal glyph
    chevron_pen = QPen(QColor(crest.accent_color), 3.0)
    chevron_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    chevron_pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    painter.setPen(chevron_pen)
    chevron = QPainterPath(QPointF(38, 22))
    chevron.lineTo(QPointF(46, 28))
    chevron.lineTo(QPointF(38, 34))
    painter.drawPath(chevron)

    bar_pen = QPen(QColor(crest.rim_color), 3.0)
    bar_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    painter.setPen(bar_pen)
    painter.drawLine(QPointF(50, 34), QPointF(62, 34))


def _draw_web_frame_and_glyph(painter: QPainter, crest: CrestSpec) -> None:
    """Hexagonal crystal frame + `< >` prism brackets & orbit accent."""
    pts: list[QPointF] = []
    for i in range(6):
        angle = math.radians(i * 60 - 90)
        pts.append(QPointF(50 + math.cos(angle) * 41, 50 + math.sin(angle) * 41))
    hex_pen = QPen(QColor(crest.rim_color), 2.2)
    hex_pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.setPen(hex_pen)
    painter.drawPolygon(QPolygonF(pts))

    # Top `< >` code prism glyph
    glyph_pen = QPen(QColor(crest.accent_color), 2.8)
    glyph_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    glyph_pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    painter.setPen(glyph_pen)
    left_br = QPainterPath(QPointF(42, 22))
    left_br.lineTo(QPointF(34, 29))
    left_br.lineTo(QPointF(42, 36))
    painter.drawPath(left_br)

    right_br = QPainterPath(QPointF(58, 22))
    right_br.lineTo(QPointF(66, 29))
    right_br.lineTo(QPointF(58, 36))
    painter.drawPath(right_br)

    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(crest.rim_color))
    painter.drawEllipse(QPointF(50, 29), 3.2, 3.2)


def _draw_extension_frame_and_glyph(painter: QPainter, crest: CrestSpec) -> None:
    """Chamfered octagonal shield frame + puzzle-tab & spark glyph."""
    oct_pts = QPolygonF(
        [
            QPointF(30, 10),
            QPointF(70, 10),
            QPointF(90, 30),
            QPointF(90, 70),
            QPointF(70, 90),
            QPointF(30, 90),
            QPointF(10, 70),
            QPointF(10, 30),
        ]
    )
    frame_pen = QPen(QColor(crest.rim_color), 2.2)
    frame_pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.setPen(frame_pen)
    painter.drawPolygon(oct_pts)

    # Mini puzzle tile at top
    tile_pen = QPen(QColor(crest.rim_color), 2.2)
    painter.setPen(tile_pen)
    painter.setBrush(QColor(crest.rim_color).lighter(115))
    painter.setOpacity(0.28)
    painter.drawRoundedRect(QRectF(40, 21, 20, 15), 3.5, 3.5)
    painter.setOpacity(1.0)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawRoundedRect(QRectF(40, 21, 20, 15), 3.5, 3.5)
    # Puzzle knob
    painter.setBrush(QColor(crest.accent_color))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.drawEllipse(QPointF(50, 20), 4.0, 4.0)
    _draw_four_point_star(painter, 65, 22, 4.5, 1.8, QColor(crest.accent_color))


def _draw_systems_frame_and_glyph(painter: QPainter, crest: CrestSpec) -> None:
    """8-notched forged bastion ring + forge anvil chevron glyph."""
    pts: list[QPointF] = []
    for i in range(16):
        angle = math.radians(i * 22.5 - 90)
        r = 41.0 if i % 2 == 0 else 35.0
        pts.append(QPointF(50 + math.cos(angle) * r, 50 + math.sin(angle) * r))
    ring_pen = QPen(QColor(crest.rim_color), 2.2)
    ring_pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.setPen(ring_pen)
    painter.drawPolygon(QPolygonF(pts))

    # Top forged bolt chevron
    bolt = QPolygonF(
        [
            QPointF(53, 18),
            QPointF(42, 31),
            QPointF(50, 31),
            QPointF(47, 40),
            QPointF(59, 27),
            QPointF(51, 27),
        ]
    )
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(crest.accent_color))
    painter.drawPolygon(bolt)


def _draw_generic_frame_and_glyph(painter: QPainter, crest: CrestSpec) -> None:
    """Double-line sanctum crest + 4-point star emblem."""
    inner_pen = QPen(QColor("#575068"), 2.0)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.setPen(inner_pen)
    painter.drawRoundedRect(QRectF(12, 12, 76, 76), 16, 16)
    _draw_four_point_star(painter, 50, 27, 9.5, 3.6, QColor(crest.rim_color))


def render_crest_pixmap(
    crest: CrestSpec,
    size: int,
    *,
    pinned: bool = False,
) -> QPixmap:
    """Render a crisp stack-differentiated RPG geometric fallback emblem."""
    px = max(24, int(size))
    pixmap = QPixmap(px, px)
    pixmap.fill(Qt.GlobalColor.transparent)

    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
    painter.scale(px / 100.0, px / 100.0)

    # Outer squircle background gradient
    grad = QLinearGradient(4, 4, 96, 96)
    grad.setColorAt(0.0, QColor(crest.bg_start))
    grad.setColorAt(1.0, QColor(crest.bg_end))
    painter.setBrush(grad)
    outer_rim = QColor("#F29A30" if pinned else crest.rim_color)
    outer_rim.setAlpha(220 if pinned else 155)
    painter.setPen(QPen(outer_rim, 3.0 if pinned else 2.4))
    painter.drawRoundedRect(QRectF(2.5, 2.5, 95, 95), 24, 24)

    # Stack-specific geometric frame & vector glyph
    if crest.style == StackCrestStyle.PYTHON:
        _draw_python_frame_and_glyph(painter, crest)
    elif crest.style == StackCrestStyle.WEB:
        _draw_web_frame_and_glyph(painter, crest)
    elif crest.style == StackCrestStyle.EXTENSION:
        _draw_extension_frame_and_glyph(painter, crest)
    elif crest.style == StackCrestStyle.SYSTEMS:
        _draw_systems_frame_and_glyph(painter, crest)
    else:
        _draw_generic_frame_and_glyph(painter, crest)

    # Bold centered monogram below the stack glyph
    font = QFont("Segoe UI")
    font.setPixelSize(28)
    font.setBold(True)
    font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 1.0)
    painter.setFont(font)
    painter.setPen(QColor("#F2EEF9"))
    painter.drawText(
        QRectF(10, 46, 80, 34),
        Qt.AlignmentFlag.AlignCenter,
        crest.monogram,
    )

    # Subtle bottom amber star dot anchor
    _draw_four_point_star(painter, 50, 84, 3.6, 1.4, QColor("#F29A30"))

    painter.end()
    return pixmap


def _render_file_icon_pixmap(
    icon_path: Path,
    size: int,
    *,
    pinned: bool,
    tokens: ThemeTokens | None,
) -> QPixmap | None:
    px = max(24, int(size))
    pixmap = QPixmap(px, px)
    pixmap.fill(Qt.GlobalColor.transparent)

    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

    radius = px * 0.24
    bg_hex = tokens.bg_surface if tokens is not None else "#1B1727"
    border_hex = (
        "#F29A30" if pinned else (tokens.border_strong if tokens is not None else "#575068")
    )

    # Clip rounded squircle container
    outer_rect = QRectF(1.0, 1.0, px - 2.0, px - 2.0)
    clip_path = QPainterPath()
    clip_path.addRoundedRect(outer_rect, radius, radius)
    painter.setBrush(QColor(bg_hex))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.drawPath(clip_path)

    painter.save()
    painter.setClipPath(clip_path)

    rendered = False
    suffix = icon_path.suffix.lower()
    if suffix == ".svg":
        renderer = QSvgRenderer(str(icon_path))
        if renderer.isValid():
            default_sz = renderer.defaultSize()
            if default_sz.isValid() and default_sz.width() > 0 and default_sz.height() > 0:
                scaled = default_sz.scaled(px, px, Qt.AspectRatioMode.KeepAspectRatio)
                x = (px - scaled.width()) / 2.0
                y = (px - scaled.height()) / 2.0
                renderer.render(painter, QRectF(x, y, scaled.width(), scaled.height()))
            else:
                renderer.render(painter, QRectF(0, 0, px, px))
            rendered = True
    elif suffix == ".ico":
        ico = QIcon(str(icon_path))
        pm = ico.pixmap(px, px)
        if not pm.isNull():
            scaled_pm = pm.scaled(
                px,
                px,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            x = (px - scaled_pm.width()) / 2.0
            y = (px - scaled_pm.height()) / 2.0
            painter.drawPixmap(QPointF(x, y), scaled_pm)
            rendered = True
    else:
        pm = QPixmap(str(icon_path))
        if not pm.isNull():
            scaled_pm = pm.scaled(
                px,
                px,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            x = (px - scaled_pm.width()) / 2.0
            y = (px - scaled_pm.height()) / 2.0
            painter.drawPixmap(QPointF(x, y), scaled_pm)
            rendered = True

    painter.restore()
    if not rendered:
        painter.end()
        return None

    # Crisp rim drawn cleanly on top
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.setPen(QPen(QColor(border_hex), 2.0 if pinned else 1.3))
    painter.drawRoundedRect(outer_rect, radius, radius)
    painter.end()
    return pixmap


def render_project_icon_pixmap(
    resolution: ProjectIconResolution,
    size: int,
    *,
    pinned: bool = False,
    tokens: ThemeTokens | None = None,
) -> QPixmap:
    """Render a project's resolved icon file or stack-differentiated RPG crest with caching."""
    mtime_ns = 0
    path_key = ""
    if resolution.icon_path is not None:
        path_key = str(resolution.icon_path)
        try:
            mtime_ns = resolution.icon_path.stat().st_mtime_ns
        except OSError:
            mtime_ns = -1

    cache_key: tuple[object, ...] = (
        path_key,
        mtime_ns,
        resolution.crest,
        int(size),
        bool(pinned),
        tokens.id if tokens is not None else "",
    )
    cached = _PIXMAP_CACHE.get(cache_key)
    if cached is not None:
        _PIXMAP_CACHE.move_to_end(cache_key)
        return cached

    if resolution.icon_path is not None and mtime_ns >= 0:
        file_pm = _render_file_icon_pixmap(
            resolution.icon_path,
            size,
            pinned=pinned,
            tokens=tokens,
        )
        if file_pm is not None:
            return _cache_put(cache_key, file_pm)

    crest_pm = render_crest_pixmap(resolution.crest, size, pinned=pinned)
    return _cache_put(cache_key, crest_pm)


def render_folder_preview_pixmap(
    resolutions: Sequence[ProjectIconResolution],
    size: int = 56,
    *,
    pinned: bool = False,
    tokens: ThemeTokens | None = None,
) -> QPixmap:
    """Render an App-Dock folder squircle containing a 2x2 grid of member project icons."""
    px = max(24, int(size))
    pixmap = QPixmap(px, px)
    pixmap.fill(Qt.GlobalColor.transparent)

    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

    bg_hex = tokens.bg_input if tokens is not None else "#191625"
    border_hex = (
        (tokens.accent_primary if tokens is not None else "#F29A30")
        if pinned
        else (tokens.border_strong if tokens is not None else "#575068")
    )
    slot_hex = tokens.bg_elevated if tokens is not None else "#231F31"
    accent_hex = tokens.accent_primary if tokens is not None else "#F29A30"
    muted_hex = tokens.text_muted if tokens is not None else "#8A829D"

    radius = px * 0.23
    inset = 1.2
    outer_rect = QRectF(inset, inset, px - inset * 2, px - inset * 2)
    painter.setBrush(QColor(bg_hex))
    painter.setPen(QPen(QColor(border_hex), 2.0 if pinned else 1.3))
    painter.drawRoundedRect(outer_rect, radius, radius)

    shown = list(resolutions)[:4]
    if shown:
        pad = max(4, round(px * 0.10))
        gap = max(2, round(px * 0.06))
        cell = max(8, (px - pad * 2 - gap) // 2)
        origin_x = (px - (cell * 2 + gap)) / 2.0
        origin_y = (px - (cell * 2 + gap)) / 2.0
        for idx in range(4):
            row, col = divmod(idx, 2)
            cx = origin_x + col * (cell + gap)
            cy = origin_y + row * (cell + gap)
            if idx < len(shown):
                mini = render_project_icon_pixmap(shown[idx], cell, pinned=False, tokens=tokens)
                painter.drawPixmap(QPointF(cx, cy), mini)
            else:
                slot_rect = QRectF(cx, cy, cell, cell)
                slot_pen = QPen(QColor(muted_hex), 0.9)
                slot_pen.setStyle(Qt.PenStyle.DashLine)
                painter.setBrush(QColor(slot_hex))
                painter.setPen(slot_pen)
                painter.drawRoundedRect(slot_rect, max(3.0, cell * 0.24), max(3.0, cell * 0.24))
    else:
        # Clean geometric folder glyph for empty folders
        w = px * 0.54
        h = px * 0.36
        x = (px - w) / 2.0
        y = (px - h) / 2.0 + px * 0.04
        tab = QPainterPath(QPointF(x, y - px * 0.08))
        tab.lineTo(QPointF(x + w * 0.38, y - px * 0.08))
        tab.lineTo(QPointF(x + w * 0.48, y))
        tab.lineTo(QPointF(x + w, y))
        tab.lineTo(QPointF(x + w, y + h))
        tab.lineTo(QPointF(x, y + h))
        tab.closeSubpath()
        painter.setBrush(QColor(accent_hex))
        painter.setPen(QPen(QColor(border_hex), 1.0))
        painter.drawPath(tab)

    painter.end()
    return pixmap
