"""Multi-resolution vector-rendered application icon for gitit Master Dev Manager."""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap

_ICON_SIZES: tuple[int, ...] = (16, 20, 24, 32, 48, 64, 128, 256)


def render_app_icon_pixmap(size: int) -> QPixmap:
    """Render the geometric gitit Dev Manager brand mark at exact pixel resolution."""
    px = max(16, int(size))
    pixmap = QPixmap(px, px)
    pixmap.fill(Qt.GlobalColor.transparent)

    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    scale = px / 256.0
    painter.scale(scale, scale)

    # Rounded squircle dark-navy surface with luminous blue rim
    bg_grad = QLinearGradient(12, 12, 244, 244)
    bg_grad.setColorAt(0.0, QColor("#1E2942"))
    bg_grad.setColorAt(1.0, QColor("#111827"))
    painter.setBrush(bg_grad)
    rim_color = QColor("#3B82F6")
    rim_color.setAlpha(135)
    painter.setPen(QPen(rim_color, 7.0))
    painter.drawRoundedRect(QRectF(14, 14, 228, 228), 54, 54)

    # Main Git trunk
    trunk_pen = QPen(QColor("#58A6FF"), 20.0)
    trunk_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    painter.setPen(trunk_pen)
    painter.drawLine(QPointF(86, 76), QPointF(86, 180))

    # Feature branch curving into emerald "done" node
    branch_grad = QLinearGradient(86, 164, 170, 82)
    branch_grad.setColorAt(0.0, QColor("#3B82F6"))
    branch_grad.setColorAt(0.65, QColor("#58A6FF"))
    branch_grad.setColorAt(1.0, QColor("#3FB950"))
    branch_pen = QPen(branch_grad, 20.0)
    branch_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    painter.setPen(branch_pen)
    branch_path = QPainterPath(QPointF(86, 164))
    branch_path.cubicTo(QPointF(86, 124), QPointF(170, 132), QPointF(170, 86))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawPath(branch_path)

    # Top trunk hollow node
    painter.setBrush(QColor("#111827"))
    painter.setPen(QPen(QColor("#58A6FF"), 12.0))
    painter.drawEllipse(QPointF(86, 74), 22, 22)

    # Bottom root solid blue node
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor("#58A6FF"))
    painter.drawEllipse(QPointF(86, 182), 22, 22)

    # Top-right emerald "get it done" node + crisp checkmark
    painter.setBrush(QColor("#3FB950"))
    painter.drawEllipse(QPointF(170, 82), 25, 25)

    check_pen = QPen(QColor("#0F172A"), 9.0)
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


def build_app_icon() -> QIcon:
    """Return a crisp multi-size QIcon for taskbar, Alt+Tab, and merged title bar."""
    icon = QIcon()
    for size in _ICON_SIZES:
        icon.addPixmap(render_app_icon_pixmap(size))
    return icon
