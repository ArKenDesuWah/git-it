"""Full-screen responsive Game Library Card Wall view with icons & drag-drop pins."""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence

from PySide6.QtCore import (
    QByteArray,
    QMimeData,
    QPoint,
    QPointF,
    QRect,
    QRectF,
    QSize,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QDrag,
    QDragEnterEvent,
    QDragLeaveEvent,
    QDragMoveEvent,
    QDropEvent,
    QEnterEvent,
    QFontMetrics,
    QLinearGradient,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPen,
    QPixmap,
    QResizeEvent,
)
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLayout,
    QLineEdit,
    QMenu,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStyle,
    QVBoxLayout,
    QWidget,
)

from gitit.desktop.flow_layout import FlowLayout
from gitit.desktop.portfolio_panel import _compute_reordered_keys, format_sync_freshness
from gitit.desktop.project_icon_renderer import (
    render_folder_preview_pixmap,
    render_project_icon_pixmap,
)
from gitit.git_ops import RepoSummary
from gitit.project_icons import IconSourceKind, ProjectIconResolution, resolve_project_icon
from gitit.routines_ops import AliveStatus, summarize_routine_counts
from gitit.theme import TWILIGHT_FORGE, ThemeTokens
from gitit.workspace import (
    DEFAULT_CATEGORY,
    CategoryDef,
    ProjectEntry,
    ProjectFolderDef,
    RoutineDef,
    make_folder_pin_token,
    suggest_folder_name,
)

_MIN_CARD_WIDTH = 265
_CARD_SPACING = 14
_MAX_COLUMNS = 6
_PINNED_GROUP_ID = "PINNED"
_CARD_DRAG_MIME = "application/x-gitit-wall-card"


def _encode_card_drag(
    *,
    kind: str,
    item_id: str,
    pinned_index: int | None = None,
    folder_index: int | None = None,
    batch_keys: Sequence[str] = (),
) -> QMimeData:
    mime = QMimeData()
    payload: dict[str, object] = {
        "kind": kind,
        "id": item_id,
        "pinned_index": pinned_index,
        "folder_index": folder_index,
    }
    if batch_keys:
        payload["batch_keys"] = list(batch_keys)
    mime.setData(_CARD_DRAG_MIME, QByteArray(json.dumps(payload).encode("utf-8")))
    return mime


def _draw_selection_overlay(
    widget: QWidget,
    tokens: ThemeTokens,
    selected: bool,
    *,
    top_offset: float = 8.0,
) -> None:
    if not selected:
        return
    painter = QPainter(widget)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    info_color = QColor(tokens.status_info)

    wash = QColor(info_color)
    wash.setAlpha(24 if tokens.mode == "dark" else 20)
    painter.setBrush(wash)
    pen = QPen(info_color, 2.0)
    painter.setPen(pen)
    painter.drawRoundedRect(
        QRectF(
            1.5,
            top_offset - 6.0 if top_offset > 12.0 else 1.5,
            max(8.0, widget.width() - 3.0),
            max(8.0, widget.height() - (top_offset - 4.5 if top_offset > 12.0 else 3.0)),
        ),
        tokens.radius_md,
        tokens.radius_md,
    )

    badge_r = 9.0
    cx = float(widget.width()) - 14.0
    cy = float(top_offset) + 6.0
    painter.setBrush(info_color)
    painter.setPen(QPen(QColor(tokens.bg_elevated), 1.4))
    painter.drawEllipse(QPointF(cx, cy), badge_r, badge_r)

    check_pen = QPen(QColor("#11131A" if tokens.mode == "dark" else "#FFFFFF"), 2.0)
    check_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    check_pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    painter.setPen(check_pen)
    check = QPainterPath(QPointF(cx - 4.0, cy + 0.2))
    check.lineTo(QPointF(cx - 1.2, cy + 3.1))
    check.lineTo(QPointF(cx + 4.2, cy - 2.8))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawPath(check)
    painter.end()


def _stamp_batch_drag_pixmap(base: QPixmap, count: int, tokens: ThemeTokens) -> QPixmap:
    if count <= 1 or base.isNull():
        return base
    out = QPixmap(base.size() + QSize(16, 12))
    out.fill(Qt.GlobalColor.transparent)
    painter = QPainter(out)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.drawPixmap(0, 6, base)
    badge = QRectF(out.width() - 26.0, 0.0, 24.0, 20.0)
    painter.setBrush(QColor(tokens.status_info))
    painter.setPen(QPen(QColor(tokens.bg_elevated), 1.4))
    painter.drawRoundedRect(badge, 10.0, 10.0)
    font = painter.font()
    font.setPointSize(9)
    font.setBold(True)
    painter.setFont(font)
    painter.setPen(QColor("#11131A" if tokens.mode == "dark" else "#FFFFFF"))
    painter.drawText(badge, Qt.AlignmentFlag.AlignCenter, str(count))
    painter.end()
    return out


class _MarqueeOverlay(QWidget):
    """Click-through rubber-band rectangle overlay painted inside `_WallCanvasWidget`."""

    def __init__(self, parent: QWidget, tokens: ThemeTokens) -> None:
        super().__init__(parent)
        self._tokens = tokens
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setVisible(False)

    def update_tokens(self, tokens: ThemeTokens) -> None:
        self._tokens = tokens
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        painter = QPainter(self)
        fill = QColor(self._tokens.status_info)
        fill.setAlpha(42)
        border = QColor(self._tokens.status_info)
        painter.setBrush(fill)
        painter.setPen(QPen(border, 1.5))
        painter.drawRect(
            QRectF(0.75, 0.75, max(0.0, self.width() - 1.5), max(0.0, self.height() - 1.5))
        )
        painter.end()


class _WallCanvasWidget(QWidget):
    """Card-wall canvas supporting Explorer-style rubber-band marquee selection."""

    empty_clicked = Signal(object)  # Qt.KeyboardModifiers
    empty_double_clicked = Signal()
    marquee_started = Signal(object)  # Qt.KeyboardModifiers
    marquee_updated = Signal(QRect, object)  # normalized rect in self coords, modifiers
    marquee_finished = Signal()

    def __init__(self, tokens: ThemeTokens, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("libraryWallHost")
        self._marquee = _MarqueeOverlay(self, tokens)
        self._origin: QPoint | None = None
        self._modifiers: Qt.KeyboardModifier = Qt.KeyboardModifier.NoModifier
        self._dragging = False
        self._armed_for_dclick = False

    def reset_interaction(self) -> None:
        """Clear pending press/marquee/double-click state (e.g. after view transitions)."""
        self._origin = None
        self._dragging = False
        self._armed_for_dclick = False
        self._marquee.hide()

    def update_tokens(self, tokens: ThemeTokens) -> None:
        self._marquee.update_tokens(tokens)

    def is_marquee_active(self) -> bool:
        return self._dragging

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._origin = event.position().toPoint()
            self._modifiers = event.modifiers()
            self._dragging = False
            self._armed_for_dclick = True
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._origin = None
            self._dragging = False
            self._marquee.hide()
            if self._armed_for_dclick:
                self._armed_for_dclick = False
                self.empty_double_clicked.emit()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if self._origin is not None and (event.buttons() & Qt.MouseButton.LeftButton):
            current = event.position().toPoint()
            if not self._dragging:
                if (current - self._origin).manhattanLength() < QApplication.startDragDistance():
                    return
                self._dragging = True
                self.marquee_started.emit(self._modifiers)
            rect = QRect(self._origin, current).normalized()
            self._marquee.setGeometry(rect)
            if not self._marquee.isVisible():
                self._marquee.show()
            self._marquee.raise_()
            self.marquee_updated.emit(rect, self._modifiers)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self._origin is not None:
            was_dragging = self._dragging
            mods = self._modifiers
            self._origin = None
            self._dragging = False
            self._marquee.hide()
            if was_dragging:
                self.marquee_finished.emit()
            else:
                self.empty_clicked.emit(mods)
            event.accept()
            return
        super().mouseReleaseEvent(event)


class _SelectionActionBar(QFrame):
    """Floating bottom-center batch toolbar visible when >= 2 wall items are selected."""

    create_folder_clicked = Signal()
    move_to_folder_clicked = Signal(object)  # folder_id | None
    pin_clicked = Signal(bool)
    category_clicked = Signal(str)
    sync_clicked = Signal()
    add_to_routine_clicked = Signal(object, str)  # routine_id | None, "open" | "sync"
    clear_clicked = Signal()

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("selectionActionBar")
        self.setVisible(False)
        self._folders: list[ProjectFolderDef] = []
        self._categories: list[CategoryDef] = []
        self._routines: list[RoutineDef] = []
        self._has_grouped_project = False

        row = QHBoxLayout(self)
        row.setContentsMargins(14, 8, 10, 8)
        row.setSpacing(8)

        self._count_lbl = QLabel("已選 0 項")
        row.addWidget(self._count_lbl)

        self._create_folder_btn = QPushButton("📁 建資料夾")
        self._create_folder_btn.setProperty("variant", "primary")
        self._create_folder_btn.clicked.connect(self.create_folder_clicked.emit)
        row.addWidget(self._create_folder_btn)

        self._move_btn = QPushButton("📂 移入 ▾")
        self._move_menu = QMenu(self._move_btn)
        self._move_btn.setMenu(self._move_menu)
        row.addWidget(self._move_btn)

        pin_btn = QPushButton("★ 釘選")
        pin_btn.clicked.connect(lambda: self.pin_clicked.emit(True))
        row.addWidget(pin_btn)

        unpin_btn = QPushButton("☆ 取消")
        unpin_btn.clicked.connect(lambda: self.pin_clicked.emit(False))
        row.addWidget(unpin_btn)

        self._cat_btn = QPushButton("分類 ▾")
        self._cat_menu = QMenu(self._cat_btn)
        self._cat_btn.setMenu(self._cat_menu)
        row.addWidget(self._cat_btn)

        self._sync_btn = QPushButton("↻ 同步")
        self._sync_btn.clicked.connect(self.sync_clicked.emit)
        row.addWidget(self._sync_btn)

        self._routine_btn = QPushButton("⚡ Routine ▾")
        self._routine_menu = QMenu(self._routine_btn)
        self._routine_btn.setMenu(self._routine_menu)
        row.addWidget(self._routine_btn)

        clear_btn = QPushButton("✕")
        clear_btn.setObjectName("toastCloseBtn")
        clear_btn.setToolTip("取消選取 (Esc)")
        clear_btn.clicked.connect(self.clear_clicked.emit)
        row.addWidget(clear_btn)

    def update_state(
        self,
        *,
        total_count: int,
        project_count: int,
        has_grouped_project: bool,
        folders: Sequence[ProjectFolderDef],
        categories: Sequence[CategoryDef],
        routines: Sequence[RoutineDef] = (),
    ) -> None:
        self._folders = list(folders)
        self._categories = list(categories)
        self._routines = list(routines)
        self._has_grouped_project = has_grouped_project
        self._count_lbl.setText(f"已選 {total_count} 項")

        has_projects = project_count > 0
        self._create_folder_btn.setEnabled(has_projects)
        self._move_btn.setEnabled(has_projects)
        self._cat_btn.setEnabled(has_projects)
        self._sync_btn.setEnabled(has_projects)
        self._routine_btn.setEnabled(has_projects)

        self._move_menu.clear()
        for folder in self._folders:
            self._move_menu.addAction(
                folder.name,
                lambda _c=False, fid=folder.id: self.move_to_folder_clicked.emit(fid),
            )
        if self._has_grouped_project:
            if self._folders:
                self._move_menu.addSeparator()
            self._move_menu.addAction(
                "↩ 移出資料夾",
                lambda: self.move_to_folder_clicked.emit(None),
            )
        if not self._move_menu.actions():
            empty_act = self._move_menu.addAction("（尚無資料夾）")
            empty_act.setEnabled(False)

        self._cat_menu.clear()
        for cat in self._categories:
            self._cat_menu.addAction(
                cat.label,
                lambda _c=False, lbl=cat.label: self.category_clicked.emit(lbl),
            )

        self._routine_menu.clear()
        for r in self._routines:
            r_sub = self._routine_menu.addMenu(f"⚡ {r.name}")
            r_sub.addAction(
                "加入 Open 開啟（並開啟編輯器）",
                lambda _c=False, rid=r.id: self.add_to_routine_clicked.emit(rid, "open"),
            )
            r_sub.addAction(
                "加入 Sync && Pull",
                lambda _c=False, rid=r.id: self.add_to_routine_clicked.emit(rid, "sync"),
            )
        if self._routines:
            self._routine_menu.addSeparator()
        self._routine_menu.addAction(
            "＋ 用選取項目建立新 Routine (Open)…",
            lambda: self.add_to_routine_clicked.emit(None, "open"),
        )
        self._routine_menu.addAction(
            "＋ 用選取項目建立新 Routine (Sync)…",
            lambda: self.add_to_routine_clicked.emit(None, "sync"),
        )

        should_show = total_count >= 2
        self.setVisible(should_show)
        if should_show:
            self.reposition()
            self.raise_()

    def reposition(self) -> None:
        parent = self.parentWidget()
        if parent is None:
            return
        self.adjustSize()
        w = self.sizeHint().width()
        h = self.sizeHint().height()
        x = max(12, (parent.width() - w) // 2)
        y = max(12, parent.height() - h - 38)
        self.move(x, y)


def _decode_card_drag(mime: QMimeData) -> dict[str, object] | None:
    if not mime.hasFormat(_CARD_DRAG_MIME):
        return None
    try:
        parsed = json.loads(bytes(mime.data(_CARD_DRAG_MIME)).decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(parsed, dict):
        return None
    kind = parsed.get("kind")
    item_id = parsed.get("id")
    if kind not in ("project", "folder") or not isinstance(item_id, str) or not item_id:
        return None
    return parsed


def _dispose_layout_items(layout: QLayout) -> None:
    """Recursively detach, hide, and schedule deletion for every widget/layout inside `layout`."""
    while layout.count():
        item = layout.takeAt(0)
        if item is None:
            continue
        widget = item.widget()
        if widget is not None:
            widget.hide()
            widget.setParent(None)
            widget.deleteLater()
            continue
        sub_layout = item.layout()
        if sub_layout is not None:
            _dispose_layout_items(sub_layout)
            sub_layout.deleteLater()


def _draw_drop_indicator(
    widget: QWidget,
    tokens: ThemeTokens,
    drop_side: str | None,
) -> None:
    if drop_side is None:
        return
    painter = QPainter(widget)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    if drop_side == "center":
        tint = QColor(tokens.accent_primary)
        tint.setAlpha(28)
        painter.setBrush(tint)
        painter.setPen(QColor(tokens.accent_primary))
        pen = painter.pen()
        pen.setWidthF(2.2)
        painter.setPen(pen)
        painter.drawRoundedRect(
            QRectF(2.0, 2.0, max(8.0, widget.width() - 4.0), max(8.0, widget.height() - 4.0)),
            tokens.radius_md,
            tokens.radius_md,
        )
    else:
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(tokens.status_info))
        x = 1 if drop_side == "left" else max(1, widget.width() - 4)
        painter.drawRoundedRect(x, 10, 3, max(12, widget.height() - 20), 1.5, 1.5)
    painter.end()


def compute_card_columns(
    available_width: int,
    *,
    min_card_width: int = _MIN_CARD_WIDTH,
    spacing: int = _CARD_SPACING,
    max_columns: int = _MAX_COLUMNS,
) -> int:
    """Compute how many game cards fit cleanly inside `available_width` without overflow."""
    if available_width <= 0:
        return 4
    cols = (available_width + spacing) // (min_card_width + spacing)
    return max(1, min(max_columns, cols))


class _ElidedLabel(QLabel):
    """Single-line label that elides with ellipsis instead of forcing parent column overflow."""

    def __init__(self, text: str = "", parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self._full_text = text
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setWordWrap(False)

    def fullText(self) -> str:  # noqa: N802
        return self._full_text

    def setText(self, text: str) -> None:  # noqa: N802
        self._full_text = text
        super().setText(text)
        self.update()

    def sizeHint(self) -> QSize:  # noqa: N802
        fm = QFontMetrics(self.font())
        return QSize(min(180, fm.horizontalAdvance(self._full_text)), fm.height() + 2)

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        fm = QFontMetrics(self.font())
        return QSize(0, fm.height() + 2)

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        painter = QPainter(self)
        fm = QFontMetrics(self.font())
        elided = fm.elidedText(self._full_text, Qt.TextElideMode.ElideRight, max(0, self.width()))
        painter.setPen(self.palette().color(self.foregroundRole()))
        painter.setFont(self.font())
        painter.drawText(
            self.rect(),
            int(self.alignment()) | int(Qt.AlignmentFlag.AlignVCenter),
            elided,
        )
        painter.end()


class _ProjectGameCard(QFrame):
    """Single clickable game-launcher card displaying icon/crest, status, and remote badge."""

    selection_pressed = Signal(str, object)  # project_key, Qt.KeyboardModifiers
    selection_released = Signal(str, object)  # project_key, Qt.KeyboardModifiers
    activated = Signal(str)  # project_key (double-click)
    pin_toggled = Signal(str, bool)
    context_menu_requested = Signal(str, QPoint)
    pinned_drop_requested = Signal(int, int)
    folder_member_drop_requested = Signal(int, int)
    merge_projects_requested = Signal(str, str)  # target_key, dragged_key
    merge_batch_requested = Signal(str, list)  # target_key, batch_project_keys

    def __init__(
        self,
        entry: ProjectEntry,
        summary: RepoSummary | None,
        tokens: ThemeTokens,
        *,
        custom_icon: str | None = None,
        icon_resolution: ProjectIconResolution | None = None,
        alive_status: AliveStatus | None = None,
        syncing: bool = False,
        selected: bool = False,
        pinned_index: int | None = None,
        folder_index: int | None = None,
        folder_name: str | None = None,
        drag_keys_provider: Callable[[str], list[str]] | None = None,
        is_selected_provider: Callable[[str], bool] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.entry = entry
        self.summary = summary
        self.custom_icon = custom_icon
        self.alive_status = alive_status
        self.pinned_index = pinned_index
        self.folder_index = folder_index
        self.folder_name = folder_name
        self._drag_keys_provider = drag_keys_provider
        self._is_selected_provider = is_selected_provider
        self._tokens = tokens
        self._syncing = syncing
        self._selected = selected
        self._multi_selected = False
        self._press_pos: QPoint | None = None
        self._press_handled = False
        self._press_modifiers: Qt.KeyboardModifier = Qt.KeyboardModifier.NoModifier
        self._drop_side: str | None = None

        self.setObjectName("gameCard")
        self.setProperty("pinned", "true" if entry.pinned else "false")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumWidth(200)
        self.setMinimumHeight(168)
        self.setMaximumHeight(186)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setAcceptDrops(True)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 12)
        layout.setSpacing(10)

        # Top row: 56x56 Project Icon + stack/crest badges + elided name + pin star
        top_row = QHBoxLayout()
        top_row.setSpacing(12)

        self._icon_label = QLabel()
        self._icon_label.setFixedSize(56, 56)
        self._icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._icon_res = (
            icon_resolution
            if icon_resolution is not None
            else resolve_project_icon(
                entry.path,
                entry.stack_tags,
                custom_icon=custom_icon,
            )
        )
        self._icon_label.setPixmap(
            render_project_icon_pixmap(
                self._icon_res,
                56,
                pinned=entry.pinned,
                tokens=tokens,
            )
        )
        top_row.addWidget(self._icon_label)

        title_col = QVBoxLayout()
        title_col.setSpacing(4)
        badge_row = QHBoxLayout()
        badge_row.setSpacing(6)
        if entry.stack_tags:
            stack_lbl = QLabel(entry.stack_tags[0])
            stack_lbl.setObjectName("badgeStack")
            badge_row.addWidget(stack_lbl)
        if self._icon_res.kind == IconSourceKind.CREST:
            crest_lbl = QLabel("Crest")
            crest_lbl.setObjectName("badgeCrest")
            crest_lbl.setToolTip(f"無圖示檔，自動產生 {self._icon_res.source_label}")
            badge_row.addWidget(crest_lbl)
        self._running_badge = QLabel("● Running")
        self._running_badge.setObjectName("badgeClean")
        self._running_badge.setVisible(bool(alive_status and alive_status.alive))
        if alive_status and alive_status.alive:
            self._running_badge.setToolTip(
                f"執行中（{alive_status.matched_by}, PID {alive_status.pid}）"
            )
        badge_row.addWidget(self._running_badge)
        badge_row.addStretch(1)

        self._name_label = _ElidedLabel(entry.name)
        name_font = self._name_label.font()
        name_font.setPointSize(12)
        name_font.setBold(True)
        self._name_label.setFont(name_font)
        self._name_label.setToolTip(entry.name)
        title_col.addLayout(badge_row)
        title_col.addWidget(self._name_label)
        top_row.addLayout(title_col, 1)

        self._pin_btn = QPushButton("★" if entry.pinned else "☆")
        self._pin_btn.setProperty("variant", "link")
        self._pin_btn.setFixedSize(28, 28)
        self._pin_btn.setToolTip("取消釘選" if entry.pinned else "釘選至 PINNED FAVORITES")
        self._pin_btn.setStyleSheet(
            f"color: {tokens.accent_primary if entry.pinned else tokens.text_muted}; "
            "font-size: 15px; padding: 0px;"
        )
        self._pin_btn.clicked.connect(
            lambda _checked=False, k=entry.key, cur=entry.pinned: self.pin_toggled.emit(k, not cur)
        )
        top_row.addWidget(self._pin_btn, 0, Qt.AlignmentFlag.AlignTop)
        layout.addLayout(top_row)

        # Middle row: Branch + semantic status + right-aligned Remote/Local badge
        mid_row = QHBoxLayout()
        mid_row.setSpacing(6)
        self._status_label = QLabel()
        self._status_label.setObjectName("monoText")
        self._status_label.setMinimumWidth(0)
        self._status_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._remote_badge = QLabel()
        self._remote_badge.setVisible(False)
        mid_row.addWidget(self._status_label, 1)
        mid_row.addWidget(self._remote_badge)
        layout.addLayout(mid_row)

        layout.addStretch(1)

        # Subtle divider + footer
        divider = QFrame()
        divider.setFixedHeight(1)
        divider.setStyleSheet(f"background-color: {tokens.border_subtle}; border: none;")
        layout.addWidget(divider)

        foot_row = QHBoxLayout()
        footer_text = f"📁 {folder_name}" if folder_name else entry.category
        cat_label = _ElidedLabel(footer_text)
        cat_label.setObjectName("mutedText")
        enter_label = QLabel("進入舞台 →")
        enter_label.setStyleSheet(
            f"color: {tokens.accent_primary}; font-size: 11px; font-weight: 700;"
        )
        foot_row.addWidget(cat_label, 1)
        foot_row.addWidget(enter_label)
        layout.addLayout(foot_row)

        self.update_status(summary, syncing=syncing)
        self._apply_tooltip()

    def _apply_tooltip(self) -> None:
        lines = [
            f"{self.entry.name} ({self.entry.category})",
            str(self.entry.path),
            f"Icon: {self._icon_res.source_label}",
        ]
        if self.summary is None:
            lines.append("Git 狀態：尚未同步（點擊進入專案或右鍵單獨同步）")
        elif not self.summary.is_repo:
            lines.append("Git 狀態：非 Git 倉庫")
        elif self.summary.has_remote:
            lines.append(f"遠端狀態：☁ Remote — {self.summary.upstream or 'origin'}")
        else:
            lines.append("遠端狀態：◌ Local only — 尚未 Publish")
        if self.alive_status and self.alive_status.alive:
            lines.append(
                f"執行狀態：● Running ({self.alive_status.matched_by}, PID {self.alive_status.pid})"
            )
        if self.pinned_index is not None:
            lines.append("提示：可直接拖曳釘選卡片調整順序")
        self.setToolTip("\n".join(lines))

    def set_alive_status(self, status: AliveStatus | None) -> None:
        """Update the emerald Running pill on this card without rebuilding."""
        self.alive_status = status
        is_alive = bool(status and status.alive)
        self._running_badge.setVisible(is_alive)
        if is_alive and status is not None:
            self._running_badge.setToolTip(f"執行中（{status.matched_by}, PID {status.pid}）")
        self._apply_tooltip()

    def update_status(self, summary: RepoSummary | None, *, syncing: bool = False) -> None:
        self.summary = summary
        self._syncing = syncing
        t = self._tokens

        if syncing and summary is None:
            self._status_label.setText("syncing…")
            self._status_label.setStyleSheet(f"color: {t.text_muted};")
            self._remote_badge.setVisible(False)
        elif summary is None:
            self._status_label.setText("○ 未同步")
            self._status_label.setStyleSheet(f"color: {t.text_muted};")
            self._remote_badge.setVisible(False)
        elif not summary.is_repo:
            self._status_label.setText("○ Non-Git")
            self._status_label.setStyleSheet(f"color: {t.text_muted};")
            self._remote_badge.setVisible(False)
        else:
            branch = summary.branch or ("(0 commits)" if not summary.has_commits else "detached")
            if summary.changed_count > 0:
                status_html = (
                    f"<span style='color:{t.text_secondary};'>⎇ {branch}</span>"
                    f"<span style='color:{t.text_muted};'> · </span>"
                    f"<span style='color:{t.status_warning}; font-weight:700;'>"
                    f"● {summary.changed_count} changed</span>"
                )
            else:
                status_html = (
                    f"<span style='color:{t.text_secondary};'>⎇ {branch}</span>"
                    f"<span style='color:{t.text_muted};'> · </span>"
                    f"<span style='color:{t.status_success}; font-weight:600;'>● clean</span>"
                )
            if summary.ahead > 0:
                status_html += (
                    f" <span style='color:{t.status_info}; font-weight:700;'>"
                    f"↑{summary.ahead}</span>"
                )
            if summary.behind > 0:
                status_html += (
                    f" <span style='color:{t.status_danger}; font-weight:700;'>"
                    f"↓{summary.behind}</span>"
                )
            self._status_label.setText(status_html)

            if summary.has_remote:
                self._remote_badge.setText("☁ Remote")
                self._remote_badge.setObjectName("badgeRemote")
            else:
                self._remote_badge.setText("◌ Local only")
                self._remote_badge.setObjectName("badgeLocal")
            self._remote_badge.style().unpolish(self._remote_badge)
            self._remote_badge.style().polish(self._remote_badge)
            self._remote_badge.setVisible(True)

        self._apply_tooltip()

    def set_selected(self, selected: bool) -> None:
        self._selected = selected

    def set_multi_selected(self, selected: bool) -> None:
        if self._multi_selected != selected:
            self._multi_selected = selected
            self.update()

    def is_multi_selected(self) -> bool:
        return self._multi_selected

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        super().paintEvent(event)
        _draw_selection_overlay(self, self._tokens, self._multi_selected, top_offset=8.0)
        _draw_drop_indicator(self, self._tokens, self._drop_side)

    def _compute_drop_zone(self, payload: dict[str, object], pos_x: float) -> str | None:
        kind = payload["kind"]
        dragged_id = str(payload["id"])
        dragged_pin_idx = payload.get("pinned_index")
        dragged_folder_idx = payload.get("folder_index")

        if self.folder_index is not None:
            if (
                kind == "project"
                and isinstance(dragged_folder_idx, int)
                and dragged_id != self.entry.key
            ):
                return "left" if pos_x < self.width() / 2.0 else "right"
            return None

        if kind == "folder":
            if self.pinned_index is not None and isinstance(dragged_pin_idx, int):
                return "left" if pos_x < self.width() / 2.0 else "right"
            return None

        if dragged_id == self.entry.key:
            return None

        if self.pinned_index is not None and isinstance(dragged_pin_idx, int):
            w = max(1.0, float(self.width()))
            if pos_x < w * 0.24:
                return "left"
            if pos_x > w * 0.76:
                return "right"
            return "center"
        return "center"

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._press_pos = event.position().toPoint()
            mods = event.modifiers()
            self._press_modifiers = mods
            if mods & Qt.KeyboardModifier.ShiftModifier:
                self._press_handled = True
                self.selection_pressed.emit(self.entry.key, mods)
            else:
                self._press_handled = False
            event.accept()
            return
        if event.button() == Qt.MouseButton.RightButton:
            self.context_menu_requested.emit(self.entry.key, event.globalPosition().toPoint())
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if (
            self._press_pos is not None
            and (event.buttons() & Qt.MouseButton.LeftButton)
            and (event.position().toPoint() - self._press_pos).manhattanLength()
            >= QApplication.startDragDistance()
        ):
            batch_keys = (
                self._drag_keys_provider(self.entry.key)
                if self._drag_keys_provider is not None
                else [self.entry.key]
            )
            drag = QDrag(self)
            drag.setMimeData(
                _encode_card_drag(
                    kind="project",
                    item_id=self.entry.key,
                    pinned_index=self.pinned_index,
                    folder_index=self.folder_index,
                    batch_keys=batch_keys,
                )
            )
            drag.setPixmap(
                _stamp_batch_drag_pixmap(self._icon_label.pixmap(), len(batch_keys), self._tokens)
            )
            drag.setHotSpot(QPoint(28, 28))
            self._press_pos = None
            self._press_handled = False
            self._press_modifiers = Qt.KeyboardModifier.NoModifier
            drag.exec(Qt.DropAction.MoveAction)
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self._press_pos is not None:
            handled = self._press_handled
            combined_mods = event.modifiers() | self._press_modifiers
            self._press_pos = None
            self._press_handled = False
            self._press_modifiers = Qt.KeyboardModifier.NoModifier
            if not handled and self.rect().contains(event.position().toPoint()):
                if combined_mods & Qt.KeyboardModifier.ControlModifier:
                    self.selection_released.emit(self.entry.key, combined_mods)
                else:
                    self.activated.emit(self.entry.key)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._press_pos = None
            self._press_handled = False
            self._press_modifiers = Qt.KeyboardModifier.NoModifier
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:  # noqa: N802
        payload = _decode_card_drag(event.mimeData())
        if payload is None:
            event.ignore()
            return
        zone = self._compute_drop_zone(payload, event.position().x())
        if zone is None:
            event.ignore()
            return
        self._drop_side = zone
        self.update()
        event.acceptProposedAction()

    def dragMoveEvent(self, event: QDragMoveEvent) -> None:  # noqa: N802
        payload = _decode_card_drag(event.mimeData())
        if payload is None:
            event.ignore()
            return
        zone = self._compute_drop_zone(payload, event.position().x())
        if zone is None:
            if self._drop_side is not None:
                self._drop_side = None
                self.update()
            event.ignore()
            return
        if zone != self._drop_side:
            self._drop_side = zone
            self.update()
        event.acceptProposedAction()

    def dragLeaveEvent(self, event: QDragLeaveEvent) -> None:  # noqa: N802
        if self._drop_side is not None:
            self._drop_side = None
            self.update()
        super().dragLeaveEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:  # noqa: N802
        if self._drop_side is not None:
            self._drop_side = None
            self.update()
        payload = _decode_card_drag(event.mimeData())
        if payload is None:
            event.ignore()
            return
        zone = self._compute_drop_zone(payload, event.position().x())
        if zone is None:
            event.ignore()
            return

        event.acceptProposedAction()
        if zone == "center":
            dragged_key = str(payload["id"])
            raw_batch = payload.get("batch_keys")
            batch_keys = (
                [str(k) for k in raw_batch if isinstance(k, str) and k]
                if isinstance(raw_batch, list) and raw_batch
                else [dragged_key]
            )
            if len(batch_keys) >= 2:
                QTimer.singleShot(
                    0,
                    lambda tgt=self.entry.key, keys=batch_keys: self.merge_batch_requested.emit(
                        tgt, keys
                    ),
                )
            else:
                QTimer.singleShot(
                    0,
                    lambda tgt=self.entry.key, src=dragged_key: self.merge_projects_requested.emit(
                        tgt, src
                    ),
                )
            return

        if self.folder_index is not None and isinstance(payload.get("folder_index"), int):
            from_idx = int(payload["folder_index"])
            insert_idx = self.folder_index if zone == "left" else self.folder_index + 1
            QTimer.singleShot(
                0,
                lambda f=from_idx, t=insert_idx: self.folder_member_drop_requested.emit(f, t),
            )
            return

        if self.pinned_index is not None and isinstance(payload.get("pinned_index"), int):
            from_idx = int(payload["pinned_index"])
            insert_idx = self.pinned_index if zone == "left" else self.pinned_index + 1
            QTimer.singleShot(
                0,
                lambda f=from_idx, t=insert_idx: self.pinned_drop_requested.emit(f, t),
            )


def _blend_color(base: QColor, tint: QColor, ratio: float) -> QColor:
    inv = 1.0 - ratio
    return QColor(
        round(base.red() * inv + tint.red() * ratio),
        round(base.green() * inv + tint.green() * ratio),
        round(base.blue() * inv + tint.blue() * ratio),
    )


def _render_folder_glyph_pixmap(size: int, tokens: ThemeTokens) -> QPixmap:
    """Render a crisp geometric amber folder icon for `_ProjectFolderCard` headers."""
    px = max(16, int(size))
    pm = QPixmap(px, px)
    pm.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pm)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

    accent = QColor(tokens.accent_primary)
    dark_accent = accent.darker(122)
    tab_path = QPainterPath(QPointF(2.0, px * 0.24))
    tab_path.lineTo(QPointF(px * 0.42, px * 0.24))
    tab_path.lineTo(QPointF(px * 0.54, px * 0.36))
    tab_path.lineTo(QPointF(px - 2.0, px * 0.36))
    tab_path.lineTo(QPointF(px - 2.0, px * 0.84))
    tab_path.lineTo(QPointF(2.0, px * 0.84))
    tab_path.closeSubpath()

    painter.setBrush(dark_accent)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.drawPath(tab_path)

    front = QRectF(2.0, px * 0.42, px - 4.0, px * 0.44)
    grad = QLinearGradient(front.topLeft(), front.bottomLeft())
    grad.setColorAt(0.0, accent.lighter(110))
    grad.setColorAt(1.0, accent)
    painter.setBrush(grad)
    painter.drawRoundedRect(front, 3.0, 3.0)
    painter.end()
    return pm


class _ProjectFolderCard(QFrame):
    """App-Dock folder card with raised tab, stacked-deck edges, and 36px icon shelf."""

    selection_pressed = Signal(str, object)  # folder_token, Qt.KeyboardModifiers
    selection_released = Signal(str, object)  # folder_token, Qt.KeyboardModifiers
    activated = Signal(str)  # folder_id (double-click)
    pin_toggled = Signal(str, bool)  # folder_id, pinned
    context_menu_requested = Signal(str, QPoint)
    pinned_drop_requested = Signal(int, int)
    project_dropped_into_folder = Signal(str, str)  # project_key, folder_id
    projects_dropped_into_folder = Signal(list, str)  # batch_keys, folder_id

    def __init__(
        self,
        folder: ProjectFolderDef,
        members: Sequence[ProjectEntry],
        member_icons: Sequence[ProjectIconResolution],
        summaries: dict[str, RepoSummary],
        alive_statuses: dict[str, AliveStatus],
        tokens: ThemeTokens,
        *,
        display_category: str,
        pinned_index: int | None = None,
        is_selected_provider: Callable[[str], bool] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.folder = folder
        self.members = list(members)
        self._member_icons = list(member_icons)
        self._display_category = display_category
        self.pinned_index = pinned_index
        self._is_selected_provider = is_selected_provider
        self._tokens = tokens
        self._press_pos: QPoint | None = None
        self._press_handled = False
        self._press_modifiers: Qt.KeyboardModifier = Qt.KeyboardModifier.NoModifier
        self._drop_side: str | None = None
        self._hovered = False
        self._multi_selected = False

        self.setObjectName("gameFolderCard")
        self.setProperty("pinned", "true" if folder.pinned else "false")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumWidth(200)
        self.setMinimumHeight(168)
        self.setMaximumHeight(186)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setAcceptDrops(True)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)

        layout = QVBoxLayout(self)
        # Leave top clearance for raised folder ear tab and right/bottom for stacked deck edges
        layout.setContentsMargins(14, 21, 18, 12)
        layout.setSpacing(7)

        # Top header row: 24px vector folder glyph + bold folder name + count pill + pin star
        top_row = QHBoxLayout()
        top_row.setSpacing(8)

        self._icon_label = QLabel()
        self._icon_label.setFixedSize(24, 24)
        self._icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._icon_label.setPixmap(_render_folder_glyph_pixmap(24, tokens))
        top_row.addWidget(self._icon_label, 0, Qt.AlignmentFlag.AlignVCenter)

        name_lbl = _ElidedLabel(folder.name)
        name_font = name_lbl.font()
        name_font.setPointSize(12)
        name_font.setBold(True)
        name_lbl.setFont(name_font)
        name_lbl.setToolTip(folder.name)
        top_row.addWidget(name_lbl, 1, Qt.AlignmentFlag.AlignVCenter)

        count_lbl = QLabel(f"{len(self.members)} 個專案")
        count_lbl.setObjectName("badgeFolder")
        top_row.addWidget(count_lbl, 0, Qt.AlignmentFlag.AlignVCenter)

        self._pin_btn = QPushButton("★" if folder.pinned else "☆")
        self._pin_btn.setProperty("variant", "link")
        self._pin_btn.setFixedSize(24, 24)
        self._pin_btn.setToolTip("取消釘選資料夾" if folder.pinned else "釘選資料夾至最愛")
        self._pin_btn.setStyleSheet(
            f"color: {tokens.accent_primary if folder.pinned else tokens.text_muted}; "
            "font-size: 15px; padding: 0px;"
        )
        self._pin_btn.clicked.connect(
            lambda _checked=False, fid=folder.id, cur=folder.pinned: self.pin_toggled.emit(
                fid, not cur
            )
        )
        top_row.addWidget(self._pin_btn, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addLayout(top_row)

        # Middle recessed horizontal App-Dock shelf displaying 36x36 member icons
        shelf = QFrame()
        shelf.setObjectName("folderIconWell")
        shelf.setFixedHeight(52)
        shelf_layout = QHBoxLayout(shelf)
        shelf_layout.setContentsMargins(9, 7, 9, 7)
        shelf_layout.setSpacing(8)

        if not self.members:
            empty_hint = QLabel("拖曳專案卡至此資料夾")
            empty_hint.setObjectName("mutedText")
            empty_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
            shelf_layout.addWidget(empty_hint, 1)
        else:
            overflow = max(0, len(self.members) - 4)
            shown_count = 3 if overflow > 0 else len(self.members)
            for idx in range(shown_count):
                member = self.members[idx]
                icon_res = self._member_icons[idx]
                tile = QLabel()
                tile.setFixedSize(36, 36)
                tile.setAlignment(Qt.AlignmentFlag.AlignCenter)
                tile.setToolTip(member.name)
                tile.setPixmap(
                    render_project_icon_pixmap(icon_res, 36, pinned=False, tokens=tokens)
                )
                shelf_layout.addWidget(tile)

            if overflow > 0:
                more_tile = QLabel(f"+{overflow + 1}")
                more_tile.setFixedSize(36, 36)
                more_tile.setAlignment(Qt.AlignmentFlag.AlignCenter)
                more_tile.setStyleSheet(
                    f"background-color: {tokens.accent_soft_bg};"
                    f"color: {tokens.accent_primary};"
                    f"border: 1px solid {tokens.accent_primary};"
                    "border-radius: 8px; font-size: 11px; font-weight: 700;"
                )
                more_tile.setToolTip(
                    "其餘專案：" + ", ".join(m.name for m in self.members[shown_count:])
                )
                shelf_layout.addWidget(more_tile)
            else:
                for _slot in range(max(0, 4 - shown_count)):
                    slot_lbl = QLabel()
                    slot_lbl.setFixedSize(36, 36)
                    slot_lbl.setStyleSheet(
                        f"background-color: {tokens.bg_surface};"
                        f"border: 1px dashed {tokens.border_subtle};"
                        "border-radius: 8px;"
                    )
                    shelf_layout.addWidget(slot_lbl)
            shelf_layout.addStretch(1)

        layout.addWidget(shelf)

        # Dedicated aggregate status row (never collides with footer category / open action)
        self._status_label = QLabel()
        self._status_label.setObjectName("monoText")
        self._status_label.setMinimumWidth(0)
        self._status_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._refresh_aggregate_status(summaries, alive_statuses)
        layout.addWidget(self._status_label)

        layout.addStretch(1)

        # Subtle divider + bottom row: category | "開啟資料夾 →"
        divider = QFrame()
        divider.setFixedHeight(1)
        divider.setStyleSheet(f"background-color: {tokens.border_subtle}; border: none;")
        layout.addWidget(divider)

        foot_row = QHBoxLayout()
        foot_row.setSpacing(6)
        cat_label = _ElidedLabel(display_category)
        cat_label.setObjectName("mutedText")
        foot_row.addWidget(cat_label, 1)

        open_lbl = QLabel("開啟資料夾 →")
        open_lbl.setStyleSheet(
            f"color: {tokens.accent_primary}; font-size: 11px; font-weight: 700;"
        )
        foot_row.addWidget(open_lbl)
        layout.addLayout(foot_row)

        names_preview = ", ".join(m.name for m in self.members[:8]) or "尚無專案"
        if len(self.members) > 8:
            names_preview += f" …(+{len(self.members) - 8})"
        self.setToolTip(f"📁 {folder.name}\n包含：{names_preview}\n提示：可將專案卡拖入此資料夾")

    def _refresh_aggregate_status(
        self,
        summaries: dict[str, RepoSummary],
        alive_statuses: dict[str, AliveStatus],
    ) -> None:
        t = self._tokens
        if not self.members:
            self._status_label.setText(f"<span style='color:{t.text_muted};'>○ 空資料夾</span>")
            return
        running_count = sum(
            1 for m in self.members if (st := alive_statuses.get(m.key)) and st.alive
        )
        dirty = 0
        clean = 0
        unsynced = 0
        for m in self.members:
            s = summaries.get(m.key)
            if s is None:
                unsynced += 1
            elif s.is_repo and s.changed_count > 0:
                dirty += 1
            elif s.is_repo:
                clean += 1
        parts: list[str] = []
        if running_count > 0:
            parts.append(
                f"<span style='color:{t.status_success}; font-weight:700;'>"
                f"● {running_count} Running</span>"
            )
        if dirty > 0:
            parts.append(
                f"<span style='color:{t.status_warning}; font-weight:700;'>● {dirty} dirty</span>"
            )
        if clean > 0:
            parts.append(
                f"<span style='color:{t.status_success}; font-weight:600;'>● {clean} clean</span>"
            )
        if not parts:
            count_text = unsynced or len(self.members)
            parts.append(f"<span style='color:{t.text_muted};'>○ {count_text} 未同步</span>")
        self._status_label.setText(f"<span style='color:{t.text_muted};'> · </span>".join(parts))

    def enterEvent(self, event: QEnterEvent) -> None:  # noqa: N802
        if not self._hovered:
            self._hovered = True
            self.update()
        super().enterEvent(event)

    def leaveEvent(self, event: object) -> None:  # noqa: N802
        if self._hovered:
            self._hovered = False
            self.update()
        super().leaveEvent(event)  # type: ignore[arg-type]

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        t = self._tokens
        w = float(self.width())
        h = float(self.height())
        r = float(t.radius_md)
        shoulder_y = 14.0
        body_r = w - 9.0
        body_b = h - 7.0

        # 2 back stacked card layers peeking at right & bottom
        back_color = _blend_color(
            QColor(t.bg_surface),
            QColor(t.accent_primary),
            0.05 if t.mode == "dark" else 0.04,
        )
        mid_color = _blend_color(
            QColor(t.bg_elevated),
            QColor(t.accent_primary),
            0.06 if t.mode == "dark" else 0.05,
        )
        border_subtle = QColor(t.border_subtle)
        border_strong = QColor(t.border_strong)
        accent = QColor(t.accent_primary)

        painter.setBrush(back_color)
        painter.setPen(QPen(border_subtle, 1.0))
        painter.drawRoundedRect(
            QRectF(10.0, shoulder_y + 6.0, body_r - 2.0, body_b - shoulder_y), r, r
        )

        painter.setBrush(mid_color)
        painter.setPen(QPen(border_strong, 1.0))
        painter.drawRoundedRect(
            QRectF(6.0, shoulder_y + 3.0, body_r - 2.0, body_b - shoulder_y), r, r
        )

        # Front unified Folder Body + Raised Top-Left Ear Tab path
        tab_right = min(114.0, max(78.0, w * 0.40))
        slope_end = tab_right + 14.0
        path = QPainterPath()
        path.moveTo(2.0, 2.0 + 7.0)
        path.quadTo(2.0, 2.0, 9.0, 2.0)
        path.lineTo(tab_right - 4.0, 2.0)
        path.quadTo(tab_right + 2.0, 2.0, tab_right + 5.0, 6.0)
        path.lineTo(slope_end, shoulder_y)
        path.lineTo(body_r - r, shoulder_y)
        path.quadTo(body_r, shoulder_y, body_r, shoulder_y + r)
        path.lineTo(body_r, body_b - r)
        path.quadTo(body_r, body_b, body_r - r, body_b)
        path.lineTo(2.0 + r, body_b)
        path.quadTo(2.0, body_b, 2.0, body_b - r)
        path.closeSubpath()

        base_top = QColor(t.bg_hover if self._hovered else t.bg_elevated)
        base_bot = QColor(t.bg_elevated if self._hovered else t.bg_surface)
        tint_ratio = 0.14 if self._hovered else (0.09 if self.folder.pinned else 0.06)
        grad = QLinearGradient(0.0, 2.0, 0.0, body_b)
        grad.setColorAt(0.0, _blend_color(base_top, accent, tint_ratio))
        grad.setColorAt(1.0, _blend_color(base_bot, accent, tint_ratio * 0.4))

        if self._hovered:
            pen = QPen(accent, 1.8)
        elif self.folder.pinned:
            pen = QPen(_blend_color(border_strong, accent, 0.45), 1.4)
        else:
            pen = QPen(border_strong, 1.2)
        painter.setBrush(grad)
        painter.setPen(pen)
        painter.drawPath(path)

        # Crisp accent stripe along top of raised folder tab when pinned or hovered
        if self.folder.pinned or self._hovered:
            cap_pen = QPen(accent, 2.6)
            cap_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            painter.setPen(cap_pen)
            painter.drawLine(QPointF(10.0, 3.2), QPointF(tab_right - 4.0, 3.2))

        painter.end()
        _draw_selection_overlay(self, self._tokens, self._multi_selected, top_offset=18.0)
        _draw_drop_indicator(self, self._tokens, self._drop_side)

    def set_multi_selected(self, selected: bool) -> None:
        if self._multi_selected != selected:
            self._multi_selected = selected
            self.update()

    def is_multi_selected(self) -> bool:
        return self._multi_selected

    def _compute_drop_zone(self, payload: dict[str, object], pos_x: float) -> str | None:
        kind = payload["kind"]
        dragged_id = str(payload["id"])
        dragged_pin_idx = payload.get("pinned_index")
        if kind == "folder":
            if (
                dragged_id != self.folder.id
                and self.pinned_index is not None
                and isinstance(dragged_pin_idx, int)
            ):
                return "left" if pos_x < self.width() / 2.0 else "right"
            return None
        # kind == "project"
        if self.pinned_index is not None and isinstance(dragged_pin_idx, int):
            w = max(1.0, float(self.width()))
            if pos_x < w * 0.22:
                return "left"
            if pos_x > w * 0.78:
                return "right"
            return "center"
        return "center"

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._press_pos = event.position().toPoint()
            mods = event.modifiers()
            self._press_modifiers = mods
            token = make_folder_pin_token(self.folder.id)
            if mods & Qt.KeyboardModifier.ShiftModifier:
                self._press_handled = True
                self.selection_pressed.emit(token, mods)
            else:
                self._press_handled = False
            event.accept()
            return
        if event.button() == Qt.MouseButton.RightButton:
            self.context_menu_requested.emit(self.folder.id, event.globalPosition().toPoint())
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if (
            self._press_pos is not None
            and self.pinned_index is not None
            and (event.buttons() & Qt.MouseButton.LeftButton)
            and (event.position().toPoint() - self._press_pos).manhattanLength()
            >= QApplication.startDragDistance()
        ):
            drag = QDrag(self)
            drag.setMimeData(
                _encode_card_drag(
                    kind="folder",
                    item_id=self.folder.id,
                    pinned_index=self.pinned_index,
                )
            )
            drag.setPixmap(
                render_folder_preview_pixmap(
                    self._member_icons, 48, pinned=self.folder.pinned, tokens=self._tokens
                )
            )
            drag.setHotSpot(QPoint(24, 24))
            self._press_pos = None
            self._press_handled = False
            self._press_modifiers = Qt.KeyboardModifier.NoModifier
            drag.exec(Qt.DropAction.MoveAction)
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self._press_pos is not None:
            handled = self._press_handled
            combined_mods = event.modifiers() | self._press_modifiers
            self._press_pos = None
            self._press_handled = False
            self._press_modifiers = Qt.KeyboardModifier.NoModifier
            if not handled and self.rect().contains(event.position().toPoint()):
                if combined_mods & Qt.KeyboardModifier.ControlModifier:
                    self.selection_released.emit(
                        make_folder_pin_token(self.folder.id),
                        combined_mods,
                    )
                else:
                    self.activated.emit(self.folder.id)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._press_pos = None
            self._press_handled = False
            self._press_modifiers = Qt.KeyboardModifier.NoModifier
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:  # noqa: N802
        payload = _decode_card_drag(event.mimeData())
        if payload is None:
            event.ignore()
            return
        zone = self._compute_drop_zone(payload, event.position().x())
        if zone is None:
            event.ignore()
            return
        self._drop_side = zone
        self.update()
        event.acceptProposedAction()

    def dragMoveEvent(self, event: QDragMoveEvent) -> None:  # noqa: N802
        payload = _decode_card_drag(event.mimeData())
        if payload is None:
            event.ignore()
            return
        zone = self._compute_drop_zone(payload, event.position().x())
        if zone is None:
            if self._drop_side is not None:
                self._drop_side = None
                self.update()
            event.ignore()
            return
        if zone != self._drop_side:
            self._drop_side = zone
            self.update()
        event.acceptProposedAction()

    def dragLeaveEvent(self, event: QDragLeaveEvent) -> None:  # noqa: N802
        if self._drop_side is not None:
            self._drop_side = None
            self.update()
        super().dragLeaveEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:  # noqa: N802
        if self._drop_side is not None:
            self._drop_side = None
            self.update()
        payload = _decode_card_drag(event.mimeData())
        if payload is None:
            event.ignore()
            return
        zone = self._compute_drop_zone(payload, event.position().x())
        if zone is None:
            event.ignore()
            return
        event.acceptProposedAction()
        if zone == "center":
            dragged_key = str(payload["id"])
            raw_batch = payload.get("batch_keys")
            batch_keys = (
                [str(k) for k in raw_batch if isinstance(k, str) and k]
                if isinstance(raw_batch, list) and raw_batch
                else [dragged_key]
            )
            if len(batch_keys) >= 2:
                QTimer.singleShot(
                    0,
                    lambda keys=batch_keys, fid=self.folder.id: (
                        self.projects_dropped_into_folder.emit(keys, fid)
                    ),
                )
            else:
                QTimer.singleShot(
                    0,
                    lambda pk=dragged_key, fid=self.folder.id: (
                        self.project_dropped_into_folder.emit(pk, fid)
                    ),
                )
            return
        if self.pinned_index is not None and isinstance(payload.get("pinned_index"), int):
            from_idx = int(payload["pinned_index"])
            insert_idx = self.pinned_index if zone == "left" else self.pinned_index + 1
            QTimer.singleShot(
                0,
                lambda f=from_idx, t=insert_idx: self.pinned_drop_requested.emit(f, t),
            )


class LibraryHomeView(QWidget):
    """Full-screen responsive Game Library Card Wall replacing the narrow left sidebar."""

    project_selected = Signal(str)
    refresh_requested = Signal()
    sync_project_requested = Signal(str)
    init_project_requested = Signal()
    clone_project_requested = Signal()
    add_root_requested = Signal()
    manage_settings_requested = Signal()
    pin_toggled = Signal(str, bool)
    pinned_reordered = Signal(list)
    category_reassigned = Signal(str, str)
    hide_requested = Signal(str)
    quick_open_requested = Signal(str, str)
    collapsed_changed = Signal(list)
    change_icon_requested = Signal(str)
    reset_icon_requested = Signal(str)
    rename_project_requested = Signal(str)
    reset_project_name_requested = Signal(str)
    run_routine_requested = Signal(str)
    sync_routine_requested = Signal(str)
    manage_routines_requested = Signal()
    add_projects_to_routine_requested = Signal(object, list, str)  # routine_id|None, keys, mode
    check_alive_requested = Signal()
    dock_launch_requested = Signal(str)
    dock_stop_requested = Signal(str)
    folder_created_requested = Signal(str, list)  # name, initial project keys
    folder_renamed_requested = Signal(str, str)  # folder_id, new_name
    folder_deleted_requested = Signal(str)  # folder_id
    folder_pin_toggled = Signal(str, bool)  # folder_id, pinned
    folder_category_reassigned = Signal(str, str)  # folder_id, category_label
    project_folder_assigned = Signal(str, object)  # project_key, folder_id | None
    folder_projects_reordered = Signal(str, list)  # folder_id, ordered project keys
    folder_view_changed = Signal(object)  # folder_id | None
    batch_pin_requested = Signal(list, bool)  # list[str] tokens, pinned
    batch_folder_assigned = Signal(list, object)  # list[str] project_keys, folder_id | None
    batch_category_reassigned = Signal(list, str)  # list[str] project_keys, category_label
    batch_hide_requested = Signal(list)  # list[str] project_keys
    batch_sync_requested = Signal(list)  # list[str] project_keys

    def __init__(
        self,
        tokens: ThemeTokens = TWILIGHT_FORGE,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._tokens = tokens
        self._projects: list[ProjectEntry] = []
        self._categories: list[CategoryDef] = []
        self._folders: list[ProjectFolderDef] = []
        self._pinned_order: list[str] = []
        self._open_folder_id: str | None = None
        self._open_folder_keys: list[str] = []
        self._summaries: dict[str, RepoSummary] = {}
        self._alive_statuses: dict[str, AliveStatus] = {}
        self._routines: list[RoutineDef] = []
        self._custom_icons: dict[str, str] = {}
        self._syncing_keys: set[str] = set()
        self._last_synced_at: str | None = None
        self._sync_in_progress = False
        self._root_count = 0
        self._selected_key: str | None = None
        self._selected_tokens: list[str] = []
        self._selection_anchor: str | None = None
        self._ordered_wall_tokens: list[str] = []
        self._marquee_base_selection: list[str] = []
        self._last_marquee_rect: QRect | None = None
        self._last_marquee_mods: Qt.KeyboardModifier = Qt.KeyboardModifier.NoModifier
        self._collapsed: set[str] = set()
        self._active_filter = "all"

        self._auto_scroll_timer = QTimer(self)
        self._auto_scroll_timer.setInterval(30)
        self._auto_scroll_timer.timeout.connect(self._on_marquee_auto_scroll)

        self._cards_by_key: dict[str, _ProjectGameCard] = {}
        self._folder_cards_by_id: dict[str, _ProjectFolderCard] = {}
        self._pinned_widgets_by_token: dict[str, QWidget] = {}
        self._section_grids: list[tuple[QGridLayout, list[QWidget]]] = []
        self._section_ids: dict[str, tuple[QGridLayout, list[QWidget]]] = {}
        self._icon_res_cache: dict[tuple[str, str | None], ProjectIconResolution] = {}
        self._visible_keys: list[str] = []
        self._visible_folder_ids: list[str] = []
        self._pinned_keys: list[str] = []
        self._section_titles: list[str] = []
        self._current_columns = 4

        self._outer = QVBoxLayout(self)
        self._outer.setContentsMargins(28, 22, 28, 12)
        self._outer.setSpacing(12)

        # Header Row
        head_row = QHBoxLayout()
        head_row.setSpacing(10)
        title = QLabel("✦ 專案總庫")
        title.setObjectName("libraryTitle")
        self._subtitle_label = QLabel("Atelier Portfolio · 0 個專案已收錄")
        self._subtitle_label.setObjectName("mutedText")
        head_row.addWidget(title)
        head_row.addWidget(self._subtitle_label, 0, Qt.AlignmentFlag.AlignBottom)
        head_row.addStretch(1)

        self._freshness_label = QLabel("未全庫同步")
        self._freshness_label.setObjectName("statusPill")
        head_row.addWidget(self._freshness_label)

        self._sync_btn = QPushButton("↻ 同步全庫")
        self._sync_btn.setToolTip("重新掃描資料夾並更新全部專案 Git 狀態 (Ctrl+Shift+R)")
        self._sync_btn.clicked.connect(self.refresh_requested.emit)
        head_row.addWidget(self._sync_btn)

        self._new_folder_btn = QPushButton("📁 新增資料夾")
        self._new_folder_btn.setToolTip("建立虛擬資料夾，將多個相關專案收納在同一張卡片中")
        self._new_folder_btn.clicked.connect(lambda: self._prompt_new_folder([]))
        head_row.addWidget(self._new_folder_btn)

        self._add_btn = QPushButton("+ 新增專案 ▾")
        self._add_btn.setProperty("variant", "primary")
        add_menu = QMenu(self._add_btn)
        add_menu.addAction("✨ 新建專案 (Init Wizard)", self.init_project_requested.emit)
        add_menu.addAction("📥 Clone GitHub 專案", self.clone_project_requested.emit)
        add_menu.addAction("📁 新增虛擬資料夾…", lambda: self._prompt_new_folder([]))
        add_menu.addSeparator()
        add_menu.addAction("📁 新增工作區根目錄", self.add_root_requested.emit)
        add_menu.addAction("⚙ 工作區設定", self.manage_settings_requested.emit)
        self._add_btn.setMenu(add_menu)
        head_row.addWidget(self._add_btn)
        self._outer.addLayout(head_row)

        # Responsive Search Row + Wrapping Filter Chips
        search_row = QHBoxLayout()
        search_row.setSpacing(10)
        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("搜尋專案名稱、分類或技術棧… (Ctrl+K)")
        self.search_input.setClearButtonEnabled(True)
        self.search_input.setMinimumWidth(180)
        self.search_input.setMaximumWidth(400)
        self.search_input.textChanged.connect(
            lambda _text: self._rebuild_wall(preserve_scroll=False)
        )
        search_row.addWidget(self.search_input, 1)
        search_row.addStretch(1)

        self._hint_label = QLabel("點擊開啟 · 空白處拖曳框選 · Ctrl/Shift 多選 · 疊放合併資料夾")
        self._hint_label.setObjectName("mutedText")
        search_row.addWidget(self._hint_label)
        self._outer.addLayout(search_row)

        self._chips_wrap = QWidget()
        self._chips_layout = FlowLayout(self._chips_wrap, margin=0, h_spacing=8, v_spacing=6)
        self._filter_group = QButtonGroup(self)
        self._filter_group.setExclusive(True)
        self._filter_buttons: dict[str, QPushButton] = {}
        for key, label in (
            ("all", "All"),
            ("pinned", "✦ Pinned"),
            ("running", "● Running"),
            ("dirty", "● Dirty"),
            ("sync", "⇅ Sync"),
            ("remote", "☁ Remote"),
            ("local", "◌ Local only"),
        ):
            btn = QPushButton(label)
            btn.setCheckable(True)
            btn.setProperty("variant", "chip")
            if key == "all":
                btn.setChecked(True)
            btn.clicked.connect(lambda _checked, k=key: self._set_filter(k))
            self._filter_group.addButton(btn)
            self._filter_buttons[key] = btn
            self._chips_layout.addWidget(btn)
        self._outer.addWidget(self._chips_wrap)

        # Application Dock / Named Routine Bar
        dock_bar = QFrame()
        dock_bar.setObjectName("dossierCard")
        dock_flow = FlowLayout(dock_bar, margin=8, h_spacing=8, v_spacing=6)
        dock_lbl = QLabel("⚡ ROUTINE")
        dock_lbl.setObjectName("sectionTitle")
        self.routine_combo = QComboBox()
        self.routine_combo.setMinimumWidth(180)
        self.routine_combo.setMaximumWidth(280)
        self.routine_combo.currentIndexChanged.connect(self._update_routine_bar_buttons)
        self._run_routine_btn = QPushButton("▶ 執行 Routine")
        self._run_routine_btn.setProperty("variant", "primary")
        self._run_routine_btn.clicked.connect(self._on_run_routine_clicked)
        self._sync_routine_btn = QPushButton("↻ 同步清單")
        self._sync_routine_btn.clicked.connect(self._on_sync_routine_clicked)
        self._check_alive_btn = QPushButton("🔍 Check Alive")
        self._check_alive_btn.clicked.connect(self.check_alive_requested.emit)
        self._manage_routines_btn = QPushButton("⚙ 管理 Routine")
        self._manage_routines_btn.clicked.connect(self.manage_routines_requested.emit)
        for widget in (
            dock_lbl,
            self.routine_combo,
            self._run_routine_btn,
            self._sync_routine_btn,
            self._check_alive_btn,
            self._manage_routines_btn,
        ):
            dock_flow.addWidget(widget)
        self._outer.addWidget(dock_bar)
        self.set_routines(())

        # Scrollable Card Wall Container (never scrolls horizontally)
        self.scroll_area = QScrollArea()
        self.scroll_area.setObjectName("libraryScroll")
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        self._wall_host = _WallCanvasWidget(self._tokens)
        self._wall_host.empty_clicked.connect(self._on_wall_empty_clicked)
        self._wall_host.empty_double_clicked.connect(self._on_wall_empty_double_clicked)
        self._wall_host.marquee_started.connect(self._on_marquee_started)
        self._wall_host.marquee_updated.connect(self._on_marquee_updated)
        self._wall_host.marquee_finished.connect(self._on_marquee_finished)
        self._wall_layout = QVBoxLayout(self._wall_host)
        self._wall_layout.setContentsMargins(0, 4, 8, 16)
        self._wall_layout.setSpacing(20)
        self.scroll_area.setWidget(self._wall_host)
        self._outer.addWidget(self.scroll_area, 1)

        # Floating bottom-center batch selection bar (zero layout shift)
        self._selection_bar = _SelectionActionBar(self)
        self._selection_bar.create_folder_clicked.connect(self._prompt_folder_from_selection)
        self._selection_bar.move_to_folder_clicked.connect(self._emit_batch_folder_assign)
        self._selection_bar.pin_clicked.connect(self._emit_batch_pin)
        self._selection_bar.category_clicked.connect(self._emit_batch_category)
        self._selection_bar.sync_clicked.connect(self._emit_batch_sync)
        self._selection_bar.add_to_routine_clicked.connect(self._emit_batch_add_to_routine)
        self._selection_bar.clear_clicked.connect(self.clear_selection)

        # Footer Row
        foot = QHBoxLayout()
        self._footer_label = QLabel("0 roots · 0 projects")
        self._footer_label.setObjectName("mutedText")
        manage_btn = QPushButton("Manage Roots")
        manage_btn.setProperty("variant", "link")
        manage_btn.clicked.connect(self.manage_settings_requested.emit)
        foot.addWidget(self._footer_label)
        foot.addStretch(1)
        foot.addWidget(manage_btn)
        self._outer.addLayout(foot)

    # ==================== Public Seams ====================

    @property
    def current_column_count(self) -> int:
        """Return the number of card columns currently rendered."""
        return self._current_columns

    def apply_theme(self, tokens: ThemeTokens) -> None:
        self._tokens = tokens
        self._wall_host.update_tokens(tokens)
        self._rebuild_wall(preserve_scroll=True)

    def focus_search(self) -> None:
        self.search_input.setFocus()
        self.search_input.selectAll()

    def set_collapsed_categories(self, labels: Sequence[str]) -> None:
        self._collapsed = set(labels)

    def set_custom_icons(self, custom_icons: dict[str, str]) -> None:
        self._custom_icons = dict(custom_icons)

    def set_folders(
        self,
        folders: Sequence[ProjectFolderDef],
        *,
        pinned_order: Sequence[str] = (),
    ) -> None:
        """Update virtual project folders and interleaved pinned ordering."""
        self._folders = list(folders)
        self._pinned_order = list(pinned_order)
        if self._open_folder_id is not None and not any(
            f.id == self._open_folder_id for f in self._folders
        ):
            self._open_folder_id = None
            self.folder_view_changed.emit(None)

    @property
    def open_folder_id(self) -> str | None:
        """Return currently opened virtual folder id, or None on the root wall."""
        return self._open_folder_id

    def visible_folder_ids(self) -> list[str]:
        """Return IDs of folder cards currently rendered on the wall."""
        return list(self._visible_folder_ids)

    def open_folder(self, folder_id: str) -> bool:
        """Drill into a virtual folder card to inspect its member projects."""
        if not any(f.id == folder_id for f in self._folders):
            return False
        self.clear_selection()
        self._open_folder_id = folder_id
        if self.search_input.text().strip():
            self.search_input.blockSignals(True)
            self.search_input.clear()
            self.search_input.blockSignals(False)
        self._rebuild_wall(preserve_scroll=False)
        self.folder_view_changed.emit(folder_id)
        return True

    def close_folder(self) -> bool:
        """Return from an opened virtual folder view back to the root card wall."""
        if self._open_folder_id is None:
            return False
        self._open_folder_id = None
        self._rebuild_wall(preserve_scroll=False)
        self.folder_view_changed.emit(None)
        return True

    def merge_projects_into_folder(
        self,
        target_key: str,
        dragged_key: str,
        name: str,
    ) -> bool:
        """Public seam emitting a folder creation merging two distinct projects."""
        if not target_key or not dragged_key or target_key == dragged_key:
            return False
        clean_name = name.strip()
        if not clean_name:
            return False
        self.folder_created_requested.emit(clean_name, [target_key, dragged_key])
        return True

    def set_routines(self, routines: Sequence[RoutineDef]) -> None:
        """Populate the Application Dock Routine dropdown with resolved ↻/▶ badges."""
        current_id = self.selected_routine_id()
        self._routines = list(routines)
        lookup = {r.id: r for r in self._routines}
        self.routine_combo.blockSignals(True)
        self.routine_combo.clear()
        if not self._routines:
            self.routine_combo.addItem("（尚未建立 Routine）", "")
            self.routine_combo.setEnabled(False)
            self._run_routine_btn.setEnabled(False)
            self._sync_routine_btn.setEnabled(False)
        else:
            for r in self._routines:
                sync_n, launch_n = summarize_routine_counts(r, routines_by_id=lookup)
                parts: list[str] = []
                if sync_n > 0:
                    parts.append(f"↻{sync_n}")
                if launch_n > 0:
                    parts.append(f"▶{launch_n}")
                badge = " · ".join(parts) if parts else "空"
                self.routine_combo.addItem(f"{r.name}  ({badge})", r.id)
            self.routine_combo.setEnabled(True)
            if current_id:
                idx = self.routine_combo.findData(current_id)
                if idx >= 0:
                    self.routine_combo.setCurrentIndex(idx)
        self.routine_combo.blockSignals(False)
        self._update_routine_bar_buttons()

    def _update_routine_bar_buttons(self) -> None:
        rid = self.selected_routine_id()
        if not rid:
            self._run_routine_btn.setEnabled(False)
            self._sync_routine_btn.setEnabled(False)
            return
        lookup = {r.id: r for r in self._routines}
        routine = lookup.get(rid)
        if routine is None:
            self._run_routine_btn.setEnabled(False)
            self._sync_routine_btn.setEnabled(False)
            return
        sync_n, launch_n = summarize_routine_counts(routine, routines_by_id=lookup)
        self._run_routine_btn.setEnabled(sync_n + launch_n > 0)
        self._sync_routine_btn.setEnabled(sync_n > 0)

    def selected_routine_id(self) -> str:
        """Return currently selected Routine id, or empty string if none exist."""
        raw = self.routine_combo.currentData()
        return str(raw) if raw else ""

    def set_alive_statuses(self, alive_map: dict[str, AliveStatus]) -> None:
        """Update Running pills & filter count across all visible cards."""
        self._alive_statuses = dict(alive_map)
        self._update_filter_counts()
        if self._active_filter == "running":
            self._rebuild_wall(preserve_scroll=True)
            return
        for key, card in self._cards_by_key.items():
            card.set_alive_status(self._alive_statuses.get(key))
        members_by_folder = self._resolve_folder_members(self._projects)
        for fid, fcard in self._folder_cards_by_id.items():
            fcard.members = members_by_folder.get(fid, [])
            fcard._refresh_aggregate_status(self._summaries, self._alive_statuses)

    def _on_run_routine_clicked(self) -> None:
        rid = self.selected_routine_id()
        if rid:
            self.run_routine_requested.emit(rid)

    def _on_sync_routine_clicked(self) -> None:
        rid = self.selected_routine_id()
        if rid:
            self.sync_routine_requested.emit(rid)

    def preload_summaries(
        self,
        summaries: dict[str, RepoSummary],
        *,
        last_synced_at: str | None = None,
    ) -> None:
        self._summaries.update(summaries)
        if last_synced_at is not None:
            self._last_synced_at = last_synced_at
        self._update_freshness_banner()

    def set_last_synced_at(self, iso_ts: str | None) -> None:
        self._last_synced_at = iso_ts
        self._update_freshness_banner()

    def cached_summaries(self) -> dict[str, RepoSummary]:
        return dict(self._summaries)

    def set_sync_progress(self, done: int, total: int) -> None:
        if total > 0 and done < total:
            self._sync_in_progress = True
            self._freshness_label.setText(f"Syncing {done}/{total}…")
            self._sync_btn.setEnabled(False)
            self._footer_label.setText(f"Syncing {done}/{total}…")
        else:
            self._sync_in_progress = False
            self._sync_btn.setEnabled(True)
            self._footer_label.setText(f"{self._root_count} roots · {len(self._projects)} projects")
            self._update_freshness_banner()

    def set_project_syncing(self, project_key: str, syncing: bool) -> None:
        if syncing:
            self._syncing_keys.add(project_key)
        else:
            self._syncing_keys.discard(project_key)
        card = self._cards_by_key.get(project_key)
        if card is not None:
            card.update_status(self._summaries.get(project_key), syncing=syncing)

    def set_portfolio(
        self,
        projects: Sequence[ProjectEntry],
        categories: Sequence[CategoryDef],
        *,
        root_count: int,
        selected_key: str | None = None,
        preserve_scroll: bool = True,
    ) -> None:
        self._projects = list(projects)
        self._categories = list(categories)
        self._root_count = root_count
        if selected_key is not None:
            self._selected_key = selected_key
        self._subtitle_label.setText(f"Atelier Portfolio · {len(self._projects)} 個專案已收錄")
        self._footer_label.setText(f"{root_count} roots · {len(self._projects)} projects")
        self._update_filter_counts()
        self._update_freshness_banner()
        self._rebuild_wall(preserve_scroll=preserve_scroll)

    def update_project_summary(self, project_key: str, summary: RepoSummary) -> None:
        self._summaries[project_key] = summary
        self._syncing_keys.discard(project_key)
        self._update_filter_counts()
        self._update_freshness_banner()
        if self._active_filter in ("dirty", "sync", "remote", "local"):
            self._rebuild_wall(preserve_scroll=True)
            return
        card = self._cards_by_key.get(project_key)
        if card is not None:
            card.update_status(summary, syncing=False)
        parent_folder = self._folder_for_project_key(project_key)
        if parent_folder is not None and parent_folder.id in self._folder_cards_by_id:
            fcard = self._folder_cards_by_id[parent_folder.id]
            fcard._refresh_aggregate_status(self._summaries, self._alive_statuses)

    def select_project_key(self, project_key: str, *, ensure_visible: bool = True) -> None:
        self._selected_key = project_key
        for key, card in self._cards_by_key.items():
            card.set_selected(key == project_key)
        if ensure_visible and project_key in self._cards_by_key:
            self.scroll_area.ensureWidgetVisible(self._cards_by_key[project_key])

    def set_filter(self, filter_key: str) -> None:
        if filter_key not in self._filter_buttons:
            return
        self._filter_buttons[filter_key].setChecked(True)
        self._set_filter(filter_key)

    def pinned_project_keys(self) -> list[str]:
        return list(self._pinned_keys)

    def visible_project_keys(self) -> list[str]:
        return list(self._visible_keys)

    def section_titles(self) -> list[str]:
        return list(self._section_titles)

    def move_pinned_project(self, project_key: str, direction: str) -> bool:
        keys = self.pinned_project_keys()
        if len(keys) < 2 or project_key not in keys:
            return False
        idx = keys.index(project_key)
        if direction in ("up", "left"):
            reordered = _compute_reordered_keys(keys, idx, idx - 1)
        elif direction in ("down", "right"):
            reordered = _compute_reordered_keys(keys, idx, idx + 2)
        elif direction == "top":
            reordered = _compute_reordered_keys(keys, idx, 0)
        elif direction == "bottom":
            reordered = _compute_reordered_keys(keys, idx, len(keys))
        else:
            return False
        if reordered is None:
            return False
        self.pinned_reordered.emit(reordered)
        return True

    def invalidate_icon_cache(self, project_key: str | None = None) -> None:
        """Clear cached icon resolution entries (all projects or a single key)."""
        if project_key is None:
            self._icon_res_cache.clear()
            return
        stale = [k for k in self._icon_res_cache if k[0] == project_key]
        for k in stale:
            self._icon_res_cache.pop(k, None)

    def _get_icon_resolution(self, entry: ProjectEntry) -> ProjectIconResolution:
        custom_icon = self._custom_icons.get(entry.key)
        cache_key = (entry.key, custom_icon)
        cached = self._icon_res_cache.get(cache_key)
        if cached is not None:
            return cached
        res = resolve_project_icon(entry.path, entry.stack_tags, custom_icon=custom_icon)
        self._icon_res_cache[cache_key] = res
        return res

    def _folder_for_project_key(self, project_key: str) -> ProjectFolderDef | None:
        for folder in self._folders:
            if project_key in folder.project_keys:
                return folder
        return None

    def _folder_map_by_project(self) -> dict[str, ProjectFolderDef]:
        mapping: dict[str, ProjectFolderDef] = {}
        for folder in self._folders:
            for key in folder.project_keys:
                mapping[key] = folder
        return mapping

    def _resolve_folder_members(
        self,
        pool: Sequence[ProjectEntry],
    ) -> dict[str, list[ProjectEntry]]:
        by_key = {p.key: p for p in pool}
        return {
            folder.id: [by_key[k] for k in folder.project_keys if k in by_key]
            for folder in self._folders
        }

    def _ordered_pinned_items(
        self,
        standalone_pinned: Sequence[ProjectEntry],
        pinned_folders: Sequence[ProjectFolderDef],
    ) -> list[tuple[str, ProjectEntry | ProjectFolderDef]]:
        rank = {tok: idx for idx, tok in enumerate(self._pinned_order)}
        items: list[tuple[str, ProjectEntry | ProjectFolderDef]] = [
            (p.key, p) for p in standalone_pinned
        ]
        items.extend((make_folder_pin_token(f.id), f) for f in pinned_folders)
        items.sort(
            key=lambda pair: (
                rank.get(pair[0], 10_000),
                0 if isinstance(pair[1], ProjectFolderDef) else 1,
                pair[1].name.casefold(),
            )
        )
        return items

    def reorder_pinned_in_place(
        self,
        projects: Sequence[ProjectEntry],
        *,
        folders: Sequence[ProjectFolderDef] | None = None,
        pinned_order: Sequence[str] | None = None,
    ) -> bool:
        """Reorder existing pinned project/folder cards in-place without rebuilding the wall."""
        if folders is not None:
            self._folders = list(folders)
        if pinned_order is not None:
            self._pinned_order = list(pinned_order)

        pinned_pair = self._section_ids.get(_PINNED_GROUP_ID)
        if pinned_pair is None:
            return False
        grid, old_cards = pinned_pair
        grouped_keys = {k for f in self._folders for k in f.project_keys}
        standalone_pinned = [
            p
            for p in projects
            if p.pinned and p.key not in grouped_keys and p.key in self._cards_by_key
        ]
        pinned_folders = [
            f
            for f in self._folders
            if f.pinned and make_folder_pin_token(f.id) in self._pinned_widgets_by_token
        ]
        ordered = self._ordered_pinned_items(standalone_pinned, pinned_folders)
        new_tokens = [tok for tok, _obj in ordered]
        if set(new_tokens) != set(self._pinned_keys) or len(new_tokens) != len(old_cards):
            return False

        self._projects = list(projects)
        self._pinned_keys = new_tokens
        pinned_set = set(new_tokens)
        non_pinned_visible = [k for k in self._visible_keys if k not in pinned_set]
        self._visible_keys = [
            *[tok for tok, obj in ordered if isinstance(obj, ProjectEntry)],
            *non_pinned_visible,
        ]

        reordered_cards: list[QWidget] = []
        proj_by_key = {p.key: p for p in projects}
        for tok, obj in ordered:
            widget = self._pinned_widgets_by_token[tok]
            if isinstance(widget, _ProjectGameCard) and isinstance(obj, ProjectEntry):
                widget.entry = proj_by_key.get(obj.key, obj)
            reordered_cards.append(widget)

        cols = self._current_columns
        for card in old_cards:
            grid.removeWidget(card)
        for col in range(_MAX_COLUMNS):
            grid.setColumnStretch(col, 1 if col < cols else 0)
        for idx, card in enumerate(reordered_cards):
            if isinstance(card, (_ProjectGameCard, _ProjectFolderCard)):
                card.pinned_index = idx
            row, col = divmod(idx, cols)
            grid.addWidget(card, row, col)
        grid.invalidate()

        new_pair = (grid, reordered_cards)
        self._section_ids[_PINNED_GROUP_ID] = new_pair
        self._section_grids = [new_pair if g is grid else (g, c) for g, c in self._section_grids]
        return True

    def reorder_pinned_drop(self, from_index: int, insert_index: int) -> bool:
        reordered = _compute_reordered_keys(self.pinned_project_keys(), from_index, insert_index)
        if reordered is None:
            return False
        self.pinned_reordered.emit(reordered)
        return True

    def reorder_open_folder_drop(self, from_index: int, insert_index: int) -> bool:
        if self._open_folder_id is None:
            return False
        reordered = _compute_reordered_keys(self._open_folder_keys, from_index, insert_index)
        if reordered is None:
            return False
        self.folder_projects_reordered.emit(self._open_folder_id, reordered)
        return True

    # ==================== Responsive Layout ====================

    def _compute_available_grid_width(self) -> int:
        """Compute width using outer frame minus scrollbar reserve to avoid toggle oscillation."""
        outer_margins = self._outer.contentsMargins()
        wall_margins = self._wall_layout.contentsMargins()
        sb_extent = self.style().pixelMetric(QStyle.PixelMetric.PM_ScrollBarExtent, None, self)
        base_w = self.scroll_area.width()
        if base_w <= 0:
            base_w = self.width() - outer_margins.left() - outer_margins.right()
        if base_w <= 0:
            return 0
        return max(1, base_w - sb_extent - wall_margins.left() - wall_margins.right() - 2)

    def _reflow_section_grids(self, columns: int) -> None:
        self._current_columns = columns
        for grid, cards in self._section_grids:
            for card in cards:
                grid.removeWidget(card)
            for col in range(_MAX_COLUMNS):
                grid.setColumnStretch(col, 1 if col < columns else 0)
            for idx, card in enumerate(cards):
                row, col = divmod(idx, columns)
                grid.addWidget(card, row, col)
            grid.invalidate()

    def _update_responsive_chrome(self) -> None:
        w = self.width()
        horiz = 16 if w < 860 else 28
        self._outer.setContentsMargins(horiz, 18 if w < 860 else 22, horiz, 12)
        self._subtitle_label.setVisible(w >= 860)
        self._hint_label.setVisible(w >= 1060)
        self._chips_wrap.updateGeometry()
        if self._selection_bar.isVisible():
            self._selection_bar.reposition()

    def resizeEvent(self, event: QResizeEvent) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._update_responsive_chrome()
        target_cols = compute_card_columns(self._compute_available_grid_width())
        if target_cols != self._current_columns:
            self._reflow_section_grids(target_cols)

    # ==================== Internals ====================

    def _set_filter(self, filter_key: str) -> None:
        self._active_filter = filter_key
        self._rebuild_wall(preserve_scroll=False)

    def _update_freshness_banner(self) -> None:
        if self._sync_in_progress:
            return
        total = len(self._projects)
        unsynced = sum(1 for p in self._projects if p.key not in self._summaries)
        label, tip = format_sync_freshness(
            self._last_synced_at,
            unsynced_count=unsynced,
            total_count=total,
        )
        self._freshness_label.setText(label)
        self._freshness_label.setToolTip(tip)

    def _matches_filter(self, entry: ProjectEntry) -> bool:
        query = self.search_input.text().strip().casefold()
        if query:
            hay = " ".join((entry.name, entry.category, " ".join(entry.stack_tags))).casefold()
            if query not in hay:
                return False

        summary = self._summaries.get(entry.key)
        if self._active_filter == "pinned":
            return entry.pinned
        if self._active_filter == "running":
            st = self._alive_statuses.get(entry.key)
            return bool(st and st.alive)
        if self._active_filter == "dirty":
            return bool(summary and summary.is_repo and summary.changed_count > 0)
        if self._active_filter == "sync":
            return bool(summary and summary.is_repo and (summary.ahead > 0 or summary.behind > 0))
        if self._active_filter == "remote":
            return bool(summary and summary.is_repo and summary.has_remote)
        if self._active_filter == "local":
            return bool(summary and summary.is_repo and not summary.has_remote)
        return True

    def _update_filter_counts(self) -> None:
        total = len(self._projects)
        pinned = sum(1 for p in self._projects if p.pinned)
        running = sum(
            1 for p in self._projects if (st := self._alive_statuses.get(p.key)) and st.alive
        )
        dirty = sum(
            1
            for p in self._projects
            if (s := self._summaries.get(p.key)) and s.is_repo and s.changed_count > 0
        )
        sync = sum(
            1
            for p in self._projects
            if (s := self._summaries.get(p.key)) and s.is_repo and (s.ahead > 0 or s.behind > 0)
        )
        remote = sum(
            1
            for p in self._projects
            if (s := self._summaries.get(p.key)) and s.is_repo and s.has_remote
        )
        local = sum(
            1
            for p in self._projects
            if (s := self._summaries.get(p.key)) and s.is_repo and not s.has_remote
        )
        self._filter_buttons["all"].setText(f"All · {total}")
        self._filter_buttons["pinned"].setText(f"✦ Pinned · {pinned}")
        self._filter_buttons["running"].setText(f"● Running · {running}")
        self._filter_buttons["dirty"].setText(f"● Dirty · {dirty}")
        self._filter_buttons["sync"].setText(f"⇅ Sync · {sync}")
        self._filter_buttons["remote"].setText(f"☁ Remote · {remote}")
        self._filter_buttons["local"].setText(f"◌ Local only · {local}")
        self._chips_wrap.updateGeometry()

    # ==================== Explorer Multi-Select & Marquee ====================

    @property
    def has_selection(self) -> bool:
        """Return True when one or more wall cards are currently selected."""
        return len(self._selected_tokens) > 0

    def selected_wall_tokens(self) -> list[str]:
        """Return currently selected wall tokens (project keys and/or `folder:<id>`)."""
        return list(self._selected_tokens)

    def selected_project_keys(self) -> list[str]:
        """Return only project keys from the current selection."""
        return [tok for tok in self._selected_tokens if not tok.startswith("folder:")]

    def selected_folder_ids(self) -> list[str]:
        """Return only folder IDs from the current selection."""
        return [tok[len("folder:") :] for tok in self._selected_tokens if tok.startswith("folder:")]

    def _is_token_selected(self, token: str) -> bool:
        return token in self._selected_tokens

    def _drag_keys_for_project(self, project_key: str) -> list[str]:
        if project_key in self._selected_tokens:
            proj_keys = self.selected_project_keys()
            if project_key in proj_keys:
                return proj_keys
        return [project_key]

    def _apply_selection_visuals(self) -> None:
        sel_set = set(self._selected_tokens)
        for key, card in self._cards_by_key.items():
            card.set_multi_selected(key in sel_set)
        for fid, fcard in self._folder_cards_by_id.items():
            fcard.set_multi_selected(make_folder_pin_token(fid) in sel_set)

        proj_keys = self.selected_project_keys()
        grouped_keys = {k for f in self._folders for k in f.project_keys}
        has_grouped = any(k in grouped_keys for k in proj_keys)
        self._selection_bar.update_state(
            total_count=len(self._selected_tokens),
            project_count=len(proj_keys),
            has_grouped_project=has_grouped,
            folders=self._folders,
            categories=self._categories,
            routines=self._routines,
        )

    def select_tokens(self, tokens: Sequence[str]) -> None:
        """Replace current wall selection with the given visible tokens."""
        visible_set = set(self._ordered_wall_tokens)
        ordered: list[str] = []
        seen: set[str] = set()
        for tok in tokens:
            if tok in seen:
                continue
            if not visible_set or tok in visible_set:
                seen.add(tok)
                ordered.append(tok)
        self._selected_tokens = ordered
        if ordered:
            self._selection_anchor = ordered[-1]
        self._apply_selection_visuals()

    def clear_selection(self) -> None:
        """Clear all selected cards and hide the floating batch selection bar."""
        if not self._selected_tokens and not self._selection_bar.isVisible():
            return
        self._selected_tokens = []
        self._selection_anchor = None
        self._apply_selection_visuals()

    def select_all_visible(self) -> None:
        """Select every currently visible project/folder card on the wall (Ctrl+A)."""
        self.select_tokens(self._ordered_wall_tokens)

    def activate_selected(self) -> bool:
        """Open the single selected project or folder (Enter/Return)."""
        if len(self._selected_tokens) != 1:
            return False
        tok = self._selected_tokens[0]
        if tok.startswith("folder:"):
            return self.open_folder(tok[len("folder:") :])
        if tok in self._cards_by_key:
            self.project_selected.emit(tok)
            return True
        return False

    def _on_project_activated(self, project_key: str) -> None:
        self.clear_selection()
        self.project_selected.emit(project_key)

    def _on_card_selection_event(self, token: str, modifiers: object) -> None:
        mods = modifiers if isinstance(modifiers, Qt.KeyboardModifier) else Qt.KeyboardModifier(0)
        ctrl = bool(mods & Qt.KeyboardModifier.ControlModifier)
        shift = bool(mods & Qt.KeyboardModifier.ShiftModifier)

        if (
            shift
            and self._selection_anchor in self._ordered_wall_tokens
            and (token in self._ordered_wall_tokens)
        ):
            a_idx = self._ordered_wall_tokens.index(self._selection_anchor)
            b_idx = self._ordered_wall_tokens.index(token)
            lo, hi = (a_idx, b_idx) if a_idx <= b_idx else (b_idx, a_idx)
            rng = self._ordered_wall_tokens[lo : hi + 1]
            if ctrl:
                merged = list(dict.fromkeys([*self._selected_tokens, *rng]))
                self._selected_tokens = merged
            else:
                self._selected_tokens = rng
            self._apply_selection_visuals()
            return

        if ctrl:
            if token in self._selected_tokens:
                self._selected_tokens = [t for t in self._selected_tokens if t != token]
            else:
                self._selected_tokens = [*self._selected_tokens, token]
            self._selection_anchor = token
            self._apply_selection_visuals()
            return

        self._selected_tokens = [token]
        self._selection_anchor = token
        self._apply_selection_visuals()

    def _on_wall_empty_clicked(self, modifiers: object) -> None:
        mods = modifiers if isinstance(modifiers, Qt.KeyboardModifier) else Qt.KeyboardModifier(0)
        if not (mods & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier)):
            self.clear_selection()

    def _on_wall_empty_double_clicked(self) -> None:
        if self._open_folder_id is not None:
            self.close_folder()

    def _on_marquee_started(self, modifiers: object) -> None:
        mods = modifiers if isinstance(modifiers, Qt.KeyboardModifier) else Qt.KeyboardModifier(0)
        self._last_marquee_mods = mods
        if mods & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier):
            self._marquee_base_selection = list(self._selected_tokens)
        else:
            self._marquee_base_selection = []
        self._auto_scroll_timer.start()

    def _on_marquee_updated(self, rect: QRect, modifiers: object) -> None:
        mods = modifiers if isinstance(modifiers, Qt.KeyboardModifier) else Qt.KeyboardModifier(0)
        self._last_marquee_rect = rect
        self._last_marquee_mods = mods
        self.select_by_marquee_rect(
            rect, modifiers=mods, base_selection=self._marquee_base_selection
        )

    def _on_marquee_finished(self) -> None:
        self._auto_scroll_timer.stop()
        self._last_marquee_rect = None
        self._marquee_base_selection = []

    def _on_marquee_auto_scroll(self) -> None:
        if not self._wall_host.is_marquee_active():
            self._auto_scroll_timer.stop()
            return
        viewport = self.scroll_area.viewport()
        vp_pos = viewport.mapFromGlobal(self.cursor().pos())
        margin = 28
        vbar = self.scroll_area.verticalScrollBar()
        delta = 0
        if vp_pos.y() < margin:
            delta = -max(4, (margin - vp_pos.y()) // 2)
        elif vp_pos.y() > viewport.height() - margin:
            delta = max(4, (vp_pos.y() - (viewport.height() - margin)) // 2)
        if delta != 0:
            vbar.setValue(vbar.value() + delta)

    def select_by_marquee_rect(
        self,
        rect_in_wall: QRect,
        *,
        modifiers: Qt.KeyboardModifier = Qt.KeyboardModifier.NoModifier,
        base_selection: Sequence[str] | None = None,
    ) -> list[str]:
        """Hit-test visible cards against a marquee rectangle in `_wall_host` coordinates."""
        hits: list[str] = []
        norm_rect = rect_in_wall.normalized()
        for token in self._ordered_wall_tokens:
            if token.startswith("folder:"):
                widget: QWidget | None = self._folder_cards_by_id.get(token[len("folder:") :])
            else:
                widget = self._cards_by_key.get(token)
            if widget is None or not widget.isVisible():
                continue
            card_rect = QRect(widget.mapTo(self._wall_host, QPoint(0, 0)), widget.size())
            if card_rect.intersects(norm_rect):
                hits.append(token)

        base = list(self._selected_tokens if base_selection is None else base_selection)
        if modifiers & Qt.KeyboardModifier.ControlModifier:
            result = list(base)
            hit_set = set(hits)
            result = [t for t in result if t not in hit_set]
            base_set = set(base)
            result.extend(t for t in hits if t not in base_set)
        elif modifiers & Qt.KeyboardModifier.ShiftModifier:
            result = list(dict.fromkeys([*base, *hits]))
        else:
            result = hits

        self._selected_tokens = result
        if hits:
            self._selection_anchor = hits[-1]
        self._apply_selection_visuals()
        return list(result)

    def _emit_batch_folder_assign(self, folder_id: object) -> None:
        proj_keys = self.selected_project_keys()
        if proj_keys:
            self.batch_folder_assigned.emit(proj_keys, folder_id)
            self.clear_selection()

    def _emit_batch_pin(self, pinned: bool) -> None:
        if self._selected_tokens:
            self.batch_pin_requested.emit(list(self._selected_tokens), pinned)
            self.clear_selection()

    def _emit_batch_category(self, category_label: str) -> None:
        proj_keys = self.selected_project_keys()
        if proj_keys:
            self.batch_category_reassigned.emit(proj_keys, category_label)
            self.clear_selection()

    def _emit_batch_sync(self) -> None:
        proj_keys = self.selected_project_keys()
        if proj_keys:
            self.batch_sync_requested.emit(proj_keys)

    def _emit_batch_add_to_routine(self, routine_id: object, mode: str) -> None:
        proj_keys = self.selected_project_keys()
        if proj_keys:
            self.add_projects_to_routine_requested.emit(routine_id, proj_keys, mode)

    def _populate_add_to_routine_menu(self, parent_menu: QMenu, proj_keys: list[str]) -> None:
        keys = list(dict.fromkeys(proj_keys))
        if not keys:
            return
        sub = parent_menu.addMenu("⚡ 加入 Routine")
        for r in self._routines:
            r_menu = sub.addMenu(f"⚡ {r.name}")
            r_menu.addAction(
                "加入 Open 開啟（並開啟編輯器）",
                lambda _c=False, rid=r.id, ks=keys: self.add_projects_to_routine_requested.emit(
                    rid, ks, "open"
                ),
            )
            r_menu.addAction(
                "加入 Sync && Pull",
                lambda _c=False, rid=r.id, ks=keys: self.add_projects_to_routine_requested.emit(
                    rid, ks, "sync"
                ),
            )
        if self._routines:
            sub.addSeparator()
        sub.addAction(
            "＋ 用選取項目建立新 Routine (Open)…",
            lambda _c=False, ks=keys: self.add_projects_to_routine_requested.emit(None, ks, "open"),
        )
        sub.addAction(
            "＋ 用選取項目建立新 Routine (Sync)…",
            lambda _c=False, ks=keys: self.add_projects_to_routine_requested.emit(None, ks, "sync"),
        )

    def _emit_batch_hide(self) -> None:
        proj_keys = self.selected_project_keys()
        if proj_keys:
            self.batch_hide_requested.emit(proj_keys)
            self.clear_selection()

    def _prompt_folder_from_selection(self) -> None:
        proj_keys = self.selected_project_keys()
        if not proj_keys:
            return
        by_key = {p.key: p for p in self._projects}
        names = [by_key[k].name for k in proj_keys if k in by_key]
        suggested = suggest_folder_name(names)
        self._prompt_new_folder(proj_keys, suggested_name=suggested)

    def _prompt_merge_batch(self, target_key: str, batch_keys: list[str]) -> None:
        all_keys = list(dict.fromkeys([target_key, *batch_keys]))
        if len(all_keys) < 2:
            return
        existing_folder = self._folder_for_project_key(target_key)
        if existing_folder is not None:
            others = [k for k in all_keys if k != target_key]
            self.batch_folder_assigned.emit(others, existing_folder.id)
            self.clear_selection()
            return
        by_key = {p.key: p for p in self._projects}
        names = [by_key[k].name for k in all_keys if k in by_key]
        self._prompt_new_folder(all_keys, suggested_name=suggest_folder_name(names))

    def _open_batch_context_menu(self, global_pos: QPoint) -> None:
        proj_keys = self.selected_project_keys()
        menu = QMenu(self)
        title_act = menu.addAction(f"已選取 {len(self._selected_tokens)} 個項目")
        title_act.setEnabled(False)
        menu.addSeparator()

        if proj_keys:
            menu.addAction(
                f"📁 建立資料夾（收納 {len(proj_keys)} 個專案）…",
                self._prompt_folder_from_selection,
            )
            move_menu = menu.addMenu("📂 移入資料夾")
            for folder in self._folders:
                move_menu.addAction(
                    folder.name,
                    lambda _c=False, fid=folder.id: self._emit_batch_folder_assign(fid),
                )
            grouped_keys = {k for f in self._folders for k in f.project_keys}
            if any(k in grouped_keys for k in proj_keys):
                if self._folders:
                    move_menu.addSeparator()
                move_menu.addAction(
                    "↩ 移出資料夾",
                    lambda: self._emit_batch_folder_assign(None),
                )
            if not move_menu.actions():
                empty_act = move_menu.addAction("（尚無資料夾）")
                empty_act.setEnabled(False)
            menu.addSeparator()

        menu.addAction("★ 全部釘選至最愛", lambda: self._emit_batch_pin(True))
        menu.addAction("☆ 全部取消釘選", lambda: self._emit_batch_pin(False))

        if proj_keys:
            cat_menu = menu.addMenu("變更分類")
            for cat in self._categories:
                cat_menu.addAction(
                    cat.label,
                    lambda _c=False, lbl=cat.label: self._emit_batch_category(lbl),
                )
            menu.addAction("↻ 批次同步 Git 狀態", self._emit_batch_sync)
            self._populate_add_to_routine_menu(menu, proj_keys)
            menu.addSeparator()
            menu.addAction("從清單隱藏選取專案", self._emit_batch_hide)

        menu.addSeparator()
        menu.addAction("取消選取 (Esc)", self.clear_selection)
        menu.exec(global_pos)

    def _clear_wall(self) -> None:
        _dispose_layout_items(self._wall_layout)
        self._cards_by_key.clear()
        self._folder_cards_by_id.clear()
        self._pinned_widgets_by_token.clear()
        self._section_grids.clear()
        self._section_ids.clear()
        self._visible_keys.clear()
        self._visible_folder_ids.clear()
        self._ordered_wall_tokens.clear()
        self._pinned_keys.clear()
        self._open_folder_keys.clear()
        self._section_titles.clear()

    def _rebuild_wall(self, *, preserve_scroll: bool = True) -> None:
        self._wall_host.reset_interaction()
        vbar = self.scroll_area.verticalScrollBar()
        saved_scroll = vbar.value() if preserve_scroll else 0
        self._current_columns = compute_card_columns(self._compute_available_grid_width())
        self._clear_wall()

        if not self._projects:
            empty_card = QFrame()
            empty_card.setObjectName("dossierCard")
            el = QVBoxLayout(empty_card)
            el.setContentsMargins(28, 36, 28, 36)
            el.setSpacing(10)
            el.setAlignment(Qt.AlignmentFlag.AlignCenter)
            t_lbl = QLabel("尚未設定工作區資料夾")
            t_lbl.setObjectName("heroTitle")
            h_lbl = QLabel("新增一個或多個專案根目錄，即可打造你的開發專案啟動庫。")
            h_lbl.setObjectName("mutedText")
            cta = QPushButton("+ 新增工作區根目錄")
            cta.setProperty("variant", "primary")
            cta.clicked.connect(self.add_root_requested.emit)
            el.addWidget(t_lbl, 0, Qt.AlignmentFlag.AlignCenter)
            el.addWidget(h_lbl, 0, Qt.AlignmentFlag.AlignCenter)
            el.addWidget(cta, 0, Qt.AlignmentFlag.AlignCenter)
            self._wall_layout.addWidget(empty_card)
            self._wall_layout.addStretch(1)
            return

        query = self.search_input.text().strip().casefold()
        is_flat_filter = bool(query) or self._active_filter in (
            "running",
            "dirty",
            "sync",
            "remote",
            "local",
        )
        folder_by_project = self._folder_map_by_project()

        # Case 1: Opened virtual folder drill-in view
        if self._open_folder_id is not None and not is_flat_filter:
            folder = next((f for f in self._folders if f.id == self._open_folder_id), None)
            if folder is not None:
                self._render_opened_folder_view(folder)
                self._wall_layout.addStretch(1)
                if preserve_scroll:
                    vbar.setValue(min(saved_scroll, vbar.maximum()))
                return
            self._open_folder_id = None

        visible = [p for p in self._projects if self._matches_filter(p)]

        # Case 2: Active search query or status filter -> surface inner projects directly
        if is_flat_filter:
            matching_folders: list[ProjectFolderDef] = []
            if query and self._active_filter in ("all", "pinned"):
                matching_folders = [
                    f
                    for f in self._folders
                    if query in f.name.casefold() and (self._active_filter == "all" or f.pinned)
                ]
            if not visible and not matching_folders:
                none_lbl = QLabel("沒有符合目前搜尋與篩選條件的專案。")
                none_lbl.setObjectName("mutedText")
                none_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
                none_lbl.setContentsMargins(0, 48, 0, 48)
                self._wall_layout.addWidget(none_lbl)
                self._wall_layout.addStretch(1)
                return

            if matching_folders:
                members_by_folder = self._resolve_folder_members(self._projects)
                self._add_mixed_section(
                    "MATCHING_FOLDERS",
                    f"📁 符合的資料夾 ({len(matching_folders)})",
                    [(make_folder_pin_token(f.id), f) for f in matching_folders],
                    members_by_folder=members_by_folder,
                    folder_by_project=folder_by_project,
                    is_pinned_group=False,
                )

            if visible:
                self._add_mixed_section(
                    "SEARCH_RESULTS",
                    f"符合的專案 ({len(visible)})",
                    [(p.key, p) for p in visible],
                    members_by_folder={},
                    folder_by_project=folder_by_project,
                    is_pinned_group=False,
                    show_folder_tag=True,
                )

            self._wall_layout.addStretch(1)
            if preserve_scroll:
                vbar.setValue(min(saved_scroll, vbar.maximum()))
            return

        # Case 3: Default root wall (group projects inside virtual App-Dock Folder Cards)
        members_by_folder = self._resolve_folder_members(self._projects)
        grouped_keys = {k for f in self._folders for k in f.project_keys}
        standalone_projects = [p for p in self._projects if p.key not in grouped_keys]

        pinned_projects = [p for p in standalone_projects if p.pinned]
        pinned_folders = [f for f in self._folders if f.pinned]
        if self._active_filter == "pinned":
            pinned_items = self._ordered_pinned_items(pinned_projects, pinned_folders)
            if not pinned_items:
                none_lbl = QLabel("尚無釘選的專案或資料夾。")
                none_lbl.setObjectName("mutedText")
                none_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
                none_lbl.setContentsMargins(0, 48, 0, 48)
                self._wall_layout.addWidget(none_lbl)
                self._wall_layout.addStretch(1)
                return
            self._pinned_keys = [tok for tok, _obj in pinned_items]
            self._add_mixed_section(
                _PINNED_GROUP_ID,
                f"✦ PINNED FAVORITES ({len(pinned_items)})",
                pinned_items,
                members_by_folder=members_by_folder,
                folder_by_project=folder_by_project,
                is_pinned_group=True,
            )
            self._wall_layout.addStretch(1)
            if preserve_scroll:
                vbar.setValue(min(saved_scroll, vbar.maximum()))
            return

        pinned_items = self._ordered_pinned_items(pinned_projects, pinned_folders)
        if pinned_items:
            self._pinned_keys = [tok for tok, _obj in pinned_items]
            self._add_mixed_section(
                _PINNED_GROUP_ID,
                f"✦ PINNED FAVORITES ({len(pinned_items)})",
                pinned_items,
                members_by_folder=members_by_folder,
                folder_by_project=folder_by_project,
                is_pinned_group=True,
            )

        by_category: dict[str, list[tuple[str, ProjectEntry | ProjectFolderDef]]] = {}
        for folder in self._folders:
            if folder.pinned:
                continue
            members = members_by_folder.get(folder.id, [])
            cat = folder.category or (members[0].category if members else DEFAULT_CATEGORY)
            by_category.setdefault(cat, []).append((make_folder_pin_token(folder.id), folder))
        for proj in standalone_projects:
            if proj.pinned:
                continue
            by_category.setdefault(proj.category, []).append((proj.key, proj))

        ordered_labels = [c.label for c in self._categories]
        for label in sorted(by_category, key=str.casefold):
            if label not in ordered_labels:
                ordered_labels.append(label)

        for label in ordered_labels:
            items = by_category.get(label)
            if not items:
                continue
            self._add_mixed_section(
                label,
                f"{label} ({len(items)})",
                items,
                members_by_folder=members_by_folder,
                folder_by_project=folder_by_project,
                is_pinned_group=False,
            )

        self._wall_layout.addStretch(1)
        if preserve_scroll:
            vbar.setValue(min(saved_scroll, vbar.maximum()))

    def _render_opened_folder_view(self, folder: ProjectFolderDef) -> None:
        members_by_folder = self._resolve_folder_members(self._projects)
        members = members_by_folder.get(folder.id, [])
        self._open_folder_keys = [m.key for m in members]
        member_icons = [self._get_icon_resolution(m) for m in members]

        header = QFrame()
        header.setObjectName("dossierCard")
        hl = QHBoxLayout(header)
        hl.setContentsMargins(16, 12, 16, 12)
        hl.setSpacing(12)

        back_btn = QPushButton("← 返回專案總庫")
        back_btn.setProperty("variant", "backPill")
        back_btn.setToolTip("返回專案總庫（也可在空白處左鍵雙擊返回，或按 Esc）")
        back_btn.clicked.connect(self.close_folder)
        hl.addWidget(back_btn)

        icon_lbl = QLabel()
        icon_lbl.setFixedSize(44, 44)
        icon_lbl.setPixmap(
            render_folder_preview_pixmap(
                member_icons, 44, pinned=folder.pinned, tokens=self._tokens
            )
        )
        hl.addWidget(icon_lbl)

        title_lbl = QLabel(folder.name)
        title_font = title_lbl.font()
        title_font.setPointSize(15)
        title_font.setBold(True)
        title_lbl.setFont(title_font)
        hl.addWidget(title_lbl)

        count_badge = QLabel(f"{len(members)} 個專案")
        count_badge.setObjectName("statusPill")
        hl.addWidget(count_badge)
        hl.addStretch(1)

        manage_btn = QPushButton("+ 管理成員 ▾")
        manage_menu = QMenu(manage_btn)
        member_set = set(folder.project_keys)
        for proj in sorted(self._projects, key=lambda p: p.name.casefold()):
            act = manage_menu.addAction(
                proj.name,
                lambda _c=False, pk=proj.key, in_f=(proj.key in member_set), fid=folder.id: (
                    self.project_folder_assigned.emit(pk, None if in_f else fid)
                ),
            )
            act.setCheckable(True)
            act.setChecked(proj.key in member_set)
        manage_btn.setMenu(manage_menu)
        hl.addWidget(manage_btn)

        rename_btn = QPushButton("✎ 重新命名")
        rename_btn.clicked.connect(lambda: self._prompt_rename_folder(folder))
        hl.addWidget(rename_btn)

        pin_btn = QPushButton("★ 已釘選" if folder.pinned else "☆ 釘選")
        pin_btn.clicked.connect(lambda: self.folder_pin_toggled.emit(folder.id, not folder.pinned))
        hl.addWidget(pin_btn)

        del_btn = QPushButton("解散資料夾")
        del_btn.setProperty("variant", "danger")
        del_btn.setToolTip("移除虛擬資料夾，所有專案會回到總庫（不會刪除硬碟檔案）")
        del_btn.clicked.connect(lambda: self.folder_deleted_requested.emit(folder.id))
        hl.addWidget(del_btn)
        self._wall_layout.addWidget(header)

        if not members:
            empty_lbl = QLabel("此資料夾目前沒有專案；可點擊「+ 管理成員 ▾」加入專案。")
            empty_lbl.setObjectName("mutedText")
            empty_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            empty_lbl.setContentsMargins(0, 48, 0, 48)
            self._wall_layout.addWidget(empty_lbl)
            return

        grid_wrap = QWidget()
        grid = QGridLayout(grid_wrap)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(_CARD_SPACING)
        grid.setVerticalSpacing(_CARD_SPACING)
        cols = self._current_columns
        for col in range(_MAX_COLUMNS):
            grid.setColumnStretch(col, 1 if col < cols else 0)

        cards: list[QWidget] = []
        for idx, entry in enumerate(members):
            card = _ProjectGameCard(
                entry,
                self._summaries.get(entry.key),
                self._tokens,
                custom_icon=self._custom_icons.get(entry.key),
                icon_resolution=self._get_icon_resolution(entry),
                alive_status=self._alive_statuses.get(entry.key),
                syncing=entry.key in self._syncing_keys,
                selected=entry.key == self._selected_key,
                pinned_index=None,
                folder_index=idx,
                folder_name=None,
                drag_keys_provider=self._drag_keys_for_project,
                is_selected_provider=self._is_token_selected,
            )
            card.selection_pressed.connect(self._on_card_selection_event)
            card.selection_released.connect(self._on_card_selection_event)
            card.activated.connect(self._on_project_activated)
            card.pin_toggled.connect(self.pin_toggled.emit)
            card.context_menu_requested.connect(self._open_context_menu)
            card.folder_member_drop_requested.connect(self.reorder_open_folder_drop)
            row, col = divmod(idx, cols)
            grid.addWidget(card, row, col)
            self._cards_by_key[entry.key] = card
            self._visible_keys.append(entry.key)
            self._ordered_wall_tokens.append(entry.key)
            cards.append(card)
        self._section_grids.append((grid, cards))
        self._section_ids[f"FOLDER:{folder.id}"] = (grid, cards)
        self._wall_layout.addWidget(grid_wrap)
        self._prune_and_sync_selection()

    def _add_mixed_section(
        self,
        group_id: str,
        display_title: str,
        items: Sequence[tuple[str, ProjectEntry | ProjectFolderDef]],
        *,
        members_by_folder: dict[str, list[ProjectEntry]],
        folder_by_project: dict[str, ProjectFolderDef],
        is_pinned_group: bool,
        show_folder_tag: bool = False,
    ) -> None:
        self._section_titles.append(display_title)
        collapsed = group_id in self._collapsed

        sec_wrap = QWidget()
        sec_layout = QVBoxLayout(sec_wrap)
        sec_layout.setContentsMargins(0, 0, 0, 0)
        sec_layout.setSpacing(10)

        head_row = QHBoxLayout()
        arrow = "▸" if collapsed else "▾"
        head_btn = QPushButton(f"{arrow} {display_title}")
        head_btn.setProperty("variant", "link")
        accent = self._tokens.accent_primary if is_pinned_group else self._tokens.text_secondary
        head_btn.setStyleSheet(
            f"color: {accent}; font-size: 13px; font-weight: 700; padding: 2px 4px;"
        )
        head_btn.clicked.connect(lambda _checked=False, gid=group_id: self._toggle_section(gid))
        head_row.addWidget(head_btn)

        line = QFrame()
        line.setFixedHeight(1)
        line.setStyleSheet(f"background-color: {self._tokens.border_subtle}; border: none;")
        head_row.addWidget(line, 1)
        sec_layout.addLayout(head_row)

        if not collapsed:
            grid = QGridLayout()
            grid.setHorizontalSpacing(_CARD_SPACING)
            grid.setVerticalSpacing(_CARD_SPACING)
            cols = self._current_columns
            for col in range(_MAX_COLUMNS):
                grid.setColumnStretch(col, 1 if col < cols else 0)

            cards: list[QWidget] = []
            for idx, (token, obj) in enumerate(items):
                if isinstance(obj, ProjectFolderDef):
                    members = members_by_folder.get(obj.id, [])
                    member_icons = [self._get_icon_resolution(m) for m in members]
                    disp_cat = obj.category or (
                        members[0].category if members else DEFAULT_CATEGORY
                    )
                    fcard = _ProjectFolderCard(
                        obj,
                        members,
                        member_icons,
                        self._summaries,
                        self._alive_statuses,
                        self._tokens,
                        display_category=disp_cat,
                        pinned_index=idx if is_pinned_group else None,
                        is_selected_provider=self._is_token_selected,
                    )
                    fcard.selection_pressed.connect(self._on_card_selection_event)
                    fcard.selection_released.connect(self._on_card_selection_event)
                    fcard.activated.connect(self.open_folder)
                    fcard.pin_toggled.connect(self.folder_pin_toggled.emit)
                    fcard.context_menu_requested.connect(self._open_folder_context_menu)
                    fcard.pinned_drop_requested.connect(self.reorder_pinned_drop)
                    fcard.project_dropped_into_folder.connect(
                        lambda pk, fid: self.project_folder_assigned.emit(pk, fid)
                    )
                    fcard.projects_dropped_into_folder.connect(
                        lambda keys, fid: self.batch_folder_assigned.emit(keys, fid)
                    )
                    widget: QWidget = fcard
                    self._folder_cards_by_id[obj.id] = fcard
                    self._visible_folder_ids.append(obj.id)
                    self._ordered_wall_tokens.append(token)
                else:
                    parent_folder = folder_by_project.get(obj.key) if show_folder_tag else None
                    pcard = _ProjectGameCard(
                        obj,
                        self._summaries.get(obj.key),
                        self._tokens,
                        custom_icon=self._custom_icons.get(obj.key),
                        icon_resolution=self._get_icon_resolution(obj),
                        alive_status=self._alive_statuses.get(obj.key),
                        syncing=obj.key in self._syncing_keys,
                        selected=obj.key == self._selected_key,
                        pinned_index=idx if is_pinned_group else None,
                        folder_name=parent_folder.name if parent_folder is not None else None,
                        drag_keys_provider=self._drag_keys_for_project,
                        is_selected_provider=self._is_token_selected,
                    )
                    pcard.selection_pressed.connect(self._on_card_selection_event)
                    pcard.selection_released.connect(self._on_card_selection_event)
                    pcard.activated.connect(self._on_project_activated)
                    pcard.pin_toggled.connect(self.pin_toggled.emit)
                    pcard.context_menu_requested.connect(self._open_context_menu)
                    pcard.pinned_drop_requested.connect(self.reorder_pinned_drop)
                    pcard.merge_projects_requested.connect(self._prompt_merge_projects)
                    pcard.merge_batch_requested.connect(self._prompt_merge_batch)
                    widget = pcard
                    self._cards_by_key[obj.key] = pcard
                    self._visible_keys.append(obj.key)
                    self._ordered_wall_tokens.append(obj.key)

                if is_pinned_group:
                    self._pinned_widgets_by_token[token] = widget
                row, col = divmod(idx, cols)
                grid.addWidget(widget, row, col)
                cards.append(widget)
            self._section_grids.append((grid, cards))
            self._section_ids[group_id] = (grid, cards)
            sec_layout.addLayout(grid)

        self._wall_layout.addWidget(sec_wrap)
        self._prune_and_sync_selection()

    def _prune_and_sync_selection(self) -> None:
        visible_set = set(self._ordered_wall_tokens)
        self._selected_tokens = [tok for tok in self._selected_tokens if tok in visible_set]
        if self._selection_anchor not in visible_set:
            self._selection_anchor = self._selected_tokens[-1] if self._selected_tokens else None
        self._apply_selection_visuals()

    def _toggle_section(self, group_id: str) -> None:
        if group_id in self._collapsed:
            self._collapsed.remove(group_id)
        else:
            self._collapsed.add(group_id)
        self.collapsed_changed.emit(sorted(self._collapsed))
        self._rebuild_wall(preserve_scroll=True)

    def _open_folder_context_menu(self, folder_id: str, global_pos: QPoint) -> None:
        folder = next((f for f in self._folders if f.id == folder_id), None)
        if folder is None:
            return
        token = make_folder_pin_token(folder.id)
        if token in self._selected_tokens and len(self._selected_tokens) >= 2:
            self._open_batch_context_menu(global_pos)
            return
        if token not in self._selected_tokens and self._selected_tokens:
            self.clear_selection()
        menu = QMenu(self)
        menu.addAction("📂 開啟資料夾", lambda: self.open_folder(folder.id))
        if folder.project_keys:
            self._populate_add_to_routine_menu(menu, list(folder.project_keys))
        menu.addSeparator()
        menu.addAction(
            "取消釘選資料夾" if folder.pinned else "釘選資料夾至最愛",
            lambda: self.folder_pin_toggled.emit(folder.id, not folder.pinned),
        )
        if folder.pinned and token in self._pinned_keys and len(self._pinned_keys) >= 2:
            idx = self._pinned_keys.index(token)
            order_menu = menu.addMenu("調整置頂順序")
            if idx > 0:
                order_menu.addAction("← 向前移動", lambda: self.move_pinned_project(token, "left"))
                order_menu.addAction("⇤ 移至最前", lambda: self.move_pinned_project(token, "top"))
            if idx < len(self._pinned_keys) - 1:
                order_menu.addAction("→ 向後移動", lambda: self.move_pinned_project(token, "right"))
                order_menu.addAction(
                    "⇥ 移至最後", lambda: self.move_pinned_project(token, "bottom")
                )

        menu.addAction("✎ 重新命名資料夾…", lambda: self._prompt_rename_folder(folder))
        cat_menu = menu.addMenu("變更分類")
        for cat in self._categories:
            act = cat_menu.addAction(
                cat.label,
                lambda _c=False, lbl=cat.label: self.folder_category_reassigned.emit(
                    folder.id, lbl
                ),
            )
            act.setCheckable(True)
            act.setChecked(cat.label == folder.category)
        menu.addSeparator()
        menu.addAction(
            "✕ 解散資料夾（保留內部專案）",
            lambda: self.folder_deleted_requested.emit(folder.id),
        )
        menu.exec(global_pos)

    def _prompt_new_folder(self, initial_keys: list[str], *, suggested_name: str = "") -> None:
        text, ok = QInputDialog.getText(
            self,
            "新增虛擬資料夾",
            "輸入資料夾名稱（僅在 gitit 內分組，不會搬動硬碟目錄）：",
            text=suggested_name,
        )
        clean = text.strip()
        if ok and clean:
            self.folder_created_requested.emit(clean, initial_keys)

    def _prompt_rename_folder(self, folder: ProjectFolderDef) -> None:
        text, ok = QInputDialog.getText(
            self,
            "重新命名資料夾",
            "輸入新的資料夾名稱：",
            text=folder.name,
        )
        clean = text.strip()
        if ok and clean and clean != folder.name:
            self.folder_renamed_requested.emit(folder.id, clean)

    def _prompt_merge_projects(self, target_key: str, dragged_key: str) -> None:
        if target_key == dragged_key:
            return
        by_key = {p.key: p for p in self._projects}
        target = by_key.get(target_key)
        dragged = by_key.get(dragged_key)
        if target is None or dragged is None:
            return
        # If target is already in a folder, just move dragged project into it directly
        existing_folder = self._folder_for_project_key(target_key)
        if existing_folder is not None:
            self.project_folder_assigned.emit(dragged_key, existing_folder.id)
            return
        default_name = suggest_folder_name([target.name, dragged.name])
        self._prompt_new_folder([target_key, dragged_key], suggested_name=default_name)

    def _open_context_menu(self, project_key: str, global_pos: QPoint) -> None:
        entry = next((p for p in self._projects if p.key == project_key), None)
        if entry is None:
            return
        if entry.key in self._selected_tokens and len(self._selected_tokens) >= 2:
            self._open_batch_context_menu(global_pos)
            return
        if entry.key not in self._selected_tokens and self._selected_tokens:
            self.clear_selection()
        menu = QMenu(self)
        menu.addAction("進入專案舞台", lambda: self.project_selected.emit(entry.key))
        menu.addAction(
            "🚀 背景啟動（防重複啟動）",
            lambda: self.dock_launch_requested.emit(entry.key),
        )
        alive_st = self._alive_statuses.get(entry.key)
        stop_act = menu.addAction(
            "⏹ 停止已追蹤程序",
            lambda: self.dock_stop_requested.emit(entry.key),
        )
        stop_act.setEnabled(
            bool(alive_st and alive_st.alive and alive_st.matched_by == "tracked_pid")
        )
        menu.addAction("🔍 檢查執行狀態 (Alive)", self.check_alive_requested.emit)
        menu.addSeparator()
        menu.addAction("開啟 VS Code", lambda: self.quick_open_requested.emit(entry.key, "editor"))
        menu.addAction(
            "開啟預設 Terminal", lambda: self.quick_open_requested.emit(entry.key, "terminal")
        )
        menu.addAction(
            "  ↳ Windows Terminal (wt)",
            lambda: self.quick_open_requested.emit(entry.key, "wt"),
        )
        menu.addAction(
            "  ↳ CMD (cmd.exe)",
            lambda: self.quick_open_requested.emit(entry.key, "cmd"),
        )
        menu.addAction(
            "  ↳ PowerShell (pwsh)", lambda: self.quick_open_requested.emit(entry.key, "pwsh")
        )
        menu.addAction("開啟資料夾", lambda: self.quick_open_requested.emit(entry.key, "explorer"))
        menu.addAction("同步此專案狀態", lambda: self.sync_project_requested.emit(entry.key))
        self._populate_add_to_routine_menu(menu, [entry.key])
        menu.addSeparator()

        menu.addAction("🎨 更換專案圖示…", lambda: self.change_icon_requested.emit(entry.key))
        reset_act = menu.addAction(
            "還原預設圖示", lambda: self.reset_icon_requested.emit(entry.key)
        )
        reset_act.setEnabled(bool(self._custom_icons.get(entry.key)))
        menu.addAction(
            "✎ 重新命名專案顯示名稱…",
            lambda: self.rename_project_requested.emit(entry.key),
        )
        reset_name_act = menu.addAction(
            "↺ 還原資料夾原名",
            lambda: self.reset_project_name_requested.emit(entry.key),
        )
        reset_name_act.setEnabled(entry.name != entry.path.name)
        menu.addSeparator()

        menu.addAction(
            "取消釘選" if entry.pinned else "釘選至最愛",
            lambda: self.pin_toggled.emit(entry.key, not entry.pinned),
        )
        if entry.pinned and entry.key in self._pinned_keys and len(self._pinned_keys) >= 2:
            idx = self._pinned_keys.index(entry.key)
            order_menu = menu.addMenu("調整置頂順序")
            if idx > 0:
                order_menu.addAction(
                    "← 向前移動", lambda: self.move_pinned_project(entry.key, "left")
                )
                order_menu.addAction(
                    "⇤ 移至最前", lambda: self.move_pinned_project(entry.key, "top")
                )
            if idx < len(self._pinned_keys) - 1:
                order_menu.addAction(
                    "→ 向後移動", lambda: self.move_pinned_project(entry.key, "right")
                )
                order_menu.addAction(
                    "⇥ 移至最後", lambda: self.move_pinned_project(entry.key, "bottom")
                )

        cat_menu = menu.addMenu("變更分類")
        for cat in self._categories:
            act = cat_menu.addAction(
                cat.label,
                lambda _checked=False, lbl=cat.label: self.category_reassigned.emit(entry.key, lbl),
            )
            act.setCheckable(True)
            act.setChecked(cat.label == entry.category)
        cat_menu.addSeparator()
        cat_menu.addAction("+ 新分類…", lambda: self._prompt_new_category(entry.key))

        current_folder = self._folder_for_project_key(entry.key)
        folder_menu = menu.addMenu("📁 資料夾")
        for folder in self._folders:
            f_act = folder_menu.addAction(
                folder.name,
                lambda _c=False, fid=folder.id: self.project_folder_assigned.emit(entry.key, fid),
            )
            f_act.setCheckable(True)
            f_act.setChecked(current_folder is not None and current_folder.id == folder.id)
        if current_folder is not None:
            folder_menu.addSeparator()
            folder_menu.addAction(
                "↩ 移出資料夾",
                lambda: self.project_folder_assigned.emit(entry.key, None),
            )
        folder_menu.addSeparator()
        folder_menu.addAction(
            "+ 新增資料夾並移入…",
            lambda: self._prompt_new_folder([entry.key], suggested_name=entry.name),
        )

        menu.addSeparator()
        menu.addAction("從清單隱藏", lambda: self.hide_requested.emit(entry.key))
        menu.exec(global_pos)

    def _prompt_new_category(self, project_key: str) -> None:
        text, ok = QInputDialog.getText(self, "新增分類", "輸入新的分類名稱：")
        clean = text.strip()
        if ok and clean:
            self.category_reassigned.emit(project_key, clean)
