"""Portfolio sidebar: search, status filter chips, color-coded delegates, context menu."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime

from PySide6.QtCore import QModelIndex, QPoint, QRect, QSize, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QDragEnterEvent,
    QDragMoveEvent,
    QDropEvent,
    QFont,
    QFontMetrics,
    QPainter,
    QPen,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from gitit.git_ops import RepoSummary
from gitit.theme import WORKBENCH_DARK, ThemeTokens
from gitit.workspace import CategoryDef, ProjectEntry

_ROLE_PROJECT_KEY = int(Qt.ItemDataRole.UserRole) + 1
_ROLE_CATEGORY_LABEL = int(Qt.ItemDataRole.UserRole) + 2
_ROLE_ENTRY = int(Qt.ItemDataRole.UserRole) + 3
_ROLE_SUMMARY = int(Qt.ItemDataRole.UserRole) + 4
_ROLE_SYNCING = int(Qt.ItemDataRole.UserRole) + 5
_PINNED_GROUP_ID = "PINNED"


def format_sync_freshness(
    iso_ts: str | None,
    *,
    unsynced_count: int,
    total_count: int,
    now: datetime | None = None,
) -> tuple[str, str]:
    """Return `(compact_label, detailed_tooltip)` describing how fresh Portfolio statuses are."""
    if total_count <= 0:
        return ("尚無專案", "請新增工作區根目錄以掃描專案。")

    if not iso_ts:
        if unsynced_count > 0:
            return (
                f"未全庫同步 · {unsynced_count}/{total_count} 未同步",
                "目前僅顯示已點選過的專案狀態；點擊 ↻ 或「Sync」即可同步全部專案。",
            )
        return (
            f"全部 {total_count} 個專案皆有本地狀態",
            "點擊 ↻ 或「Sync」可立即重新檢查全部專案 Git 狀態。",
        )

    current = now if now is not None else datetime.now().astimezone()
    try:
        synced_dt = datetime.fromisoformat(iso_ts)
        if synced_dt.tzinfo is None:
            synced_dt = synced_dt.replace(tzinfo=current.tzinfo)
        delta_sec = max(0.0, (current - synced_dt).total_seconds())
        exact_str = synced_dt.astimezone(current.tzinfo).strftime("%Y-%m-%d %H:%M:%S")
    except ValueError:
        return (
            "已載入快取狀態",
            "點擊 ↻ 或「Sync」可重新同步全部專案 Git 狀態。",
        )

    if delta_sec < 60:
        rel = "剛剛"
    elif delta_sec < 3600:
        rel = f"{int(delta_sec // 60)} 分鐘前"
    elif delta_sec < 86400:
        rel = f"{int(delta_sec // 3600)} 小時前"
    else:
        rel = f"{int(delta_sec // 86400)} 天前"

    if unsynced_count > 0:
        label = f"快取 · {rel}同步（{unsynced_count} 未同步）"
    else:
        label = f"上次全庫同步：{rel}"

    tip = (
        f"最後全庫同步時間：{exact_str}\n"
        f"已快取：{total_count - unsynced_count}/{total_count} 個專案\n"
        "提示：點選專案會即時刷新該專案；按 ↻ 或 Ctrl+Shift+R 可同步全部。"
    )
    return (label, tip)


def _format_project_tooltip(
    entry: ProjectEntry,
    summary: RepoSummary | None,
    *,
    is_pinned_reorderable: bool = False,
) -> str:
    lines = [str(entry.path), f"Category: {entry.category}"]
    if summary is None:
        lines.append("Git 狀態：尚未同步（點選專案或右鍵「同步此專案狀態」即可更新）")
    elif not summary.is_repo:
        lines.append("Git 狀態：非 Git 倉庫")
    else:
        if summary.has_remote:
            remote_desc = summary.upstream or "origin（已連結遠端，尚未設定 upstream）"
            lines.append(f"遠端狀態：☁ Remote — {remote_desc}")
        else:
            lines.append("遠端狀態：Local only — 僅本機倉庫（尚未 Publish 至 GitHub）")
    if is_pinned_reorderable:
        lines.append("提示：可直接拖曳或右鍵調整置頂順序")
    return "\n".join(lines)


def _compute_reordered_keys(
    keys: Sequence[str],
    from_idx: int,
    insert_idx: int,
) -> list[str] | None:
    """Move item at `from_idx` to gap `insert_idx`, returning new list if changed."""
    items = list(keys)
    n = len(items)
    if n < 2 or from_idx < 0 or from_idx >= n:
        return None
    clamped = max(0, min(insert_idx, n))
    if clamped == from_idx or clamped == from_idx + 1:
        return None
    moved = items.pop(from_idx)
    if from_idx < clamped:
        clamped -= 1
    items.insert(clamped, moved)
    return items if items != list(keys) else None


class PortfolioTreeWidget(QTreeWidget):
    """QTreeWidget allowing safe drag-and-drop reordering strictly within PINNED."""

    pinned_reordered = Signal(list)  # list[str] of normalized project keys

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.setDropIndicatorShown(True)
        self.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.setDefaultDropAction(Qt.DropAction.MoveAction)

    def _pinned_group(self) -> QTreeWidgetItem | None:
        for idx in range(self.topLevelItemCount()):
            group = self.topLevelItem(idx)
            if group is not None and group.data(0, _ROLE_CATEGORY_LABEL) == _PINNED_GROUP_ID:
                return group
        return None

    def _is_draggable_pinned_item(self, item: QTreeWidgetItem | None) -> bool:
        if item is None:
            return False
        parent = item.parent()
        return (
            parent is not None
            and parent.data(0, _ROLE_CATEGORY_LABEL) == _PINNED_GROUP_ID
            and parent.childCount() >= 2
        )

    def startDrag(self, supported_actions: Qt.DropAction) -> None:  # noqa: N802
        if not self._is_draggable_pinned_item(self.currentItem()):
            return
        super().startDrag(supported_actions)

    def _is_valid_pinned_drop_target(self, pos: QPoint) -> bool:
        pinned_group = self._pinned_group()
        if pinned_group is None or not self._is_draggable_pinned_item(self.currentItem()):
            return False
        target = self.itemAt(pos)
        if target is None:
            return False
        return target is pinned_group or target.parent() is pinned_group

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:  # noqa: N802
        if event.source() is self and self._is_draggable_pinned_item(self.currentItem()):
            event.acceptProposedAction()
            return
        event.ignore()

    def dragMoveEvent(self, event: QDragMoveEvent) -> None:  # noqa: N802
        if event.source() is not self or not self._is_valid_pinned_drop_target(
            event.position().toPoint()
        ):
            event.ignore()
            return
        super().dragMoveEvent(event)
        event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent) -> None:  # noqa: N802
        # Never let Qt's default InternalMove mutate/delete rows behind our back
        pinned_group = self._pinned_group()
        dragged = self.currentItem()
        if (
            event.source() is not self
            or pinned_group is None
            or dragged is None
            or dragged.parent() is not pinned_group
        ):
            event.ignore()
            return

        drop_point = event.position().toPoint()
        target = self.itemAt(drop_point)
        if target is None or (target is not pinned_group and target.parent() is not pinned_group):
            event.ignore()
            return

        from_idx = pinned_group.indexOfChild(dragged)
        indicator = self.dropIndicatorPosition()
        if target is pinned_group:
            insert_idx = (
                0
                if indicator == QAbstractItemView.DropIndicatorPosition.AboveItem
                else pinned_group.childCount()
            )
        else:
            target_idx = pinned_group.indexOfChild(target)
            if indicator == QAbstractItemView.DropIndicatorPosition.AboveItem:
                insert_idx = target_idx
            elif indicator == QAbstractItemView.DropIndicatorPosition.BelowItem:
                insert_idx = target_idx + 1
            else:
                rect = self.visualItemRect(target)
                insert_idx = target_idx if drop_point.y() < rect.center().y() else target_idx + 1

        keys = [
            str(pinned_group.child(i).data(0, _ROLE_PROJECT_KEY))
            for i in range(pinned_group.childCount())
        ]
        reordered = _compute_reordered_keys(keys, from_idx, insert_idx)
        event.ignore()
        if reordered is not None:
            self.pinned_reordered.emit(reordered)


class PortfolioItemDelegate(QStyledItemDelegate):
    """Theme-aware renderer giving every project clear semantic status colors and stack pills."""

    def __init__(self, tokens: ThemeTokens, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._tokens = tokens

    def update_theme(self, tokens: ThemeTokens) -> None:
        self._tokens = tokens

    def sizeHint(
        self,
        option: QStyleOptionViewItem,
        index: QModelIndex,
    ) -> QSize:
        entry = index.data(_ROLE_ENTRY)
        if isinstance(entry, ProjectEntry):
            return QSize(option.rect.width(), 52)
        return QSize(option.rect.width(), 28)

    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionViewItem,
        index: QModelIndex,
    ) -> None:
        entry = index.data(_ROLE_ENTRY)
        if not isinstance(entry, ProjectEntry):
            self._paint_category(
                painter, option, str(index.data(Qt.ItemDataRole.DisplayRole) or "")
            )
            return
        summary = index.data(_ROLE_SUMMARY)
        syncing = bool(index.data(_ROLE_SYNCING))
        self._paint_project(
            painter,
            option,
            entry,
            summary if isinstance(summary, RepoSummary) else None,
            syncing=syncing,
        )

    def _paint_category(
        self,
        painter: QPainter,
        option: QStyleOptionViewItem,
        title: str,
    ) -> None:
        painter.save()
        font = QFont(option.font)
        font.setPointSize(9)
        font.setBold(True)
        painter.setFont(font)
        painter.setPen(QColor(self._tokens.text_muted))
        rect = option.rect.adjusted(2, 0, -4, 0)
        painter.drawText(rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, title)
        painter.restore()

    def _paint_project(
        self,
        painter: QPainter,
        option: QStyleOptionViewItem,
        entry: ProjectEntry,
        summary: RepoSummary | None,
        *,
        syncing: bool = False,
    ) -> None:
        t = self._tokens
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        card = option.rect.adjusted(2, 2, -4, -2)
        is_selected = bool(option.state & QStyle.StateFlag.State_Selected)
        is_hover = bool(option.state & QStyle.StateFlag.State_MouseOver)

        if is_selected:
            painter.setBrush(QColor(t.bg_selected))
            painter.setPen(QPen(QColor(t.accent_primary), 1))
            painter.drawRoundedRect(card, t.radius_sm, t.radius_sm)
            rail = QRect(card.left(), card.top() + 6, 3, max(10, card.height() - 12))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(t.accent_primary))
            painter.drawRoundedRect(rail, 1.5, 1.5)
        elif is_hover:
            painter.setBrush(QColor(t.bg_hover))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawRoundedRect(card, t.radius_sm, t.radius_sm)

        pad_l = card.left() + 10
        pad_r = card.right() - 8
        top_y = card.top() + 5
        bot_y = card.top() + 27

        # Right-aligned stack pill on row 1
        pill_left = pad_r
        if entry.stack_tags:
            tag = entry.stack_tags[0]
            tag_font = QFont(option.font)
            tag_font.setPointSize(8)
            tag_fm = QFontMetrics(tag_font)
            pill_w = tag_fm.horizontalAdvance(tag) + 12
            pill_h = 18
            pill_rect = QRect(pad_r - pill_w, top_y, pill_w, pill_h)
            pill_left = pill_rect.left() - 6

            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(t.accent_soft_bg))
            painter.drawRoundedRect(pill_rect, 4, 4)
            painter.setFont(tag_font)
            painter.setPen(QColor(t.status_info))
            painter.drawText(pill_rect, Qt.AlignmentFlag.AlignCenter, tag)

        # Project name on row 1
        name_font = QFont(option.font)
        name_font.setPointSize(10)
        name_font.setBold(is_selected or entry.pinned)
        painter.setFont(name_font)
        painter.setPen(QColor(t.text_primary))
        name_rect = QRect(pad_l, top_y - 1, max(20, pill_left - pad_l), 20)
        elided_name = QFontMetrics(name_font).elidedText(
            entry.name, Qt.TextElideMode.ElideRight, name_rect.width()
        )
        painter.drawText(
            name_rect,
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            elided_name,
        )

        # Row 2: Semantic colored Git / Non-Git status segments
        meta_font = QFont(option.font)
        meta_font.setPointSize(8)
        painter.setFont(meta_font)
        x = pad_l
        max_x = pad_r

        def draw_segment(text: str, color_hex: str, *, bold: bool = False) -> None:
            nonlocal x
            if x >= max_x:
                return
            seg_font = QFont(meta_font)
            seg_font.setBold(bold)
            painter.setFont(seg_font)
            seg_fm = QFontMetrics(seg_font)
            w = seg_fm.horizontalAdvance(text)
            avail = max_x - x
            shown = seg_fm.elidedText(text, Qt.TextElideMode.ElideRight, avail)
            painter.setPen(QColor(color_hex))
            painter.drawText(
                QRect(x, bot_y, avail, 18),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                shown,
            )
            x += min(w, avail)

        if syncing and summary is None:
            draw_segment("syncing…", t.text_muted)
        elif summary is None:
            draw_segment("○ 未同步", t.text_muted)
        elif not summary.is_repo:
            draw_segment("○ Non-Git", t.text_muted)
        else:
            # Right-aligned explicit remote/local-only badge on Row 2 for instant clarity
            badge_font = QFont(option.font)
            badge_font.setPointSize(7)
            badge_font.setBold(not summary.has_remote)
            badge_fm = QFontMetrics(badge_font)
            if summary.has_remote:
                badge_text = "☁ Remote"
                badge_bg = QColor(t.accent_soft_bg)
                badge_border = None
                badge_fg = QColor(t.status_info)
            else:
                badge_text = "Local only"
                badge_bg = QColor(t.bg_elevated)
                badge_border = QColor(t.border_strong)
                badge_fg = QColor(t.text_secondary)

            badge_w = badge_fm.horizontalAdvance(badge_text) + 10
            badge_h = 16
            badge_rect = QRect(pad_r - badge_w, bot_y + 1, badge_w, badge_h)
            max_x = badge_rect.left() - 6

            painter.setBrush(badge_bg)
            painter.setPen(QPen(badge_border, 1) if badge_border is not None else Qt.PenStyle.NoPen)
            painter.drawRoundedRect(badge_rect, 3, 3)
            painter.setFont(badge_font)
            painter.setPen(badge_fg)
            painter.drawText(badge_rect, Qt.AlignmentFlag.AlignCenter, badge_text)

            branch = summary.branch or ("(0 commits)" if not summary.has_commits else "detached")
            draw_segment(branch, t.text_secondary)
            draw_segment(" · ", t.text_muted)
            if summary.changed_count > 0:
                draw_segment(f"● {summary.changed_count} changed", t.status_warning, bold=True)
            else:
                draw_segment("● clean", t.status_success)
            if summary.ahead > 0:
                draw_segment(f" ↑{summary.ahead}", t.status_info, bold=True)
            if summary.behind > 0:
                draw_segment(f" ↓{summary.behind}", t.status_danger, bold=True)

        painter.restore()


class PortfolioPanel(QFrame):
    """Left sidebar listing projects grouped by user-defined categories."""

    project_selected = Signal(str)  # project key
    refresh_requested = Signal()  # full Playnite-style library sync
    sync_project_requested = Signal(str)  # single project on-demand status sync
    init_project_requested = Signal()
    clone_project_requested = Signal()
    add_root_requested = Signal()
    manage_settings_requested = Signal()
    pin_toggled = Signal(str, bool)  # project key, new pinned state
    pinned_reordered = Signal(list)  # list[str] of normalized pinned keys
    category_reassigned = Signal(str, str)  # project key, new category label
    hide_requested = Signal(str)  # project key
    quick_open_requested = Signal(str, str)  # project key, "editor" | "terminal" | "explorer"
    collapsed_changed = Signal(list)  # list[str] collapsed category labels

    def __init__(
        self,
        tokens: ThemeTokens = WORKBENCH_DARK,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("portfolioPanel")
        self.setMinimumWidth(290)
        self.setMaximumWidth(440)

        self._projects: list[ProjectEntry] = []
        self._categories: list[CategoryDef] = []
        self._summaries: dict[str, RepoSummary] = {}
        self._syncing_keys: set[str] = set()
        self._last_synced_at: str | None = None
        self._sync_in_progress = False
        self._root_count = 0
        self._selected_key: str | None = None
        self._collapsed: set[str] = set()
        self._active_filter = "all"
        self._rebuilding = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 10)
        layout.setSpacing(8)

        # Header
        header_row = QHBoxLayout()
        title = QLabel("PORTFOLIO")
        title.setObjectName("sectionTitle")
        header_row.addWidget(title)
        header_row.addStretch(1)

        self._refresh_btn = QPushButton("↻")
        self._refresh_btn.setProperty("variant", "icon")
        self._refresh_btn.setToolTip(
            "同步整個工作區：重新掃描資料夾並更新全部專案 Git 狀態 (Ctrl+Shift+R)"
        )
        self._refresh_btn.clicked.connect(self.refresh_requested.emit)
        header_row.addWidget(self._refresh_btn)

        self._add_btn = QPushButton("+")
        self._add_btn.setProperty("variant", "primary")
        self._add_btn.setToolTip("建立新專案、Clone GitHub 倉庫或新增工作區根目錄")
        self._add_btn.setMinimumWidth(46)
        add_menu = QMenu(self._add_btn)
        add_menu.addAction("✨ 新建專案 (Init Wizard)", self.init_project_requested.emit)
        add_menu.addAction("📥 Clone GitHub 專案", self.clone_project_requested.emit)
        add_menu.addSeparator()
        add_menu.addAction("📁 新增工作區根目錄", self.add_root_requested.emit)
        self._add_btn.setMenu(add_menu)
        header_row.addWidget(self._add_btn)
        layout.addLayout(header_row)

        # Search input
        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("搜尋專案名稱、分類或技術棧… (Ctrl+K)")
        self.search_input.setClearButtonEnabled(True)
        self.search_input.textChanged.connect(
            lambda _text: self._rebuild_tree(preserve_scroll=False)
        )
        layout.addWidget(self.search_input)

        # Filter chips
        chip_row = QHBoxLayout()
        chip_row.setSpacing(6)
        self._filter_group = QButtonGroup(self)
        self._filter_group.setExclusive(True)
        self._filter_buttons: dict[str, QPushButton] = {}
        for key, label in (
            ("all", "All"),
            ("dirty", "Dirty"),
            ("sync", "Sync"),
            ("pinned", "Pinned"),
        ):
            btn = QPushButton(label)
            btn.setCheckable(True)
            btn.setProperty("variant", "chip")
            if key == "all":
                btn.setChecked(True)
            btn.clicked.connect(lambda _checked, k=key: self._set_filter(k))
            self._filter_group.addButton(btn)
            self._filter_buttons[key] = btn
            chip_row.addWidget(btn)
        chip_row.addStretch(1)
        layout.addLayout(chip_row)

        # Calm Sync Freshness Bar (answers "are my cached statuses up to date?" at a glance)
        freshness_row = QHBoxLayout()
        freshness_row.setContentsMargins(2, 0, 2, 0)
        freshness_row.setSpacing(6)
        self._freshness_label = QLabel("未全庫同步")
        self._freshness_label.setObjectName("mutedText")
        self._sync_now_btn = QPushButton("Sync")
        self._sync_now_btn.setProperty("variant", "link")
        self._sync_now_btn.setToolTip("立即同步全部專案 Git 狀態 (Ctrl+Shift+R)")
        self._sync_now_btn.clicked.connect(self.refresh_requested.emit)
        freshness_row.addWidget(self._freshness_label, 1)
        freshness_row.addWidget(self._sync_now_btn)
        layout.addLayout(freshness_row)

        # Empty state card
        self._empty_box = QFrame()
        self._empty_box.setObjectName("card")
        empty_layout = QVBoxLayout(self._empty_box)
        empty_layout.setContentsMargins(14, 16, 14, 16)
        empty_layout.setSpacing(8)
        empty_title = QLabel("尚未設定工作區資料夾")
        empty_title.setObjectName("cardTitle")
        empty_hint = QLabel("新增一個或多個專案根目錄，並自由選擇資料夾結構與分類方式。")
        empty_hint.setObjectName("mutedText")
        empty_hint.setWordWrap(True)
        empty_cta = QPushButton("+ 新增工作區根目錄")
        empty_cta.setProperty("variant", "primary")
        empty_cta.clicked.connect(self.add_root_requested.emit)
        empty_layout.addWidget(empty_title)
        empty_layout.addWidget(empty_hint)
        empty_layout.addWidget(empty_cta)
        self._empty_box.setVisible(False)
        layout.addWidget(self._empty_box)

        # Category + Project tree with theme-aware semantic color delegate
        self.tree = PortfolioTreeWidget()
        self.tree.setObjectName("portfolioTree")
        self.tree.setHeaderHidden(True)
        self.tree.setIndentation(12)
        self.tree.setRootIsDecorated(True)
        self.tree.setUniformRowHeights(False)
        self.tree.setMouseTracking(True)
        self._delegate = PortfolioItemDelegate(tokens, self.tree)
        self.tree.setItemDelegate(self._delegate)
        self.tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._open_context_menu)
        self.tree.itemSelectionChanged.connect(self._on_selection_changed)
        self.tree.itemCollapsed.connect(self._on_group_toggled)
        self.tree.itemExpanded.connect(self._on_group_toggled)
        self.tree.pinned_reordered.connect(self.pinned_reordered.emit)
        layout.addWidget(self.tree, 1)

        # Footer
        footer_row = QHBoxLayout()
        self._footer_label = QLabel("0 projects")
        self._footer_label.setObjectName("mutedText")
        manage_btn = QPushButton("Manage Roots")
        manage_btn.setProperty("variant", "link")
        manage_btn.clicked.connect(self.manage_settings_requested.emit)
        footer_row.addWidget(self._footer_label)
        footer_row.addStretch(1)
        footer_row.addWidget(manage_btn)
        layout.addLayout(footer_row)

    def apply_theme(self, tokens: ThemeTokens) -> None:
        self._delegate.update_theme(tokens)
        self.tree.viewport().update()

    def focus_search(self) -> None:
        self.search_input.setFocus()
        self.search_input.selectAll()

    def set_collapsed_categories(self, labels: Sequence[str]) -> None:
        self._collapsed = set(labels)

    def preload_summaries(
        self,
        summaries: dict[str, RepoSummary],
        *,
        last_synced_at: str | None = None,
    ) -> None:
        """Seed cached Git summaries before rendering so startup needs zero mass re-fetch."""
        self._summaries.update(summaries)
        if last_synced_at is not None:
            self._last_synced_at = last_synced_at
        self._update_freshness_banner()

    def set_last_synced_at(self, iso_ts: str | None) -> None:
        """Record timestamp of the most recent full library sync and update freshness display."""
        self._last_synced_at = iso_ts
        self._update_freshness_banner()

    def cached_summaries(self) -> dict[str, RepoSummary]:
        """Return a snapshot of all currently known project summaries."""
        return dict(self._summaries)

    def set_sync_progress(self, done: int, total: int) -> None:
        """Display calm sync progress while user-initiated full library sync runs."""
        if total > 0 and done < total:
            self._sync_in_progress = True
            self._freshness_label.setText(f"Syncing {done}/{total}…")
            self._sync_now_btn.setEnabled(False)
            self._footer_label.setText(f"Syncing {done}/{total}…")
        else:
            self._sync_in_progress = False
            self._sync_now_btn.setEnabled(True)
            self._footer_label.setText(f"{self._root_count} roots · {len(self._projects)} projects")
            self._update_freshness_banner()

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

    def set_project_syncing(self, project_key: str, syncing: bool) -> None:
        """Mark a single project row as actively syncing (used only during user-requested sync)."""
        if syncing:
            self._syncing_keys.add(project_key)
        else:
            self._syncing_keys.discard(project_key)
        for top_idx in range(self.tree.topLevelItemCount()):
            group = self.tree.topLevelItem(top_idx)
            if group is None:
                continue
            for child_idx in range(group.childCount()):
                item = group.child(child_idx)
                if item is not None and item.data(0, _ROLE_PROJECT_KEY) == project_key:
                    item.setData(0, _ROLE_SYNCING, syncing)
        self.tree.viewport().update()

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
        self._footer_label.setText(f"{root_count} roots · {len(self._projects)} projects")
        self._empty_box.setVisible(len(self._projects) == 0)
        self.tree.setVisible(len(self._projects) > 0)
        self._update_filter_counts()
        self._update_freshness_banner()
        self._rebuild_tree(preserve_scroll=preserve_scroll)

    def update_project_summary(self, project_key: str, summary: RepoSummary) -> None:
        self._summaries[project_key] = summary
        self._syncing_keys.discard(project_key)
        self._update_filter_counts()
        self._update_freshness_banner()
        if self._active_filter in ("dirty", "sync"):
            self._rebuild_tree(preserve_scroll=True)
            return
        self._update_item_data(project_key, summary)

    def select_project_key(self, project_key: str, *, ensure_visible: bool = True) -> None:
        self._selected_key = project_key
        vbar = self.tree.verticalScrollBar()
        saved_scroll = vbar.value()
        was_rebuilding = self._rebuilding
        self._rebuilding = True
        try:
            for top_idx in range(self.tree.topLevelItemCount()):
                group = self.tree.topLevelItem(top_idx)
                if group is None:
                    continue
                for child_idx in range(group.childCount()):
                    item = group.child(child_idx)
                    if item is not None and item.data(0, _ROLE_PROJECT_KEY) == project_key:
                        self.tree.setCurrentItem(item)
                        if not ensure_visible:
                            vbar.setValue(min(saved_scroll, vbar.maximum()))
                        return
        finally:
            self._rebuilding = was_rebuilding

    def pinned_project_keys(self) -> list[str]:
        """Return currently displayed pinned project keys in display order."""
        group = self.tree._pinned_group()
        if group is None:
            return []
        return [
            str(group.child(idx).data(0, _ROLE_PROJECT_KEY)) for idx in range(group.childCount())
        ]

    def move_pinned_project(self, project_key: str, direction: str) -> bool:
        """Move a pinned project (`up`, `down`, `top`, `bottom`) and emit `pinned_reordered`."""
        keys = self.pinned_project_keys()
        if len(keys) < 2 or project_key not in keys:
            return False
        idx = keys.index(project_key)
        if direction == "up":
            reordered = _compute_reordered_keys(keys, idx, idx - 1)
        elif direction == "down":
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

    def reorder_pinned_drop(self, from_index: int, insert_index: int) -> bool:
        """Apply a drag-drop reorder within the PINNED group and emit `pinned_reordered`."""
        reordered = _compute_reordered_keys(self.pinned_project_keys(), from_index, insert_index)
        if reordered is None:
            return False
        self.pinned_reordered.emit(reordered)
        return True

    def set_filter(self, filter_key: str) -> None:
        """Select a portfolio filter chip (`all`, `dirty`, `sync`, or `pinned`)."""
        if filter_key not in self._filter_buttons:
            return
        self._filter_buttons[filter_key].setChecked(True)
        self._set_filter(filter_key)

    def _set_filter(self, filter_key: str) -> None:
        self._active_filter = filter_key
        self._rebuild_tree(preserve_scroll=False)

    def _matches_filter(self, entry: ProjectEntry) -> bool:
        summary = self._summaries.get(entry.key)
        if self._active_filter == "pinned" and not entry.pinned:
            return False
        if self._active_filter == "dirty" and (summary is None or summary.changed_count <= 0):
            return False
        if self._active_filter == "sync" and (
            summary is None or (summary.ahead == 0 and summary.behind == 0)
        ):
            return False

        query = self.search_input.text().strip().casefold()
        if not query:
            return True
        haystack = " ".join(
            [entry.name, entry.category, *entry.stack_tags, str(entry.path)]
        ).casefold()
        return query in haystack

    def _update_filter_counts(self) -> None:
        total = len(self._projects)
        dirty = sum(
            1
            for p in self._projects
            if (s := self._summaries.get(p.key)) is not None and s.changed_count > 0
        )
        sync = sum(
            1
            for p in self._projects
            if (s := self._summaries.get(p.key)) is not None and (s.ahead > 0 or s.behind > 0)
        )
        pinned = sum(1 for p in self._projects if p.pinned)

        self._filter_buttons["all"].setText(f"All {total}")
        self._filter_buttons["dirty"].setText(f"Dirty {dirty}")
        self._filter_buttons["sync"].setText(f"Sync {sync}")
        self._filter_buttons["pinned"].setText(f"Pinned {pinned}")

    def _update_item_data(self, project_key: str, summary: RepoSummary) -> None:
        for top_idx in range(self.tree.topLevelItemCount()):
            group = self.tree.topLevelItem(top_idx)
            if group is None:
                continue
            for child_idx in range(group.childCount()):
                item = group.child(child_idx)
                if item is not None and item.data(0, _ROLE_PROJECT_KEY) == project_key:
                    item.setData(0, _ROLE_SUMMARY, summary)
                    item.setData(0, _ROLE_SYNCING, False)
                    entry = item.data(0, _ROLE_ENTRY)
                    if isinstance(entry, ProjectEntry):
                        is_pinned_reorder = (
                            group.data(0, _ROLE_CATEGORY_LABEL) == _PINNED_GROUP_ID
                            and group.childCount() >= 2
                        )
                        item.setToolTip(
                            0,
                            _format_project_tooltip(
                                entry,
                                summary,
                                is_pinned_reorderable=is_pinned_reorder,
                            ),
                        )
        self.tree.viewport().update()

    def _rebuild_tree(self, *, preserve_scroll: bool = True) -> None:
        vbar = self.tree.verticalScrollBar()
        saved_scroll = vbar.value() if preserve_scroll else 0
        self._rebuilding = True
        try:
            self.tree.clear()
            filtered = [p for p in self._projects if self._matches_filter(p)]

            pinned = [p for p in filtered if p.pinned]
            if pinned:
                self._add_group(_PINNED_GROUP_ID, f"📌 PINNED ({len(pinned)})", pinned)

            by_cat: dict[str, list[ProjectEntry]] = {}
            for entry in filtered:
                if entry.pinned:
                    continue
                by_cat.setdefault(entry.category, []).append(entry)

            ordered_labels = [c.label for c in self._categories]
            ordered_labels.extend(sorted(k for k in by_cat if k not in ordered_labels))

            for label in ordered_labels:
                items = by_cat.get(label)
                if not items:
                    continue
                items.sort(key=lambda e: e.name.casefold())
                self._add_group(label, f"{label} ({len(items)})", items)

            # Force synchronous item layout so scrollbar maximum reflects all rebuilt rows
            self.tree.doItemsLayout()
            if self._selected_key:
                self.select_project_key(self._selected_key, ensure_visible=not preserve_scroll)
            if preserve_scroll:
                vbar.setValue(min(saved_scroll, vbar.maximum()))
        finally:
            self._rebuilding = False

    def _add_group(self, group_id: str, title: str, entries: Sequence[ProjectEntry]) -> None:
        is_pinned_group = group_id == _PINNED_GROUP_ID
        group_item = QTreeWidgetItem([title])
        group_flags = Qt.ItemFlag.ItemIsEnabled
        if is_pinned_group and len(entries) >= 2:
            group_flags |= Qt.ItemFlag.ItemIsDropEnabled
            group_item.setToolTip(0, "拖曳置頂專案即可調整順序，或右鍵選擇上移／下移")
        group_item.setFlags(group_flags)
        group_item.setData(0, _ROLE_CATEGORY_LABEL, group_id)
        self.tree.addTopLevelItem(group_item)

        for entry in entries:
            child = QTreeWidgetItem([entry.name])
            child_flags = Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
            if is_pinned_group and len(entries) >= 2:
                child_flags |= Qt.ItemFlag.ItemIsDragEnabled
            child.setFlags(child_flags)
            child.setData(0, _ROLE_PROJECT_KEY, entry.key)
            child.setData(0, _ROLE_ENTRY, entry)
            summary = self._summaries.get(entry.key)
            if summary is not None:
                child.setData(0, _ROLE_SUMMARY, summary)
            if entry.key in self._syncing_keys:
                child.setData(0, _ROLE_SYNCING, True)
            child.setToolTip(
                0,
                _format_project_tooltip(
                    entry,
                    summary,
                    is_pinned_reorderable=(is_pinned_group and len(entries) >= 2),
                ),
            )
            group_item.addChild(child)

        group_item.setExpanded(group_id not in self._collapsed)

    def _on_selection_changed(self) -> None:
        if self._rebuilding:
            return
        selected = self.tree.selectedItems()
        if not selected:
            return
        key = selected[0].data(0, _ROLE_PROJECT_KEY)
        if isinstance(key, str) and key:
            self._selected_key = key
            self.project_selected.emit(key)

    def _on_group_toggled(self, item: QTreeWidgetItem) -> None:
        if self._rebuilding:
            return
        group_id = item.data(0, _ROLE_CATEGORY_LABEL)
        if not isinstance(group_id, str):
            return
        if item.isExpanded():
            self._collapsed.discard(group_id)
        else:
            self._collapsed.add(group_id)
        self.collapsed_changed.emit(sorted(self._collapsed))

    def _open_context_menu(self, pos: QPoint) -> None:
        item = self.tree.itemAt(pos)
        if item is None:
            return
        key = item.data(0, _ROLE_PROJECT_KEY)
        if not isinstance(key, str) or not key:
            return
        entry = next((p for p in self._projects if p.key == key), None)
        if entry is None:
            return

        menu = QMenu(self)
        pin_label = "取消置頂 (Unpin)" if entry.pinned else "置頂 (Pin)"
        menu.addAction(pin_label, lambda: self.pin_toggled.emit(key, not entry.pinned))

        if entry.pinned:
            pinned_keys = self.pinned_project_keys()
            if len(pinned_keys) >= 2 and key in pinned_keys:
                pin_idx = pinned_keys.index(key)
                up_act = menu.addAction(
                    "↑ 上移置頂項目",
                    lambda: self.move_pinned_project(key, "up"),
                )
                up_act.setEnabled(pin_idx > 0)
                down_act = menu.addAction(
                    "↓ 下移置頂項目",
                    lambda: self.move_pinned_project(key, "down"),
                )
                down_act.setEnabled(pin_idx < len(pinned_keys) - 1)
                top_act = menu.addAction(
                    "⤒ 移至置頂最前",
                    lambda: self.move_pinned_project(key, "top"),
                )
                top_act.setEnabled(pin_idx > 0)
                bottom_act = menu.addAction(
                    "⤓ 移至置頂最後",
                    lambda: self.move_pinned_project(key, "bottom"),
                )
                bottom_act.setEnabled(pin_idx < len(pinned_keys) - 1)
            menu.addSeparator()

        move_menu = menu.addMenu("移動至分類…")
        labels = sorted(
            {*(c.label for c in self._categories), entry.detected_category},
            key=str.casefold,
        )
        for label in labels:
            act = move_menu.addAction(
                f"✓ {label}" if label == entry.category else label,
                lambda cat=label: self.category_reassigned.emit(key, cat),
            )
            act.setEnabled(label != entry.category)
        move_menu.addSeparator()
        move_menu.addAction(
            "+ 建立新分類並移入…",
            lambda: self._prompt_new_category(key),
        )

        menu.addAction("隱藏此專案", lambda: self.hide_requested.emit(key))
        menu.addAction("↻ 同步此專案狀態", lambda: self.sync_project_requested.emit(key))
        menu.addSeparator()
        menu.addAction("在 VS Code 開啟", lambda: self.quick_open_requested.emit(key, "editor"))
        menu.addAction("開啟預設終端機", lambda: self.quick_open_requested.emit(key, "terminal"))
        term_menu = menu.addMenu("開啟指定終端機…")
        term_menu.addAction(
            "Windows Terminal (wt)",
            lambda: self.quick_open_requested.emit(key, "wt"),
        )
        term_menu.addAction(
            "CMD (cmd.exe)",
            lambda: self.quick_open_requested.emit(key, "cmd"),
        )
        term_menu.addAction(
            "PowerShell (pwsh)",
            lambda: self.quick_open_requested.emit(key, "pwsh"),
        )
        menu.addAction("開啟資料夾", lambda: self.quick_open_requested.emit(key, "explorer"))
        menu.exec(self.tree.viewport().mapToGlobal(pos))

    def _prompt_new_category(self, project_key: str) -> None:
        name, ok = QInputDialog.getText(self, "新增分類", "輸入新分類名稱：")
        if ok and name.strip():
            self.category_reassigned.emit(project_key, name.strip())
