"""Changes & Gitmoji Commit Workbench tab: semantic file list, diff preview, composer."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import PurePosixPath

from PySide6.QtCore import QModelIndex, QPoint, QRect, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QKeySequence, QPainter, QShortcut
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QVBoxLayout,
    QWidget,
)

from gitit.commit_rules import (
    COMMIT_TYPES,
    FIRST_COMMIT_DEFAULTS,
    format_commit_message,
    validate_description,
    validate_scope,
)
from gitit.desktop.diff_highlighter import UnifiedDiffHighlighter
from gitit.git_ops import ChangedFile, FileDiffPreview
from gitit.theme import ThemeTokens

_ROLE_CHANGED_FILE = int(Qt.ItemDataRole.UserRole) + 1


class ChangedFileDelegate(QStyledItemDelegate):
    """Draws color-coded Git status badges (M/A/D/??) and Staged/Modified/Untracked pills."""

    def __init__(self, tokens: ThemeTokens, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._tokens = tokens

    def update_theme(self, tokens: ThemeTokens) -> None:
        self._tokens = tokens

    def sizeHint(self, option: QStyleOptionViewItem, index: QModelIndex) -> QSize:
        return QSize(option.rect.width(), 32)

    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionViewItem,
        index: QModelIndex,
    ) -> None:
        changed = index.data(_ROLE_CHANGED_FILE)
        if not isinstance(changed, ChangedFile):
            super().paint(painter, option, index)
            return

        t = self._tokens
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        # Draw standard background & checkbox indicator via Qt style (without default text)
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        opt.text = ""
        style = opt.widget.style() if opt.widget else None
        if style is not None:
            style.drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, opt.widget)
            text_rect = style.subElementRect(QStyle.SubElement.SE_ItemViewItemText, opt, opt.widget)
        else:
            text_rect = option.rect.adjusted(26, 0, -6, 0)

        code = changed.code.strip() or "M"
        if changed.is_untracked:
            badge_fg, badge_bg = t.status_info, t.accent_soft_bg
            state_label, state_fg, state_bg = "Untracked", t.text_muted, t.bg_elevated
        elif "D" in code:
            badge_fg, badge_bg = t.status_danger, t.status_danger_bg
            state_label = "Staged" if changed.is_staged and not changed.is_unstaged else "Deleted"
            state_fg, state_bg = t.status_danger, t.status_danger_bg
        elif "A" in code:
            badge_fg, badge_bg = t.status_success, t.status_success_bg
            state_label, state_fg, state_bg = "Staged", t.status_success, t.status_success_bg
        elif "R" in code:
            badge_fg, badge_bg = t.status_info, t.accent_soft_bg
            state_label, state_fg, state_bg = "Renamed", t.status_info, t.accent_soft_bg
        else:
            badge_fg, badge_bg = t.status_warning, t.status_warning_bg
            if changed.is_staged and not changed.is_unstaged:
                state_label, state_fg, state_bg = "Staged", t.status_success, t.status_success_bg
            elif changed.is_staged and changed.is_unstaged:
                state_label, state_fg, state_bg = "Partial", t.status_warning, t.status_warning_bg
            else:
                state_label, state_fg, state_bg = "Modified", t.status_warning, t.status_warning_bg

        cy = text_rect.center().y()

        # Left status code badge ([M], [??], [A], [D])
        code_font = QFont(option.font)
        code_font.setPointSize(8)
        code_font.setBold(True)
        code_rect = QRect(text_rect.left() + 2, cy - 9, 24, 18)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(badge_bg))
        painter.drawRoundedRect(code_rect, 4, 4)
        painter.setFont(code_font)
        painter.setPen(QColor(badge_fg))
        painter.drawText(code_rect, Qt.AlignmentFlag.AlignCenter, code)

        # Right-aligned state pill
        pill_font = QFont(option.font)
        pill_font.setPointSize(8)
        pill_fm = QFontMetrics(pill_font)
        pill_w = pill_fm.horizontalAdvance(state_label) + 12
        pill_rect = QRect(text_rect.right() - pill_w - 4, cy - 9, pill_w, 18)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(state_bg))
        painter.drawRoundedRect(pill_rect, 4, 4)
        painter.setFont(pill_font)
        painter.setPen(QColor(state_fg))
        painter.drawText(pill_rect, Qt.AlignmentFlag.AlignCenter, state_label)

        # File path in the middle
        path_font = QFont(option.font)
        path_font.setPointSize(9)
        painter.setFont(path_font)
        painter.setPen(QColor(t.text_secondary if changed.is_untracked else t.text_primary))
        path_left = code_rect.right() + 8
        path_w = max(20, pill_rect.left() - path_left - 8)
        path_rect = QRect(path_left, text_rect.top(), path_w, text_rect.height())
        elided = QFontMetrics(path_font).elidedText(
            changed.display_path, Qt.TextElideMode.ElideMiddle, path_w
        )
        painter.drawText(
            path_rect,
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            elided,
        )

        painter.restore()


class ChangesView(QWidget):
    """Split view for staging files, inspecting unified diffs, and composing Gitmoji commits."""

    file_selected = Signal(object)  # ChangedFile
    commit_requested = Signal(list, str)  # selected_paths: list[str], commit_message: str
    ignore_requested = Signal(str)  # relative pattern to append to .gitignore
    discard_requested = Signal(list)  # list[ChangedFile]

    def __init__(self, tokens: ThemeTokens, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._files: list[ChangedFile] = []
        self._busy = False
        self._busy_label: str | None = None
        self._updating_list = False
        self._is_first_commit = False

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        outer.addWidget(splitter)

        # ==================== Left Pane: Files + Commit Composer ====================
        left_widget = QWidget()
        left_layout = QVBoxLayout(left_widget)
        left_layout.setContentsMargins(14, 12, 10, 12)
        left_layout.setSpacing(10)

        files_header = QHBoxLayout()
        self._files_title = QLabel("CHANGED FILES (0)")
        self._files_title.setObjectName("sectionTitle")
        files_header.addWidget(self._files_title)
        files_header.addStretch(1)

        select_all_btn = QPushButton("全選")
        select_all_btn.setProperty("variant", "link")
        select_all_btn.clicked.connect(lambda: self._set_all_checked(True))
        tracked_only_btn = QPushButton("僅選已追蹤")
        tracked_only_btn.setProperty("variant", "link")
        tracked_only_btn.setToolTip("只勾選已被 Git 追蹤的修改檔，取消勾選 Untracked 檔案")
        tracked_only_btn.clicked.connect(self._select_tracked_only)
        unselect_all_btn = QPushButton("全不選")
        unselect_all_btn.setProperty("variant", "link")
        unselect_all_btn.clicked.connect(lambda: self._set_all_checked(False))

        self.discard_menu_btn = QPushButton("放棄…")
        self.discard_menu_btn.setProperty("variant", "link")
        self.discard_menu_btn.setToolTip("放棄已勾選或全部的變更（含確認視窗）")
        self._discard_menu = QMenu(self.discard_menu_btn)
        self._discard_menu.aboutToShow.connect(self._populate_discard_menu)
        self.discard_menu_btn.setMenu(self._discard_menu)

        files_header.addWidget(select_all_btn)
        files_header.addWidget(tracked_only_btn)
        files_header.addWidget(unselect_all_btn)
        files_header.addWidget(self.discard_menu_btn)
        left_layout.addLayout(files_header)

        self._clean_label = QLabel("目前工作目錄乾淨，沒有未提交的變更。")
        self._clean_label.setObjectName("mutedText")
        self._clean_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._clean_label.setMinimumHeight(90)
        left_layout.addWidget(self._clean_label)

        self.file_list = QListWidget()
        self._file_delegate = ChangedFileDelegate(tokens, self.file_list)
        self.file_list.setItemDelegate(self._file_delegate)
        self.file_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.file_list.customContextMenuRequested.connect(self._open_file_context_menu)
        self.file_list.itemChanged.connect(self._on_file_check_changed)
        self.file_list.currentItemChanged.connect(self._on_file_current_changed)
        self.file_list.itemClicked.connect(self._on_file_clicked)
        left_layout.addWidget(self.file_list, 1)

        # Gitmoji Commit Composer
        composer = QFrame()
        composer.setObjectName("composerBox")
        comp_layout = QVBoxLayout(composer)
        comp_layout.setContentsMargins(12, 12, 12, 12)
        comp_layout.setSpacing(8)

        comp_title = QLabel("GITMOJI COMMIT COMPOSER")
        comp_title.setObjectName("sectionTitle")
        comp_layout.addWidget(comp_title)

        type_label = QLabel("類型 Type")
        type_label.setObjectName("mutedText")
        self.type_combo = QComboBox()
        for ct in COMMIT_TYPES:
            self.type_combo.addItem(f"{ct.emoji} {ct.code}  —  {ct.description}", ct.prefix)
        self.type_combo.currentIndexChanged.connect(self._refresh_composer_state)
        comp_layout.addWidget(type_label)
        comp_layout.addWidget(self.type_combo)

        scope_header = QHBoxLayout()
        scope_label = QLabel("範圍 Scope（必填小寫）")
        scope_label.setObjectName("mutedText")
        self.scope_status = QLabel("")
        self.scope_status.setObjectName("validationLabel")
        scope_header.addWidget(scope_label)
        scope_header.addStretch(1)
        scope_header.addWidget(self.scope_status)
        comp_layout.addLayout(scope_header)

        self.scope_input = QLineEdit()
        self.scope_input.setPlaceholderText("例如 workspace、ui、cli、docs")
        self.scope_input.textChanged.connect(self._refresh_composer_state)
        comp_layout.addWidget(self.scope_input)

        desc_header = QHBoxLayout()
        desc_label = QLabel("提交說明 Description（單行標題）")
        desc_label.setObjectName("mutedText")
        self.desc_status = QLabel("")
        self.desc_status.setObjectName("validationLabel")
        desc_header.addWidget(desc_label)
        desc_header.addStretch(1)
        desc_header.addWidget(self.desc_status)
        comp_layout.addLayout(desc_header)

        self.desc_input = QLineEdit()
        self.desc_input.setPlaceholderText("簡潔描述這次變更的目的")
        self.desc_input.textChanged.connect(self._refresh_composer_state)
        comp_layout.addWidget(self.desc_input)

        preview_frame = QFrame()
        preview_frame.setObjectName("previewBox")
        pv_layout = QVBoxLayout(preview_frame)
        pv_layout.setContentsMargins(10, 8, 10, 8)
        pv_layout.setSpacing(2)
        pv_title = QLabel("LIVE PREVIEW")
        pv_title.setObjectName("sectionTitle")
        self.preview_label = QLabel("—")
        self.preview_label.setObjectName("monoText")
        self.preview_label.setWordWrap(True)
        pv_layout.addWidget(pv_title)
        pv_layout.addWidget(self.preview_label)
        comp_layout.addWidget(preview_frame)

        btn_row = QHBoxLayout()
        self.commit_btn = QPushButton("Commit (0 files)")
        self.commit_btn.setProperty("variant", "primary")
        self.commit_btn.clicked.connect(self._emit_commit)
        clear_btn = QPushButton("清除表單")
        clear_btn.clicked.connect(lambda: self.clear_composer(reset_type=True))
        btn_row.addWidget(self.commit_btn, 1)
        btn_row.addWidget(clear_btn)
        comp_layout.addLayout(btn_row)

        left_layout.addWidget(composer)
        splitter.addWidget(left_widget)

        # ==================== Right Pane: Unified Diff Preview ====================
        right_widget = QWidget()
        right_layout = QVBoxLayout(right_widget)
        right_layout.setContentsMargins(10, 12, 14, 12)
        right_layout.setSpacing(8)

        diff_header = QHBoxLayout()
        self._diff_path_label = QLabel("選擇左側檔案以檢視 Unified Diff")
        self._diff_path_label.setObjectName("monoText")
        self._diff_badge = QLabel("")
        self._diff_badge.setObjectName("badgeStack")
        self._diff_badge.setVisible(False)
        diff_header.addWidget(self._diff_path_label)
        diff_header.addWidget(self._diff_badge)
        diff_header.addStretch(1)
        self.discard_file_btn = QPushButton("↺ 放棄此檔案")
        self.discard_file_btn.setProperty("variant", "danger")
        self.discard_file_btn.setToolTip("放棄目前檢視檔案的變更（含確認視窗）")
        self.discard_file_btn.setVisible(False)
        self.discard_file_btn.clicked.connect(self._on_discard_current_clicked)
        diff_header.addWidget(self.discard_file_btn)
        right_layout.addLayout(diff_header)

        self.diff_viewer = QPlainTextEdit()
        self.diff_viewer.setObjectName("diffViewer")
        self.diff_viewer.setReadOnly(True)
        self.diff_viewer.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.diff_viewer.setPlaceholderText("點選任一變更檔案即可載入差異預覽。")
        self._highlighter = UnifiedDiffHighlighter(self.diff_viewer.document(), tokens)
        right_layout.addWidget(self.diff_viewer, 1)

        splitter.addWidget(right_widget)
        splitter.setSizes([430, 690])

        shortcut = QShortcut(QKeySequence("Ctrl+Return"), composer)
        shortcut.activated.connect(self._emit_commit)
        shortcut_enter = QShortcut(QKeySequence("Ctrl+Enter"), composer)
        shortcut_enter.activated.connect(self._emit_commit)

        self._refresh_composer_state()

    def apply_theme(self, tokens: ThemeTokens) -> None:
        self._file_delegate.update_theme(tokens)
        self._highlighter.update_theme(tokens)
        self.file_list.viewport().update()

    def set_busy(self, busy: bool, *, busy_label: str | None = None) -> None:
        self._busy = busy
        self._busy_label = busy_label if busy else None
        self._refresh_composer_state()

    def set_loading(self, project_name: str = "") -> None:
        """Show a calm in-place loading state so stale repo changes never mislead."""
        self._files = []
        self._updating_list = True
        try:
            self.file_list.clear()
        finally:
            self._updating_list = False
        msg = f"正在讀取 {project_name} 的 Git 變更…" if project_name else "正在讀取 Git 變更…"
        self._clean_label.setText(msg)
        self._clean_label.setVisible(True)
        self.file_list.setVisible(False)
        self.clear_diff_preview()
        self._refresh_composer_state()
        self._files_title.setText("CHANGES (LOADING…)")

    def set_changes(
        self,
        files: Sequence[ChangedFile],
        *,
        is_first_commit: bool = False,
        preserve_state: bool = False,
    ) -> None:
        prev_known = {item.path for item in self._files} if preserve_state else set()
        prev_checked = set(self.selected_paths()) if preserve_state else set()
        prev_current_path: str | None = None
        if preserve_state:
            curr_item = self.file_list.currentItem()
            if curr_item is not None:
                curr_changed = curr_item.data(_ROLE_CHANGED_FILE)
                if isinstance(curr_changed, ChangedFile):
                    prev_current_path = curr_changed.path
        prev_scroll = self.file_list.verticalScrollBar().value() if preserve_state else 0

        self._files = list(files)
        self._is_first_commit = is_first_commit
        self._updating_list = True
        restore_row = 0
        try:
            self.file_list.clear()
            has_any_staged = any(item.is_staged for item in self._files)
            has_tracked = any(not f.is_untracked for f in self._files)
            for idx, item in enumerate(self._files):
                row = QListWidgetItem(item.display_path)
                row.setFlags(
                    Qt.ItemFlag.ItemIsEnabled
                    | Qt.ItemFlag.ItemIsSelectable
                    | Qt.ItemFlag.ItemIsUserCheckable
                )
                if preserve_state and item.path in prev_known:
                    checked = item.path in prev_checked
                elif has_any_staged:
                    checked = item.is_staged
                elif is_first_commit:
                    checked = True
                else:
                    checked = (not item.is_untracked) if has_tracked else True
                row.setCheckState(Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)
                row.setData(_ROLE_CHANGED_FILE, item)
                row.setToolTip(
                    f"{item.display_path}\n右鍵可放棄變更或將 Untracked 檔案加入 .gitignore"
                    if item.is_untracked
                    else f"{item.display_path}\n右鍵可放棄此檔案的變更"
                )
                self.file_list.addItem(row)
                if prev_current_path is not None and item.path == prev_current_path:
                    restore_row = idx
        finally:
            self._updating_list = False

        has_files = len(self._files) > 0
        self._clean_label.setText("目前工作目錄乾淨，沒有未提交的變更。")
        self._clean_label.setVisible(not has_files)
        self.file_list.setVisible(has_files)

        if (
            is_first_commit
            and not self.scope_input.text().strip()
            and not self.desc_input.text().strip()
        ):
            idx = self.type_combo.findData(FIRST_COMMIT_DEFAULTS.type_prefix)
            if idx >= 0:
                self.type_combo.setCurrentIndex(idx)
            self.scope_input.setText(FIRST_COMMIT_DEFAULTS.scope)
            self.desc_input.setText(FIRST_COMMIT_DEFAULTS.message)

        if has_files:
            self.file_list.setCurrentRow(restore_row)
            if preserve_state:
                self.file_list.verticalScrollBar().setValue(prev_scroll)
        else:
            self.clear_diff_preview()

        self._refresh_composer_state()

    def current_changed_file(self) -> ChangedFile | None:
        """Return the currently highlighted ChangedFile in the list, if any."""
        item = self.file_list.currentItem()
        if item is None:
            return None
        changed = item.data(_ROLE_CHANGED_FILE)
        return changed if isinstance(changed, ChangedFile) else None

    def selected_paths(self) -> list[str]:
        return [item.path for item in self.selected_changed_files()]

    def selected_changed_files(self) -> list[ChangedFile]:
        """Return checked ChangedFile entries in display order."""
        items: list[ChangedFile] = []
        for idx in range(self.file_list.count()):
            item = self.file_list.item(idx)
            if item is None or item.checkState() != Qt.CheckState.Checked:
                continue
            changed = item.data(_ROLE_CHANGED_FILE)
            if isinstance(changed, ChangedFile):
                items.append(changed)
        return items

    def set_diff_loading(self, path: str) -> None:
        self._diff_path_label.setText(path)
        self._diff_badge.setText("Loading…")
        self._diff_badge.setVisible(True)
        self.diff_viewer.setPlainText("載入 Diff 中…")

    def show_diff_preview(self, preview: FileDiffPreview) -> None:
        self._diff_path_label.setText(preview.path)
        badge_parts: list[str] = []
        if preview.is_untracked:
            badge_parts.append("Untracked")
        if preview.is_binary:
            badge_parts.append("Binary")
        if preview.is_truncated:
            badge_parts.append("Truncated (256 KB)")
        if badge_parts:
            self._diff_badge.setText(" · ".join(badge_parts))
            self._diff_badge.setVisible(True)
        else:
            self._diff_badge.setVisible(False)

        if preview.is_binary:
            rendered = preview.content or "Binary file — text diff preview omitted."
        elif not preview.content.strip():
            rendered = "(此檔案沒有可顯示的文字差異)"
        else:
            rendered = preview.content
            if preview.is_truncated:
                rendered += "\n\n# --- Diff output truncated at 256 KB ---"

        has_curr = self.current_changed_file() is not None
        if self.diff_viewer.toPlainText() == rendered:
            self.discard_file_btn.setVisible(has_curr)
            self.discard_file_btn.setEnabled(not self._busy and has_curr)
            return
        scroll_v = self.diff_viewer.verticalScrollBar().value()
        self.diff_viewer.setPlainText(rendered)
        self.diff_viewer.verticalScrollBar().setValue(scroll_v)
        self.discard_file_btn.setVisible(has_curr)
        self.discard_file_btn.setEnabled(not self._busy and has_curr)

    def clear_diff_preview(self) -> None:
        self._diff_path_label.setText("選擇左側檔案以檢視 Unified Diff")
        self._diff_badge.setVisible(False)
        self.discard_file_btn.setVisible(False)
        self.diff_viewer.clear()

    def clear_composer(self, *, reset_type: bool = False) -> None:
        if reset_type:
            self.type_combo.setCurrentIndex(0)
        self.scope_input.clear()
        self.desc_input.clear()
        self._refresh_composer_state()

    def _set_all_checked(self, checked: bool) -> None:
        self._updating_list = True
        try:
            state = Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
            for idx in range(self.file_list.count()):
                item = self.file_list.item(idx)
                if item is not None:
                    item.setCheckState(state)
        finally:
            self._updating_list = False
        self._refresh_composer_state()

    def _select_tracked_only(self) -> None:
        self._updating_list = True
        try:
            for idx in range(self.file_list.count()):
                item = self.file_list.item(idx)
                if item is None:
                    continue
                changed = item.data(_ROLE_CHANGED_FILE)
                is_tracked = isinstance(changed, ChangedFile) and not changed.is_untracked
                item.setCheckState(Qt.CheckState.Checked if is_tracked else Qt.CheckState.Unchecked)
        finally:
            self._updating_list = False
        self._refresh_composer_state()

    def _populate_discard_menu(self) -> None:
        self._discard_menu.clear()
        checked = self.selected_changed_files()
        act_selected = self._discard_menu.addAction(
            f"↺ 放棄已勾選的變更 ({len(checked)})…",
            lambda items=list(checked): self.discard_requested.emit(items),
        )
        act_selected.setEnabled(not self._busy and len(checked) > 0)
        act_all = self._discard_menu.addAction(
            f"↺ 放棄全部變更 ({len(self._files)})…",
            lambda items=list(self._files): self.discard_requested.emit(items),
        )
        act_all.setEnabled(not self._busy and len(self._files) > 0)

    def _on_discard_current_clicked(self) -> None:
        current = self.current_changed_file()
        if current is not None and not self._busy:
            self.discard_requested.emit([current])

    def _open_file_context_menu(self, pos: QPoint) -> None:
        item = self.file_list.itemAt(pos)
        if item is None:
            return
        changed = item.data(_ROLE_CHANGED_FILE)
        if not isinstance(changed, ChangedFile):
            return

        menu = QMenu(self)
        act_one = menu.addAction(
            f"↺ 放棄「{changed.display_path}」的變更…",
            lambda target=changed: self.discard_requested.emit([target]),
        )
        act_one.setEnabled(not self._busy)

        checked = self.selected_changed_files()
        if 1 < len(checked) < len(self._files):
            act_sel = menu.addAction(
                f"↺ 放棄已勾選的 {len(checked)} 個檔案…",
                lambda items=list(checked): self.discard_requested.emit(items),
            )
            act_sel.setEnabled(not self._busy)

        if len(self._files) > 1:
            act_all = menu.addAction(
                f"↺ 放棄全部 {len(self._files)} 個變更…",
                lambda items=list(self._files): self.discard_requested.emit(items),
            )
            act_all.setEnabled(not self._busy)

        menu.addSeparator()
        if changed.is_untracked:
            menu.addAction(
                f"將「{changed.path}」加入 .gitignore",
                lambda p=changed.path: self.ignore_requested.emit(p),
            )
            parent = str(PurePosixPath(changed.path).parent)
            if parent and parent != ".":
                folder_pat = f"{parent}/"
                menu.addAction(
                    f"忽略整個資料夾「{folder_pat}」",
                    lambda p=folder_pat: self.ignore_requested.emit(p),
                )
        else:
            info = menu.addAction("已追蹤檔案（如需忽略請先從 Git 移除追蹤）")
            info.setEnabled(False)
        menu.exec(self.file_list.viewport().mapToGlobal(pos))

    def _on_file_check_changed(self, _item: QListWidgetItem) -> None:
        if self._updating_list:
            return
        self._refresh_composer_state()

    def _on_file_current_changed(
        self,
        current: QListWidgetItem | None,
        _previous: QListWidgetItem | None,
    ) -> None:
        if current is None:
            return
        changed = current.data(_ROLE_CHANGED_FILE)
        if isinstance(changed, ChangedFile):
            self.file_selected.emit(changed)

    def _on_file_clicked(self, item: QListWidgetItem) -> None:
        changed = item.data(_ROLE_CHANGED_FILE)
        if isinstance(changed, ChangedFile):
            self.file_selected.emit(changed)

    def _refresh_composer_state(self) -> None:
        checked_count = len(self.selected_paths())
        untracked_count = sum(1 for item in self._files if item.is_untracked)
        tracked_count = len(self._files) - untracked_count
        self._files_title.setText(
            f"CHANGES ({checked_count} SEL · {tracked_count} TRACKED · {untracked_count} UNTRACKED)"
        )

        type_prefix = str(self.type_combo.currentData() or COMMIT_TYPES[0].prefix)
        scope_raw = self.scope_input.text()
        desc_raw = self.desc_input.text()

        scope_err = validate_scope(scope_raw)
        desc_err = validate_description(desc_raw)

        if not scope_raw.strip():
            self.scope_status.setText("必填")
            self.scope_status.setProperty("status", "invalid")
        elif scope_err is not None:
            self.scope_status.setText("格式錯誤（限小寫英數 - _ /）")
            self.scope_status.setProperty("status", "invalid")
        else:
            self.scope_status.setText("✓ 有效")
            self.scope_status.setProperty("status", "valid")
        self.scope_status.style().unpolish(self.scope_status)
        self.scope_status.style().polish(self.scope_status)

        if not desc_raw.strip():
            self.desc_status.setText("必填")
            self.desc_status.setProperty("status", "invalid")
        elif desc_err is not None:
            self.desc_status.setText(desc_err)
            self.desc_status.setProperty("status", "invalid")
        else:
            self.desc_status.setText("✓ 有效")
            self.desc_status.setProperty("status", "valid")
        self.desc_status.style().unpolish(self.desc_status)
        self.desc_status.style().polish(self.desc_status)

        can_commit = not self._busy and checked_count > 0 and scope_err is None and desc_err is None

        if scope_err is None and desc_err is None:
            self.preview_label.setText(format_commit_message(type_prefix, scope_raw, desc_raw))
        else:
            preview_scope = scope_raw.strip().lower() or "<scope>"
            preview_desc = desc_raw.strip() or "<description>"
            self.preview_label.setText(f"{type_prefix}({preview_scope}): {preview_desc}")

        if self._busy and self._busy_label:
            self.commit_btn.setText(self._busy_label)
        else:
            self.commit_btn.setText(f"Commit ({checked_count} files)   Ctrl+↵")
        self.commit_btn.setEnabled(can_commit)
        self.discard_menu_btn.setEnabled(not self._busy and len(self._files) > 0)
        has_curr = self.current_changed_file() is not None
        self.discard_file_btn.setEnabled(not self._busy and has_curr)

    def _emit_commit(self) -> None:
        if not self.commit_btn.isEnabled():
            return
        selected = self.selected_paths()
        type_prefix = str(self.type_combo.currentData() or COMMIT_TYPES[0].prefix)
        message = format_commit_message(
            type_prefix,
            self.scope_input.text(),
            self.desc_input.text(),
        )
        self.commit_requested.emit(selected, message)
