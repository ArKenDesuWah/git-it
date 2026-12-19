"""Read-only project file browser tab with lazy directory tree and text/image preview."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QPoint, Qt, Signal
from PySide6.QtGui import QGuiApplication, QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSplitter,
    QStackedWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from gitit.desktop.workers import TaskRunner
from gitit.file_browser import (
    FileNode,
    FilePreview,
    PreviewKind,
    find_files,
    format_file_size,
    list_directory,
    read_file_preview,
)

_ROLE_NODE = int(Qt.ItemDataRole.UserRole) + 1
_ROLE_PLACEHOLDER = int(Qt.ItemDataRole.UserRole) + 2


class FilesView(QWidget):
    """Project-wide read-only file explorer supporting all projects (Git and Non-Git)."""

    open_file_requested = Signal(object)  # Path
    reveal_path_requested = Signal(object)  # Path

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._project_root: Path | None = None
        self._current_preview: FilePreview | None = None
        self._preview_gen = 0
        self._search_gen = 0
        self._runner = TaskRunner(self, max_threads=2)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        outer.addWidget(splitter)

        # ==================== Left Pane: Search + Lazy Tree ====================
        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(14, 12, 10, 12)
        left_layout.setSpacing(8)

        search_row = QHBoxLayout()
        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("搜尋檔名或相對路徑…")
        self.search_input.setClearButtonEnabled(True)
        self.search_input.textChanged.connect(self._on_search_changed)
        refresh_btn = QPushButton("↻")
        refresh_btn.setToolTip("重新整理檔案樹")
        refresh_btn.setFixedWidth(34)
        refresh_btn.clicked.connect(self.reload_tree)
        search_row.addWidget(self.search_input, 1)
        search_row.addWidget(refresh_btn)
        left_layout.addLayout(search_row)

        self.show_hidden_check = QCheckBox("顯示隱藏與建置目錄 (.git / .venv / node_modules)")
        self.show_hidden_check.toggled.connect(lambda _c: self.reload_tree())
        left_layout.addWidget(self.show_hidden_check)

        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.setIndentation(16)
        self.tree.itemExpanded.connect(self._on_item_expanded)
        self.tree.currentItemChanged.connect(self._on_current_item_changed)
        self.tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._open_context_menu)
        left_layout.addWidget(self.tree, 1)

        splitter.addWidget(left)

        # ==================== Right Pane: Read-Only Preview ====================
        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(10, 12, 14, 12)
        right_layout.setSpacing(8)

        header = QHBoxLayout()
        self._path_label = QLabel("選擇左側檔案以唯讀預覽")
        self._path_label.setObjectName("monoText")
        self._meta_badge = QLabel("")
        self._meta_badge.setObjectName("badgeStack")
        self._meta_badge.setVisible(False)

        self._copy_path_btn = QPushButton("Copy Path")
        self._copy_path_btn.setEnabled(False)
        self._copy_path_btn.clicked.connect(self._copy_current_path)
        self._reveal_btn = QPushButton("Folder")
        self._reveal_btn.setEnabled(False)
        self._reveal_btn.clicked.connect(self._reveal_current_file)
        self._open_editor_btn = QPushButton("Open in VS Code")
        self._open_editor_btn.setProperty("variant", "primary")
        self._open_editor_btn.setEnabled(False)
        self._open_editor_btn.clicked.connect(self._open_current_in_editor)

        header.addWidget(self._path_label)
        header.addWidget(self._meta_badge)
        header.addStretch(1)
        header.addWidget(self._copy_path_btn)
        header.addWidget(self._reveal_btn)
        header.addWidget(self._open_editor_btn)
        right_layout.addLayout(header)

        self._preview_stack = QStackedWidget()
        right_layout.addWidget(self._preview_stack, 1)

        # Page 0: Info / Binary / Error message
        self._message_label = QLabel("從左側選取任一專案檔案即可安全預覽內容（唯讀模式）。")
        self._message_label.setObjectName("mutedText")
        self._message_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._message_label.setWordWrap(True)
        self._preview_stack.addWidget(self._message_label)

        # Page 1: Text / Code preview
        self.text_viewer = QPlainTextEdit()
        self.text_viewer.setObjectName("filePreviewViewer")
        self.text_viewer.setReadOnly(True)
        self.text_viewer.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self._preview_stack.addWidget(self.text_viewer)

        # Page 2: Image preview
        img_scroll = QScrollArea()
        img_scroll.setWidgetResizable(True)
        img_host = QWidget()
        img_layout = QVBoxLayout(img_host)
        img_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._image_label = QLabel()
        self._image_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._image_info_label = QLabel("")
        self._image_info_label.setObjectName("mutedText")
        self._image_info_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        img_layout.addWidget(self._image_label)
        img_layout.addWidget(self._image_info_label)
        img_scroll.setWidget(img_host)
        self._preview_stack.addWidget(img_scroll)

        splitter.addWidget(right)
        splitter.setSizes([340, 780])

    @property
    def current_preview(self) -> FilePreview | None:
        return self._current_preview

    def set_project(self, project_root: Path | None) -> None:
        """Bind the file browser to a project root directory and populate top level."""
        self._project_root = project_root
        self._current_preview = None
        self._preview_gen += 1
        self._search_gen += 1
        self.search_input.blockSignals(True)
        self.search_input.clear()
        self.search_input.blockSignals(False)
        self._clear_preview()
        self.reload_tree()

    def reload_tree(self) -> None:
        """Rebuild the tree (or filtered flat list when a search query is active)."""
        self.tree.clear()
        if self._project_root is None or not self._project_root.is_dir():
            return

        query = self.search_input.text().strip()
        show_hidden = self.show_hidden_check.isChecked()
        if query:
            self._run_filtered_search(self._project_root, query, show_hidden=show_hidden)
            return

        nodes = list_directory(self._project_root, "", show_hidden=show_hidden)
        for node in nodes:
            self.tree.addTopLevelItem(self._make_tree_item(node, show_full_path=False))

    def shutdown(self) -> None:
        self._runner.wait_for_done(1500)

    def _make_tree_item(self, node: FileNode, *, show_full_path: bool) -> QTreeWidgetItem:
        if node.is_dir:
            label = f"📁 {node.name}/"
        else:
            display = node.rel_path if show_full_path else node.name
            label = f"📄 {display}   ({format_file_size(node.size_bytes)})"
        item = QTreeWidgetItem([label])
        item.setData(0, _ROLE_NODE, node)
        item.setToolTip(0, node.rel_path)
        if node.is_dir:
            placeholder = QTreeWidgetItem(["載入中…"])
            placeholder.setData(0, _ROLE_PLACEHOLDER, True)
            item.addChild(placeholder)
        return item

    def _on_item_expanded(self, item: QTreeWidgetItem) -> None:
        if self._project_root is None:
            return
        if item.childCount() != 1 or not item.child(0).data(0, _ROLE_PLACEHOLDER):
            return
        node = item.data(0, _ROLE_NODE)
        if not isinstance(node, FileNode) or not node.is_dir:
            return

        item.takeChildren()
        children = list_directory(
            self._project_root,
            node.rel_path,
            show_hidden=self.show_hidden_check.isChecked(),
        )
        for child in children:
            item.addChild(self._make_tree_item(child, show_full_path=False))

    def _on_search_changed(self, _text: str) -> None:
        self.reload_tree()

    def _run_filtered_search(self, root: Path, query: str, *, show_hidden: bool) -> None:
        self._search_gen += 1
        gen = self._search_gen

        def _worker() -> list[FileNode]:
            return find_files(root, query, show_hidden=show_hidden, limit=200)

        def _on_ok(nodes: list[FileNode]) -> None:
            if gen != self._search_gen:
                return
            self.tree.clear()
            for node in nodes:
                self.tree.addTopLevelItem(self._make_tree_item(node, show_full_path=True))

        self._runner.submit(_worker, on_success=_on_ok)

    def _on_current_item_changed(
        self,
        current: QTreeWidgetItem | None,
        _previous: QTreeWidgetItem | None,
    ) -> None:
        if current is None or self._project_root is None:
            return
        node = current.data(0, _ROLE_NODE)
        if not isinstance(node, FileNode) or node.is_dir:
            return
        self.preview_file(node.rel_path)

    def preview_file(self, rel_path: str) -> None:
        """Load a read-only preview for `rel_path` asynchronously."""
        if self._project_root is None:
            return
        root = self._project_root
        self._preview_gen += 1
        gen = self._preview_gen
        self._path_label.setText(rel_path)
        self._meta_badge.setText("Loading…")
        self._meta_badge.setVisible(True)

        def _worker() -> FilePreview:
            return read_file_preview(root, rel_path)

        def _on_ok(preview: FilePreview) -> None:
            if gen != self._preview_gen:
                return
            self._apply_preview(preview)

        self._runner.submit(_worker, on_success=_on_ok)

    def _apply_preview(self, preview: FilePreview) -> None:
        self._current_preview = preview
        self._path_label.setText(preview.rel_path)
        self._copy_path_btn.setEnabled(True)
        self._reveal_btn.setEnabled(preview.abs_path.exists())
        self._open_editor_btn.setEnabled(preview.abs_path.is_file())

        size_text = format_file_size(preview.size_bytes)
        if preview.kind == PreviewKind.TEXT:
            badge = f"{preview.line_count} lines · {size_text}"
            if preview.is_truncated:
                badge += " · Truncated"
            self._meta_badge.setText(badge)
            self._meta_badge.setVisible(True)
            content = preview.content
            if preview.is_truncated:
                content += "\n\n# --- File preview truncated at 256 KB ---"
            self.text_viewer.setPlainText(content)
            self._preview_stack.setCurrentIndex(1)
            return

        if preview.kind == PreviewKind.IMAGE:
            pixmap = QPixmap(str(preview.abs_path))
            if not pixmap.isNull():
                scaled = pixmap.scaled(
                    680,
                    520,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
                self._image_label.setPixmap(scaled)
                self._image_info_label.setText(
                    f"{pixmap.width()} × {pixmap.height()} px · {size_text}"
                )
                self._meta_badge.setText(
                    f"Image · {pixmap.width()}×{pixmap.height()} · {size_text}"
                )
                self._meta_badge.setVisible(True)
                self._preview_stack.setCurrentIndex(2)
                return
            self._meta_badge.setText(f"Image · {size_text}")
            self._meta_badge.setVisible(True)
            self._message_label.setText("無法渲染此圖片格式，請點右上角以系統工具檢視。")
            self._preview_stack.setCurrentIndex(0)
            return

        self._meta_badge.setText(
            f"{'Binary' if preview.kind == PreviewKind.BINARY else 'Error'} · {size_text}"
        )
        self._meta_badge.setVisible(True)
        self._message_label.setText(preview.content or "無法顯示此檔案預覽。")
        self._preview_stack.setCurrentIndex(0)

    def _clear_preview(self) -> None:
        self._path_label.setText("選擇左側檔案以唯讀預覽")
        self._meta_badge.setVisible(False)
        self._copy_path_btn.setEnabled(False)
        self._reveal_btn.setEnabled(False)
        self._open_editor_btn.setEnabled(False)
        self.text_viewer.clear()
        self._message_label.setText("從左側選取任一專案檔案即可安全預覽內容（唯讀模式）。")
        self._preview_stack.setCurrentIndex(0)

    def _copy_current_path(self) -> None:
        if self._current_preview is not None:
            QGuiApplication.clipboard().setText(self._current_preview.rel_path)

    def _reveal_current_file(self) -> None:
        if self._current_preview is not None:
            self.reveal_path_requested.emit(self._current_preview.abs_path)

    def _open_current_in_editor(self) -> None:
        if self._current_preview is not None:
            self.open_file_requested.emit(self._current_preview.abs_path)

    def _open_context_menu(self, pos: QPoint) -> None:
        if self._project_root is None:
            return
        item = self.tree.itemAt(pos)
        if item is None:
            return
        node = item.data(0, _ROLE_NODE)
        if not isinstance(node, FileNode):
            return
        abs_path = (self._project_root / node.rel_path).resolve()

        menu = QMenu(self)
        if not node.is_dir:
            menu.addAction(
                "在 VS Code 開啟檔案",
                lambda: self.open_file_requested.emit(abs_path),
            )
        menu.addAction(
            "在檔案總管顯示 (Explorer)",
            lambda: self.reveal_path_requested.emit(abs_path),
        )
        menu.addAction(
            "複製相對路徑",
            lambda: QGuiApplication.clipboard().setText(node.rel_path),
        )
        menu.exec(self.tree.viewport().mapToGlobal(pos))
