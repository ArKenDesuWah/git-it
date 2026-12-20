"""Scripts & Python/uv Environment workbench tab with live QProcess output console."""

from __future__ import annotations

import shutil
import time
from collections.abc import Callable, Sequence
from pathlib import Path

from PySide6.QtCore import QMimeData, QPoint, QProcess, QProcessEnvironment, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QDrag,
    QDragEnterEvent,
    QDragLeaveEvent,
    QDragMoveEvent,
    QDropEvent,
    QGuiApplication,
    QMouseEvent,
    QPainter,
    QPaintEvent,
)
from PySide6.QtWidgets import (
    QAbstractButton,
    QApplication,
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from gitit.desktop.workers import TaskRunner
from gitit.scripts_ops import (
    ProjectScript,
    append_extra_args,
    discover_project_scripts,
    parse_command_args,
)
from gitit.uv_ops import UvClient, UvProjectInfo, build_clean_project_env, inspect_uv_project
from gitit.workspace import CustomScriptDef, get_workspace_config_path

_SCRIPT_MIME_TYPE = "application/x-gitit-script-id"


class _DraggableScriptRow(QFrame):
    """Script card row supporting smooth drag-and-drop reordering."""

    def __init__(
        self,
        script_id: str,
        *,
        draggable: bool = True,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.script_id = script_id
        self._draggable = draggable
        self._drag_start_pos: QPoint | None = None
        self.setObjectName("scriptRow")

    def _is_on_button(self, pos: QPoint) -> bool:
        child = self.childAt(pos)
        while child is not None and child is not self:
            if isinstance(child, QAbstractButton):
                return True
            child = child.parentWidget()
        return False

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if (
            self._draggable
            and event.button() == Qt.MouseButton.LeftButton
            and not self._is_on_button(event.position().toPoint())
        ):
            self._drag_start_pos = event.position().toPoint()
        else:
            self._drag_start_pos = None
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if (
            self._draggable
            and self._drag_start_pos is not None
            and (event.buttons() & Qt.MouseButton.LeftButton)
            and (event.position().toPoint() - self._drag_start_pos).manhattanLength()
            >= QApplication.startDragDistance()
        ):
            self._drag_start_pos = None
            drag = QDrag(self)
            mime = QMimeData()
            mime.setData(_SCRIPT_MIME_TYPE, self.script_id.encode("utf-8"))
            drag.setMimeData(mime)
            pix = self.grab()
            drag.setPixmap(pix)
            drag.setHotSpot(event.position().toPoint())
            drag.exec(Qt.DropAction.MoveAction)
            return
        super().mouseMoveEvent(event)


class _ScriptsDropContainer(QWidget):
    """Container hosting draggable script rows with a crisp insertion line indicator."""

    script_dropped = Signal(str, int)  # dragged script_id, target insert index

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAcceptDrops(True)
        self._drop_index: int | None = None

    def _script_rows(self) -> list[_DraggableScriptRow]:
        layout = self.layout()
        if layout is None:
            return []
        rows: list[_DraggableScriptRow] = []
        for idx in range(layout.count()):
            item = layout.itemAt(idx)
            widget = item.widget() if item is not None else None
            if isinstance(widget, _DraggableScriptRow):
                rows.append(widget)
        return rows

    def _calc_drop_index(self, y: int) -> int:
        rows = self._script_rows()
        for idx, row in enumerate(rows):
            mid_y = row.geometry().center().y()
            if y < mid_y:
                return idx
        return len(rows)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:  # noqa: N802
        if event.mimeData().hasFormat(_SCRIPT_MIME_TYPE):
            event.acceptProposedAction()
            return
        event.ignore()

    def dragMoveEvent(self, event: QDragMoveEvent) -> None:  # noqa: N802
        if not event.mimeData().hasFormat(_SCRIPT_MIME_TYPE):
            event.ignore()
            return
        self._drop_index = self._calc_drop_index(event.position().toPoint().y())
        self.update()
        event.acceptProposedAction()

    def dragLeaveEvent(self, event: QDragLeaveEvent) -> None:  # noqa: N802
        self._drop_index = None
        self.update()
        super().dragLeaveEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:  # noqa: N802
        if not event.mimeData().hasFormat(_SCRIPT_MIME_TYPE):
            event.ignore()
            return
        raw_bytes = bytes(event.mimeData().data(_SCRIPT_MIME_TYPE))
        script_id = raw_bytes.decode("utf-8", errors="ignore").strip()
        insert_idx = self._calc_drop_index(event.position().toPoint().y())
        self._drop_index = None
        self.update()
        event.acceptProposedAction()
        if script_id:
            self.script_dropped.emit(script_id, insert_idx)

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        super().paintEvent(event)
        if self._drop_index is None:
            return
        rows = self._script_rows()
        if not rows:
            return
        if self._drop_index <= 0:
            line_y = max(1, rows[0].geometry().top() - 3)
        elif self._drop_index >= len(rows):
            line_y = rows[-1].geometry().bottom() + 3
        else:
            prev_bottom = rows[self._drop_index - 1].geometry().bottom()
            next_top = rows[self._drop_index].geometry().top()
            line_y = (prev_bottom + next_top) // 2

        painter = QPainter(self)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#58A6FF"))
        painter.drawRoundedRect(4, line_y - 1, max(10, self.width() - 12), 3, 1.5, 1.5)
        painter.end()


class CustomScriptDialog(QDialog):
    """Add or edit a per-project custom script stored in ~/.config/gitit/workspace.json."""

    def __init__(
        self,
        *,
        project_name: str = "project",
        existing: CustomScriptDef | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("編輯自訂指令" if existing else "新增專案自訂指令")
        self.setMinimumWidth(460)

        layout = QVBoxLayout(self)
        layout.setSpacing(10)

        hint = QLabel(
            "此指令僅存於 gitit 本機設定檔 (~/.config/gitit/workspace.json)，"
            "不會修改專案內的任何檔案。"
        )
        hint.setObjectName("mutedText")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        form = QFormLayout()
        form.setSpacing(8)
        self.name_input = QLineEdit(existing.name if existing else "")
        self.name_input.setPlaceholderText("例如：dev、start、build-win")

        self.command_input = QLineEdit(" ".join(existing.command) if existing else "")
        self.command_input.setPlaceholderText(f"例如：uv run {project_name} --dev")

        self.prefer_terminal_check = QCheckBox("預設強調使用外部終端機開啟 (↗ Terminal)")
        self.prefer_terminal_check.setChecked(existing.prefer_terminal if existing else True)

        form.addRow("指令名稱：", self.name_input)
        form.addRow("完整指令：", self.command_input)
        form.addRow("", self.prefer_terminal_check)
        layout.addLayout(form)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self._validate_and_accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _validate_and_accept(self) -> None:
        if not self.name_input.text().strip():
            QMessageBox.warning(self, "名稱必填", "請輸入自訂指令的顯示名稱（例如 dev）。")
            return
        if not parse_command_args(self.command_input.text()):
            QMessageBox.warning(
                self, "指令必填", "請輸入可執行的指令（例如 uv run scribe --dev）。"
            )
            return
        self.accept()

    def result_script(self) -> CustomScriptDef:
        return CustomScriptDef(
            name=self.name_input.text().strip(),
            command=parse_command_args(self.command_input.text()),
            prefer_terminal=self.prefer_terminal_check.isChecked(),
        )


class ScriptsEnvView(QWidget):
    """Displays runnable project scripts, Python/uv env controls, and a live output console."""

    run_in_terminal_requested = Signal(object, list)  # Path, list[str] command
    custom_scripts_changed = Signal(object, list)  # Path, list[CustomScriptDef]
    script_order_changed = Signal(object, list)  # Path, list[str] ordered script_ids
    open_file_requested = Signal(object)  # Path (setting/script file to open in editor)
    status_message = Signal(str, str)  # message, tone ("info" | "success" | "warning" | "error")

    def __init__(
        self,
        *,
        uv_factory: Callable[[Path], UvClient] = UvClient,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._project_dir: Path | None = None
        self._config_path: Path | None = None
        self._custom_scripts: list[CustomScriptDef] = []
        self._script_order: list[str] = []
        self._scripts: list[ProjectScript] = []
        self._uv_info = UvProjectInfo(is_uv_project=False)
        self._uv_factory = uv_factory
        self._runner = TaskRunner(self, max_threads=2)
        self._uv_busy = False

        self._process: QProcess | None = None
        self._process_start_ts = 0.0

        outer = QVBoxLayout(self)
        outer.setContentsMargins(12, 10, 12, 12)
        outer.setSpacing(8)

        vertical_split = QSplitter(Qt.Orientation.Vertical)
        outer.addWidget(vertical_split, 1)

        # ==================== Top Half: Scripts (Left) + uv Env (Right) ====================
        top_split = QSplitter(Qt.Orientation.Horizontal)
        vertical_split.addWidget(top_split)

        # Left Card: Project Scripts
        scripts_card = QFrame()
        scripts_card.setObjectName("card")
        sc_layout = QVBoxLayout(scripts_card)
        sc_layout.setContentsMargins(12, 10, 12, 10)
        sc_layout.setSpacing(8)

        sc_header = QHBoxLayout()
        sc_title = QLabel("PROJECT SCRIPTS (custom / pyproject.toml / package.json / scripts/)")
        sc_title.setObjectName("sectionTitle")
        self._add_script_btn = QPushButton("+ Add")
        self._add_script_btn.setProperty("variant", "primary")
        self._add_script_btn.setToolTip(
            "新增專案專屬自訂指令（如 uv run scribe --dev），存於 gitit 設定檔不修改專案"
        )
        self._add_script_btn.clicked.connect(self._on_add_custom_script_clicked)

        self._config_files_btn = QPushButton("⚙ 設定檔")
        self._config_files_btn.setToolTip("快速在編輯器開啟此專案的相關設定檔")
        self._config_files_menu = QMenu(self._config_files_btn)
        self._config_files_menu.aboutToShow.connect(self._populate_config_files_menu)
        self._config_files_btn.setMenu(self._config_files_menu)

        rescan_btn = QPushButton("↻ 掃描")
        rescan_btn.clicked.connect(self.refresh_project)
        sc_header.addWidget(sc_title)
        sc_header.addStretch(1)
        sc_header.addWidget(self._add_script_btn)
        sc_header.addWidget(self._config_files_btn)
        sc_header.addWidget(rescan_btn)
        sc_layout.addLayout(sc_header)

        self.extra_args_input = QLineEdit()
        self.extra_args_input.setPlaceholderText(
            "額外執行參數（選填，如 --dev --port 8080；將自動附加於下方 ▶ Run / ↗ Terminal）…"
        )
        self.extra_args_input.setClearButtonEnabled(True)
        sc_layout.addWidget(self.extra_args_input)

        self._scripts_empty = QLabel(
            "尚未偵測到可執行腳本。可點擊右上角「+ Add」新增本機自訂指令，"
            "或在專案的 pyproject.toml 新增 [tool.gitit.scripts] / package.json 定義 scripts。"
        )
        self._scripts_empty.setObjectName("mutedText")
        self._scripts_empty.setWordWrap(True)
        self._scripts_empty.setVisible(False)
        sc_layout.addWidget(self._scripts_empty)

        self._scripts_scroll = QScrollArea()
        self._scripts_scroll.setWidgetResizable(True)
        self._scripts_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scripts_container = _ScriptsDropContainer()
        self._scripts_container.script_dropped.connect(self.reorder_script_drop)
        self._scripts_list_layout = QVBoxLayout(self._scripts_container)
        self._scripts_list_layout.setContentsMargins(0, 0, 4, 0)
        self._scripts_list_layout.setSpacing(6)
        self._scripts_list_layout.addStretch(1)
        self._scripts_scroll.setWidget(self._scripts_container)
        sc_layout.addWidget(self._scripts_scroll, 1)

        top_split.addWidget(scripts_card)

        # Right Card: Python / uv Project Environment (visible only for Python/uv projects)
        self._uv_card = QFrame()
        self._uv_card.setObjectName("card")
        uv_layout = QVBoxLayout(self._uv_card)
        uv_layout.setContentsMargins(12, 10, 12, 10)
        uv_layout.setSpacing(8)

        uv_header = QHBoxLayout()
        uv_title = QLabel("PYTHON / UV ENVIRONMENT")
        uv_title.setObjectName("sectionTitle")
        self._venv_badge = QLabel(".venv")
        self._venv_badge.setObjectName("badgeClean")
        uv_header.addWidget(uv_title)
        uv_header.addStretch(1)
        uv_header.addWidget(self._venv_badge)
        uv_layout.addLayout(uv_header)

        uv_actions = QHBoxLayout()
        uv_actions.setSpacing(6)
        self._sync_btn = QPushButton("↻ uv sync --dev")
        self._sync_btn.clicked.connect(self._on_uv_sync)
        self._venv_btn = QPushButton("Rebuild .venv")
        self._venv_btn.clicked.connect(self._on_uv_venv)
        self._install_tool_btn = QPushButton("Install Tool -e")
        self._install_tool_btn.clicked.connect(self._on_uv_install_editable)
        uv_actions.addWidget(self._sync_btn)
        uv_actions.addWidget(self._venv_btn)
        uv_actions.addWidget(self._install_tool_btn)
        uv_layout.addLayout(uv_actions)

        add_row = QHBoxLayout()
        add_row.setSpacing(6)
        self.pkg_input = QLineEdit()
        self.pkg_input.setPlaceholderText("輸入套件名稱（空白分隔，如 httpx rich）…")
        self.pkg_input.returnPressed.connect(self._on_uv_add)
        self.dev_dep_check = QCheckBox("Dev")
        self._add_pkg_btn = QPushButton("+ Add")
        self._add_pkg_btn.setProperty("variant", "primary")
        self._add_pkg_btn.clicked.connect(self._on_uv_add)
        add_row.addWidget(self.pkg_input, 1)
        add_row.addWidget(self.dev_dep_check)
        add_row.addWidget(self._add_pkg_btn)
        uv_layout.addLayout(add_row)

        dep_header = QHBoxLayout()
        self._deps_title = QLabel("DEPENDENCIES (0)")
        self._deps_title.setObjectName("sectionTitle")
        self._remove_dep_btn = QPushButton("Remove Selected")
        self._remove_dep_btn.setProperty("variant", "danger")
        self._remove_dep_btn.setEnabled(False)
        self._remove_dep_btn.clicked.connect(self._on_uv_remove_selected)
        dep_header.addWidget(self._deps_title)
        dep_header.addStretch(1)
        dep_header.addWidget(self._remove_dep_btn)
        uv_layout.addLayout(dep_header)

        self.deps_list = QListWidget()
        self.deps_list.currentItemChanged.connect(
            lambda cur, _prev: self._remove_dep_btn.setEnabled(
                cur is not None and not self._uv_busy
            )
        )
        uv_layout.addWidget(self.deps_list, 1)

        top_split.addWidget(self._uv_card)
        top_split.setSizes([660, 420])

        # ==================== Bottom Pane: Live Output Console ====================
        console_card = QFrame()
        console_card.setObjectName("card")
        con_layout = QVBoxLayout(console_card)
        con_layout.setContentsMargins(12, 8, 12, 10)
        con_layout.setSpacing(6)

        con_header = QHBoxLayout()
        con_title = QLabel("LIVE OUTPUT")
        con_title.setObjectName("sectionTitle")
        self._cmd_label = QLabel("待命 — 點擊上方 ▶ Run 即可即時檢視輸出")
        self._cmd_label.setObjectName("monoText")
        self._exit_badge = QLabel("")
        self._exit_badge.setObjectName("badgeStack")
        self._exit_badge.setVisible(False)

        self.stop_btn = QPushButton("⏹ Stop")
        self.stop_btn.setProperty("variant", "danger")
        self.stop_btn.setEnabled(False)
        self.stop_btn.clicked.connect(self.stop_running_process)

        self.console_viewer = QPlainTextEdit()
        self.console_viewer.setObjectName("consoleViewer")
        self.console_viewer.setReadOnly(True)
        self.console_viewer.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)

        copy_btn = QPushButton("Copy")
        copy_btn.clicked.connect(
            lambda: QGuiApplication.clipboard().setText(self.console_viewer.toPlainText())
        )
        clear_btn = QPushButton("Clear")
        clear_btn.clicked.connect(self.console_viewer.clear)

        con_header.addWidget(con_title)
        con_header.addWidget(self._cmd_label, 1)
        con_header.addWidget(self._exit_badge)
        con_header.addWidget(self.stop_btn)
        con_header.addWidget(copy_btn)
        con_header.addWidget(clear_btn)
        con_layout.addLayout(con_header)

        con_layout.addWidget(self.console_viewer, 1)

        vertical_split.addWidget(console_card)
        vertical_split.setSizes([440, 240])

    @property
    def scripts(self) -> tuple[ProjectScript, ...]:
        return tuple(self._scripts)

    @property
    def is_process_running(self) -> bool:
        return (
            self._process is not None and self._process.state() != QProcess.ProcessState.NotRunning
        )

    def set_project(
        self,
        project_dir: Path | None,
        *,
        custom_scripts: Sequence[CustomScriptDef] = (),
        script_order: Sequence[str] = (),
        config_path: Path | None = None,
    ) -> None:
        changed_dir = project_dir != self._project_dir
        self._project_dir = project_dir
        self._config_path = config_path
        self._custom_scripts = list(custom_scripts)
        self._script_order = list(script_order)
        if changed_dir:
            self.extra_args_input.clear()
        self.refresh_project()

    def refresh_project(self) -> None:
        if self._project_dir is None or not self._project_dir.is_dir():
            self._scripts = []
            self._uv_info = UvProjectInfo(is_uv_project=False)
            self._add_script_btn.setEnabled(False)
            self._config_files_btn.setEnabled(False)
            self._render_scripts()
            self._render_uv_panel()
            return

        self._add_script_btn.setEnabled(True)
        self._config_files_btn.setEnabled(True)
        self._scripts = discover_project_scripts(
            self._project_dir,
            custom_scripts=self._custom_scripts,
            script_order=self._script_order,
            config_path=self._config_path,
        )
        self._uv_info = inspect_uv_project(self._project_dir)
        self._render_scripts()
        self._render_uv_panel()

    def move_script(self, script_id: str, direction: str) -> bool:
        """Reorder any project script (`up`, `down`, `top`, `bottom`) and persist order."""
        if self._project_dir is None or len(self._scripts) < 2:
            return False
        ids = [s.script_id for s in self._scripts]
        if script_id not in ids:
            return False
        idx = ids.index(script_id)
        if direction == "up":
            if idx <= 0:
                return False
            ids[idx - 1], ids[idx] = ids[idx], ids[idx - 1]
        elif direction == "down":
            if idx >= len(ids) - 1:
                return False
            ids[idx], ids[idx + 1] = ids[idx + 1], ids[idx]
        elif direction == "top":
            if idx <= 0:
                return False
            ids.insert(0, ids.pop(idx))
        elif direction == "bottom":
            if idx >= len(ids) - 1:
                return False
            ids.append(ids.pop(idx))
        else:
            return False

        self._script_order = ids
        self.script_order_changed.emit(self._project_dir, list(self._script_order))
        self.refresh_project()
        return True

    def reorder_script_drop(self, script_id: str, insert_index: int) -> bool:
        """Apply a drag-and-drop reorder to `insert_index` and persist script order."""
        if self._project_dir is None or len(self._scripts) < 2:
            return False
        ids = [s.script_id for s in self._scripts]
        if script_id not in ids:
            return False
        from_idx = ids.index(script_id)
        clamped = max(0, min(insert_index, len(ids)))
        if clamped == from_idx or clamped == from_idx + 1:
            return False
        moved = ids.pop(from_idx)
        if from_idx < clamped:
            clamped -= 1
        ids.insert(clamped, moved)
        self._script_order = ids
        self.script_order_changed.emit(self._project_dir, list(self._script_order))
        self.refresh_project()
        return True

    def _populate_config_files_menu(self) -> None:
        self._config_files_menu.clear()
        if self._project_dir is not None and self._project_dir.is_dir():
            for filename in ("pyproject.toml", "package.json", "Cargo.toml", "go.mod"):
                candidate = self._project_dir / filename
                if candidate.is_file():
                    self._config_files_menu.addAction(
                        f"📄 {filename}",
                        lambda p=candidate: self.open_file_requested.emit(p),
                    )
        ws_cfg = self._config_path if self._config_path is not None else get_workspace_config_path()
        if self._config_files_menu.actions():
            self._config_files_menu.addSeparator()
        self._config_files_menu.addAction(
            f"⚙ {ws_cfg.name}（gitit 本機設定）",
            lambda p=ws_cfg: self.open_file_requested.emit(p),
        )

    def _open_script_context_menu(
        self,
        row: QFrame,
        pos: QPoint,
        script: ProjectScript,
        row_idx: int,
        total_rows: int,
    ) -> None:
        menu = QMenu(row)
        if total_rows >= 2:
            up_act = menu.addAction(
                "↑ 上移",
                lambda: self.move_script(script.script_id, "up"),
            )
            up_act.setEnabled(row_idx > 0)
            down_act = menu.addAction(
                "↓ 下移",
                lambda: self.move_script(script.script_id, "down"),
            )
            down_act.setEnabled(row_idx < total_rows - 1)
            top_act = menu.addAction(
                "⤒ 移至最前",
                lambda: self.move_script(script.script_id, "top"),
            )
            top_act.setEnabled(row_idx > 0)
            bottom_act = menu.addAction(
                "⤓ 移至最後",
                lambda: self.move_script(script.script_id, "bottom"),
            )
            bottom_act.setEnabled(row_idx < total_rows - 1)
            menu.addSeparator()

        if script.source_file is not None:
            menu.addAction(
                f"📄 開啟相關設定檔 ({script.source_file.name})",
                lambda p=script.source_file: self.open_file_requested.emit(p),
            )
        if script.is_custom and script.custom_index is not None:
            c_idx = script.custom_index
            menu.addSeparator()
            menu.addAction(
                "✎ 編輯自訂指令",
                lambda idx=c_idx: self._on_edit_custom_script_clicked(idx),
            )
            menu.addAction(
                "✕ 刪除自訂指令",
                lambda idx=c_idx: self._on_delete_custom_script_clicked(idx),
            )
        menu.exec(row.mapToGlobal(pos))

    def add_custom_script(self, script: CustomScriptDef) -> None:
        """Append a project-scoped custom script, refresh UI, and notify persistence layer."""
        if self._project_dir is None:
            return
        self._custom_scripts.append(script)
        self.custom_scripts_changed.emit(self._project_dir, list(self._custom_scripts))
        self.refresh_project()

    def update_custom_script(self, index: int, script: CustomScriptDef) -> bool:
        """Update an existing custom script by index and emit `custom_scripts_changed`."""
        if self._project_dir is None or index < 0 or index >= len(self._custom_scripts):
            return False
        self._custom_scripts[index] = script
        self.custom_scripts_changed.emit(self._project_dir, list(self._custom_scripts))
        self.refresh_project()
        return True

    def delete_custom_script(self, index: int) -> bool:
        """Delete a custom script by index and emit `custom_scripts_changed`."""
        if self._project_dir is None or index < 0 or index >= len(self._custom_scripts):
            return False
        self._custom_scripts.pop(index)
        self.custom_scripts_changed.emit(self._project_dir, list(self._custom_scripts))
        self.refresh_project()
        return True

    def _on_add_custom_script_clicked(self) -> None:
        if self._project_dir is None:
            return
        dlg = CustomScriptDialog(project_name=self._project_dir.name, parent=self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.add_custom_script(dlg.result_script())

    def _on_edit_custom_script_clicked(self, index: int) -> None:
        if self._project_dir is None or index < 0 or index >= len(self._custom_scripts):
            return
        dlg = CustomScriptDialog(
            project_name=self._project_dir.name,
            existing=self._custom_scripts[index],
            parent=self,
        )
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.update_custom_script(index, dlg.result_script())

    def _on_delete_custom_script_clicked(self, index: int) -> None:
        if index < 0 or index >= len(self._custom_scripts):
            return
        target = self._custom_scripts[index]
        answer = QMessageBox.question(
            self,
            "刪除自訂指令",
            f"確定要刪除此專案的自訂指令「{target.name}」嗎？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer == QMessageBox.StandardButton.Yes:
            self.delete_custom_script(index)

    def _compose_command(self, base_command: Sequence[str]) -> list[str]:
        return append_extra_args(base_command, self.extra_args_input.text())

    def _render_scripts(self) -> None:
        while self._scripts_list_layout.count() > 1:
            child = self._scripts_list_layout.takeAt(0)
            widget = child.widget() if child is not None else None
            if widget is not None:
                widget.deleteLater()

        self._scripts_empty.setVisible(len(self._scripts) == 0)
        total_rows = len(self._scripts)
        for row_idx, script in enumerate(self._scripts):
            row = _DraggableScriptRow(script.script_id, draggable=(total_rows >= 2))
            row.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            row.customContextMenuRequested.connect(
                lambda pos, r=row, s=script, i=row_idx, tot=total_rows: (
                    self._open_script_context_menu(r, pos, s, i, tot)
                )
            )
            row_layout = QHBoxLayout(row)
            row_layout.setContentsMargins(10, 8, 10, 8)
            row_layout.setSpacing(8)

            if total_rows >= 2:
                grip = QLabel("⋮⋮")
                grip.setObjectName("mutedText")
                grip.setCursor(Qt.CursorShape.OpenHandCursor)
                grip.setToolTip("按住拖曳即可調整腳本順序（或右鍵上移／下移）")
                row_layout.addWidget(grip)

            info_col = QVBoxLayout()
            info_col.setSpacing(2)
            top_line = QHBoxLayout()
            top_line.setSpacing(6)
            name_lbl = QLabel(script.name)
            name_lbl.setObjectName("cardTitle")
            src_badge = QLabel(script.source)
            src_badge.setObjectName("badgeClean" if script.is_custom else "badgeStack")
            top_line.addWidget(name_lbl)
            top_line.addWidget(src_badge)
            top_line.addStretch(1)

            cmd_lbl = QLabel(script.command_display)
            cmd_lbl.setObjectName("monoText")
            cmd_lbl.setToolTip(script.description or script.command_display)
            info_col.addLayout(top_line)
            info_col.addWidget(cmd_lbl)
            row_layout.addLayout(info_col, 1)

            if script.source_file is not None:
                open_cfg_btn = QPushButton("File")
                open_cfg_btn.setProperty("variant", "icon")
                open_cfg_btn.setToolTip(f"開啟相關設定檔：{script.source_file.name}")
                open_cfg_btn.clicked.connect(
                    lambda _c=False, p=script.source_file: self.open_file_requested.emit(p)
                )
                row_layout.addWidget(open_cfg_btn)

            if script.is_custom and script.custom_index is not None:
                c_idx = script.custom_index
                edit_btn = QPushButton("Edit")
                edit_btn.setProperty("variant", "icon")
                edit_btn.setToolTip("編輯此自訂指令")
                edit_btn.clicked.connect(
                    lambda _c=False, idx=c_idx: self._on_edit_custom_script_clicked(idx)
                )
                del_btn = QPushButton("✕")
                del_btn.setProperty("variant", "icon")
                del_btn.setToolTip("刪除此自訂指令")
                del_btn.clicked.connect(
                    lambda _c=False, idx=c_idx: self._on_delete_custom_script_clicked(idx)
                )
                row_layout.addWidget(edit_btn)
                row_layout.addWidget(del_btn)

            run_btn = QPushButton("▶ Run")
            if not script.prefer_terminal:
                run_btn.setProperty("variant", "primary")
            run_btn.clicked.connect(
                lambda _c=False, cmd=tuple(script.command): self.run_command_inline(
                    self._compose_command(cmd)
                )
            )
            term_btn = QPushButton("↗ Terminal")
            if script.prefer_terminal:
                term_btn.setProperty("variant", "primary")
            term_btn.clicked.connect(
                lambda _c=False, cmd=tuple(script.command): self._emit_run_in_terminal(
                    self._compose_command(cmd)
                )
            )
            row_layout.addWidget(run_btn)
            row_layout.addWidget(term_btn)

            self._scripts_list_layout.insertWidget(self._scripts_list_layout.count() - 1, row)

    def _render_uv_panel(self) -> None:
        info = self._uv_info
        self._uv_card.setVisible(info.is_uv_project)
        if not info.is_uv_project:
            return

        if info.has_venv:
            self._venv_badge.setText(".venv OK")
            self._venv_badge.setObjectName("badgeClean")
            self._venv_btn.setText("Rebuild .venv")
        else:
            self._venv_badge.setText("無 .venv")
            self._venv_badge.setObjectName("badgeDirty")
            self._venv_btn.setText("Create .venv")
        self._venv_badge.style().unpolish(self._venv_badge)
        self._venv_badge.style().polish(self._venv_badge)

        self._install_tool_btn.setVisible(info.has_scripts)

        self.deps_list.clear()
        for dep in info.dependencies:
            item = QListWidgetItem(f"{dep}   [runtime]")
            item.setData(Qt.ItemDataRole.UserRole, (dep, False))
            self.deps_list.addItem(item)
        for dep in info.dev_dependencies:
            item = QListWidgetItem(f"{dep}   [dev]")
            item.setData(Qt.ItemDataRole.UserRole, (dep, True))
            self.deps_list.addItem(item)

        total = len(info.dependencies) + len(info.dev_dependencies)
        self._deps_title.setText(f"DEPENDENCIES ({total})")
        self._set_uv_controls_enabled(not self._uv_busy)

    def _set_uv_controls_enabled(self, enabled: bool) -> None:
        self._sync_btn.setEnabled(enabled)
        self._venv_btn.setEnabled(enabled)
        self._install_tool_btn.setEnabled(enabled)
        self._add_pkg_btn.setEnabled(enabled)
        self.pkg_input.setEnabled(enabled)
        self._remove_dep_btn.setEnabled(enabled and self.deps_list.currentItem() is not None)

    # ==================== Script Execution (QProcess / Terminal) ====================

    def run_command_inline(self, command: Sequence[str]) -> bool:
        """Execute `command` inside the active project directory with live merged output."""
        if self._project_dir is None or not self._project_dir.is_dir():
            return False
        args = [str(part) for part in command if str(part)]
        if not args:
            return False
        if self.is_process_running:
            self.status_message.emit("已有指令正在執行中，請先按 ⏹ Stop 中止。", "warning")
            return False

        clean_env = build_clean_project_env(self._project_dir)
        clean_path = next((v for k, v in clean_env.items() if k.upper() == "PATH"), None)
        program = shutil.which(args[0], path=clean_path) or shutil.which(args[0]) or args[0]
        proc = QProcess(self)
        proc.setWorkingDirectory(str(self._project_dir))
        qenv = QProcessEnvironment()
        for key, val in clean_env.items():
            qenv.insert(key, val)
        proc.setProcessEnvironment(qenv)
        proc.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        proc.readyReadStandardOutput.connect(self._on_process_output)
        proc.finished.connect(self._on_process_finished)
        proc.errorOccurred.connect(self._on_process_error)

        self._process = proc
        self._process_start_ts = time.monotonic()
        self._cmd_label.setText(" ".join(args))
        self._exit_badge.setText("Running…")
        self._exit_badge.setObjectName("badgeStack")
        self._exit_badge.style().unpolish(self._exit_badge)
        self._exit_badge.style().polish(self._exit_badge)
        self._exit_badge.setVisible(True)
        self.stop_btn.setEnabled(True)

        self.console_viewer.clear()
        self.console_viewer.appendPlainText(f"$ {' '.join(args)}\n")
        proc.start(program, args[1:])
        return True

    def stop_running_process(self) -> None:
        if self._process is None:
            return
        if self._process.state() != QProcess.ProcessState.NotRunning:
            self.console_viewer.appendPlainText("\n[gitit] 正在中止執行中的行程…")
            self._process.terminate()
            if not self._process.waitForFinished(1200):
                self._process.kill()
                self._process.waitForFinished(1000)

    def shutdown(self) -> None:
        self.stop_running_process()
        self._runner.wait_for_done(1500)

    def _emit_run_in_terminal(self, command: list[str]) -> None:
        if self._project_dir is not None:
            self.run_in_terminal_requested.emit(self._project_dir, command)

    def _on_process_output(self) -> None:
        if self._process is None:
            return
        raw = bytes(self._process.readAllStandardOutput()).decode("utf-8", errors="replace")
        if raw:
            cursor = self.console_viewer.textCursor()
            cursor.movePosition(cursor.MoveOperation.End)
            cursor.insertText(raw)
            self.console_viewer.setTextCursor(cursor)
            self.console_viewer.ensureCursorVisible()

    def _on_process_finished(self, exit_code: int, _status: QProcess.ExitStatus) -> None:
        elapsed = time.monotonic() - self._process_start_ts
        self.stop_btn.setEnabled(False)
        self._exit_badge.setText(f"Exit {exit_code} · {elapsed:.1f}s")
        self._exit_badge.setObjectName("badgeClean" if exit_code == 0 else "badgeDirty")
        self._exit_badge.style().unpolish(self._exit_badge)
        self._exit_badge.style().polish(self._exit_badge)
        self._exit_badge.setVisible(True)
        if self._process is not None:
            self._process.deleteLater()
            self._process = None

    def _on_process_error(self, error: QProcess.ProcessError) -> None:
        if error == QProcess.ProcessError.FailedToStart:
            self.console_viewer.appendPlainText(
                "\n[gitit] 無法啟動指令，請確認執行檔已安裝且在 PATH 中。"
            )
            self.stop_btn.setEnabled(False)
            self._exit_badge.setText("Failed")
            self._exit_badge.setObjectName("badgeDirty")
            self._exit_badge.style().unpolish(self._exit_badge)
            self._exit_badge.style().polish(self._exit_badge)
            self._exit_badge.setVisible(True)

    # ==================== Python / uv Actions (Async + Safety Confirmations) ====================

    def _run_uv_task(self, label: str, fn: Callable[[UvClient], str]) -> None:
        if self._project_dir is None or self._uv_busy:
            return
        project_dir = self._project_dir
        self._uv_busy = True
        self._set_uv_controls_enabled(False)
        self._cmd_label.setText(label)
        self.console_viewer.appendPlainText(f"\n$ {label}")

        def _worker() -> str:
            return fn(self._uv_factory(project_dir))

        def _on_ok(out: str) -> None:
            self._uv_busy = False
            if out:
                self.console_viewer.appendPlainText(out)
            self.status_message.emit(f"{label} 完成。", "success")
            self.refresh_project()

        def _on_err(exc: Exception) -> None:
            self._uv_busy = False
            self._set_uv_controls_enabled(True)
            self.console_viewer.appendPlainText(f"[ERROR] {exc}")
            self.status_message.emit(f"{label} 失敗：{exc}", "error")

        self._runner.submit(_worker, on_success=_on_ok, on_error=_on_err)

    def _on_uv_add(self) -> None:
        raw = self.pkg_input.text().strip()
        if not raw:
            return
        pkgs = [tok for tok in raw.split() if tok]
        is_dev = self.dev_dep_check.isChecked()
        self.pkg_input.clear()
        flag = " --dev" if is_dev else ""
        self._run_uv_task(
            f"uv add{flag} {' '.join(pkgs)}",
            lambda client: client.add(pkgs, dev=is_dev),
        )

    def _on_uv_remove_selected(self) -> None:
        item = self.deps_list.currentItem()
        if item is None:
            return
        data = item.data(Qt.ItemDataRole.UserRole)
        if not isinstance(data, tuple) or len(data) != 2:
            return
        pkg_name, is_dev = str(data[0]), bool(data[1])
        answer = QMessageBox.question(
            self,
            "確認移除套件",
            f"確定要從專案移除 {'dev ' if is_dev else ''}套件「{pkg_name}」嗎？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        flag = " --dev" if is_dev else ""
        self._run_uv_task(
            f"uv remove{flag} {pkg_name}",
            lambda client: client.remove([pkg_name], dev=is_dev),
        )

    def _on_uv_sync(self) -> None:
        self._run_uv_task("uv sync --dev", lambda client: client.sync(dev=True))

    def _on_uv_venv(self) -> None:
        clear = self._uv_info.has_venv
        if clear:
            answer = QMessageBox.question(
                self,
                "確認重建 .venv",
                "此專案已存在 `.venv`，重建會先清空既有虛擬環境 (`uv venv --clear`)。\n確定繼續？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
        label = "uv venv --clear" if clear else "uv venv"
        self._run_uv_task(label, lambda client: client.venv(clear=clear))

    def _on_uv_install_editable(self) -> None:
        answer = QMessageBox.question(
            self,
            "確認全域可編輯安裝",
            "即將執行 `uv tool install --editable . --force`，"
            "若已有同名全域工具會被覆蓋。\n確定繼續？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        self._run_uv_task(
            "uv tool install --editable . --force",
            lambda client: client.tool_install_editable(),
        )
