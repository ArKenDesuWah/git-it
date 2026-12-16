"""Portfolio sidebar: search, status filter chips, color-coded delegates, context menu."""

from __future__ import annotations

from collections.abc import Sequence

from PySide6.QtCore import QModelIndex, QPoint, QRect, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import (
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
        self._paint_project(
            painter,
            option,
            entry,
            summary if isinstance(summary, RepoSummary) else None,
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

        if summary is None:
            draw_segment("scanning…", t.text_muted)
        elif not summary.is_repo:
            draw_segment("○ Non-Git", t.text_muted)
        else:
            branch = summary.branch or ("(0 commits)" if not summary.has_commits else "detached")
            draw_segment(branch, t.text_secondary)
            draw_segment("  ·  ", t.text_muted)
            if summary.changed_count > 0:
                draw_segment(f"● {summary.changed_count} changed", t.status_warning, bold=True)
            else:
                draw_segment("● clean", t.status_success)
            if summary.ahead > 0:
                draw_segment(f"  ↑{summary.ahead}", t.status_info, bold=True)
            if summary.behind > 0:
                draw_segment(f"  ↓{summary.behind}", t.status_danger, bold=True)
            if not summary.has_remote:
                draw_segment("  local", t.text_muted)

        painter.restore()


class PortfolioPanel(QFrame):
    """Left sidebar listing projects grouped by user-defined categories."""

    project_selected = Signal(str)  # project key
    refresh_requested = Signal()
    add_root_requested = Signal()
    manage_settings_requested = Signal()
    pin_toggled = Signal(str, bool)  # project key, new pinned state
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
        self._recent_keys: list[str] = []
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
        self._refresh_btn.setToolTip("重新掃描工作區 (F5)")
        self._refresh_btn.setFixedWidth(34)
        self._refresh_btn.clicked.connect(self.refresh_requested.emit)
        header_row.addWidget(self._refresh_btn)

        self._add_btn = QPushButton("+")
        self._add_btn.setToolTip("新增工作區根目錄或手動加入專案")
        self._add_btn.setFixedWidth(34)
        self._add_btn.clicked.connect(self.add_root_requested.emit)
        header_row.addWidget(self._add_btn)
        layout.addLayout(header_row)

        # Search input
        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("搜尋專案名稱、分類或技術棧… (Ctrl+K)")
        self.search_input.setClearButtonEnabled(True)
        self.search_input.textChanged.connect(lambda _text: self._rebuild_tree())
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
        self.tree = QTreeWidget()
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

    def set_portfolio(
        self,
        projects: Sequence[ProjectEntry],
        categories: Sequence[CategoryDef],
        *,
        root_count: int,
        selected_key: str | None = None,
        recent_keys: Sequence[str] = (),
    ) -> None:
        self._projects = list(projects)
        self._categories = list(categories)
        self._recent_keys = list(recent_keys)
        if selected_key is not None:
            self._selected_key = selected_key
        self._footer_label.setText(f"{root_count} roots · {len(self._projects)} projects")
        self._empty_box.setVisible(len(self._projects) == 0)
        self.tree.setVisible(len(self._projects) > 0)
        self._update_filter_counts()
        self._rebuild_tree()

    def update_project_summary(self, project_key: str, summary: RepoSummary) -> None:
        self._summaries[project_key] = summary
        self._update_filter_counts()
        if self._active_filter in ("dirty", "sync"):
            self._rebuild_tree()
            return
        self._update_item_data(project_key, summary)

    def select_project_key(self, project_key: str) -> None:
        self._selected_key = project_key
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
                        return
        finally:
            self._rebuilding = False

    def set_filter(self, filter_key: str) -> None:
        """Select a portfolio filter chip (`all`, `dirty`, `sync`, or `pinned`)."""
        if filter_key not in self._filter_buttons:
            return
        self._filter_buttons[filter_key].setChecked(True)
        self._set_filter(filter_key)

    def _set_filter(self, filter_key: str) -> None:
        self._active_filter = filter_key
        self._rebuild_tree()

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
        self.tree.viewport().update()

    def _rebuild_tree(self) -> None:
        self._rebuilding = True
        try:
            self.tree.clear()
            filtered = [p for p in self._projects if self._matches_filter(p)]

            pinned = [p for p in filtered if p.pinned]
            if pinned:
                self._add_group("PINNED", f"📌 PINNED ({len(pinned)})", pinned)

            shown_recent: set[str] = set()
            if self._active_filter == "all" and not self.search_input.text().strip():
                by_key = {p.key: p for p in filtered if not p.pinned}
                recent_entries = [by_key[k] for k in self._recent_keys if k in by_key][:5]
                if recent_entries:
                    self._add_group("RECENT", f"🕒 RECENT ({len(recent_entries)})", recent_entries)
                    shown_recent = {p.key for p in recent_entries}

            by_cat: dict[str, list[ProjectEntry]] = {}
            for entry in filtered:
                if entry.pinned or entry.key in shown_recent:
                    continue
                by_cat.setdefault(entry.category, []).append(entry)

            ordered_labels = [c.label for c in self._categories]
            ordered_labels.extend(sorted(k for k in by_cat if k not in ordered_labels))

            for label in ordered_labels:
                items = by_cat.get(label)
                if not items:
                    continue
                self._add_group(label, f"{label} ({len(items)})", items)

            if self._selected_key:
                self.select_project_key(self._selected_key)
        finally:
            self._rebuilding = False

    def _add_group(self, group_id: str, title: str, entries: Sequence[ProjectEntry]) -> None:
        group_item = QTreeWidgetItem([title])
        group_item.setFlags(Qt.ItemFlag.ItemIsEnabled)
        group_item.setData(0, _ROLE_CATEGORY_LABEL, group_id)
        self.tree.addTopLevelItem(group_item)

        for entry in entries:
            child = QTreeWidgetItem([entry.name])
            child.setData(0, _ROLE_PROJECT_KEY, entry.key)
            child.setData(0, _ROLE_ENTRY, entry)
            if entry.key in self._summaries:
                child.setData(0, _ROLE_SUMMARY, self._summaries[entry.key])
            child.setToolTip(0, f"{entry.path}\nCategory: {entry.category}")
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
