"""History tab: filterable commit log, metadata/stat detail, and on-demand full diff."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from gitit.commit_rules import COMMIT_TYPES
from gitit.desktop.diff_highlighter import UnifiedDiffHighlighter
from gitit.git_ops import CommitDetail, CommitEntry
from gitit.theme import ThemeTokens

_ROLE_COMMIT_ENTRY = int(Qt.ItemDataRole.UserRole) + 1


@dataclass(frozen=True)
class HistoryFilter:
    """Active filter parameters for `GitClient.get_commit_log`."""

    commit_type: str | None = None
    search: str | None = None
    all_branches: bool = False
    limit: int = 30


class HistoryView(QWidget):
    """Filterable Git commit history with metadata card, --stat, and on-demand full diff."""

    filter_changed = Signal(object)  # HistoryFilter
    commit_selected = Signal(str)  # full_hash
    load_diff_requested = Signal(str)  # full_hash

    def __init__(self, tokens: ThemeTokens, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._current_hash: str | None = None
        self._updating_filters = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 10, 14, 12)
        layout.setSpacing(10)

        # Filter bar
        filter_row = QHBoxLayout()
        filter_row.setSpacing(8)

        self.type_combo = QComboBox()
        self.type_combo.addItem("Type: All types", "")
        for ct in COMMIT_TYPES:
            self.type_combo.addItem(f"{ct.emoji} {ct.code}", ct.code)
        self.type_combo.currentIndexChanged.connect(self._emit_filter)
        filter_row.addWidget(self.type_combo)

        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("關鍵字搜尋 Commit 訊息… (Enter 套用)")
        self.search_input.setClearButtonEnabled(True)
        self.search_input.returnPressed.connect(self._emit_filter)
        filter_row.addWidget(self.search_input, 1)

        self.all_branches_check = QCheckBox("All branches (--all)")
        self.all_branches_check.toggled.connect(lambda _c: self._emit_filter())
        filter_row.addWidget(self.all_branches_check)

        self.limit_combo = QComboBox()
        for count in (20, 30, 50, 100):
            self.limit_combo.addItem(f"Limit: {count}", count)
        self.limit_combo.setCurrentIndex(1)
        self.limit_combo.currentIndexChanged.connect(self._emit_filter)
        filter_row.addWidget(self.limit_combo)

        apply_btn = QPushButton("篩選")
        apply_btn.clicked.connect(self._emit_filter)
        clear_btn = QPushButton("清除篩選")
        clear_btn.clicked.connect(self.reset_filters)
        filter_row.addWidget(apply_btn)
        filter_row.addWidget(clear_btn)
        layout.addLayout(filter_row)

        # Split: Commit list | Detail & On-Demand Diff
        splitter = QSplitter(Qt.Orientation.Horizontal)
        layout.addWidget(splitter, 1)

        left_box = QWidget()
        left_layout = QVBoxLayout(left_box)
        left_layout.setContentsMargins(0, 0, 8, 0)
        self._empty_label = QLabel("目前沒有符合條件的 Commit 紀錄。")
        self._empty_label.setObjectName("mutedText")
        self._empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._empty_label.setVisible(False)
        left_layout.addWidget(self._empty_label)

        self.commit_list = QListWidget()
        self.commit_list.currentItemChanged.connect(self._on_commit_current_changed)
        left_layout.addWidget(self.commit_list, 1)
        splitter.addWidget(left_box)

        right_box = QWidget()
        right_layout = QVBoxLayout(right_box)
        right_layout.setContentsMargins(8, 0, 0, 0)
        right_layout.setSpacing(8)

        meta_card = QFrame()
        meta_card.setObjectName("metaCard")
        meta_layout = QVBoxLayout(meta_card)
        meta_layout.setContentsMargins(12, 10, 12, 10)
        meta_layout.setSpacing(4)
        self._subject_label = QLabel("點選左側 Commit 檢視詳情")
        self._subject_label.setObjectName("commitSubject")
        self._subject_label.setWordWrap(True)
        self._meta_label = QLabel("")
        self._meta_label.setObjectName("monoText")
        self._body_label = QLabel("")
        self._body_label.setObjectName("mutedText")
        self._body_label.setWordWrap(True)
        meta_layout.addWidget(self._subject_label)
        meta_layout.addWidget(self._meta_label)
        meta_layout.addWidget(self._body_label)
        right_layout.addWidget(meta_card)

        stat_title = QLabel("CHANGED FILES (--stat)")
        stat_title.setObjectName("sectionTitle")
        right_layout.addWidget(stat_title)

        self.stat_viewer = QPlainTextEdit()
        self.stat_viewer.setObjectName("statViewer")
        self.stat_viewer.setReadOnly(True)
        self.stat_viewer.setMaximumHeight(130)
        self.stat_viewer.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        right_layout.addWidget(self.stat_viewer)

        diff_bar = QHBoxLayout()
        diff_title = QLabel("COMMIT PATCH DIFF (ON-DEMAND)")
        diff_title.setObjectName("sectionTitle")
        self.load_diff_btn = QPushButton("載入完整 Diff")
        self.load_diff_btn.setEnabled(False)
        self.load_diff_btn.clicked.connect(self._emit_load_diff)
        diff_bar.addWidget(diff_title)
        diff_bar.addStretch(1)
        diff_bar.addWidget(self.load_diff_btn)
        right_layout.addLayout(diff_bar)

        self.diff_viewer = QPlainTextEdit()
        self.diff_viewer.setObjectName("diffViewer")
        self.diff_viewer.setReadOnly(True)
        self.diff_viewer.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.diff_viewer.setPlaceholderText("點擊「載入完整 Diff」按需檢視此 Commit 的完整補丁。")
        self._highlighter = UnifiedDiffHighlighter(self.diff_viewer.document(), tokens)
        right_layout.addWidget(self.diff_viewer, 1)

        splitter.addWidget(right_box)
        splitter.setSizes([450, 660])

    def apply_theme(self, tokens: ThemeTokens) -> None:
        self._highlighter.update_theme(tokens)

    @property
    def current_subject(self) -> str:
        """Return the currently displayed commit subject line."""
        return self._subject_label.text()

    def current_filter(self) -> HistoryFilter:
        commit_type = str(self.type_combo.currentData() or "").strip() or None
        search = self.search_input.text().strip() or None
        limit = int(self.limit_combo.currentData() or 30)
        return HistoryFilter(
            commit_type=commit_type,
            search=search,
            all_branches=self.all_branches_check.isChecked(),
            limit=limit,
        )

    def reset_filters(self) -> None:
        self._updating_filters = True
        try:
            self.type_combo.setCurrentIndex(0)
            self.search_input.clear()
            self.all_branches_check.setChecked(False)
            self.limit_combo.setCurrentIndex(1)
        finally:
            self._updating_filters = False
        self._emit_filter()

    def set_loading(self) -> None:
        """Show a calm in-place loading state while fetching commit history."""
        self.commit_list.clear()
        self._current_hash = None
        self._empty_label.setText("正在讀取 Commit 歷史…")
        self._empty_label.setVisible(True)
        self.commit_list.setVisible(False)
        self.clear_detail()

    def set_commits(self, entries: Sequence[CommitEntry]) -> None:
        self.commit_list.clear()
        self._current_hash = None
        for entry in entries:
            refs_part = f"  [{entry.refs}]" if entry.refs else ""
            text = (
                f"{entry.subject}\n"
                f"{entry.short_hash}{refs_part}  ·  {entry.author}  ·  {entry.relative_date}"
            )
            item = QListWidgetItem(text)
            item.setData(_ROLE_COMMIT_ENTRY, entry)
            self.commit_list.addItem(item)

        has_entries = len(entries) > 0
        self._empty_label.setText("目前沒有符合條件的 Commit 紀錄。")
        self._empty_label.setVisible(not has_entries)
        self.commit_list.setVisible(has_entries)
        if has_entries:
            self.commit_list.setCurrentRow(0)
        else:
            self.clear_detail()

    def show_commit_detail(self, detail: CommitDetail) -> None:
        self._current_hash = detail.full_hash
        body_lines = detail.body.splitlines()
        subject = body_lines[0] if body_lines else detail.short_hash
        extra_body = "\n".join(body_lines[1:]).strip()
        refs_text = f"  ({detail.refs})" if detail.refs else ""

        self._subject_label.setText(subject)
        self._meta_label.setText(
            f"{detail.short_hash}{refs_text}  ·  {detail.author}  ·  {detail.iso_date}"
        )
        self._body_label.setText(extra_body)
        self._body_label.setVisible(bool(extra_body))
        self.stat_viewer.setPlainText(detail.stat or "(無檔案統計)")
        self.diff_viewer.clear()
        self.load_diff_btn.setEnabled(True)

    def show_commit_diff(self, diff_text: str) -> None:
        self.diff_viewer.setPlainText(diff_text or "(此 Commit 沒有文字差異)")

    def clear_detail(self) -> None:
        self._current_hash = None
        self._subject_label.setText("點選左側 Commit 檢視詳情")
        self._meta_label.setText("")
        self._body_label.setText("")
        self._body_label.setVisible(False)
        self.stat_viewer.clear()
        self.diff_viewer.clear()
        self.load_diff_btn.setEnabled(False)

    def _emit_filter(self) -> None:
        if self._updating_filters:
            return
        self.filter_changed.emit(self.current_filter())

    def _on_commit_current_changed(
        self,
        current: QListWidgetItem | None,
        _previous: QListWidgetItem | None,
    ) -> None:
        if current is None:
            return
        entry = current.data(_ROLE_COMMIT_ENTRY)
        if isinstance(entry, CommitEntry):
            self._current_hash = entry.full_hash
            self.commit_selected.emit(entry.full_hash)

    def _emit_load_diff(self) -> None:
        if self._current_hash:
            self.diff_viewer.setPlainText("載入完整 Diff 中…")
            self.load_diff_requested.emit(self._current_hash)
