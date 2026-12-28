"""Project file browser tab with editable Markdown view mode, text mode & zoom."""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from dataclasses import replace
from pathlib import Path, PurePosixPath

from PySide6.QtCore import (
    QBuffer,
    QByteArray,
    QIODevice,
    QMimeData,
    QPoint,
    QSize,
    Qt,
    QUrl,
    Signal,
)
from PySide6.QtGui import (
    QFont,
    QGuiApplication,
    QKeyEvent,
    QMovie,
    QPaintEvent,
    QPixmap,
    QResizeEvent,
    QTextBlockFormat,
    QTextCharFormat,
    QTextDocument,
    QWheelEvent,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QButtonGroup,
    QCheckBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSplitter,
    QStackedWidget,
    QTextEdit,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from gitit.desktop.markdown_rich import (
    _get_anim_controller,
    _get_video_controller,
    apply_markdown_default_stylesheet,
    is_code_block_format,
    load_document_images,
    mount_document_videos,
    paint_markdown_decorations,
    style_markdown_document,
    toggle_code_block_on_cursor,
    toggle_inline_code_on_cursor,
)
from gitit.desktop.media_player_card import InlineVideoCard, detect_animated_format
from gitit.desktop.workers import TaskRunner
from gitit.file_browser import (
    FileNode,
    FilePreview,
    PreviewKind,
    copy_or_move_entries,
    create_project_file,
    create_project_folder,
    delete_project_entries,
    find_files,
    format_file_size,
    is_markdown_path,
    list_directory,
    read_file_preview,
    rename_project_entry,
    write_project_file,
)
from gitit.theme import TWILIGHT_FORGE, ThemeTokens
from gitit.workspace import DEFAULT_TEXT_ZOOM, TEXT_ZOOM_STEP, clamp_text_zoom

_ROLE_NODE = int(Qt.ItemDataRole.UserRole) + 1
_ROLE_PLACEHOLDER = int(Qt.ItemDataRole.UserRole) + 2
_MIME_GITIT_OP = "application/x-gitit-file-op"
_MIME_WIN_DROP_EFFECT = "Preferred DropEffect"
_WIN_DROP_EFFECT_MOVE = b"\x02\x00\x00\x00"
_WIN_DROP_EFFECT_COPY = b"\x05\x00\x00\x00"
_FENCED_TABLE_QUIRK_RE = re.compile(r"\n\|```\n\s*\|")


def _export_markdown_from_doc(
    doc: QTextDocument,
    *,
    preserve_trailing_newline: bool,
) -> str:
    """Export GitHub-flavored Markdown from a QTextDocument, cleaning Qt 6.12 quirks."""
    raw = doc.toMarkdown(QTextDocument.MarkdownFeature.MarkdownDialectGitHub)
    raw = _FENCED_TABLE_QUIRK_RE.sub("\n```\n\n|", raw)
    stripped = raw.rstrip("\r\n")
    if not stripped:
        return ""
    return f"{stripped}\n" if preserve_trailing_newline else stripped


def _handle_zoom_save_key(widget: QWidget, event: QKeyEvent) -> bool:
    mods = event.modifiers()
    ctrl = bool(mods & Qt.KeyboardModifier.ControlModifier)
    alt = bool(mods & Qt.KeyboardModifier.AltModifier)
    if not ctrl or alt:
        return False
    key = event.key()
    if key in (Qt.Key.Key_Plus, Qt.Key.Key_Equal):
        widget.zoom_step_requested.emit(1)  # type: ignore[attr-defined]
        event.accept()
        return True
    if key in (Qt.Key.Key_Minus, Qt.Key.Key_Underscore):
        widget.zoom_step_requested.emit(-1)  # type: ignore[attr-defined]
        event.accept()
        return True
    if key == Qt.Key.Key_0:
        widget.zoom_reset_requested.emit()  # type: ignore[attr-defined]
        event.accept()
        return True
    if key == Qt.Key.Key_S:
        widget.save_requested.emit()  # type: ignore[attr-defined]
        event.accept()
        return True
    return False


class _ZoomablePlainTextEdit(QPlainTextEdit):
    """Plain-text/code editor supporting Ctrl+Wheel, Ctrl+/-/0 zoom, and Ctrl+S save."""

    zoom_step_requested = Signal(int)
    zoom_reset_requested = Signal()
    save_requested = Signal()

    def wheelEvent(self, event: QWheelEvent) -> None:  # noqa: N802
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            delta = event.angleDelta().y()
            if delta != 0:
                self.zoom_step_requested.emit(1 if delta > 0 else -1)
            event.accept()
            return
        super().wheelEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        if _handle_zoom_save_key(self, event):
            return
        super().keyPressEvent(event)


class _ZoomableMarkdownEdit(QTextEdit):
    """Rich Markdown editor with styled code areas, Ctrl+B/I/Shift+C/` formatting & zoom."""

    zoom_step_requested = Signal(int)
    zoom_reset_requested = Signal()
    save_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._tokens: ThemeTokens = TWILIGHT_FORGE
        self._zoom_percent = DEFAULT_TEXT_ZOOM
        self.verticalScrollBar().valueChanged.connect(self._on_scroll_or_layout)
        self.horizontalScrollBar().valueChanged.connect(self._on_scroll_or_layout)
        self.document().documentLayout().documentSizeChanged.connect(
            lambda _sz: self._reposition_videos()
        )
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self._show_format_menu)

    def _on_scroll_or_layout(self, _value: int = 0) -> None:
        self._reposition_videos()
        self.viewport().update()

    def _reposition_videos(self) -> None:
        _get_video_controller(self).reposition()

    def embedded_video_cards(self) -> list[InlineVideoCard]:
        return _get_video_controller(self).cards()

    def cleanup_media(self) -> None:
        _get_anim_controller(self).clear()
        _get_video_controller(self).clear()

    def set_theme_and_zoom(self, tokens: ThemeTokens, zoom_percent: int) -> None:
        self._tokens = tokens
        self._zoom_percent = clamp_text_zoom(zoom_percent)
        _get_video_controller(self).apply_theme(tokens)
        self._reposition_videos()
        self.viewport().update()

    def resizeEvent(self, event: QResizeEvent) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._reposition_videos()

    def _show_format_menu(self, pos: QPoint) -> None:
        menu = self.createStandardContextMenu(pos)
        if not self.isReadOnly():
            menu.addSeparator()
            menu.addAction(
                "切換程式碼區塊 (Ctrl+Shift+C)",
                lambda: (
                    toggle_code_block_on_cursor(
                        self.textCursor(),
                        self._tokens,
                        zoom_percent=self._zoom_percent,
                    ),
                    self.viewport().update(),
                ),
            )
            menu.addAction(
                "切換行內程式碼 (Ctrl+`)",
                lambda: (
                    toggle_inline_code_on_cursor(self.textCursor(), self._tokens),
                    self.viewport().update(),
                ),
            )
        menu.exec(self.viewport().mapToGlobal(pos))

    def wheelEvent(self, event: QWheelEvent) -> None:  # noqa: N802
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            delta = event.angleDelta().y()
            if delta != 0:
                self.zoom_step_requested.emit(1 if delta > 0 else -1)
            event.accept()
            return
        super().wheelEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        if _handle_zoom_save_key(self, event):
            return
        mods = event.modifiers()
        ctrl = bool(mods & Qt.KeyboardModifier.ControlModifier)
        shift = bool(mods & Qt.KeyboardModifier.ShiftModifier)
        alt = bool(mods & Qt.KeyboardModifier.AltModifier)

        if not self.isReadOnly() and ctrl and not alt:
            if shift and event.key() == Qt.Key.Key_C:
                toggle_code_block_on_cursor(
                    self.textCursor(),
                    self._tokens,
                    zoom_percent=self._zoom_percent,
                )
                self.viewport().update()
                event.accept()
                return
            if event.key() == Qt.Key.Key_QuoteLeft:
                toggle_inline_code_on_cursor(self.textCursor(), self._tokens)
                self.viewport().update()
                event.accept()
                return
            if event.key() == Qt.Key.Key_B:
                fmt = QTextCharFormat()
                cur_weight = self.fontWeight()
                fmt.setFontWeight(
                    QFont.Weight.Normal if cur_weight >= QFont.Weight.Bold else QFont.Weight.Bold
                )
                self.mergeCurrentCharFormat(fmt)
                event.accept()
                return
            if event.key() == Qt.Key.Key_I:
                fmt = QTextCharFormat()
                fmt.setFontItalic(not self.fontItalic())
                self.mergeCurrentCharFormat(fmt)
                event.accept()
                return

        # Keep inner lines of a code block compact when pressing Enter inside the block
        if (
            not self.isReadOnly()
            and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
            and is_code_block_format(self.textCursor().blockFormat())
        ):
            super().keyPressEvent(event)
            cur = self.textCursor()
            new_blk = cur.block()
            prev_blk = new_blk.previous()
            if prev_blk.isValid() and is_code_block_format(prev_blk.blockFormat()):
                pbf = QTextBlockFormat(prev_blk.blockFormat())
                if pbf.bottomMargin() > 0.0:
                    nbf = QTextBlockFormat(new_blk.blockFormat())
                    nbf.setTopMargin(0.0)
                    pbf.setBottomMargin(0.0)
                    tmp = self.textCursor()
                    tmp.setPosition(prev_blk.position())
                    tmp.setBlockFormat(pbf)
                    tmp.setPosition(new_blk.position())
                    tmp.setBlockFormat(nbf)
            self.viewport().update()
            return

        super().keyPressEvent(event)

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        paint_markdown_decorations(
            self.viewport(),
            self.document(),
            self._tokens,
            scroll_x=self.horizontalScrollBar().value(),
            scroll_y=self.verticalScrollBar().value(),
        )
        super().paintEvent(event)


class _ExplorerTreeWidget(QTreeWidget):
    """Multi-select project tree supporting Windows Explorer keyboard shortcuts."""

    copy_shortcut = Signal()
    cut_shortcut = Signal()
    paste_shortcut = Signal()
    rename_shortcut = Signal()
    delete_shortcut = Signal()
    new_folder_shortcut = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        mods = event.modifiers()
        ctrl = bool(mods & Qt.KeyboardModifier.ControlModifier)
        shift = bool(mods & Qt.KeyboardModifier.ShiftModifier)
        alt = bool(mods & Qt.KeyboardModifier.AltModifier)
        key = event.key()

        if ctrl and not alt and not shift:
            if key == Qt.Key.Key_C:
                self.copy_shortcut.emit()
                event.accept()
                return
            if key == Qt.Key.Key_X:
                self.cut_shortcut.emit()
                event.accept()
                return
            if key == Qt.Key.Key_V:
                self.paste_shortcut.emit()
                event.accept()
                return
        if ctrl and shift and not alt and key == Qt.Key.Key_N:
            self.new_folder_shortcut.emit()
            event.accept()
            return
        if not ctrl and not alt and not shift:
            if key == Qt.Key.Key_F2:
                self.rename_shortcut.emit()
                event.accept()
                return
            if key == Qt.Key.Key_Delete:
                self.delete_shortcut.emit()
                event.accept()
                return
        super().keyPressEvent(event)


class FilesView(QWidget):
    """Project-wide file explorer with editable Markdown View Mode, Text Mode & zoom."""

    open_file_requested = Signal(object)  # Path
    reveal_path_requested = Signal(object)  # Path
    file_saved = Signal(object)  # Path
    files_changed = Signal()
    zoom_changed = Signal(int)  # percent
    status_message = Signal(str, str)  # message, tone

    def __init__(
        self,
        tokens: ThemeTokens = TWILIGHT_FORGE,
        *,
        zoom_percent: int = DEFAULT_TEXT_ZOOM,
        confirm_delete: Callable[[Sequence[FileNode]], bool] | None = None,
        clipboard_mime_getter: Callable[[], QMimeData | None] | None = None,
        clipboard_mime_setter: Callable[[QMimeData | None], None] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._tokens = tokens
        self._zoom_percent = clamp_text_zoom(zoom_percent)
        self._confirm_delete = confirm_delete
        self._clipboard_mime_getter = clipboard_mime_getter
        self._clipboard_mime_setter = clipboard_mime_setter
        self._fallback_file_op: tuple[list[Path], bool] | None = None
        self._project_root: Path | None = None
        self._current_preview: FilePreview | None = None
        self._saved_text = ""
        self._working_text = ""
        self._is_dirty = False
        self._is_editable = False
        self._is_markdown_file = False
        self._active_mode = "text"  # "markdown" | "text"
        self._preferred_md_mode = "markdown"
        self._syncing_editors = False
        self._resource_sync_depth = 0
        self._image_fetcher = None
        self._media_fetcher = None
        self._preview_ba: QByteArray | None = None
        self._preview_buf: QBuffer | None = None
        self._preview_movie: QMovie | None = None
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

        ops_row = QHBoxLayout()
        ops_row.setSpacing(4)
        self.new_file_btn = QPushButton("+ 檔案")
        self.new_file_btn.setToolTip("在目前選取資料夾新增檔案")
        self.new_file_btn.clicked.connect(lambda: self.create_new_file())
        self.new_folder_btn = QPushButton("+ 資料夾")
        self.new_folder_btn.setToolTip("在目前選取資料夾新增子資料夾 (Ctrl+Shift+N)")
        self.new_folder_btn.clicked.connect(lambda: self.create_new_folder())
        self.paste_btn = QPushButton("📋 貼上")
        self.paste_btn.setToolTip("貼上剪貼簿內的檔案或資料夾 (Ctrl+V)")
        self.paste_btn.clicked.connect(lambda: self.paste_into_target())
        ops_row.addWidget(self.new_file_btn)
        ops_row.addWidget(self.new_folder_btn)
        ops_row.addWidget(self.paste_btn)
        ops_row.addStretch(1)
        left_layout.addLayout(ops_row)

        self.tree = _ExplorerTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.setIndentation(16)
        self.tree.itemExpanded.connect(self._on_item_expanded)
        self.tree.currentItemChanged.connect(self._on_current_item_changed)
        self.tree.copy_shortcut.connect(self.copy_selected)
        self.tree.cut_shortcut.connect(self.cut_selected)
        self.tree.paste_shortcut.connect(self.paste_into_target)
        self.tree.rename_shortcut.connect(self.rename_selected)
        self.tree.delete_shortcut.connect(self.delete_selected)
        self.tree.new_folder_shortcut.connect(self.create_new_folder)
        self.tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._open_context_menu)
        left_layout.addWidget(self.tree, 1)

        splitter.addWidget(left)

        # ==================== Right Pane: Preview / Editor ====================
        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(10, 12, 14, 12)
        right_layout.setSpacing(8)

        header = QHBoxLayout()
        header.setSpacing(6)
        self._path_label = QLabel("選擇左側檔案以檢視或編輯")
        self._path_label.setObjectName("monoText")
        self._meta_badge = QLabel("")
        self._meta_badge.setObjectName("badgeStack")
        self._meta_badge.setVisible(False)

        # Segmented Markdown / Text toggle (visible for .md files)
        self.markdown_mode_btn = QPushButton("📖 Markdown")
        self.markdown_mode_btn.setCheckable(True)
        self.markdown_mode_btn.setProperty("variant", "chip")
        self.markdown_mode_btn.setToolTip("切換至可視化 Markdown 檢視／編輯模式")
        self.markdown_mode_btn.setVisible(False)

        self.text_mode_btn = QPushButton("📝 Text")
        self.text_mode_btn.setCheckable(True)
        self.text_mode_btn.setProperty("variant", "chip")
        self.text_mode_btn.setToolTip("切換至純文字 Markdown 原始碼編輯模式")
        self.text_mode_btn.setVisible(False)

        mode_group = QButtonGroup(self)
        mode_group.setExclusive(True)
        mode_group.addButton(self.markdown_mode_btn)
        mode_group.addButton(self.text_mode_btn)
        self.markdown_mode_btn.clicked.connect(lambda: self.set_view_mode("markdown"))
        self.text_mode_btn.clicked.connect(lambda: self.set_view_mode("text"))

        # Save / Revert actions (visible for editable text/Markdown files)
        self.save_btn = QPushButton("💾 Save")
        self.save_btn.setProperty("variant", "primary")
        self.save_btn.setToolTip("儲存變更至磁碟 (Ctrl+S)")
        self.save_btn.setEnabled(False)
        self.save_btn.setVisible(False)
        self.save_btn.clicked.connect(self.save_current_file)

        self.revert_btn = QPushButton("↩ 還原")
        self.revert_btn.setToolTip("捨棄未儲存變更並還原磁碟內容")
        self.revert_btn.setEnabled(False)
        self.revert_btn.setVisible(False)
        self.revert_btn.clicked.connect(self.revert_current_file)

        # Zoom controls
        self.zoom_out_btn = QPushButton("A-")
        self.zoom_out_btn.setToolTip("縮小文字 (Ctrl+- / Ctrl+滾輪)")
        self.zoom_out_btn.setFixedWidth(34)
        self.zoom_out_btn.clicked.connect(self.zoom_out)

        self.zoom_reset_btn = QPushButton(f"{self._zoom_percent}%")
        self.zoom_reset_btn.setToolTip("重設文字縮放至 100% (Ctrl+0)")
        self.zoom_reset_btn.setMinimumWidth(48)
        self.zoom_reset_btn.clicked.connect(self.reset_zoom)

        self.zoom_in_btn = QPushButton("A+")
        self.zoom_in_btn.setToolTip("放大文字 (Ctrl++ / Ctrl+滾輪)")
        self.zoom_in_btn.setFixedWidth(34)
        self.zoom_in_btn.clicked.connect(self.zoom_in)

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
        header.addWidget(self.markdown_mode_btn)
        header.addWidget(self.text_mode_btn)
        header.addWidget(self.save_btn)
        header.addWidget(self.revert_btn)
        header.addWidget(self.zoom_out_btn)
        header.addWidget(self.zoom_reset_btn)
        header.addWidget(self.zoom_in_btn)
        header.addWidget(self._copy_path_btn)
        header.addWidget(self._reveal_btn)
        header.addWidget(self._open_editor_btn)
        right_layout.addLayout(header)

        self._preview_stack = QStackedWidget()
        right_layout.addWidget(self._preview_stack, 1)

        # Page 0: Info / Binary / Error message
        self._message_label = QLabel(
            "從左側選取任一專案檔案即可檢視或編輯（Markdown 支援雙模式）。"
        )
        self._message_label.setObjectName("mutedText")
        self._message_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._message_label.setWordWrap(True)
        self._preview_stack.addWidget(self._message_label)

        # Page 1: Plain Text / Code editor
        self.text_viewer = _ZoomablePlainTextEdit()
        self.text_viewer.setObjectName("filePreviewViewer")
        self.text_viewer.setReadOnly(True)
        self.text_viewer.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.text_viewer.textChanged.connect(self._on_editor_text_changed)
        self.text_viewer.zoom_step_requested.connect(self._on_zoom_step)
        self.text_viewer.zoom_reset_requested.connect(self.reset_zoom)
        self.text_viewer.save_requested.connect(self.save_current_file)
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

        # Page 3: Editable Rich Markdown View Mode
        self.markdown_editor = _ZoomableMarkdownEdit()
        self.markdown_editor.setObjectName("markdownEditor")
        self.markdown_editor.setAcceptRichText(True)
        self.markdown_editor.setReadOnly(True)
        self.markdown_editor.textChanged.connect(self._on_editor_text_changed)
        self.markdown_editor.zoom_step_requested.connect(self._on_zoom_step)
        self.markdown_editor.zoom_reset_requested.connect(self.reset_zoom)
        self.markdown_editor.save_requested.connect(self.save_current_file)
        self._preview_stack.addWidget(self.markdown_editor)

        # Page 4: Embedded direct video preview
        video_host = QWidget()
        video_layout = QVBoxLayout(video_host)
        video_layout.setContentsMargins(16, 16, 16, 16)
        self.video_preview_card = InlineVideoCard(self._tokens)
        video_layout.addWidget(self.video_preview_card, 1)
        self._preview_stack.addWidget(video_host)

        splitter.addWidget(right)
        splitter.setSizes([300, 860])

        self._apply_zoom_styles()

    # ==================== Public Properties & Seams ====================

    @property
    def current_preview(self) -> FilePreview | None:
        return self._current_preview

    @property
    def view_mode(self) -> str:
        """Return active editor mode (`"markdown"` or `"text"`)."""
        return self._active_mode

    @property
    def is_dirty(self) -> bool:
        """Return True when the active file has unsaved in-memory edits."""
        return self._is_dirty

    @property
    def zoom_percent(self) -> int:
        """Return current text zoom percentage."""
        return self._zoom_percent

    def apply_theme(self, tokens: ThemeTokens) -> None:
        """Update ThemeTokens and restyle Markdown tables/code blocks without losing edits."""
        self._tokens = tokens
        self.video_preview_card.apply_theme(tokens)
        self._apply_zoom_styles()
        if self._is_markdown_file and self._current_preview is not None:
            preserve_text = self.current_editor_text()
            was_dirty = self._is_dirty
            self._render_markdown_editor(preserve_text)
            self._is_dirty = was_dirty
            if was_dirty:
                self.markdown_editor.document().setModified(True)
            self._refresh_dirty_ui()

    def set_zoom_percent(self, percent: int, *, emit_signal: bool = True) -> int:
        """Set text zoom percentage across both Text and Markdown modes."""
        clamped = clamp_text_zoom(percent)
        changed = clamped != self._zoom_percent
        self._zoom_percent = clamped
        self._apply_zoom_styles()
        if changed and emit_signal:
            self.zoom_changed.emit(clamped)
        return clamped

    def zoom_in(self) -> int:
        return self.set_zoom_percent(self._zoom_percent + TEXT_ZOOM_STEP)

    def zoom_out(self) -> int:
        return self.set_zoom_percent(self._zoom_percent - TEXT_ZOOM_STEP)

    def reset_zoom(self) -> int:
        return self.set_zoom_percent(DEFAULT_TEXT_ZOOM)

    def _on_zoom_step(self, steps: int) -> None:
        self.set_zoom_percent(self._zoom_percent + steps * TEXT_ZOOM_STEP)

    def _apply_zoom_styles(self) -> None:
        pct = self._zoom_percent
        self.zoom_reset_btn.setText(f"{pct}%")
        text_px = max(8, round(13 * pct / 100))
        md_px = max(9, round(14 * pct / 100))
        self.text_viewer.setStyleSheet(f"font-size: {text_px}px;")
        self.markdown_editor.setStyleSheet(f"font-size: {md_px}px;")
        self.markdown_editor.set_theme_and_zoom(self._tokens, pct)
        apply_markdown_default_stylesheet(
            self.markdown_editor.document(),
            self._tokens,
            zoom_percent=pct,
        )

    def _begin_resource_sync(self) -> None:
        self._resource_sync_depth += 1
        self._syncing_editors = True

    def _end_resource_sync(self) -> None:
        self._resource_sync_depth = max(0, self._resource_sync_depth - 1)
        if self._resource_sync_depth == 0:
            self._syncing_editors = False

    def _render_markdown_editor(self, md_text: str) -> None:
        self._begin_resource_sync()
        try:
            doc = self.markdown_editor.document()
            doc.setMarkdown(md_text, QTextDocument.MarkdownFeature.MarkdownDialectGitHub)
            style_markdown_document(doc, self._tokens, zoom_percent=self._zoom_percent)
            self.markdown_editor.set_theme_and_zoom(self._tokens, self._zoom_percent)
        finally:
            self._end_resource_sync()

        base_dir = (
            self._current_preview.abs_path.parent
            if self._current_preview is not None
            else self._project_root
        )
        load_document_images(
            self.markdown_editor,
            self._tokens,
            base_dir=base_dir,
            fetcher=self._image_fetcher,
            on_before_apply=self._begin_resource_sync,
            on_after_apply=self._end_resource_sync,
        )
        mount_document_videos(
            self.markdown_editor,
            self._tokens,
            base_dir=base_dir,
            media_fetcher=self._media_fetcher,
            on_before_apply=self._begin_resource_sync,
            on_after_apply=self._end_resource_sync,
        )

    def current_editor_text(self) -> str:
        """Return latest in-memory text, exporting from Markdown editor only when edited."""
        if self._active_mode == "markdown":
            if self.markdown_editor.document().isModified():
                return _export_markdown_from_doc(
                    self.markdown_editor.document(),
                    preserve_trailing_newline=self._saved_text.endswith("\n"),
                )
            return self._working_text
        if self.text_viewer.document().isModified():
            return self.text_viewer.toPlainText()
        return self._working_text

    def set_view_mode(self, mode: str) -> None:
        """Switch between `"markdown"` and `"text"` modes, synchronizing any edits."""
        if mode not in ("markdown", "text"):
            return
        if mode == "markdown" and not self._is_markdown_file:
            return
        if self._current_preview is None or self._current_preview.kind != PreviewKind.TEXT:
            return

        if mode == "text":
            if self._active_mode == "markdown" and self.markdown_editor.document().isModified():
                self._working_text = _export_markdown_from_doc(
                    self.markdown_editor.document(),
                    preserve_trailing_newline=self._saved_text.endswith("\n"),
                )
                self._is_dirty = self._working_text != self._saved_text
            self._syncing_editors = True
            try:
                self.text_viewer.setPlainText(self._working_text)
                self.text_viewer.document().setModified(False)
            finally:
                self._syncing_editors = False
            self.markdown_editor.cleanup_media()
            self._active_mode = "text"
            self._preferred_md_mode = "text"
            self.text_mode_btn.setChecked(True)
            self._preview_stack.setCurrentIndex(1)
        else:
            if self._active_mode == "text" and self.text_viewer.document().isModified():
                self._working_text = self.text_viewer.toPlainText()
                self._is_dirty = self._working_text != self._saved_text
            self._render_markdown_editor(self._working_text)
            self._active_mode = "markdown"
            self._preferred_md_mode = "markdown"
            self.markdown_mode_btn.setChecked(True)
            self._preview_stack.setCurrentIndex(3)

        self._refresh_dirty_ui()

    def save_current_file(self) -> bool:
        """Persist current edits back to disk inside the active project root."""
        if self._project_root is None or self._current_preview is None or not self._is_editable:
            return False
        text = self.current_editor_text()
        try:
            saved_path = write_project_file(
                self._project_root,
                self._current_preview.rel_path,
                text,
            )
        except (OSError, ValueError) as exc:
            self.status_message.emit(f"儲存失敗：{exc}", "error")
            return False

        self._saved_text = text
        self._working_text = text
        self._is_dirty = False
        self._syncing_editors = True
        try:
            if self._active_mode == "markdown":
                self.markdown_editor.document().setModified(False)
                self.text_viewer.setPlainText(text)
                self.text_viewer.document().setModified(False)
            else:
                self.text_viewer.document().setModified(False)
                if self._is_markdown_file:
                    self._render_markdown_editor(text)
        finally:
            self._syncing_editors = False

        try:
            size_bytes = saved_path.stat().st_size
        except OSError:
            size_bytes = len(text.encode("utf-8"))
        self._current_preview = replace(
            self._current_preview,
            size_bytes=size_bytes,
            line_count=text.count("\n") + (1 if text else 0),
            content=text,
        )
        self._refresh_dirty_ui()
        self.file_saved.emit(saved_path)
        self.status_message.emit(f"已儲存 {self._current_preview.rel_path}", "success")
        return True

    def revert_current_file(self) -> bool:
        """Discard unsaved edits and restore the last loaded/saved disk content."""
        if self._current_preview is None or self._current_preview.kind != PreviewKind.TEXT:
            return False
        self._working_text = self._saved_text
        self._is_dirty = False
        self._syncing_editors = True
        try:
            self.text_viewer.setPlainText(self._saved_text)
            self.text_viewer.document().setModified(False)
            if self._is_markdown_file:
                self._render_markdown_editor(self._saved_text)
        finally:
            self._syncing_editors = False
        self._refresh_dirty_ui()
        return True

    def _on_editor_text_changed(self) -> None:
        if self._syncing_editors or not self._is_editable:
            return
        if self._active_mode == "markdown":
            self._is_dirty = self.markdown_editor.document().isModified()
        else:
            self._is_dirty = self.text_viewer.toPlainText() != self._saved_text
        self._refresh_dirty_ui()

    def _refresh_dirty_ui(self) -> None:
        preview = self._current_preview
        if preview is None:
            self._path_label.setText("選擇左側檔案以檢視或編輯")
            self.save_btn.setEnabled(False)
            self.revert_btn.setEnabled(False)
            return
        dirty_prefix = "● " if self._is_dirty else ""
        self._path_label.setText(f"{dirty_prefix}{preview.rel_path}")
        if preview.kind == PreviewKind.TEXT:
            size_text = format_file_size(preview.size_bytes)
            badge = f"{preview.line_count} lines · {size_text}"
            if preview.is_truncated:
                badge += " · Truncated (唯讀)"
            elif self._is_dirty:
                badge += " · 未儲存"
            self._meta_badge.setText(badge)
            self._meta_badge.setVisible(True)
        self.save_btn.setEnabled(self._is_editable and self._is_dirty)
        self.revert_btn.setEnabled(self._is_editable and self._is_dirty)

    # ==================== Project Binding & Tree ====================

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

    def _collect_expanded_rel_paths(self) -> set[str]:
        expanded: set[str] = set()

        def _walk(item: QTreeWidgetItem) -> None:
            node = item.data(0, _ROLE_NODE)
            if isinstance(node, FileNode) and node.is_dir and item.isExpanded():
                expanded.add(node.rel_path)
                for idx in range(item.childCount()):
                    _walk(item.child(idx))

        for idx in range(self.tree.topLevelItemCount()):
            top = self.tree.topLevelItem(idx)
            if top is not None:
                _walk(top)
        return expanded

    def _expand_and_select_rel_path(
        self,
        expanded_paths: set[str],
        select_rel_path: str | None,
    ) -> None:
        if select_rel_path:
            parts = PurePosixPath(select_rel_path).parts
            for depth in range(1, len(parts)):
                expanded_paths.add(PurePosixPath(*parts[:depth]).as_posix())

        found_item: QTreeWidgetItem | None = None

        def _apply(item: QTreeWidgetItem) -> None:
            nonlocal found_item
            node = item.data(0, _ROLE_NODE)
            if not isinstance(node, FileNode):
                return
            if select_rel_path and node.rel_path == select_rel_path:
                found_item = item
            if node.is_dir and node.rel_path in expanded_paths:
                self._ensure_children_loaded(item)
                item.setExpanded(True)
                for idx in range(item.childCount()):
                    child = item.child(idx)
                    if child is not None:
                        _apply(child)

        for idx in range(self.tree.topLevelItemCount()):
            top = self.tree.topLevelItem(idx)
            if top is not None:
                _apply(top)

        if found_item is not None:
            self.tree.setCurrentItem(found_item)
            self.tree.scrollToItem(found_item)

    def reload_tree(
        self,
        *,
        preserve_expanded: bool = False,
        select_rel_path: str | None = None,
    ) -> None:
        """Rebuild the tree (or filtered flat list when a search query is active)."""
        expanded = self._collect_expanded_rel_paths() if preserve_expanded else set()
        self.tree.blockSignals(True)
        try:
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

            if preserve_expanded or select_rel_path:
                self._expand_and_select_rel_path(expanded, select_rel_path)
        finally:
            self.tree.blockSignals(False)

    def _stop_preview_movie(self) -> None:
        self._image_label.setMovie(None)
        if self._preview_movie is not None:
            self._preview_movie.stop()
            self._preview_movie.deleteLater()
            self._preview_movie = None
        if self._preview_buf is not None:
            self._preview_buf.close()
            self._preview_buf = None
        self._preview_ba = None

    def shutdown(self) -> None:
        self._stop_preview_movie()
        self.video_preview_card.cleanup()
        self.markdown_editor.cleanup_media()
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

    def _ensure_children_loaded(self, item: QTreeWidgetItem) -> None:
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

    def _on_item_expanded(self, item: QTreeWidgetItem) -> None:
        self._ensure_children_loaded(item)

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
        previous: QTreeWidgetItem | None,
    ) -> None:
        if current is None or self._project_root is None:
            return
        node = current.data(0, _ROLE_NODE)
        if not isinstance(node, FileNode) or node.is_dir:
            return
        if self._is_dirty and self.isVisible() and self._current_preview is not None:
            answer = QMessageBox.question(
                self,
                "未儲存的變更",
                f"「{self._current_preview.rel_path}」有尚未儲存的修改，要先儲存嗎？",
                QMessageBox.StandardButton.Save
                | QMessageBox.StandardButton.Discard
                | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Save,
            )
            if answer == QMessageBox.StandardButton.Save:
                if not self.save_current_file():
                    self.tree.blockSignals(True)
                    self.tree.setCurrentItem(previous)
                    self.tree.blockSignals(False)
                    return
            elif answer == QMessageBox.StandardButton.Cancel:
                self.tree.blockSignals(True)
                self.tree.setCurrentItem(previous)
                self.tree.blockSignals(False)
                return
        self.preview_file(node.rel_path)

    def preview_file(self, rel_path: str) -> None:
        """Load a preview/editor view for `rel_path` asynchronously."""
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
        self._stop_preview_movie()
        self.video_preview_card.cleanup()
        self.markdown_editor.cleanup_media()
        self._current_preview = preview
        self._is_dirty = False
        self._copy_path_btn.setEnabled(True)
        self._reveal_btn.setEnabled(preview.abs_path.exists())
        self._open_editor_btn.setEnabled(preview.abs_path.is_file())

        size_text = format_file_size(preview.size_bytes)
        if preview.kind == PreviewKind.TEXT:
            self._is_markdown_file = is_markdown_path(preview.rel_path)
            self._is_editable = not preview.is_truncated
            self._saved_text = preview.content
            self._working_text = preview.content

            self.text_viewer.setLineWrapMode(
                QPlainTextEdit.LineWrapMode.WidgetWidth
                if self._is_markdown_file
                else QPlainTextEdit.LineWrapMode.NoWrap
            )
            self.text_viewer.setReadOnly(not self._is_editable)
            self.markdown_editor.setReadOnly(not self._is_editable)

            display_text = preview.content
            if preview.is_truncated:
                display_text += "\n\n# --- File preview truncated at 1 MB (Read-Only) ---"

            self._syncing_editors = True
            try:
                self.text_viewer.setPlainText(display_text)
                self.text_viewer.document().setModified(False)
            finally:
                self._syncing_editors = False

            self.markdown_mode_btn.setVisible(self._is_markdown_file)
            self.text_mode_btn.setVisible(self._is_markdown_file)
            self.save_btn.setVisible(True)
            self.revert_btn.setVisible(True)

            if self._is_markdown_file:
                self._render_markdown_editor(self._working_text)
                if self._preferred_md_mode == "text":
                    self._active_mode = "text"
                    self.text_mode_btn.setChecked(True)
                    self._preview_stack.setCurrentIndex(1)
                else:
                    self._active_mode = "markdown"
                    self.markdown_mode_btn.setChecked(True)
                    self._preview_stack.setCurrentIndex(3)
            else:
                self._active_mode = "text"
                self._preview_stack.setCurrentIndex(1)

            self._refresh_dirty_ui()
            return

        self._is_markdown_file = False
        self._is_editable = False
        self._saved_text = ""
        self._working_text = ""
        self.markdown_mode_btn.setVisible(False)
        self.text_mode_btn.setVisible(False)
        self.save_btn.setVisible(False)
        self.revert_btn.setVisible(False)
        self._path_label.setText(preview.rel_path)

        if preview.kind == PreviewKind.IMAGE:
            try:
                raw_bytes = preview.abs_path.read_bytes()
            except OSError:
                raw_bytes = b""
            anim_fmt = detect_animated_format(raw_bytes)
            if anim_fmt:
                self._preview_ba = QByteArray(raw_bytes)
                self._preview_buf = QBuffer(self._preview_ba)
                self._preview_buf.open(QIODevice.OpenModeFlag.ReadOnly)
                movie = QMovie(self._preview_buf, QByteArray(anim_fmt))
                if movie.isValid():
                    movie.jumpToFrame(0)
                    first_img = movie.currentImage()
                    orig_w, orig_h = first_img.width(), first_img.height()
                    if orig_w > 680 or orig_h > 520:
                        scale = min(680.0 / max(1, orig_w), 520.0 / max(1, orig_h))
                        movie.setScaledSize(
                            QSize(max(1, round(orig_w * scale)), max(1, round(orig_h * scale)))
                        )
                    self._preview_movie = movie
                    self._image_label.setMovie(movie)
                    movie.start()
                    label_fmt = anim_fmt.decode("ascii").upper()
                    self._image_info_label.setText(
                        f"Animated {label_fmt} · {orig_w} × {orig_h} px · "
                        f"{movie.frameCount()} frames · {size_text}"
                    )
                    self._meta_badge.setText(
                        f"Animated {label_fmt} · {orig_w}×{orig_h} · {size_text}"
                    )
                    self._meta_badge.setVisible(True)
                    self._preview_stack.setCurrentIndex(2)
                    return
                self._stop_preview_movie()

            pixmap = QPixmap()
            if raw_bytes and pixmap.loadFromData(raw_bytes):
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

        if preview.kind == PreviewKind.VIDEO:
            self._meta_badge.setText(f"Video · {size_text}")
            self._meta_badge.setVisible(True)
            self.video_preview_card.set_media_source(
                str(preview.abs_path),
                title=preview.abs_path.name,
                base_dir=self._project_root,
            )
            self._preview_stack.setCurrentIndex(4)
            return

        self._meta_badge.setText(
            f"{'Binary' if preview.kind == PreviewKind.BINARY else 'Error'} · {size_text}"
        )
        self._meta_badge.setVisible(True)
        self._message_label.setText(preview.content or "無法顯示此檔案預覽。")
        self._preview_stack.setCurrentIndex(0)

    def _clear_preview(self) -> None:
        self._stop_preview_movie()
        self.video_preview_card.cleanup()
        self.markdown_editor.cleanup_media()
        self._is_dirty = False
        self._is_editable = False
        self._is_markdown_file = False
        self._saved_text = ""
        self._working_text = ""
        self._path_label.setText("選擇左側檔案以檢視或編輯")
        self._meta_badge.setVisible(False)
        self.markdown_mode_btn.setVisible(False)
        self.text_mode_btn.setVisible(False)
        self.save_btn.setVisible(False)
        self.save_btn.setEnabled(False)
        self.revert_btn.setVisible(False)
        self.revert_btn.setEnabled(False)
        self._copy_path_btn.setEnabled(False)
        self._reveal_btn.setEnabled(False)
        self._open_editor_btn.setEnabled(False)
        self._syncing_editors = True
        try:
            self.text_viewer.clear()
            self.markdown_editor.clear()
        finally:
            self._syncing_editors = False
        self._message_label.setText("從左側選取任一專案檔案即可檢視或編輯（Markdown 支援雙模式）。")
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

    def _selected_nodes(self) -> list[FileNode]:
        nodes: list[FileNode] = []
        seen: set[str] = set()
        items = self.tree.selectedItems()
        if not items:
            curr = self.tree.currentItem()
            if curr is not None:
                items = [curr]
        for item in items:
            node = item.data(0, _ROLE_NODE)
            if isinstance(node, FileNode) and node.rel_path not in seen:
                seen.add(node.rel_path)
                nodes.append(node)
        return nodes

    def _target_rel_dir_for_node(self, node: FileNode | None) -> str:
        if node is None:
            return ""
        if node.is_dir:
            return node.rel_path
        parent = PurePosixPath(node.rel_path).parent
        return "" if str(parent) == "." else parent.as_posix()

    def _current_target_rel_dir(self) -> str:
        curr = self.tree.currentItem()
        node = curr.data(0, _ROLE_NODE) if curr is not None else None
        return self._target_rel_dir_for_node(node if isinstance(node, FileNode) else None)

    def _rel_from_abs(self, path: Path) -> str | None:
        if self._project_root is None:
            return None
        try:
            return path.resolve().relative_to(self._project_root.resolve()).as_posix()
        except (OSError, ValueError):
            return None

    def _put_files_on_clipboard(self, paths: Sequence[Path], *, cut: bool) -> None:
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(p)) for p in paths])
        mime.setData(_MIME_GITIT_OP, b"cut" if cut else b"copy")
        mime.setData(_MIME_WIN_DROP_EFFECT, _WIN_DROP_EFFECT_MOVE if cut else _WIN_DROP_EFFECT_COPY)
        self._fallback_file_op = (list(paths), cut)
        if self._clipboard_mime_setter is not None:
            self._clipboard_mime_setter(mime)
        else:
            QGuiApplication.clipboard().setMimeData(mime)

    def _clear_clipboard_cut(self) -> None:
        self._fallback_file_op = None
        if self._clipboard_mime_setter is not None:
            self._clipboard_mime_setter(None)
        else:
            QGuiApplication.clipboard().clear()

    def _read_clipboard_file_op(self) -> tuple[list[Path], bool]:
        mime = (
            self._clipboard_mime_getter()
            if self._clipboard_mime_getter is not None
            else QGuiApplication.clipboard().mimeData()
        )
        paths: list[Path] = []
        is_cut = False
        if mime is not None and mime.hasUrls():
            for url in mime.urls():
                if url.isLocalFile():
                    local = url.toLocalFile()
                    if local:
                        paths.append(Path(local))
            if paths:
                if mime.hasFormat(_MIME_GITIT_OP):
                    is_cut = bytes(mime.data(_MIME_GITIT_OP)).strip().lower() == b"cut"
                elif mime.hasFormat(_MIME_WIN_DROP_EFFECT):
                    raw_effect = bytes(mime.data(_MIME_WIN_DROP_EFFECT))
                    if raw_effect and (raw_effect[0] & 0x02) and not (raw_effect[0] & 0x01):
                        is_cut = True
                return paths, is_cut

        if self._clipboard_mime_getter is None and self._fallback_file_op is not None:
            fb_paths, fb_cut = self._fallback_file_op
            live_paths = [p for p in fb_paths if p.exists() or p.is_symlink()]
            if live_paths:
                return live_paths, fb_cut
        return [], False

    def copy_selected(self) -> list[Path]:
        """Copy selected files/folders to the native OS clipboard."""
        if self._project_root is None:
            return []
        nodes = self._selected_nodes()
        if not nodes:
            return []
        paths = [(self._project_root / n.rel_path).resolve() for n in nodes]
        self._put_files_on_clipboard(paths, cut=False)
        self.status_message.emit(f"已複製 {len(paths)} 個項目至剪貼簿。", "info")
        return paths

    def cut_selected(self) -> list[Path]:
        """Cut selected files/folders to the native OS clipboard for moving."""
        if self._project_root is None:
            return []
        nodes = self._selected_nodes()
        if not nodes:
            return []
        paths = [(self._project_root / n.rel_path).resolve() for n in nodes]
        self._put_files_on_clipboard(paths, cut=True)
        self.status_message.emit(f"已剪下 {len(paths)} 個項目（按 Ctrl+V 移動）。", "info")
        return paths

    def paste_into_target(self, target_rel_dir: str | None = None) -> list[Path]:
        """Paste OS clipboard files/folders into `target_rel_dir` (or current selection dir)."""
        if self._project_root is None:
            return []
        sources, is_cut = self._read_clipboard_file_op()
        if not sources:
            self.status_message.emit("剪貼簿中沒有可貼上的檔案或資料夾。", "info")
            return []
        dest_dir = self._current_target_rel_dir() if target_rel_dir is None else target_rel_dir
        try:
            pasted = copy_or_move_entries(
                self._project_root,
                sources,
                dest_dir,
                move=is_cut,
            )
        except (OSError, ValueError) as exc:
            self.status_message.emit(f"貼上失敗：{exc}", "error")
            return []

        if is_cut:
            self._clear_clipboard_cut()
        if not pasted:
            self.status_message.emit("項目已位於目標資料夾中。", "info")
            return []

        first_rel = self._rel_from_abs(pasted[0])
        self.reload_tree(preserve_expanded=True, select_rel_path=first_rel)
        action = "移動" if is_cut else "貼上"
        self.status_message.emit(f"已{action} {len(pasted)} 個項目。", "success")
        self.files_changed.emit()
        return pasted

    def create_new_file(
        self,
        parent_rel_dir: str | None = None,
        *,
        name: str | None = None,
    ) -> Path | None:
        """Create a new file in `parent_rel_dir` (prompting if `name` is omitted)."""
        if self._project_root is None:
            return None
        target_dir = self._current_target_rel_dir() if parent_rel_dir is None else parent_rel_dir
        if name is None:
            text, ok = QInputDialog.getText(
                self,
                "新增檔案",
                f"在「{target_dir or '/'}」中建立新檔案名稱：",
            )
            if not ok or not text.strip():
                return None
            name = text.strip()
        try:
            created = create_project_file(self._project_root, target_dir, name)
        except (OSError, ValueError) as exc:
            self.status_message.emit(f"新增檔案失敗：{exc}", "error")
            return None

        rel = self._rel_from_abs(created)
        self.reload_tree(preserve_expanded=True, select_rel_path=rel)
        if rel:
            self.preview_file(rel)
        self.status_message.emit(f"已建立檔案 {rel or created.name}", "success")
        self.files_changed.emit()
        return created

    def create_new_folder(
        self,
        parent_rel_dir: str | None = None,
        *,
        name: str | None = None,
    ) -> Path | None:
        """Create a new subfolder in `parent_rel_dir` (prompting if `name` is omitted)."""
        if self._project_root is None:
            return None
        target_dir = self._current_target_rel_dir() if parent_rel_dir is None else parent_rel_dir
        if name is None:
            text, ok = QInputDialog.getText(
                self,
                "新增資料夾",
                f"在「{target_dir or '/'}」中建立新資料夾名稱：",
            )
            if not ok or not text.strip():
                return None
            name = text.strip()
        try:
            created = create_project_folder(self._project_root, target_dir, name)
        except (OSError, ValueError) as exc:
            self.status_message.emit(f"新增資料夾失敗：{exc}", "error")
            return None

        rel = self._rel_from_abs(created)
        self.reload_tree(preserve_expanded=True, select_rel_path=rel)
        self.status_message.emit(f"已建立資料夾 {rel or created.name}", "success")
        self.files_changed.emit()
        return created

    def rename_selected(self, new_name: str | None = None) -> Path | None:
        """Rename the single selected file or folder."""
        if self._project_root is None:
            return None
        nodes = self._selected_nodes()
        if len(nodes) != 1:
            return None
        target = nodes[0]
        if new_name is None:
            text, ok = QInputDialog.getText(
                self,
                "重新命名",
                f"將「{target.name}」重新命名為：",
                text=target.name,
            )
            if not ok or not text.strip() or text.strip() == target.name:
                return None
            new_name = text.strip()
        try:
            renamed = rename_project_entry(self._project_root, target.rel_path, new_name)
        except (OSError, ValueError) as exc:
            self.status_message.emit(f"重新命名失敗：{exc}", "error")
            return None

        new_rel = self._rel_from_abs(renamed)
        self.reload_tree(preserve_expanded=True, select_rel_path=new_rel)
        if (
            self._current_preview is not None
            and self._current_preview.rel_path == target.rel_path
            and new_rel
        ):
            self.preview_file(new_rel)
        self.status_message.emit(f"已重新命名為 {renamed.name}", "success")
        self.files_changed.emit()
        return renamed

    def _prompt_delete_entries(self, nodes: Sequence[FileNode]) -> bool:
        shown = [n.rel_path for n in nodes[:8]]
        lines = [f"  • {p}" for p in shown]
        if len(nodes) > len(shown):
            lines.append(f"  … 另有 {len(nodes) - len(shown)} 個項目")
        title = "刪除檔案或資料夾" if len(nodes) == 1 else f"刪除 {len(nodes)} 個項目"
        body = (
            "確定要永久刪除以下項目嗎？\n\n"
            + "\n".join(lines)
            + "\n\n此操作會直接從磁碟移除檔案／資料夾。"
        )
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle(title)
        box.setText(body)
        delete_btn = box.addButton("永久刪除", QMessageBox.ButtonRole.DestructiveRole)
        cancel_btn = box.addButton("取消", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(cancel_btn)
        box.setEscapeButton(cancel_btn)
        box.exec()
        return box.clickedButton() is delete_btn

    def delete_selected(self) -> list[Path]:
        """Confirm and delete selected files/folders inside the project root."""
        if self._project_root is None:
            return []
        nodes = self._selected_nodes()
        if not nodes:
            return []
        confirmer = self._confirm_delete or self._prompt_delete_entries
        if not confirmer(nodes):
            return []

        rel_paths = [n.rel_path for n in nodes]
        try:
            deleted = delete_project_entries(self._project_root, rel_paths)
        except (OSError, ValueError) as exc:
            self.status_message.emit(f"刪除失敗：{exc}", "error")
            return []

        if self._current_preview is not None:
            curr_rel = self._current_preview.rel_path
            if any(curr_rel == rp or curr_rel.startswith(f"{rp}/") for rp in rel_paths):
                self._current_preview = None
                self._clear_preview()
        self.reload_tree(preserve_expanded=True)
        self.status_message.emit(f"已刪除 {len(deleted)} 個項目。", "success")
        self.files_changed.emit()
        return deleted

    def _duplicate_selected(self) -> list[Path]:
        if self._project_root is None:
            return []
        nodes = self._selected_nodes()
        if not nodes:
            return []
        target_dir = self._target_rel_dir_for_node(nodes[0])
        sources = [(self._project_root / n.rel_path).resolve() for n in nodes]
        try:
            created = copy_or_move_entries(
                self._project_root,
                sources,
                target_dir,
                move=False,
            )
        except (OSError, ValueError) as exc:
            self.status_message.emit(f"建立副本失敗：{exc}", "error")
            return []
        if created:
            self.reload_tree(
                preserve_expanded=True,
                select_rel_path=self._rel_from_abs(created[0]),
            )
            self.status_message.emit(f"已建立 {len(created)} 個副本。", "success")
            self.files_changed.emit()
        return created

    def _open_context_menu(self, pos: QPoint) -> None:
        if self._project_root is None:
            return
        item = self.tree.itemAt(pos)
        clip_sources, _is_cut = self._read_clipboard_file_op()
        has_clip = bool(clip_sources)
        menu = QMenu(self)

        if item is None:
            paste_act = menu.addAction(
                "📋 貼上至此專案根目錄 (Ctrl+V)",
                lambda: self.paste_into_target(""),
            )
            paste_act.setEnabled(has_clip)
            menu.addSeparator()
            menu.addAction("＋ 新增檔案…", lambda: self.create_new_file(""))
            menu.addAction("＋ 新增資料夾…", lambda: self.create_new_folder(""))
            menu.addSeparator()
            menu.addAction(
                "在檔案總管顯示專案根目錄",
                lambda p=self._project_root: self.reveal_path_requested.emit(p),
            )
            menu.exec(self.tree.viewport().mapToGlobal(pos))
            return

        if not item.isSelected():
            self.tree.setCurrentItem(item)
        node = item.data(0, _ROLE_NODE)
        if not isinstance(node, FileNode):
            return
        nodes = self._selected_nodes()
        abs_path = (self._project_root / node.rel_path).resolve()
        target_dir = self._target_rel_dir_for_node(node)

        menu.addAction("複製 (Ctrl+C)", self.copy_selected)
        menu.addAction("剪下 (Ctrl+X)", self.cut_selected)
        paste_act = menu.addAction(
            "📋 貼上 (Ctrl+V)",
            lambda d=target_dir: self.paste_into_target(d),
        )
        paste_act.setEnabled(has_clip)
        menu.addSeparator()
        if len(nodes) == 1:
            menu.addAction("重新命名 (F2)", self.rename_selected)
        menu.addAction("建立副本", self._duplicate_selected)
        menu.addAction("刪除 (Del)", self.delete_selected)
        menu.addSeparator()
        menu.addAction("＋ 新增檔案…", lambda d=target_dir: self.create_new_file(d))
        menu.addAction("＋ 新增資料夾…", lambda d=target_dir: self.create_new_folder(d))
        menu.addSeparator()
        if not node.is_dir and len(nodes) == 1:
            menu.addAction(
                "在 VS Code 開啟檔案",
                lambda p=abs_path: self.open_file_requested.emit(p),
            )
        menu.addAction(
            "在檔案總管顯示 (Explorer)",
            lambda p=abs_path: self.reveal_path_requested.emit(p),
        )
        menu.addAction(
            "複製相對路徑",
            lambda rel=node.rel_path: QGuiApplication.clipboard().setText(rel),
        )
        menu.exec(self.tree.viewport().mapToGlobal(pos))
