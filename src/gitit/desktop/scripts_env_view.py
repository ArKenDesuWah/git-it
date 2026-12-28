"""Scripts & Python/uv Environment workbench tab with live QProcess output console."""

from __future__ import annotations

import shutil
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from PySide6.QtCore import (
    QMimeData,
    QPoint,
    QProcess,
    QProcessEnvironment,
    Qt,
    QTimer,
    QUrl,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QDesktopServices,
    QDrag,
    QDragEnterEvent,
    QDragLeaveEvent,
    QDragMoveEvent,
    QDropEvent,
    QGuiApplication,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPaintEvent,
    QTextCursor,
)
from PySide6.QtWidgets import (
    QAbstractButton,
    QApplication,
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QInputDialog,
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
    QStackedWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from gitit.desktop.ansi_console import (
    AnsiSpan,
    AnsiStreamParser,
    AnsiStyle,
    append_ansi_spans,
)
from gitit.desktop.workers import TaskRunner
from gitit.platform.app_identity import get_console_fallback_encoding
from gitit.routines_ops import extract_local_dev_urls, terminate_process_tree
from gitit.scripts_ops import (
    NodeProjectInfo,
    ProjectScript,
    append_extra_args,
    discover_project_scripts,
    inspect_node_project,
    parse_command_args,
    resolve_project_executable,
)
from gitit.theme import TWILIGHT_FORGE, ThemeTokens
from gitit.uv_ops import UvClient, UvProjectInfo, build_clean_project_env, inspect_uv_project
from gitit.workspace import CustomScriptDef, get_workspace_config_path, normalize_project_key

_SCRIPT_MIME_TYPE = "application/x-gitit-script-id"
_IDLE_CMD_TEXT = "待命 — 點擊上方 ▶ Run 即可即時檢視輸出"


class _SmartConsoleDecoder:
    """Streaming console decoder: strict UTF-8 first, falling back to OS OEM codepage (CP950)."""

    def __init__(self, fallback_encoding: str | None = None) -> None:
        self._fallback = fallback_encoding or get_console_fallback_encoding()
        self._pending = b""

    def decode(self, chunk: bytes, *, final: bool = False) -> str:
        data = self._pending + chunk
        self._pending = b""
        if not data:
            return ""
        try:
            return data.decode("utf-8")
        except UnicodeDecodeError as exc:
            if (
                not final
                and exc.end == len(data)
                and len(data) - exc.start < 4
                and exc.reason in ("unexpected end of data", "truncated data")
            ):
                self._pending = data[exc.start :]
                return data[: exc.start].decode("utf-8")

        parts: list[str] = []
        lines = data.splitlines(keepends=True)
        for idx, line in enumerate(lines):
            is_last_partial = (
                not final and idx == len(lines) - 1 and not line.endswith((b"\n", b"\r"))
            )
            try:
                parts.append(line.decode("utf-8"))
                continue
            except UnicodeDecodeError as exc:
                if (
                    is_last_partial
                    and exc.end == len(line)
                    and len(line) - exc.start < 4
                    and exc.reason in ("unexpected end of data", "truncated data")
                ):
                    self._pending = line[exc.start :]
                    parts.append(line[: exc.start].decode("utf-8"))
                    continue
            parts.append(line.decode(self._fallback, errors="replace"))
        return "".join(parts)


def _make_utf8_decoder() -> _SmartConsoleDecoder:
    return _SmartConsoleDecoder()


@dataclass(frozen=True)
class RunningInlineSession:
    """Snapshot of a currently running built-in Live Output console session."""

    project_key: str
    project_name: str
    command: str
    pid: int


@dataclass
class _ProjectConsoleSession:
    """Isolated built-in console state and subprocess handle for one project."""

    project_key: str
    viewer: QPlainTextEdit
    project_name: str = ""
    ansi_parser: AnsiStreamParser = field(default_factory=AnsiStreamParser)
    utf8_decoder: _SmartConsoleDecoder = field(default_factory=_make_utf8_decoder)
    process: QProcess | None = None
    process_start_ts: float = 0.0
    cmd_label_text: str = _IDLE_CMD_TEXT
    exit_badge_text: str = ""
    exit_badge_object_name: str = "badgeStack"
    exit_badge_visible: bool = False
    last_exit_code: int | None = None
    command_history: list[str] = field(default_factory=list)
    history_index: int = 0
    detected_urls: list[tuple[str, int]] = field(default_factory=list)
    url_scan_tail: str = ""
    project_dir: Path | None = None
    pending_steps: list[tuple[str, tuple[str, ...]]] = field(default_factory=list)
    step_index: int = 0
    step_total: int = 0

    @property
    def is_running(self) -> bool:
        return self.process is not None and self.process.state() != QProcess.ProcessState.NotRunning


def _powershell_executable(search_path: str | None = None) -> str:
    return shutil.which("pwsh", path=search_path) or shutil.which("pwsh") or "powershell.exe"


def _has_unquoted_shell_operator(raw: str) -> bool:
    quote: str | None = None
    for idx, ch in enumerate(raw):
        if ch in ("'", '"'):
            if quote is None:
                quote = ch
            elif quote == ch:
                quote = None
            continue
        if quote is not None:
            continue
        if ch in ("|", ";", ">", "<"):
            return True
        if ch == "&" and idx + 1 < len(raw) and raw[idx + 1] == "&":
            return True
    return False


def _resolve_interactive_command(
    raw: str,
    project_dir: Path,
    *,
    search_path: str | None = None,
) -> list[str]:
    """Resolve user-entered console text into a safe list-argument command."""
    clean = raw.strip()
    if not clean:
        return []
    tokens = list(parse_command_args(clean))
    if tokens and not _has_unquoted_shell_operator(clean):
        first = tokens[0]
        lower_first = first.lower()
        if lower_first.endswith(".ps1"):
            return [_powershell_executable(search_path), "-NoProfile", "-File", *tokens]
        if lower_first.endswith((".bat", ".cmd")) and sys.platform == "win32":
            return ["cmd.exe", "/c", *tokens]
        if (
            shutil.which(first, path=search_path)
            or shutil.which(first)
            or Path(first).is_file()
            or (project_dir / first).is_file()
        ):
            return tokens

    if sys.platform == "win32":
        return [_powershell_executable(search_path), "-NoProfile", "-Command", clean]
    return ["/bin/sh", "-c", clean]


class _ConsoleCommandInput(QLineEdit):
    """Single-line terminal command input supporting Up/Down history recall."""

    history_prev = Signal()
    history_next = Signal()

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        if event.key() == Qt.Key.Key_Up:
            self.history_prev.emit()
            event.accept()
            return
        if event.key() == Qt.Key.Key_Down:
            self.history_next.emit()
            event.accept()
            return
        super().keyPressEvent(event)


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
            # Defer emission until Windows OLE DoDragDrop unwinds
            QTimer.singleShot(
                0, lambda sid=script_id, idx=insert_idx: self.script_dropped.emit(sid, idx)
            )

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
    """Add or edit a per-project custom script or `.exe` stored in workspace.json."""

    def __init__(
        self,
        *,
        project_name: str = "project",
        project_dir: Path | None = None,
        existing: CustomScriptDef | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._project_dir = project_dir
        self.setWindowTitle("編輯自訂指令 / 執行檔" if existing else "新增自訂指令或執行檔 (.exe)")
        self.setMinimumWidth(480)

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

        cmd_row = QHBoxLayout()
        cmd_row.setSpacing(6)
        self.command_input = QLineEdit(" ".join(existing.command) if existing else "")
        self.command_input.setPlaceholderText(
            f"例如：uv run {project_name} --dev 或 dist/{project_name}/{project_name}.exe"
        )
        self.browse_exe_btn = QPushButton("📁 .exe…")
        self.browse_exe_btn.setToolTip("瀏覽並選取專案內或本機的 .exe / .bat / .ps1")
        self.browse_exe_btn.clicked.connect(self._browse_executable)
        cmd_row.addWidget(self.command_input, 1)
        cmd_row.addWidget(self.browse_exe_btn)

        self.prefer_terminal_check = QCheckBox("預設強調使用外部終端機開啟 (↗ Terminal)")
        self.prefer_terminal_check.setChecked(existing.prefer_terminal if existing else False)

        form.addRow("指令名稱：", self.name_input)
        form.addRow("完整指令：", cmd_row)
        form.addRow("", self.prefer_terminal_check)
        layout.addLayout(form)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self._validate_and_accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _browse_executable(self) -> None:
        start_dir = self._project_dir or Path.cwd()
        if self._project_dir is not None and (self._project_dir / "dist").is_dir():
            start_dir = self._project_dir / "dist"
        picked, _filt = QFileDialog.getOpenFileName(
            self,
            "選擇執行檔或腳本",
            str(start_dir),
            "Executables (*.exe *.bat *.cmd *.ps1);;All Files (*.*)",
        )
        if not picked:
            return
        chosen = Path(picked)
        display_path = str(chosen)
        if self._project_dir is not None:
            try:
                display_path = chosen.resolve().relative_to(self._project_dir.resolve()).as_posix()
            except ValueError:
                display_path = str(chosen)
        quoted = f'"{display_path}"' if " " in display_path else display_path
        self.command_input.setText(quoted)
        if not self.name_input.text().strip():
            self.name_input.setText(chosen.stem)
        if chosen.suffix.lower() == ".exe":
            self.prefer_terminal_check.setChecked(False)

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
    script_label_changed = Signal(object, str, object)  # Path, script_id, label | None
    script_prefer_terminal_changed = Signal(object, str, object)  # Path, script_id, bool | None
    bind_launch_script_requested = Signal(object, str, bool)  # Path, script_id, in_terminal
    unbind_launch_script_requested = Signal(object)  # Path
    open_file_requested = Signal(object)  # Path (setting/script file to open in editor)
    status_message = Signal(str, str)  # message, tone ("info" | "success" | "warning" | "error")
    inline_process_state_changed = Signal(str, bool, int)  # project_key, running, pid
    open_dev_ports_requested = Signal()
    scripts_refreshed = Signal()

    def __init__(
        self,
        *,
        tokens: ThemeTokens = TWILIGHT_FORGE,
        uv_factory: Callable[[Path], UvClient] = UvClient,
        url_opener: Callable[[str], Any] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._tokens = tokens
        self._url_opener = (
            url_opener
            if url_opener is not None
            else (lambda url: QDesktopServices.openUrl(QUrl(url)))
        )
        self._project_dir: Path | None = None
        self._active_project_key: str | None = None
        self._config_path: Path | None = None
        self._custom_scripts: list[CustomScriptDef] = []
        self._script_order: list[str] = []
        self._script_labels: dict[str, str] = {}
        self._script_prefer_terminal: dict[str, bool] = {}
        self._project_display_name: str | None = None
        self._bound_launch_script_id: str | None = None
        self._bound_launch_in_terminal = False
        self._bound_launch_is_explicit = False
        self._scripts: list[ProjectScript] = []
        self._uv_info = UvProjectInfo(is_uv_project=False)
        self._node_info = NodeProjectInfo(is_node_project=False)
        self._uv_factory = uv_factory
        self._runner = TaskRunner(self, max_threads=2)
        self._uv_busy = False
        self._sessions: dict[str, _ProjectConsoleSession] = {}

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

        self._launch_hint_label = QLabel(
            "💡 未固定綁定時，右上角 ▶ LAUNCH 預設執行清單第 1 個腳本"
            "（可將開啟程式拖曳至最前、右鍵固定綁定，或點 + Add 加入 .exe）。"
        )
        self._launch_hint_label.setObjectName("mutedText")
        self._launch_hint_label.setWordWrap(True)
        sc_layout.addWidget(self._launch_hint_label)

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

        self._env_panel_host = QWidget()
        env_col = QVBoxLayout(self._env_panel_host)
        env_col.setContentsMargins(0, 0, 0, 0)
        env_col.setSpacing(8)
        env_col.addWidget(self._uv_card)

        # Node / Frontend Environment Card (visible when package.json exists)
        self._node_card = QFrame()
        self._node_card.setObjectName("card")
        node_layout = QVBoxLayout(self._node_card)
        node_layout.setContentsMargins(12, 10, 12, 10)
        node_layout.setSpacing(8)

        node_header = QHBoxLayout()
        self._node_title = QLabel("NODE ENVIRONMENT (npm)")
        self._node_title.setObjectName("sectionTitle")
        self._node_modules_badge = QLabel("node_modules")
        self._node_modules_badge.setObjectName("badgeClean")
        node_header.addWidget(self._node_title)
        node_header.addStretch(1)
        node_header.addWidget(self._node_modules_badge)
        node_layout.addLayout(node_header)

        node_actions = QHBoxLayout()
        node_actions.setSpacing(6)
        self._node_install_btn = QPushButton("↻ npm install")
        self._node_install_btn.clicked.connect(self._on_node_install)
        self._node_ci_btn = QPushButton("↻ npm ci")
        self._node_ci_btn.clicked.connect(self._on_node_ci)
        node_actions.addWidget(self._node_install_btn)
        node_actions.addWidget(self._node_ci_btn)
        node_actions.addStretch(1)
        node_layout.addLayout(node_actions)

        self._node_deps_title = QLabel("DEPENDENCIES (0)")
        self._node_deps_title.setObjectName("sectionTitle")
        node_layout.addWidget(self._node_deps_title)

        self.node_deps_list = QListWidget()
        node_layout.addWidget(self.node_deps_list, 1)

        self._node_card.setVisible(False)
        env_col.addWidget(self._node_card)

        top_split.addWidget(self._env_panel_host)
        top_split.setSizes([660, 420])

        # ==================== Bottom Pane: Live Output Console ====================
        self._console_card = QFrame()
        self._console_card.setObjectName("consoleCard")
        self._console_card.setProperty("running", "false")
        con_layout = QVBoxLayout(self._console_card)
        con_layout.setContentsMargins(12, 8, 12, 10)
        con_layout.setSpacing(6)

        con_header = QHBoxLayout()
        con_title = QLabel("LIVE OUTPUT")
        con_title.setObjectName("sectionTitle")
        self._cmd_label = QLabel(_IDLE_CMD_TEXT)
        self._cmd_label.setObjectName("monoText")
        self._exit_badge = QLabel("")
        self._exit_badge.setObjectName("badgeStack")
        self._exit_badge.setVisible(False)

        self.open_url_btn = QToolButton()
        self.open_url_btn.setProperty("variant", "accentSoft")
        self.open_url_btn.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
        self.open_url_btn.setToolTip("點擊開啟最新偵測到的本機開發伺服器網址")
        self.open_url_btn.clicked.connect(self._on_open_detected_url_clicked)
        self._open_url_menu = QMenu(self.open_url_btn)
        self.open_url_btn.setMenu(self._open_url_menu)
        self.open_url_btn.setVisible(False)

        self.stop_btn = QPushButton("⏹ Stop")
        self.stop_btn.setProperty("variant", "danger")
        self.stop_btn.setEnabled(False)
        self.stop_btn.clicked.connect(self.stop_running_process)

        self._console_stack = QStackedWidget()
        self._idle_console_viewer = self._create_console_viewer()
        self._console_stack.addWidget(self._idle_console_viewer)

        copy_btn = QPushButton("Copy")
        copy_btn.clicked.connect(
            lambda: QGuiApplication.clipboard().setText(self.console_viewer.toPlainText())
        )
        clear_btn = QPushButton("Clear")
        clear_btn.clicked.connect(self._clear_console)

        self.dev_ports_btn = QPushButton("⚡ Ports")
        self.dev_ports_btn.setToolTip("管理並釋放殘留的本機開發伺服器 Port")
        self.dev_ports_btn.clicked.connect(self.open_dev_ports_requested.emit)

        con_header.addWidget(con_title)
        con_header.addWidget(self._cmd_label, 1)
        con_header.addWidget(self._exit_badge)
        con_header.addWidget(self.open_url_btn)
        con_header.addWidget(self.stop_btn)
        con_header.addWidget(copy_btn)
        con_header.addWidget(clear_btn)
        con_header.addWidget(self.dev_ports_btn)
        con_layout.addLayout(con_header)

        con_layout.addWidget(self._console_stack, 1)

        self._prompt_bar = QFrame()
        self._prompt_bar.setObjectName("consolePromptBar")
        prompt_layout = QHBoxLayout(self._prompt_bar)
        prompt_layout.setContentsMargins(8, 5, 8, 5)
        prompt_layout.setSpacing(8)

        self._prompt_badge = QLabel("$ >")
        self._prompt_badge.setObjectName("consolePromptBadge")
        self._prompt_badge.setProperty("state", "idle")

        self.command_input = _ConsoleCommandInput()
        self.command_input.setObjectName("consolePromptInput")
        self.command_input.setPlaceholderText(
            "在此輸入指令並按 Enter 執行（支援 .ps1 與 ↑/↓ 歷史指令）…"
        )
        self.command_input.returnPressed.connect(self.submit_console_input)
        self.command_input.history_prev.connect(lambda: self._navigate_console_history(-1))
        self.command_input.history_next.connect(lambda: self._navigate_console_history(1))

        self._prompt_submit_btn = QPushButton("↵ Run")
        self._prompt_submit_btn.setToolTip("執行指令（或於執行中送出文字至 stdin）")
        self._prompt_submit_btn.clicked.connect(self.submit_console_input)

        prompt_layout.addWidget(self._prompt_badge)
        prompt_layout.addWidget(self.command_input, 1)
        prompt_layout.addWidget(self._prompt_submit_btn)
        con_layout.addWidget(self._prompt_bar)

        vertical_split.addWidget(self._console_card)
        vertical_split.setSizes([440, 240])

    @property
    def scripts(self) -> tuple[ProjectScript, ...]:
        return tuple(self._scripts)

    @property
    def console_viewer(self) -> QPlainTextEdit:
        """Return the active project's isolated output console viewer."""
        session = self._active_session()
        return session.viewer if session is not None else self._idle_console_viewer

    @property
    def detected_urls(self) -> tuple[tuple[str, int], ...]:
        """Return deduplicated `(url, port)` pairs detected in the active console session."""
        session = self._active_session()
        return tuple(session.detected_urls) if session is not None else ()

    def apply_theme(self, tokens: ThemeTokens) -> None:
        """Update active ThemeTokens used for rendering ANSI console colors."""
        self._tokens = tokens

    def _create_console_viewer(self) -> QPlainTextEdit:
        viewer = QPlainTextEdit()
        viewer.setObjectName("consoleViewer")
        viewer.setReadOnly(True)
        viewer.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        viewer.setMaximumBlockCount(5000)
        return viewer

    def _active_session(self) -> _ProjectConsoleSession | None:
        if self._active_project_key is None:
            return None
        return self._sessions.get(self._active_project_key)

    def _get_or_create_session(self, project_key: str) -> _ProjectConsoleSession:
        existing = self._sessions.get(project_key)
        if existing is not None:
            return existing
        viewer = self._create_console_viewer()
        self._console_stack.addWidget(viewer)
        session = _ProjectConsoleSession(project_key=project_key, viewer=viewer)
        self._sessions[project_key] = session
        return session

    def _sync_console_header(self) -> None:
        session = self._active_session()
        is_running = bool(session is not None and session.is_running)
        self._console_card.setProperty("running", "true" if is_running else "false")
        self._console_card.style().unpolish(self._console_card)
        self._console_card.style().polish(self._console_card)
        if session is None:
            self._console_stack.setCurrentWidget(self._idle_console_viewer)
            self._cmd_label.setText(_IDLE_CMD_TEXT)
            self._exit_badge.setText("")
            self._exit_badge.setVisible(False)
            self._sync_detected_url_button(None)
            self.stop_btn.setEnabled(False)
            self._set_prompt_state(
                "$ >",
                "idle",
                placeholder="請先選擇專案…",
                submit_text="↵ Run",
                enabled=False,
            )
            return
        self._console_stack.setCurrentWidget(session.viewer)
        self._cmd_label.setText(session.cmd_label_text)
        self._exit_badge.setText(session.exit_badge_text)
        self._exit_badge.setObjectName(session.exit_badge_object_name)
        self._exit_badge.style().unpolish(self._exit_badge)
        self._exit_badge.style().polish(self._exit_badge)
        self._exit_badge.setVisible(session.exit_badge_visible)
        self._sync_detected_url_button(session)
        self.stop_btn.setEnabled(is_running)
        if is_running:
            self._set_prompt_state(
                "● 執行中 >",
                "running",
                placeholder="指令執行中 — 輸入文字按 Enter 可送出至標準輸入 (stdin)…",
                submit_text="↵ Send",
                enabled=True,
            )
        elif session.last_exit_code == 0:
            self._set_prompt_state(
                "✓ 完成 >",
                "done",
                placeholder="已完成 — 輸入下一個指令並按 Enter 執行（↑/↓ 歷史指令）…",
                submit_text="↵ Run",
                enabled=True,
            )
        elif session.last_exit_code is not None:
            self._set_prompt_state(
                f"✕ Exit {session.last_exit_code} >",
                "error",
                placeholder="指令已結束 — 可輸入新指令並按 Enter 執行（↑/↓ 歷史指令）…",
                submit_text="↵ Run",
                enabled=True,
            )
        else:
            self._set_prompt_state(
                "$ >",
                "idle",
                placeholder="在此輸入指令並按 Enter 執行（支援 .ps1 與 ↑/↓ 歷史指令）…",
                submit_text="↵ Run",
                enabled=True,
            )

    def _set_prompt_state(
        self,
        label: str,
        state: str,
        *,
        placeholder: str,
        submit_text: str,
        enabled: bool,
    ) -> None:
        self._prompt_badge.setText(label)
        self._prompt_badge.setProperty("state", state)
        self._prompt_badge.style().unpolish(self._prompt_badge)
        self._prompt_badge.style().polish(self._prompt_badge)
        self.command_input.setPlaceholderText(placeholder)
        self.command_input.setEnabled(enabled)
        self._prompt_submit_btn.setText(submit_text)
        self._prompt_submit_btn.setEnabled(enabled)

    def _open_url(self, url: str) -> None:
        self._url_opener(url)

    def _on_open_detected_url_clicked(self) -> None:
        session = self._active_session()
        if session is not None and session.detected_urls:
            self._open_url(session.detected_urls[-1][0])

    def _sync_detected_url_button(self, session: _ProjectConsoleSession | None) -> None:
        self._open_url_menu.clear()
        if session is None or not session.detected_urls:
            self.open_url_btn.setVisible(False)
            return
        latest_url, latest_port = session.detected_urls[-1]
        self.open_url_btn.setText(f"🌐 :{latest_port}")
        self.open_url_btn.setToolTip(f"開啟 {latest_url}")
        for url, _port in reversed(session.detected_urls):
            self._open_url_menu.addAction(
                f"🌐 {url}",
                lambda _checked=False, target=url: self._open_url(target),
            )
        self._open_url_menu.addSeparator()
        self._open_url_menu.addAction(
            f"複製最新網址 ({latest_url})",
            lambda _checked=False, target=latest_url: QGuiApplication.clipboard().setText(target),
        )
        self.open_url_btn.setVisible(True)

    def _scan_session_urls(
        self,
        session: _ProjectConsoleSession,
        text: str,
        *,
        flush: bool = False,
    ) -> None:
        combined = session.url_scan_tail + text
        if not combined:
            return
        if flush:
            scan_target = combined
            session.url_scan_tail = ""
        else:
            last_break = max(combined.rfind("\n"), combined.rfind("\r"))
            if last_break >= 0:
                scan_target = combined[: last_break + 1]
                session.url_scan_tail = combined[last_break + 1 :][-512:]
            elif combined.endswith((" ", "\t", "/")):
                scan_target = combined
                session.url_scan_tail = combined[-512:]
            else:
                session.url_scan_tail = combined[-512:]
                return

        found = extract_local_dev_urls(scan_target)
        if not found:
            return
        added = False
        existing = set(session.detected_urls)
        for item in found:
            if item not in existing:
                session.detected_urls.append(item)
                existing.add(item)
                added = True
        if added and session is self._active_session():
            self._sync_detected_url_button(session)

    def _clear_session_console(self, session: _ProjectConsoleSession) -> None:
        session.viewer.clear()
        session.ansi_parser.reset()
        session.detected_urls.clear()
        session.url_scan_tail = ""
        if session is self._active_session():
            self._sync_detected_url_button(session)

    def _clear_console(self) -> None:
        session = self._active_session()
        if session is not None:
            self._clear_session_console(session)
        else:
            self._idle_console_viewer.clear()

    def _append_session_plain(self, session: _ProjectConsoleSession, text: str) -> None:
        if not text:
            return
        append_ansi_spans(
            session.viewer,
            [AnsiSpan(text=text, style=AnsiStyle())],
            tokens=self._tokens,
        )

    def _append_session_ansi(self, session: _ProjectConsoleSession, chunk: str) -> None:
        if not chunk:
            return
        spans = session.ansi_parser.feed(chunk)
        if spans:
            append_ansi_spans(session.viewer, spans, tokens=self._tokens)
            self._scan_session_urls(session, "".join(span.text for span in spans))

    def _flush_session_streams(self, session: _ProjectConsoleSession) -> None:
        tail_text = session.utf8_decoder.decode(b"", final=True)
        if tail_text:
            self._append_session_ansi(session, tail_text)
        tail_spans = session.ansi_parser.flush()
        if tail_spans:
            append_ansi_spans(session.viewer, tail_spans, tokens=self._tokens)
            self._scan_session_urls(session, "".join(span.text for span in tail_spans))
        self._scan_session_urls(session, "", flush=True)
        cursor = session.viewer.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        session.viewer.setTextCursor(cursor)

    @property
    def is_process_running(self) -> bool:
        session = self._active_session()
        return bool(session is not None and session.is_running)

    def is_project_running(self, project_dir: Path | str) -> bool:
        """Return True if the given project currently has a running inline console process."""
        key = normalize_project_key(project_dir)
        session = self._sessions.get(key)
        return bool(session is not None and session.is_running)

    def running_inline_processes(self) -> dict[str, int]:
        """Return mapping of project keys to live PIDs for all running inline consoles."""
        active: dict[str, int] = {}
        for key, session in self._sessions.items():
            if session.is_running and session.process is not None:
                active[key] = int(session.process.processId())
        return active

    def running_inline_sessions(self) -> list[RunningInlineSession]:
        """Return metadata snapshots for all currently running Live Output sessions."""
        running: list[RunningInlineSession] = []
        for key, session in self._sessions.items():
            if session.is_running and session.process is not None:
                running.append(
                    RunningInlineSession(
                        project_key=key,
                        project_name=session.project_name or Path(key).name or key,
                        command=session.cmd_label_text,
                        pid=int(session.process.processId()),
                    )
                )
        return running

    def stop_project_process(self, project_key: str) -> bool:
        """Stop the running inline process for `project_key` if active."""
        session = self._sessions.get(project_key)
        if session is None or not session.is_running:
            return False
        self._stop_session_process(session)
        return True

    def stop_all_processes(self) -> int:
        """Stop all currently running inline processes and return the count stopped."""
        stopped = 0
        for session in list(self._sessions.values()):
            if session.is_running:
                self._stop_session_process(session)
                stopped += 1
        return stopped

    def set_project(
        self,
        project_dir: Path | None,
        *,
        custom_scripts: Sequence[CustomScriptDef] = (),
        script_order: Sequence[str] = (),
        script_labels: Mapping[str, str] | None = None,
        script_prefer_terminal: Mapping[str, bool] | None = None,
        project_display_name: str | None = None,
        bound_launch_script_id: str | None = None,
        bound_launch_in_terminal: bool = False,
        config_path: Path | None = None,
    ) -> None:
        new_key = normalize_project_key(project_dir) if project_dir is not None else None
        changed_dir = new_key != self._active_project_key
        self._project_dir = project_dir
        self._active_project_key = new_key
        self._config_path = config_path
        self._custom_scripts = list(custom_scripts)
        self._script_order = list(script_order)
        self._script_labels = dict(script_labels) if script_labels else {}
        self._script_prefer_terminal = (
            dict(script_prefer_terminal) if script_prefer_terminal else {}
        )
        self._bound_launch_script_id = bound_launch_script_id
        self._bound_launch_in_terminal = bool(bound_launch_in_terminal)
        self._project_display_name = (
            project_display_name.strip()
            if isinstance(project_display_name, str) and project_display_name.strip()
            else None
        )
        if new_key is not None:
            session = self._get_or_create_session(new_key)
            if project_dir is not None:
                session.project_name = self._project_display_name or project_dir.name
        if changed_dir:
            self.extra_args_input.clear()
        self._sync_console_header()
        self.refresh_project()

    def set_bound_launch_script(
        self,
        script_id: str | None,
        *,
        in_terminal: bool = False,
        explicit: bool = False,
    ) -> None:
        """Highlight which script is currently bound to (or defaulted by) Hero LAUNCH."""
        clean_id = script_id.strip() if isinstance(script_id, str) and script_id.strip() else None
        new_in_term = bool(in_terminal) if clean_id else False
        new_explicit = bool(explicit) if clean_id else False
        if (
            clean_id == self._bound_launch_script_id
            and new_in_term == self._bound_launch_in_terminal
            and new_explicit == self._bound_launch_is_explicit
        ):
            return
        self._bound_launch_script_id = clean_id
        self._bound_launch_in_terminal = new_in_term
        self._bound_launch_is_explicit = new_explicit
        self._render_scripts()

    def set_project_display_name(self, display_name: str | None) -> None:
        """Update cached project display name used for active console alerts."""
        clean = (
            display_name.strip() if isinstance(display_name, str) and display_name.strip() else None
        )
        self._project_display_name = clean
        session = self._active_session()
        if session is not None and self._project_dir is not None:
            session.project_name = clean or self._project_dir.name

    def refresh_project(self) -> None:
        if self._project_dir is None or not self._project_dir.is_dir():
            self._scripts = []
            self._uv_info = UvProjectInfo(is_uv_project=False)
            self._node_info = NodeProjectInfo(is_node_project=False)
            self._add_script_btn.setEnabled(False)
            self._config_files_btn.setEnabled(False)
            self._render_scripts()
            self._render_uv_panel()
            self._render_node_panel()
            self._sync_env_panel_visibility()
            self.scripts_refreshed.emit()
            return

        self._add_script_btn.setEnabled(True)
        self._config_files_btn.setEnabled(True)
        self._scripts = discover_project_scripts(
            self._project_dir,
            custom_scripts=self._custom_scripts,
            script_order=self._script_order,
            script_labels=self._script_labels,
            script_prefer_terminal=self._script_prefer_terminal,
            config_path=self._config_path,
        )
        self._uv_info = inspect_uv_project(self._project_dir)
        self._node_info = inspect_node_project(self._project_dir)
        self._render_scripts()
        self._render_uv_panel()
        self._render_node_panel()
        self._sync_env_panel_visibility()
        self.scripts_refreshed.emit()

    def _apply_script_order_in_memory(self, ordered_ids: list[str]) -> None:
        by_id = {s.script_id: s for s in self._scripts}
        reordered = [by_id[sid] for sid in ordered_ids if sid in by_id]
        reordered.extend(s for s in self._scripts if s.script_id not in ordered_ids)
        self._scripts = reordered
        self._script_order = ordered_ids
        if self._project_dir is not None:
            self.script_order_changed.emit(self._project_dir, list(self._script_order))
        self._render_scripts()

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

        self._apply_script_order_in_memory(ids)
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
        self._apply_script_order_in_memory(ids)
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

    def set_script_label(self, script_id: str, label: str | None) -> bool:
        """Set or clear a custom display label for `script_id` and emit persistence signal."""
        clean_id = script_id.strip()
        if self._project_dir is None or not clean_id:
            return False
        matched = next((s for s in self._scripts if s.script_id == clean_id), None)
        clean = label.strip() if isinstance(label, str) and label.strip() else None
        if clean is None or (matched is not None and clean == matched.name):
            self._script_labels.pop(clean_id, None)
            persisted: str | None = None
        else:
            self._script_labels[clean_id] = clean
            persisted = clean
        self.script_label_changed.emit(self._project_dir, clean_id, persisted)
        self.refresh_project()
        return True

    def set_script_prefer_terminal(self, script_id: str, prefer_terminal: bool) -> bool:
        """Toggle primary amber highlight between `↗ Terminal` and `▶ Run` for a script."""
        clean_id = script_id.strip()
        if self._project_dir is None or not clean_id:
            return False
        matched = next((s for s in self._scripts if s.script_id == clean_id), None)
        if matched is not None and matched.is_custom and matched.custom_index is not None:
            existing = self._custom_scripts[matched.custom_index]
            return self.update_custom_script(
                matched.custom_index,
                replace(existing, prefer_terminal=bool(prefer_terminal)),
            )
        flag = bool(prefer_terminal)
        self._script_prefer_terminal[clean_id] = flag
        self.script_prefer_terminal_changed.emit(self._project_dir, clean_id, flag)
        self.refresh_project()
        return True

    def _prompt_rename_script(self, script: ProjectScript) -> None:
        if script.is_custom and script.custom_index is not None:
            text, ok = QInputDialog.getText(
                self,
                "重新命名自訂指令",
                "輸入新的指令顯示名稱：",
                text=script.name,
            )
            if ok and text.strip():
                existing = self._custom_scripts[script.custom_index]
                self.update_custom_script(script.custom_index, replace(existing, name=text.strip()))
            return

        text, ok = QInputDialog.getText(
            self,
            "重新命名腳本顯示名稱",
            f"輸入易讀的顯示名稱（留白則還原預設：{script.name}）：\n"
            "僅存於 gitit 本機設定，不會修改專案檔案。",
            text=script.display_name,
        )
        if ok:
            self.set_script_label(script.script_id, text.strip() or None)

    def _open_script_context_menu(
        self,
        row: QFrame,
        pos: QPoint,
        script: ProjectScript,
        row_idx: int,
        total_rows: int,
    ) -> None:
        menu = QMenu(row)
        if self._project_dir is not None:
            proj_dir = self._project_dir
            is_bound_inline = (
                self._bound_launch_script_id == script.script_id
                and not self._bound_launch_in_terminal
            )
            is_bound_term = (
                self._bound_launch_script_id == script.script_id and self._bound_launch_in_terminal
            )
            bind_inline_act = menu.addAction(
                "🎯 設為預設 LAUNCH（內建主控台）",
                lambda p=proj_dir, sid=script.script_id: self.bind_launch_script_requested.emit(
                    p, sid, False
                ),
            )
            bind_inline_act.setCheckable(True)
            bind_inline_act.setChecked(is_bound_inline)
            bind_term_act = menu.addAction(
                "🎯 設為預設 LAUNCH（外部終端機）",
                lambda p=proj_dir, sid=script.script_id: self.bind_launch_script_requested.emit(
                    p, sid, True
                ),
            )
            bind_term_act.setCheckable(True)
            bind_term_act.setChecked(is_bound_term)
            if self._bound_launch_is_explicit:
                menu.addAction(
                    "↺ 取消固定綁定（改回跟隨清單 #1）",
                    lambda p=proj_dir: self.unbind_launch_script_requested.emit(p),
                )
            menu.addSeparator()
        menu.addAction(
            "✎ 重新命名顯示名稱…",
            lambda s=script: self._prompt_rename_script(s),
        )
        if script.label:
            menu.addAction(
                "↺ 還原預設名稱",
                lambda sid=script.script_id: self.set_script_label(sid, None),
            )
        if script.prefer_terminal:
            menu.addAction(
                "▶ 改為強調內建執行 (▶ Run)",
                lambda sid=script.script_id: self.set_script_prefer_terminal(sid, False),
            )
        else:
            menu.addAction(
                "↗ 改為強調外部終端機 (↗ Terminal)",
                lambda sid=script.script_id: self.set_script_prefer_terminal(sid, True),
            )
        menu.addSeparator()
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
        dlg = CustomScriptDialog(
            project_name=self._project_dir.name,
            project_dir=self._project_dir,
            parent=self,
        )
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.add_custom_script(dlg.result_script())

    def _on_edit_custom_script_clicked(self, index: int) -> None:
        if self._project_dir is None or index < 0 or index >= len(self._custom_scripts):
            return
        dlg = CustomScriptDialog(
            project_name=self._project_dir.name,
            project_dir=self._project_dir,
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
                widget.hide()
                widget.setParent(None)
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
            name_lbl = QLabel(script.display_name)
            name_lbl.setObjectName("cardTitle")
            name_lbl.setToolTip(f"原始腳本：{script.name}" if script.label else script.name)
            src_badge = QLabel(script.source)
            src_badge.setObjectName("badgeClean" if script.is_custom else "badgeStack")
            top_line.addWidget(name_lbl)
            top_line.addWidget(src_badge)
            if self._bound_launch_script_id == script.script_id:
                if self._bound_launch_is_explicit:
                    badge_txt = (
                        "↗ LAUNCH · 已綁定"
                        if self._bound_launch_in_terminal
                        else "▶ LAUNCH · 已綁定"
                    )
                    badge_tip = (
                        "已固定綁定為右上角 LAUNCH 按鈕（不受排序影響；右鍵可改回跟隨清單 #1）"
                    )
                else:
                    badge_txt = "▶ LAUNCH · #1"
                    badge_tip = (
                        "未固定綁定時，預設執行清單第 1 個腳本"
                        "（將啟動程式拖曳到最上方即可切換，或右鍵固定綁定）"
                    )
                launch_badge = QLabel(badge_txt)
                launch_badge.setObjectName("badgeLaunch")
                launch_badge.setToolTip(badge_tip)
                top_line.addWidget(launch_badge)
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
            else:
                rename_btn = QPushButton("Rename")
                rename_btn.setProperty("variant", "icon")
                rename_btn.setToolTip("重新命名顯示名稱（僅存於本機設定，不修改專案檔案）")
                rename_btn.clicked.connect(lambda _c=False, s=script: self._prompt_rename_script(s))
                row_layout.addWidget(rename_btn)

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

    def _sync_env_panel_visibility(self) -> None:
        self._env_panel_host.setVisible(
            self._uv_info.is_uv_project or self._node_info.is_node_project
        )

    def _render_node_panel(self) -> None:
        info = self._node_info
        self._node_card.setVisible(info.is_node_project)
        if not info.is_node_project:
            return
        self._node_title.setText(f"NODE ENVIRONMENT ({info.runner})")
        if info.has_node_modules:
            self._node_modules_badge.setText("node_modules OK")
            self._node_modules_badge.setObjectName("badgeClean")
            self._node_install_btn.setProperty("variant", "")
        else:
            self._node_modules_badge.setText("無 node_modules")
            self._node_modules_badge.setObjectName("badgeDirty")
            self._node_install_btn.setProperty("variant", "primary")
        for w in (self._node_modules_badge, self._node_install_btn):
            w.style().unpolish(w)
            w.style().polish(w)

        self._node_install_btn.setText(f"↻ {info.runner} install")
        self._node_ci_btn.setVisible(info.has_lockfile)
        if info.runner == "npm":
            self._node_ci_btn.setText("↻ npm ci")
        else:
            self._node_ci_btn.setText(f"↻ {info.runner} install --frozen-lockfile")

        self.node_deps_list.clear()
        for dep in info.dependencies:
            self.node_deps_list.addItem(f"{dep}   [runtime]")
        for dep in info.dev_dependencies:
            self.node_deps_list.addItem(f"{dep}   [dev]")
        total = len(info.dependencies) + len(info.dev_dependencies)
        self._node_deps_title.setText(f"DEPENDENCIES ({total})")

    def _on_node_install(self) -> None:
        if self._node_info.is_node_project:
            self.run_command_inline([self._node_info.runner, "install"])

    def _on_node_ci(self) -> None:
        if not self._node_info.is_node_project:
            return
        runner = self._node_info.runner
        if runner == "npm":
            self.run_command_inline(["npm", "ci"])
        else:
            self.run_command_inline([runner, "install", "--frozen-lockfile"])

    def _set_uv_controls_enabled(self, enabled: bool) -> None:
        self._sync_btn.setEnabled(enabled)
        self._venv_btn.setEnabled(enabled)
        self._install_tool_btn.setEnabled(enabled)
        self._add_pkg_btn.setEnabled(enabled)
        self.pkg_input.setEnabled(enabled)
        self._remove_dep_btn.setEnabled(enabled and self.deps_list.currentItem() is not None)

    # ==================== Script Execution (QProcess / Terminal) ====================

    def _start_session_process(
        self,
        session: _ProjectConsoleSession,
        project_dir: Path,
        args: Sequence[str],
        *,
        display_command: str | None = None,
        clear_console: bool = True,
        header_line: str | None = None,
        project_display_name: str | None = None,
    ) -> bool:
        clean_args = [str(part) for part in args if str(part)]
        if not clean_args or not project_dir.is_dir():
            return False

        clean_env = build_clean_project_env(project_dir)
        clean_path = next((v for k, v in clean_env.items() if k.upper() == "PATH"), None)
        program = resolve_project_executable(project_dir, clean_args[0], search_path=clean_path)
        proc = QProcess(self)
        proc.setWorkingDirectory(str(project_dir))
        qenv = QProcessEnvironment()
        for key, val in clean_env.items():
            qenv.insert(key, val)
        proc.setProcessEnvironment(qenv)
        proc.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        proc.started.connect(lambda s=session, p=proc: self._on_process_started(s, p))
        proc.readyReadStandardOutput.connect(
            lambda s=session, p=proc: self._on_process_output(s, p)
        )
        proc.finished.connect(
            lambda code, status, s=session, p=proc: self._on_process_finished(s, p, code, status)
        )
        proc.errorOccurred.connect(lambda err, s=session, p=proc: self._on_process_error(s, p, err))

        shown_cmd = (display_command or "").strip() or " ".join(clean_args)
        session.project_dir = project_dir
        session.project_name = (
            (project_display_name or "").strip() or session.project_name or project_dir.name
        )
        session.process = proc
        session.process_start_ts = time.monotonic()
        session.cmd_label_text = shown_cmd
        session.exit_badge_text = "● Running…"
        session.exit_badge_object_name = "badgeDirty"
        session.exit_badge_visible = True
        session.last_exit_code = None
        session.utf8_decoder = _make_utf8_decoder()

        if clear_console:
            self._clear_session_console(session)
        banner = header_line if header_line is not None else f"$ {shown_cmd}\n\n"
        self._append_session_plain(session, banner)
        if session is self._active_session():
            self._sync_console_header()
        proc.start(program, clean_args[1:])
        return True

    def run_command_inline(
        self,
        command: Sequence[str],
        *,
        display_command: str | None = None,
    ) -> bool:
        """Execute `command` inside the active project's isolated output console."""
        if self._project_dir is None or not self._project_dir.is_dir():
            return False
        args = [str(part) for part in command if str(part)]
        if not args:
            return False
        project_key = normalize_project_key(self._project_dir)
        session = self._get_or_create_session(project_key)
        if session.is_running:
            self.status_message.emit(
                f"此專案（{self._project_dir.name}）已有指令正在執行中，請先按 ⏹ Stop 中止。",
                "warning",
            )
            return False
        session.pending_steps.clear()
        session.step_index = 1
        session.step_total = 1
        return self._start_session_process(
            session,
            self._project_dir,
            args,
            display_command=display_command,
            clear_console=True,
            project_display_name=self._project_display_name or self._project_dir.name,
        )

    def run_project_command_sequence(
        self,
        project_dir: Path,
        steps: Sequence[tuple[str, Sequence[str]]],
        *,
        project_display_name: str | None = None,
    ) -> bool:
        """Run sequential `(label, argv)` steps inside `project_dir`'s isolated Live Output."""
        if not project_dir.is_dir():
            return False
        normalized: list[tuple[str, tuple[str, ...]]] = []
        for label, raw_cmd in steps:
            argv = tuple(str(part) for part in raw_cmd if str(part))
            if not argv:
                continue
            normalized.append(((label or "").strip() or " ".join(argv), argv))
        if not normalized:
            return False

        project_key = normalize_project_key(project_dir)
        session = self._get_or_create_session(project_key)
        if session.is_running:
            shown_name = (project_display_name or "").strip() or project_dir.name
            self.status_message.emit(
                f"此專案（{shown_name}）已有指令正在執行中，略過重複啟動。",
                "warning",
            )
            return False

        first_label, first_cmd = normalized[0]
        session.pending_steps = normalized[1:]
        session.step_total = len(normalized)
        session.step_index = 1
        cmd_text = " ".join(first_cmd)
        if session.step_total > 1:
            header = f"$ [1/{session.step_total} {first_label}] {cmd_text}\n\n"
            shown_cmd = f"[1/{session.step_total}] {first_label}: {cmd_text}"
        else:
            header = f"$ {cmd_text}\n\n"
            shown_cmd = cmd_text
        return self._start_session_process(
            session,
            project_dir,
            first_cmd,
            display_command=shown_cmd,
            clear_console=True,
            header_line=header,
            project_display_name=project_display_name or project_dir.name,
        )

    def submit_console_input(self) -> bool:
        """Run a typed command when idle, or send stdin to the running process."""
        session = self._active_session()
        if session is None:
            return False
        text = self.command_input.text()
        self.command_input.clear()
        if session.is_running and session.process is not None:
            payload = (text + "\n").encode("utf-8")
            session.process.write(payload)
            if text:
                append_ansi_spans(
                    session.viewer,
                    [AnsiSpan(text=f"> {text}\n", style=AnsiStyle(dim=True))],
                    tokens=self._tokens,
                )
            cursor = session.viewer.textCursor()
            cursor.movePosition(QTextCursor.MoveOperation.End)
            session.viewer.setTextCursor(cursor)
            session.viewer.ensureCursorVisible()
            return True
        if not text.strip():
            return False
        return self.run_raw_command_inline(text)

    def run_raw_command_inline(self, raw: str) -> bool:
        """Execute a raw command string typed in the console prompt bar."""
        if self._project_dir is None or not self._project_dir.is_dir():
            return False
        clean = raw.strip()
        if not clean:
            return False
        session = self._get_or_create_session(normalize_project_key(self._project_dir))
        if not session.command_history or session.command_history[-1] != clean:
            session.command_history.append(clean)
        session.history_index = len(session.command_history)
        if clean.lower() in ("clear", "cls"):
            self._clear_session_console(session)
            return True
        clean_env = build_clean_project_env(self._project_dir)
        clean_path = next((v for k, v in clean_env.items() if k.upper() == "PATH"), None)
        resolved_cmd = _resolve_interactive_command(
            clean,
            self._project_dir,
            search_path=clean_path,
        )
        if not resolved_cmd:
            return False
        return self.run_command_inline(resolved_cmd, display_command=clean)

    def _navigate_console_history(self, delta: int) -> None:
        session = self._active_session()
        if session is None or not session.command_history:
            return
        new_idx = max(0, min(len(session.command_history), session.history_index + delta))
        session.history_index = new_idx
        if new_idx >= len(session.command_history):
            self.command_input.clear()
        else:
            self.command_input.setText(session.command_history[new_idx])

    def _stop_session_process(self, session: _ProjectConsoleSession) -> None:
        session.pending_steps.clear()
        proc = session.process
        if proc is None:
            return
        if proc.state() != QProcess.ProcessState.NotRunning:
            self._append_session_plain(session, "\n[gitit] 正在中止執行中的行程樹…\n")
            pid = int(proc.processId())
            # Terminate the full process tree FIRST while the parent PID is still alive
            # so Windows `taskkill /T /F` catches `cmd.exe -> npx -> node.exe` children.
            if pid > 0:
                terminate_process_tree(pid)
            if not proc.waitForFinished(1500):
                proc.terminate()
                if not proc.waitForFinished(800):
                    proc.kill()
                    proc.waitForFinished(1000)

    def stop_running_process(self) -> None:
        session = self._active_session()
        if session is not None:
            self._stop_session_process(session)

    def shutdown(self) -> None:
        for session in list(self._sessions.values()):
            self._stop_session_process(session)
        self._runner.wait_for_done(1500)

    def _emit_run_in_terminal(self, command: list[str]) -> None:
        if self._project_dir is not None:
            self.run_in_terminal_requested.emit(self._project_dir, command)

    def _on_process_started(self, session: _ProjectConsoleSession, proc: QProcess) -> None:
        if session.process is not proc:
            return
        if session is self._active_session():
            self._sync_console_header()
        self.inline_process_state_changed.emit(session.project_key, True, int(proc.processId()))

    def _on_process_output(self, session: _ProjectConsoleSession, proc: QProcess) -> None:
        if session.process is not proc:
            return
        raw_bytes = bytes(proc.readAllStandardOutput())
        if raw_bytes:
            text = session.utf8_decoder.decode(raw_bytes, final=False)
            self._append_session_ansi(session, text)

    def _on_process_finished(
        self,
        session: _ProjectConsoleSession,
        proc: QProcess,
        exit_code: int,
        _status: QProcess.ExitStatus,
    ) -> None:
        if session.process is not proc:
            proc.deleteLater()
            return
        raw_bytes = bytes(proc.readAllStandardOutput())
        if raw_bytes:
            text = session.utf8_decoder.decode(raw_bytes, final=False)
            self._append_session_ansi(session, text)
        self._flush_session_streams(session)
        elapsed = time.monotonic() - session.process_start_ts
        session.last_exit_code = exit_code
        session.process = None
        proc.deleteLater()

        if exit_code == 0 and session.pending_steps and session.project_dir is not None:
            next_label, next_cmd = session.pending_steps.pop(0)
            session.step_index += 1
            cmd_text = " ".join(next_cmd)
            divider = (
                f"\n── ✓ 步驟完成 ({elapsed:.1f}s) · "
                f"▶ 下一步 [{session.step_index}/{session.step_total} {next_label}]: "
                f"{cmd_text} ──\n\n"
            )
            shown_cmd = f"[{session.step_index}/{session.step_total}] {next_label}: {cmd_text}"
            started = self._start_session_process(
                session,
                session.project_dir,
                next_cmd,
                display_command=shown_cmd,
                clear_console=False,
                header_line=divider,
                project_display_name=session.project_name,
            )
            if started:
                return
            session.pending_steps.clear()

        if exit_code == 0:
            session.exit_badge_text = f"✓ Exit 0 · {elapsed:.1f}s"
            session.exit_badge_object_name = "badgeClean"
            footer_spans = [
                AnsiSpan(
                    text=f"\n✓ 完成 (Exit 0 · {elapsed:.1f}s)",
                    style=AnsiStyle(fg=self._tokens.status_success, bold=True),
                ),
                AnsiSpan(
                    text=" — 可於下方輸入下一個指令\n",
                    style=AnsiStyle(dim=True),
                ),
            ]
        else:
            skipped_count = len(session.pending_steps)
            session.pending_steps.clear()
            session.exit_badge_text = f"✕ Exit {exit_code} · {elapsed:.1f}s"
            session.exit_badge_object_name = "badgeDirty"
            abort_note = (
                f"\n⚠ 步驟失敗（Exit {exit_code}），已中止後續 {skipped_count} 個步驟。\n"
                if skipped_count > 0
                else ""
            )
            footer_spans = [
                AnsiSpan(
                    text=f"\n✕ 已結束 (Exit {exit_code} · {elapsed:.1f}s)\n{abort_note}",
                    style=AnsiStyle(fg=self._tokens.status_danger, bold=True),
                ),
            ]
        append_ansi_spans(session.viewer, footer_spans, tokens=self._tokens)
        cursor = session.viewer.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        session.viewer.setTextCursor(cursor)
        session.viewer.ensureCursorVisible()
        session.exit_badge_visible = True
        if session is self._active_session():
            if self._project_dir is not None and self._node_info.is_node_project:
                self._node_info = inspect_node_project(self._project_dir)
                self._render_node_panel()
            self._sync_console_header()
        self.inline_process_state_changed.emit(session.project_key, False, 0)

    def _on_process_error(
        self,
        session: _ProjectConsoleSession,
        proc: QProcess,
        error: QProcess.ProcessError,
    ) -> None:
        if session.process is not proc:
            return
        if error == QProcess.ProcessError.FailedToStart:
            self._append_session_plain(
                session,
                "\n[gitit] 無法啟動指令，請確認執行檔已安裝且在 PATH 中。\n",
            )
            session.last_exit_code = -1
            session.exit_badge_text = "Failed"
            session.exit_badge_object_name = "badgeDirty"
            session.exit_badge_visible = True
            session.process = None
            proc.deleteLater()
            if session is self._active_session():
                self._sync_console_header()
            self.inline_process_state_changed.emit(session.project_key, False, 0)

    # ==================== Python / uv Actions (Async + Safety Confirmations) ====================

    def _run_uv_task(self, label: str, fn: Callable[[UvClient], str]) -> None:
        if self._project_dir is None or self._uv_busy:
            return
        project_dir = self._project_dir
        project_key = normalize_project_key(project_dir)
        session = self._get_or_create_session(project_key)
        self._uv_busy = True
        self._set_uv_controls_enabled(False)
        session.cmd_label_text = label
        self._append_session_plain(session, f"\n$ {label}\n")
        if session is self._active_session():
            self._cmd_label.setText(label)

        def _worker() -> str:
            return fn(self._uv_factory(project_dir))

        def _on_ok(out: str) -> None:
            self._uv_busy = False
            if out:
                session.ansi_parser.reset()
                self._append_session_ansi(session, out if out.endswith("\n") else f"{out}\n")
                session.ansi_parser.flush()
            self.status_message.emit(f"{label} 完成。", "success")
            if self._active_project_key == project_key:
                self.refresh_project()
            else:
                self._set_uv_controls_enabled(True)

        def _on_err(exc: Exception) -> None:
            self._uv_busy = False
            self._set_uv_controls_enabled(True)
            self._append_session_plain(session, f"[ERROR] {exc}\n")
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
