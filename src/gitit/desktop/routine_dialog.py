"""3-tab dialog for managing Sync-only, Open-only, Mixed, and Combined Routines."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from PySide6.QtCore import QMimeData, QPoint, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QDrag,
    QDragEnterEvent,
    QDragLeaveEvent,
    QDragMoveEvent,
    QDropEvent,
    QMouseEvent,
    QPainter,
    QPaintEvent,
)
from PySide6.QtWidgets import (
    QAbstractButton,
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLayout,
    QLineEdit,
    QListWidget,
    QMenu,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSplitter,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from gitit.routines_ops import derive_alive_signature, summarize_routine_counts
from gitit.scripts_ops import ProjectScript, discover_project_scripts, parse_command_args
from gitit.workspace import (
    ProjectEntry,
    RoutineDef,
    RoutineItemDef,
    RoutineScriptStep,
    WorkspaceConfig,
    get_project_custom_scripts,
    get_project_script_labels,
    get_project_script_order,
    normalize_project_key,
    slugify_routine_id,
)


def _clear_layout_widgets(layout: QLayout) -> None:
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
        sub = item.layout()
        if sub is not None:
            _clear_layout_widgets(sub)
            sub.deleteLater()


def _format_routine_badge(sync_n: int, launch_n: int) -> str:
    parts: list[str] = []
    if sync_n > 0:
        parts.append(f"↻{sync_n}")
    if launch_n > 0:
        parts.append(f"▶{launch_n}")
    return " · ".join(parts) if parts else "空"


def _would_create_cycle(
    source_id: str,
    candidate_id: str,
    routines_by_id: dict[str, RoutineDef],
) -> bool:
    """Return True if adding `candidate_id` under `source_id.include_routines` forms a cycle."""
    if source_id == candidate_id:
        return True
    stack = [candidate_id]
    seen: set[str] = set()
    while stack:
        cur_id = stack.pop()
        if cur_id == source_id:
            return True
        if cur_id in seen:
            continue
        seen.add(cur_id)
        cur = routines_by_id.get(cur_id)
        if cur is not None:
            stack.extend(cur.include_routines)
    return False


class _CollapsibleGroupHeader(QFrame):
    """Collapsible Library group header (`★ 已釘選` / `📁 Folder` / `分類`) with bulk add."""

    toggled = Signal(str)  # group_id
    add_all_clicked = Signal(list)  # list[str] project keys

    def __init__(
        self,
        group_id: str,
        title: str,
        project_keys: Sequence[str],
        *,
        collapsed: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.group_id = group_id
        self.project_keys = list(project_keys)
        self._title = title
        self._collapsed = collapsed
        self.setObjectName("previewBox")
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        row = QHBoxLayout(self)
        row.setContentsMargins(8, 4, 8, 4)
        row.setSpacing(6)

        self._label = QLabel("")
        self._label.setObjectName("sectionTitle")
        row.addWidget(self._label, 1)

        self.add_all_btn = QPushButton("＋ 加入整組")
        self.add_all_btn.setProperty("variant", "link")
        self.add_all_btn.clicked.connect(lambda: self.add_all_clicked.emit(list(self.project_keys)))
        row.addWidget(self.add_all_btn)
        self._sync_label()

    def set_collapsed(self, collapsed: bool) -> None:
        self._collapsed = collapsed
        self._sync_label()

    def set_count(self, count: int) -> None:
        arrow = "▸" if self._collapsed else "▾"
        self._label.setText(f"{arrow} {self._title} ({count})")

    def _sync_label(self) -> None:
        self.set_count(len(self.project_keys))

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            child = self.childAt(event.position().toPoint())
            if not isinstance(child, QAbstractButton):
                self.toggled.emit(self.group_id)
                event.accept()
                return
        super().mousePressEvent(event)


class _SyncProjectRow(QFrame):
    """Lightweight checkbox row for Tab 0: Sync & Pull project set."""

    changed = Signal()
    toggled_checked = Signal(str, bool)

    def __init__(
        self,
        entry: ProjectEntry,
        checked: bool,
        *,
        folder_name: str | None = None,
        is_pinned: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.entry = entry
        self.folder_name = folder_name or ""
        self.is_pinned = bool(is_pinned)
        self.setObjectName("scriptRow")

        row = QHBoxLayout(self)
        row.setContentsMargins(10, 7, 10, 7)
        row.setSpacing(8)

        prefix = "★ " if self.is_pinned else ""
        self.sync_check = QCheckBox(f"{prefix}{entry.name}")
        nf = self.sync_check.font()
        nf.setBold(True)
        self.sync_check.setFont(nf)
        self.sync_check.setChecked(checked)
        self.sync_check.toggled.connect(self._on_toggled)
        row.addWidget(self.sync_check)

        if self.folder_name:
            f_badge = QLabel(f"📁 {self.folder_name}")
            f_badge.setObjectName("statusPill")
            row.addWidget(f_badge)

        cat_lbl = QLabel(entry.category)
        cat_lbl.setObjectName("mutedText")
        row.addWidget(cat_lbl)
        row.addStretch(1)

        if entry.stack_tags:
            badge = QLabel(entry.stack_tags[0])
            badge.setObjectName("badgeStack")
            row.addWidget(badge)

    def _on_toggled(self, checked: bool) -> None:
        self.toggled_checked.emit(self.entry.key, checked)
        self.changed.emit()


_ROUTINE_ROW_MIME = "application/x-gitit-routine-project"


class _OpenRowsDropContainer(QWidget):
    """Drop target container supporting smooth drag-and-drop reordering of Routine rows."""

    row_dropped = Signal(str, int)  # project_key, insert_index among enabled rows

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAcceptDrops(True)
        self._drop_line_y: int | None = None
        self._drop_index: int | None = None

    def _compute_drop_target(self, pos_y: float) -> tuple[int, int] | None:
        enabled_rows: list[_OpenProjectRow] = []
        layout = self.layout()
        if layout is None:
            return None
        for idx in range(layout.count()):
            item = layout.itemAt(idx)
            w = item.widget() if item is not None else None
            if isinstance(w, _OpenProjectRow) and w.isVisible() and w.open_check.isChecked():
                enabled_rows.append(w)
        if not enabled_rows:
            return None
        for idx, row in enumerate(enabled_rows):
            mid = row.geometry().center().y()
            if pos_y < mid:
                return idx, row.geometry().top() - 3
        last = enabled_rows[-1]
        return len(enabled_rows), last.geometry().bottom() + 3

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:  # noqa: N802
        if event.mimeData().hasFormat(_ROUTINE_ROW_MIME):
            event.acceptProposedAction()
            return
        super().dragEnterEvent(event)

    def dragMoveEvent(self, event: QDragMoveEvent) -> None:  # noqa: N802
        if event.mimeData().hasFormat(_ROUTINE_ROW_MIME):
            target = self._compute_drop_target(event.position().y())
            if target is not None:
                self._drop_index, self._drop_line_y = target
                self.update()
                event.acceptProposedAction()
                return
        super().dragMoveEvent(event)

    def dragLeaveEvent(self, event: QDragLeaveEvent) -> None:  # noqa: N802
        self._drop_line_y = None
        self._drop_index = None
        self.update()
        super().dragLeaveEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:  # noqa: N802
        if event.mimeData().hasFormat(_ROUTINE_ROW_MIME):
            raw = bytes(event.mimeData().data(_ROUTINE_ROW_MIME)).decode("utf-8", errors="ignore")
            target = self._compute_drop_target(event.position().y())
            drop_idx = target[0] if target is not None else self._drop_index
            self._drop_line_y = None
            self._drop_index = None
            self.update()
            if raw and drop_idx is not None:
                self.row_dropped.emit(raw, drop_idx)
                event.acceptProposedAction()
                return
        super().dropEvent(event)

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        super().paintEvent(event)
        if self._drop_line_y is not None:
            painter = QPainter(self)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor("#d89a56"))
            painter.drawRoundedRect(6, self._drop_line_y, max(20, self.width() - 12), 3, 1, 1)
            painter.end()


class _OpenProjectRow(QFrame):
    """Launch configuration row for Tab 1: ordered Routine project with scripts & mode."""

    changed = Signal()
    toggled_checked = Signal(str, bool)  # project_key, checked
    move_requested = Signal(str, int)  # project_key, delta (-1 | +1)

    def __init__(
        self,
        entry: ProjectEntry,
        config: WorkspaceConfig,
        existing: RoutineItemDef | None,
        *,
        folder_name: str | None = None,
        is_pinned: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.entry = entry
        self.folder_name = folder_name or ""
        self.is_pinned = bool(is_pinned)
        self._drag_start_pos: QPoint | None = None
        self.setObjectName("scriptRow")

        outer = QVBoxLayout(self)
        outer.setContentsMargins(10, 7, 10, 7)
        outer.setSpacing(6)

        top = QHBoxLayout()
        top.setSpacing(8)

        self._grip_label = QLabel("⋮⋮")
        self._grip_label.setObjectName("mutedText")
        self._grip_label.setCursor(Qt.CursorShape.OpenHandCursor)
        self._grip_label.setToolTip("按住拖曳即可調整執行順序（或點右側 ↑／↓）")
        top.addWidget(self._grip_label)

        self.order_badge = QLabel("#1")
        self.order_badge.setObjectName("badgeLaunch")
        top.addWidget(self.order_badge)

        prefix = "★ " if self.is_pinned else ""
        self.open_check = QCheckBox(f"{prefix}{entry.name}")
        nf = self.open_check.font()
        nf.setBold(True)
        self.open_check.setFont(nf)
        self.open_check.setChecked(bool(existing is not None and existing.launch_enabled))
        top.addWidget(self.open_check)

        if self.folder_name:
            f_badge = QLabel(f"📁 {self.folder_name}")
            f_badge.setObjectName("statusPill")
            top.addWidget(f_badge)

        cat_lbl = QLabel(entry.category)
        cat_lbl.setObjectName("mutedText")
        top.addWidget(cat_lbl)
        top.addStretch(1)

        self.mode_combo = QComboBox()
        self.mode_combo.addItem("內建 Live Output", "live_output")
        self.mode_combo.addItem("外部終端機", "terminal")
        self.mode_combo.addItem("背景常駐 (Dock)", "dock")
        self.mode_combo.setToolTip("選擇此專案在 Routine 中的啟動方式")
        initial_mode = (
            existing.effective_launch_mode
            if existing is not None and existing.launch_enabled
            else "live_output"
        )
        m_idx = self.mode_combo.findData(initial_mode)
        if m_idx >= 0:
            self.mode_combo.setCurrentIndex(m_idx)
        self.mode_combo.currentIndexChanged.connect(self._on_mode_changed)
        top.addWidget(self.mode_combo)

        self.row_up_btn = QPushButton("↑")
        self.row_up_btn.setProperty("variant", "icon")
        self.row_up_btn.setToolTip("上移執行順序")
        self.row_up_btn.clicked.connect(lambda: self.move_requested.emit(self.entry.key, -1))
        self.row_down_btn = QPushButton("↓")
        self.row_down_btn.setProperty("variant", "icon")
        self.row_down_btn.setToolTip("下移執行順序")
        self.row_down_btn.clicked.connect(lambda: self.move_requested.emit(self.entry.key, 1))
        top.addWidget(self.row_up_btn)
        top.addWidget(self.row_down_btn)
        outer.addLayout(top)

        self._scripts: list[ProjectScript] = discover_project_scripts(
            entry.path,
            custom_scripts=get_project_custom_scripts(config, entry.key),
            script_order=get_project_script_order(config, entry.key),
            script_labels=get_project_script_labels(config, entry.key),
        )
        self._scripts_by_id: dict[str, ProjectScript] = {sc.script_id: sc for sc in self._scripts}
        self._steps: list[RoutineScriptStep] = (
            list(existing.launch_scripts) if existing is not None else []
        )
        self._has_legacy_cmd = bool(
            existing is not None and existing.launch_command and not self._steps
        )

        self._detail_wrap = QWidget()
        detail_col = QVBoxLayout(self._detail_wrap)
        detail_col.setContentsMargins(22, 0, 0, 0)
        detail_col.setSpacing(6)

        self._picker_host = QWidget()
        picker_row = QHBoxLayout(self._picker_host)
        picker_row.setContentsMargins(0, 0, 0, 0)
        picker_row.setSpacing(6)
        self.script_picker = QComboBox()
        self.script_picker.setMinimumWidth(220)
        for sc in self._scripts:
            self.script_picker.addItem(f"{sc.display_name}  ({sc.command_display})", sc.script_id)
        self.add_step_btn = QPushButton("+ 加入步驟")
        self.add_step_btn.setProperty("variant", "primary")
        self.add_step_btn.setEnabled(len(self._scripts) > 0)
        self.add_step_btn.clicked.connect(self._on_add_selected_script)
        picker_row.addWidget(QLabel("專案腳本："))
        picker_row.addWidget(self.script_picker, 1)
        picker_row.addWidget(self.add_step_btn)
        detail_col.addWidget(self._picker_host)

        self._empty_steps_hint = QLabel(
            "尚未加入步驟 — 從上方選取腳本後按「+ 加入步驟」（未加入時執行將使用專案第 1 個腳本）"
        )
        self._empty_steps_hint.setObjectName("mutedText")
        self._empty_steps_hint.setWordWrap(True)
        detail_col.addWidget(self._empty_steps_hint)

        self._steps_host = QWidget()
        self._steps_layout = QVBoxLayout(self._steps_host)
        self._steps_layout.setContentsMargins(0, 0, 0, 0)
        self._steps_layout.setSpacing(4)
        detail_col.addWidget(self._steps_host)

        self._custom_cmd_row = QWidget()
        cmd_layout = QHBoxLayout(self._custom_cmd_row)
        cmd_layout.setContentsMargins(0, 0, 0, 0)
        cmd_layout.setSpacing(8)

        self.cmd_combo = QComboBox()
        self.cmd_combo.setEditable(True)
        self.cmd_combo.setMinimumWidth(220)
        for sc in self._scripts:
            self.cmd_combo.addItem(" ".join(sc.command))
        if existing is not None and existing.launch_command:
            self.cmd_combo.setEditText(" ".join(existing.launch_command))
        elif self.cmd_combo.count() > 0:
            self.cmd_combo.setCurrentIndex(0)
        else:
            self.cmd_combo.setEditText("")
        line_edit = self.cmd_combo.lineEdit()
        if line_edit is not None:
            line_edit.setPlaceholderText("啟動指令（留空則自動使用專案首個腳本）")
        cmd_layout.addWidget(QLabel("指令："))
        cmd_layout.addWidget(self.cmd_combo, 1)
        detail_col.addWidget(self._custom_cmd_row)

        self._alive_row = QWidget()
        alive_layout = QHBoxLayout(self._alive_row)
        alive_layout.setContentsMargins(0, 0, 0, 0)
        alive_layout.setSpacing(8)

        self.alive_edit = QLineEdit(existing.alive_match if existing is not None else "")
        derived = derive_alive_signature(parse_command_args(self.cmd_combo.currentText()))
        self.alive_edit.setPlaceholderText(f"Alive 特徵（預設：{derived or entry.name}）")
        alive_layout.addWidget(QLabel("Alive 偵測特徵："))
        alive_layout.addWidget(self.alive_edit, 1)
        detail_col.addWidget(self._alive_row)
        outer.addWidget(self._detail_wrap)

        self._render_steps()
        self.open_check.toggled.connect(self._on_toggled)
        self._sync_enabled()

    @property
    def selected_launch_mode(self) -> str:
        return str(self.mode_combo.currentData() or "live_output")

    @property
    def selected_steps(self) -> tuple[RoutineScriptStep, ...]:
        return tuple(self._steps)

    def set_launch_mode(self, mode: str) -> None:
        idx = self.mode_combo.findData(mode)
        if idx >= 0:
            self.mode_combo.setCurrentIndex(idx)

    def add_script_step(self, script_id: str) -> bool:
        sc = self._scripts_by_id.get(script_id)
        if sc is None:
            return False
        self._steps.append(
            RoutineScriptStep(
                script_id=sc.script_id,
                label=sc.display_name,
                expected_command=tuple(sc.command),
            )
        )
        self._render_steps()
        self.changed.emit()
        return True

    def set_script_steps(self, script_ids: Sequence[str]) -> None:
        self._steps.clear()
        for sid in script_ids:
            sc = self._scripts_by_id.get(sid)
            if sc is not None:
                self._steps.append(
                    RoutineScriptStep(
                        script_id=sc.script_id,
                        label=sc.display_name,
                        expected_command=tuple(sc.command),
                    )
                )
        self._render_steps()
        self.changed.emit()

    def _on_add_selected_script(self) -> None:
        sid = self.script_picker.currentData()
        if isinstance(sid, str) and sid:
            self.add_script_step(sid)

    def _move_step(self, idx: int, delta: int) -> None:
        target = idx + delta
        if not (0 <= idx < len(self._steps) and 0 <= target < len(self._steps)):
            return
        self._steps[idx], self._steps[target] = self._steps[target], self._steps[idx]
        self._render_steps()
        self.changed.emit()

    def _sync_step(self, idx: int) -> None:
        if not (0 <= idx < len(self._steps)):
            return
        st = self._steps[idx]
        sc = self._scripts_by_id.get(st.script_id)
        if sc is None:
            return
        self._steps[idx] = RoutineScriptStep(
            script_id=sc.script_id,
            label=sc.display_name,
            expected_command=tuple(sc.command),
        )
        self._render_steps()
        self.changed.emit()

    def _remove_step(self, idx: int) -> None:
        if not (0 <= idx < len(self._steps)):
            return
        self._steps.pop(idx)
        self._render_steps()
        self.changed.emit()

    def _render_steps(self) -> None:
        _clear_layout_widgets(self._steps_layout)
        self._sync_detail_visibility()
        for idx, step in enumerate(self._steps):
            chip = QFrame()
            chip.setObjectName("previewBox")
            h = QHBoxLayout(chip)
            h.setContentsMargins(8, 4, 8, 4)
            h.setSpacing(6)
            current = self._scripts_by_id.get(step.script_id)
            label_text = step.label or step.script_id
            cmd_text = (
                current.command_display
                if current is not None
                else (" ".join(step.expected_command) or "(missing)")
            )
            lbl = QLabel(f"{idx + 1}. {label_text}  —  {cmd_text}")
            lbl.setObjectName("monoText")
            h.addWidget(lbl, 1)

            if current is None:
                warn = QLabel("⚠ 找不到腳本")
                warn.setObjectName("badgeDirty")
                h.addWidget(warn)
            elif step.expected_command and tuple(current.command) != tuple(step.expected_command):
                warn = QLabel("⚠ 指令已變更")
                warn.setObjectName("badgeDirty")
                warn.setToolTip(
                    f"舊：{' '.join(step.expected_command)}\n新：{current.command_display}"
                )
                h.addWidget(warn)
                sync_btn = QPushButton("↻ 同步")
                sync_btn.clicked.connect(lambda _c=False, i=idx: self._sync_step(i))
                h.addWidget(sync_btn)

            up_btn = QPushButton("↑")
            up_btn.setProperty("variant", "icon")
            up_btn.setToolTip("上移此步驟")
            up_btn.setEnabled(idx > 0)
            up_btn.clicked.connect(lambda _c=False, i=idx: self._move_step(i, -1))
            dn_btn = QPushButton("↓")
            dn_btn.setProperty("variant", "icon")
            dn_btn.setToolTip("下移此步驟")
            dn_btn.setEnabled(idx < len(self._steps) - 1)
            dn_btn.clicked.connect(lambda _c=False, i=idx: self._move_step(i, 1))
            rm_btn = QPushButton("✕")
            rm_btn.setProperty("variant", "icon")
            rm_btn.setToolTip("移除此步驟")
            rm_btn.clicked.connect(lambda _c=False, i=idx: self._remove_step(i))
            h.addWidget(up_btn)
            h.addWidget(dn_btn)
            h.addWidget(rm_btn)
            self._steps_layout.addWidget(chip)

    def set_order_position(self, index: int | None, total_enabled: int) -> None:
        is_ordered = index is not None
        self._grip_label.setVisible(is_ordered)
        self.order_badge.setVisible(is_ordered)
        self.row_up_btn.setVisible(is_ordered)
        self.row_down_btn.setVisible(is_ordered)
        if index is not None:
            self.order_badge.setText(f"#{index + 1}")
            self.row_up_btn.setEnabled(index > 0)
            self.row_down_btn.setEnabled(index < total_enabled - 1)

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self.open_check.isChecked():
            child = self.childAt(event.position().toPoint())
            if not isinstance(child, (QAbstractButton, QComboBox, QLineEdit)):
                self._drag_start_pos = event.position().toPoint()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if (
            self._drag_start_pos is not None
            and self.open_check.isChecked()
            and (event.buttons() & Qt.MouseButton.LeftButton)
            and (event.position().toPoint() - self._drag_start_pos).manhattanLength()
            >= QApplication.startDragDistance()
        ):
            self._drag_start_pos = None
            drag = QDrag(self)
            mime = QMimeData()
            mime.setData(_ROUTINE_ROW_MIME, self.entry.key.encode("utf-8"))
            drag.setMimeData(mime)
            drag.exec(Qt.DropAction.MoveAction)
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        self._drag_start_pos = None
        super().mouseReleaseEvent(event)

    def _on_mode_changed(self, _idx: int) -> None:
        self._sync_detail_visibility()
        self.changed.emit()

    def _sync_detail_visibility(self) -> None:
        has_scripts = len(self._scripts) > 0
        has_steps = len(self._steps) > 0
        self._picker_host.setVisible(has_scripts)
        self._steps_host.setVisible(has_steps)
        self._empty_steps_hint.setVisible(
            has_scripts and not has_steps and not self._has_legacy_cmd
        )
        self._custom_cmd_row.setVisible(
            (not has_steps) and (not has_scripts or self._has_legacy_cmd)
        )
        self._alive_row.setVisible(self.selected_launch_mode == "dock")

    def _on_toggled(self, checked: bool) -> None:
        self._sync_enabled()
        self.toggled_checked.emit(self.entry.key, checked)
        self.changed.emit()

    def _sync_enabled(self) -> None:
        on = self.open_check.isChecked()
        self.mode_combo.setEnabled(on)
        self._detail_wrap.setVisible(on)
        self._sync_detail_visibility()
        if not on:
            self.set_order_position(None, 0)


class _IncludeRoutineRow(QFrame):
    """Checkbox row for Tab 2: Compose other existing Routines into this Routine."""

    changed = Signal()

    def __init__(
        self,
        routine: RoutineDef,
        badge_text: str,
        checked: bool,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.routine = routine
        self.setObjectName("scriptRow")

        row = QHBoxLayout(self)
        row.setContentsMargins(10, 8, 10, 8)
        row.setSpacing(8)

        self.include_check = QCheckBox(f"⚡ {routine.name}")
        nf = self.include_check.font()
        nf.setBold(True)
        self.include_check.setFont(nf)
        self.include_check.setChecked(checked)
        self.include_check.toggled.connect(lambda _c: self.changed.emit())
        row.addWidget(self.include_check)

        id_lbl = QLabel(routine.id)
        id_lbl.setObjectName("monoText")
        row.addWidget(id_lbl)
        row.addStretch(1)

        badge = QLabel(badge_text)
        badge.setObjectName("statusPill")
        row.addWidget(badge)


class RoutineEditorDialog(QDialog):
    """Manage Sync-only, Open-only, Mixed, and Combined Application Dock Routines."""

    def __init__(
        self,
        config: WorkspaceConfig,
        projects: Sequence[ProjectEntry],
        *,
        initial_routine_id: str | None = None,
        initial_tab: int | None = None,
        preselected_keys: Sequence[str] = (),
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("管理 Routines — gitit Application Dock")
        self.setMinimumSize(920, 640)

        self._config = config
        self._projects = list(projects)
        self._preselected_keys = [
            normalize_project_key(k) for k in preselected_keys if str(k).strip()
        ]
        self._routines: list[RoutineDef] = list(config.routines)
        self._folder_id_by_key: dict[str, str] = {}
        self._folder_name_by_key: dict[str, str] = {}
        self._pinned_keys: set[str] = {p.key for p in self._projects if p.pinned}
        for folder in self._config.folders:
            for mk in folder.project_keys:
                nkey = normalize_project_key(mk)
                self._folder_id_by_key[nkey] = folder.id
                self._folder_name_by_key[nkey] = folder.name
                if folder.pinned:
                    self._pinned_keys.add(nkey)

        self._categories: list[str] = sorted(
            {p.category for p in self._projects if p.category},
            key=str.casefold,
        )
        # Default collapse categories when portfolio is large so Library groups stay scannable
        self._collapsed_groups: set[str] = set()
        if len(self._config.folders) > 4:
            for folder in self._config.folders:
                self._collapsed_groups.add(f"folder:{folder.id}")
        if len(self._projects) >= 10:
            for cat in self._categories:
                self._collapsed_groups.add(f"category:{cat}")

        self._sync_rows: list[_SyncProjectRow] = []
        self._sync_row_map: dict[str, _SyncProjectRow] = {}
        self._sync_group_map: dict[str, tuple[_CollapsibleGroupHeader, list[_SyncProjectRow]]] = {}
        self._open_rows: list[_OpenProjectRow] = []
        self._open_row_map: dict[str, _OpenProjectRow] = {}
        self._open_group_map: dict[str, tuple[_CollapsibleGroupHeader, list[_OpenProjectRow]]] = {}
        self._include_rows: list[_IncludeRoutineRow] = []
        self._current_index = -1

        outer = QVBoxLayout(self)
        outer.setContentsMargins(14, 14, 14, 12)
        outer.setSpacing(10)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        outer.addWidget(splitter, 1)

        # ==================== Left Pane: Routine List ====================
        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 8, 0)
        left_layout.setSpacing(8)
        left_title = QLabel("ROUTINES")
        left_title.setObjectName("sectionTitle")
        left_layout.addWidget(left_title)

        self.routine_list = QListWidget()
        self.routine_list.currentRowChanged.connect(self._on_routine_row_changed)
        left_layout.addWidget(self.routine_list, 1)

        btn_row = QHBoxLayout()
        add_btn = QPushButton("+ 新增")
        add_btn.setProperty("variant", "primary")
        add_btn.clicked.connect(self._add_routine_prompt)
        rename_btn = QPushButton("改名")
        rename_btn.clicked.connect(self._rename_routine_prompt)
        del_btn = QPushButton("刪除")
        del_btn.clicked.connect(self._delete_current_routine)
        btn_row.addWidget(add_btn)
        btn_row.addWidget(rename_btn)
        btn_row.addWidget(del_btn)
        left_layout.addLayout(btn_row)
        splitter.addWidget(left)

        # ==================== Right Pane: 3-Tab Task Editor ====================
        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(8, 0, 0, 0)
        right_layout.setSpacing(8)

        head = QHBoxLayout()
        self._routine_title = QLabel("選擇或新增一個 Routine")
        self._routine_title.setObjectName("cardTitle")
        head.addWidget(self._routine_title, 1)
        self._summary_pill = QLabel("Sync 0 · Open 0 · 組合 0")
        self._summary_pill.setObjectName("statusPill")
        head.addWidget(self._summary_pill)
        right_layout.addLayout(head)

        tools_row = QHBoxLayout()
        tools_row.setSpacing(8)
        self.filter_input = QLineEdit()
        self.filter_input.setPlaceholderText("搜尋專案名稱、資料夾或分類…")
        self.filter_input.setClearButtonEnabled(True)
        self.filter_input.textChanged.connect(self._apply_project_filter)

        self.scope_combo = QComboBox()
        self.scope_combo.setMinimumWidth(150)
        self.scope_combo.addItem("全部範圍", "all")
        if self._pinned_keys:
            self.scope_combo.addItem("★ 已釘選", "pinned")
        for folder in self._config.folders:
            self.scope_combo.addItem(f"📁 {folder.name}", f"folder:{folder.id}")
        for cat in self._categories:
            self.scope_combo.addItem(f"分類：{cat}", f"category:{cat}")
        self.scope_combo.currentIndexChanged.connect(
            lambda _i: self._apply_project_filter(self.filter_input.text())
        )

        self.only_checked_check = QCheckBox("僅顯示已勾選")
        self.only_checked_check.toggled.connect(
            lambda _c: self._apply_project_filter(self.filter_input.text())
        )
        self._quick_add_btn = QPushButton("+ 快速加入 ▾")
        self._quick_add_menu = QMenu(self._quick_add_btn)
        self._quick_add_menu.aboutToShow.connect(self._populate_quick_add_menu)
        self._quick_add_btn.setMenu(self._quick_add_menu)

        tools_row.addWidget(self.filter_input, 1)
        tools_row.addWidget(self.scope_combo)
        tools_row.addWidget(self.only_checked_check)
        tools_row.addWidget(self._quick_add_btn)
        right_layout.addLayout(tools_row)

        self.editor_tabs = QTabWidget()

        # Tab 0: ① Sync & Pull
        sync_scroll = QScrollArea()
        sync_scroll.setWidgetResizable(True)
        sync_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._sync_host = QWidget()
        self._sync_layout = QVBoxLayout(self._sync_host)
        self._sync_layout.setContentsMargins(2, 6, 8, 6)
        self._sync_layout.setSpacing(6)
        sync_scroll.setWidget(self._sync_host)
        self.editor_tabs.addTab(sync_scroll, "① Sync && Pull (0)")

        # Tab 1: ② Open 開啟 (ordered reorderable execution list)
        open_scroll = QScrollArea()
        open_scroll.setWidgetResizable(True)
        open_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._open_host = _OpenRowsDropContainer()
        self._open_host.row_dropped.connect(self.reorder_open_project_drop)
        self._open_layout = QVBoxLayout(self._open_host)
        self._open_layout.setContentsMargins(2, 6, 8, 6)
        self._open_layout.setSpacing(6)
        self._unchecked_divider = QLabel("其他可加入的專案")
        self._unchecked_divider.setObjectName("sectionTitle")
        self._unchecked_divider.setContentsMargins(4, 10, 4, 2)
        self._unchecked_divider.setVisible(False)
        open_scroll.setWidget(self._open_host)
        self.editor_tabs.addTab(open_scroll, "② Open 開啟 (0)")

        # Tab 2: ③ 組合其他 Routine
        inc_scroll = QScrollArea()
        inc_scroll.setWidgetResizable(True)
        inc_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._include_host = QWidget()
        self._include_layout = QVBoxLayout(self._include_host)
        self._include_layout.setContentsMargins(2, 6, 8, 6)
        self._include_layout.setSpacing(6)
        inc_scroll.setWidget(self._include_host)
        self.editor_tabs.addTab(inc_scroll, "③ 組合其他 Routine (0)")

        right_layout.addWidget(self.editor_tabs, 1)

        cli_row = QHBoxLayout()
        self._cli_edit = QLineEdit()
        self._cli_edit.setReadOnly(True)
        copy_cli_btn = QPushButton("Copy CLI")
        copy_cli_btn.clicked.connect(self._copy_cli_command)
        cli_row.addWidget(QLabel("外部呼叫："))
        cli_row.addWidget(self._cli_edit, 1)
        cli_row.addWidget(copy_cli_btn)
        right_layout.addLayout(cli_row)

        splitter.addWidget(right)
        splitter.setSizes([240, 660])

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        save_btn = buttons.button(QDialogButtonBox.StandardButton.Save)
        if save_btn is not None:
            save_btn.setText("Save Routines")
            save_btn.setProperty("variant", "primary")
        buttons.accepted.connect(self._on_save)
        buttons.rejected.connect(self.reject)
        outer.addWidget(buttons)

        self._refresh_routine_list()
        if self._routines:
            target_idx = 0
            if initial_routine_id:
                for i, r in enumerate(self._routines):
                    if r.id == initial_routine_id:
                        target_idx = i
                        break
            self.routine_list.setCurrentRow(target_idx)
        else:
            self._update_tab_counts()
        if initial_tab is not None and 0 <= initial_tab < self.editor_tabs.count():
            self.editor_tabs.setCurrentIndex(initial_tab)

    # ==================== Public Seams ====================

    def set_scope_filter(self, scope_token: str) -> bool:
        """Select a Library scope filter (`all`, `pinned`, `folder:<id>`, `category:<name>`)."""
        idx = self.scope_combo.findData(scope_token)
        if idx < 0:
            return False
        self.scope_combo.setCurrentIndex(idx)
        return True

    def create_routine(self, name: str) -> RoutineDef | None:
        """Create and select a new empty named Routine."""
        clean = name.strip()
        if not clean:
            return None
        self._flush_current_rows()
        base_id = slugify_routine_id(clean)
        used = {r.id for r in self._routines}
        rid = base_id
        suffix = 2
        while rid in used:
            rid = f"{base_id}-{suffix}"
            suffix += 1
        new_r = RoutineDef(id=rid, name=clean, items=(), include_routines=())
        self._routines.append(new_r)
        self._refresh_routine_list()
        self.routine_list.setCurrentRow(len(self._routines) - 1)
        return new_r

    def set_project_sync(self, project_key: str, enabled: bool) -> bool:
        """Toggle a project inside Tab 0 (`Sync & Pull`) for the active Routine."""
        row = self._sync_row_map.get(normalize_project_key(project_key))
        if row is None:
            return False
        row.sync_check.setChecked(enabled)
        return True

    def set_project_open(
        self,
        project_key: str,
        enabled: bool,
        *,
        command: Sequence[str] | None = None,
        in_terminal: bool | None = None,
        launch_mode: str | None = None,
        script_ids: Sequence[str] | None = None,
        alive_match: str | None = None,
    ) -> bool:
        """Toggle and optionally configure a project inside Tab 1 (`Open 開啟`)."""
        row = self._open_row_map.get(normalize_project_key(project_key))
        if row is None:
            return False
        row.open_check.setChecked(enabled)
        if command is not None:
            row.cmd_combo.setEditText(" ".join(command))
        if launch_mode is not None:
            row.set_launch_mode(launch_mode)
        elif in_terminal is not None:
            row.set_launch_mode("terminal" if in_terminal else "dock")
        if script_ids is not None:
            row.set_script_steps(script_ids)
        if alive_match is not None:
            row.alive_edit.setText(alive_match)
        return True

    def move_open_project(self, project_key: str, delta: int) -> bool:
        """Move an enabled project row up (`-1`) or down (`+1`) in execution order."""
        key = normalize_project_key(project_key)
        enabled = [r for r in self._open_rows if r.open_check.isChecked()]
        unchecked = [r for r in self._open_rows if not r.open_check.isChecked()]
        idx = next((i for i, r in enumerate(enabled) if r.entry.key == key), -1)
        target = idx + delta
        if idx < 0 or not (0 <= target < len(enabled)):
            return False
        enabled[idx], enabled[target] = enabled[target], enabled[idx]
        self._open_rows = [*enabled, *unchecked]
        self._rebuild_open_layout()
        self._flush_current_rows()
        return True

    def reorder_open_project_drop(self, project_key: str, insert_index: int) -> bool:
        """Apply a drag-and-drop reorder among enabled project rows."""
        key = normalize_project_key(project_key)
        enabled = [r for r in self._open_rows if r.open_check.isChecked()]
        unchecked = [r for r in self._open_rows if not r.open_check.isChecked()]
        from_idx = next((i for i, r in enumerate(enabled) if r.entry.key == key), -1)
        if from_idx < 0 or len(enabled) < 2:
            return False
        clamped = max(0, min(insert_index, len(enabled)))
        if clamped == from_idx or clamped == from_idx + 1:
            return False
        moving = enabled.pop(from_idx)
        target_idx = clamped - 1 if clamped > from_idx else clamped
        enabled.insert(target_idx, moving)
        self._open_rows = [*enabled, *unchecked]
        self._rebuild_open_layout()
        self._flush_current_rows()
        return True

    def _on_open_row_toggled(self, project_key: str, checked: bool) -> None:
        key = normalize_project_key(project_key)
        enabled = [r for r in self._open_rows if r.open_check.isChecked() and r.entry.key != key]
        unchecked = [
            r for r in self._open_rows if (not r.open_check.isChecked()) and r.entry.key != key
        ]
        target = self._open_row_map.get(key)
        if target is not None:
            if checked:
                enabled.append(target)
            else:
                unchecked.append(target)
                unchecked.sort(key=lambda r: r.entry.name.casefold())
        self._open_rows = [*enabled, *unchecked]
        self._rebuild_open_layout()

    def _group_rows_by_library(
        self,
        rows: Sequence[Any],
    ) -> list[tuple[str, str, list[Any]]]:
        """Partition unchecked project rows into Library hierarchy: Pinned → Folders → Category."""
        pinned_rows: list[Any] = []
        folder_buckets: dict[str, list[Any]] = {f.id: [] for f in self._config.folders}
        cat_buckets: dict[str, list[Any]] = {}

        for row in rows:
            key = row.entry.key
            if key in self._pinned_keys:
                pinned_rows.append(row)
            elif key in self._folder_id_by_key and self._folder_id_by_key[key] in folder_buckets:
                folder_buckets[self._folder_id_by_key[key]].append(row)
            else:
                cat_buckets.setdefault(row.entry.category, []).append(row)

        groups: list[tuple[str, str, list[Any]]] = []
        if pinned_rows:
            groups.append(("pinned", "★ 已釘選", pinned_rows))
        for folder in self._config.folders:
            bucket = folder_buckets[folder.id]
            if bucket:
                groups.append((f"folder:{folder.id}", f"📁 {folder.name}", bucket))
        groups.extend(
            (f"category:{cat}", f"分類：{cat}", cat_buckets[cat])
            for cat in sorted(cat_buckets, key=str.casefold)
        )
        return groups

    def _toggle_group_collapsed(self, group_id: str) -> None:
        if group_id in self._collapsed_groups:
            self._collapsed_groups.remove(group_id)
        else:
            self._collapsed_groups.add(group_id)
        self._apply_project_filter(self.filter_input.text())

    def _clear_layout_keep_rows(self, layout: QVBoxLayout) -> None:
        while layout.count():
            item = layout.takeAt(0)
            if item is None:
                continue
            w = item.widget()
            if isinstance(w, _CollapsibleGroupHeader):
                w.hide()
                w.setParent(None)
                w.deleteLater()
            elif w is None and item.layout() is not None:
                item.layout().deleteLater()

    def _rebuild_sync_layout(self) -> None:
        self._clear_layout_keep_rows(self._sync_layout)
        self._sync_group_map.clear()
        checked = [r for r in self._sync_rows if r.sync_check.isChecked()]
        unchecked = [r for r in self._sync_rows if not r.sync_check.isChecked()]
        for row in checked:
            self._sync_layout.addWidget(row)
        for gid, title, g_rows in self._group_rows_by_library(unchecked):
            header = _CollapsibleGroupHeader(
                gid,
                title,
                [r.entry.key for r in g_rows],
                collapsed=(gid in self._collapsed_groups),
            )
            header.toggled.connect(self._toggle_group_collapsed)
            header.add_all_clicked.connect(lambda keys: self._batch_set_tab(0, keys, True))
            self._sync_group_map[gid] = (header, g_rows)
            self._sync_layout.addWidget(header)
            for row in g_rows:
                self._sync_layout.addWidget(row)
        self._sync_layout.addStretch(1)
        self._apply_project_filter(self.filter_input.text())

    def _rebuild_open_layout(self) -> None:
        self._clear_layout_keep_rows(self._open_layout)
        self._open_group_map.clear()
        enabled = [r for r in self._open_rows if r.open_check.isChecked()]
        unchecked = [r for r in self._open_rows if not r.open_check.isChecked()]
        total_enabled = len(enabled)
        for idx, row in enumerate(enabled):
            row.set_order_position(idx, total_enabled)
            self._open_layout.addWidget(row)
        self._unchecked_divider.setVisible(bool(enabled and unchecked))
        self._open_layout.addWidget(self._unchecked_divider)
        for gid, title, g_rows in self._group_rows_by_library(unchecked):
            header = _CollapsibleGroupHeader(
                gid,
                title,
                [r.entry.key for r in g_rows],
                collapsed=(gid in self._collapsed_groups),
            )
            header.toggled.connect(self._toggle_group_collapsed)
            header.add_all_clicked.connect(lambda keys: self._batch_set_tab(1, keys, True))
            self._open_group_map[gid] = (header, g_rows)
            self._open_layout.addWidget(header)
            for row in g_rows:
                row.set_order_position(None, total_enabled)
                self._open_layout.addWidget(row)
        self._open_layout.addStretch(1)
        self._apply_project_filter(self.filter_input.text())

    def set_included_routines(self, routine_ids: Sequence[str]) -> None:
        """Check sub-routines inside Tab 2 (`組合其他 Routine`) matching `routine_ids`."""
        wanted = set(routine_ids)
        for inc_row in self._include_rows:
            inc_row.include_check.setChecked(inc_row.routine.id in wanted)

    def result_routines(self) -> tuple[RoutineDef, ...]:
        """Return updated routines after flushing the active 3-tab editor state."""
        self._flush_current_rows()
        return tuple(self._routines)

    # ==================== Internals ====================

    def _routines_map(self) -> dict[str, RoutineDef]:
        return {r.id: r for r in self._routines}

    def _on_save(self) -> None:
        self._flush_current_rows()
        self.accept()

    def _refresh_routine_list(self) -> None:
        lookup = self._routines_map()
        self.routine_list.blockSignals(True)
        self.routine_list.clear()
        for r in self._routines:
            sync_n, launch_n = summarize_routine_counts(r, routines_by_id=lookup)
            self.routine_list.addItem(f"⚡ {r.name}  ({_format_routine_badge(sync_n, launch_n)})")
        self.routine_list.blockSignals(False)

    def _update_tab_counts(self) -> None:
        sync_n = sum(1 for r in self._sync_rows if r.sync_check.isChecked())
        open_n = sum(1 for r in self._open_rows if r.open_check.isChecked())
        inc_n = sum(1 for r in self._include_rows if r.include_check.isChecked())
        self.editor_tabs.setTabText(0, f"① Sync && Pull ({sync_n})")
        self.editor_tabs.setTabText(1, f"② Open 開啟 ({open_n})")
        self.editor_tabs.setTabText(2, f"③ 組合其他 Routine ({inc_n})")
        self._summary_pill.setText(f"Sync {sync_n} · Open {open_n} · 組合 {inc_n}")

        if 0 <= self._current_index < len(self._routines):
            self._flush_current_rows()

    def _flush_current_rows(self) -> None:
        if not (0 <= self._current_index < len(self._routines)):
            return
        if not self._sync_rows and not self._open_rows and not self._include_rows:
            return
        cur = self._routines[self._current_index]
        sync_keys = {r.entry.key for r in self._sync_rows if r.sync_check.isChecked()}
        enabled_open_rows = [r for r in self._open_rows if r.open_check.isChecked()]
        open_keys_seen: set[str] = set()

        merged_items: list[RoutineItemDef] = []
        # Enabled Open rows come FIRST in exact user-defined execution order (#1, #2, ...)
        for open_row in enabled_open_rows:
            key = open_row.entry.key
            open_keys_seen.add(key)
            cmd = parse_command_args(open_row.cmd_combo.currentText())
            mode = open_row.selected_launch_mode
            steps = open_row.selected_steps
            merged_items.append(
                RoutineItemDef(
                    project_key=key,
                    sync_git=(key in sync_keys),
                    launch_enabled=True,
                    launch_command=cmd if not steps else (),
                    launch_in_terminal=(mode == "terminal"),
                    alive_match=open_row.alive_edit.text().strip(),
                    launch_mode=mode,
                    launch_scripts=steps,
                )
            )
        # Follow with any Sync-only items in project order
        for entry in self._projects:
            if entry.key in open_keys_seen or entry.key not in sync_keys:
                continue
            merged_items.append(
                RoutineItemDef(
                    project_key=entry.key,
                    sync_git=True,
                    launch_enabled=False,
                )
            )

        included = tuple(r.routine.id for r in self._include_rows if r.include_check.isChecked())
        self._routines[self._current_index] = RoutineDef(
            id=cur.id,
            name=cur.name,
            items=tuple(merged_items),
            include_routines=included,
        )
        lookup = self._routines_map()
        for idx, routine in enumerate(self._routines):
            list_item = self.routine_list.item(idx)
            if list_item is not None:
                s_n, l_n = summarize_routine_counts(routine, routines_by_id=lookup)
                list_item.setText(f"⚡ {routine.name}  ({_format_routine_badge(s_n, l_n)})")

    def _on_routine_row_changed(self, row: int) -> None:
        self._flush_current_rows()
        self._current_index = row

        # Detach reusable divider before clearing row widgets
        self._open_layout.removeWidget(self._unchecked_divider)
        self._unchecked_divider.setVisible(False)
        _clear_layout_widgets(self._sync_layout)
        _clear_layout_widgets(self._open_layout)
        _clear_layout_widgets(self._include_layout)
        self._sync_rows.clear()
        self._sync_row_map.clear()
        self._open_rows.clear()
        self._open_row_map.clear()
        self._include_rows.clear()

        has_routine = 0 <= row < len(self._routines)
        self._quick_add_btn.setEnabled(has_routine)
        if not has_routine:
            self._routine_title.setText("點擊左側「+ 新增」建立第一個 Routine")
            self._cli_edit.clear()
            self._summary_pill.setText("Sync 0 · Open 0 · 組合 0")
            self.editor_tabs.setTabText(0, "① Sync && Pull (0)")
            self.editor_tabs.setTabText(1, "② Open 開啟 (0)")
            self.editor_tabs.setTabText(2, "③ 組合其他 Routine (0)")
            return

        routine = self._routines[row]
        self._routine_title.setText(f"⚡ {routine.name}")
        self._cli_edit.setText(f"gitit routine run {routine.id}")

        existing_map = {normalize_project_key(item.project_key): item for item in routine.items}
        existing_order = {
            normalize_project_key(item.project_key): idx for idx, item in enumerate(routine.items)
        }

        # Tab 0: Sync & Pull (checked projects float to top; rest grouped by Library)
        sync_ordered = sorted(
            self._projects,
            key=lambda e: (
                0 if ((it := existing_map.get(e.key)) and it.sync_git) else 1,
                e.name.casefold(),
            ),
        )
        for entry in sync_ordered:
            it = existing_map.get(entry.key)
            s_row = _SyncProjectRow(
                entry,
                checked=bool(it and it.sync_git),
                folder_name=self._folder_name_by_key.get(entry.key),
                is_pinned=(entry.key in self._pinned_keys),
            )
            s_row.toggled_checked.connect(lambda _k, _c: self._rebuild_sync_layout())
            s_row.changed.connect(self._update_tab_counts)
            self._sync_rows.append(s_row)
            self._sync_row_map[entry.key] = s_row
        self._rebuild_sync_layout()

        # Tab 1: Open 開啟 (preserve exact saved execution order for enabled projects)
        open_ordered = sorted(
            self._projects,
            key=lambda e: (
                0 if ((it := existing_map.get(e.key)) and it.launch_enabled) else 1,
                existing_order.get(e.key, 999999)
                if ((it := existing_map.get(e.key)) and it.launch_enabled)
                else 0,
                e.name.casefold(),
            ),
        )
        for entry in open_ordered:
            it = existing_map.get(entry.key)
            o_row = _OpenProjectRow(
                entry,
                self._config,
                it,
                folder_name=self._folder_name_by_key.get(entry.key),
                is_pinned=(entry.key in self._pinned_keys),
            )
            o_row.changed.connect(self._update_tab_counts)
            o_row.toggled_checked.connect(self._on_open_row_toggled)
            o_row.move_requested.connect(self.move_open_project)
            self._open_rows.append(o_row)
            self._open_row_map[entry.key] = o_row
        self._rebuild_open_layout()

        # Tab 2: Compose other Routines (cycle-safe)
        hint = QLabel("勾選其他 Routine，即可把「純 Sync」與「純 Open」組合成一鍵執行的複合流程。")
        hint.setObjectName("mutedText")
        hint.setWordWrap(True)
        self._include_layout.addWidget(hint)

        lookup = self._routines_map()
        included_set = set(routine.include_routines)
        added_any = False
        for other in self._routines:
            if _would_create_cycle(routine.id, other.id, lookup):
                continue
            s_n, l_n = summarize_routine_counts(other, routines_by_id=lookup)
            i_row = _IncludeRoutineRow(
                other,
                _format_routine_badge(s_n, l_n),
                checked=(other.id in included_set),
            )
            i_row.changed.connect(self._update_tab_counts)
            self._include_rows.append(i_row)
            self._include_layout.addWidget(i_row)
            added_any = True

        if not added_any:
            empty_inc = QLabel("目前沒有其他可組合的 Routine；請先建立另一組 Routine。")
            empty_inc.setObjectName("mutedText")
            empty_inc.setContentsMargins(6, 16, 6, 16)
            self._include_layout.addWidget(empty_inc)
        self._include_layout.addStretch(1)

        self._apply_project_filter(self.filter_input.text())
        self._update_tab_counts()

    def _row_matches_filter(self, row: Any, needle: str, scope: str) -> bool:
        entry = row.entry
        if scope == "pinned":
            if entry.key not in self._pinned_keys:
                return False
        elif scope.startswith("folder:"):
            target_fid = scope[len("folder:") :]
            if self._folder_id_by_key.get(entry.key) != target_fid:
                return False
        elif scope.startswith("category:"):
            target_cat = scope[len("category:") :]
            if entry.category != target_cat:
                return False

        if not needle:
            return True
        hay = f"{entry.name} {entry.category} {getattr(row, 'folder_name', '')}".casefold()
        return needle in hay

    def _apply_project_filter(self, text: str) -> None:
        needle = text.strip().casefold()
        only_checked = self.only_checked_check.isChecked()
        scope = str(self.scope_combo.currentData() or "all")
        force_expand = bool(needle) or scope != "all"

        # Checked rows stay visible when matching filter
        for s_row in self._sync_rows:
            if s_row.sync_check.isChecked():
                s_row.setVisible(self._row_matches_filter(s_row, needle, scope))
        for o_row in self._open_rows:
            if o_row.open_check.isChecked():
                o_row.setVisible(self._row_matches_filter(o_row, needle, scope))

        # Unchecked rows respect group collapse unless searching/scoping
        for gid, (header, g_rows) in self._sync_group_map.items():
            matched = [r for r in g_rows if self._row_matches_filter(r, needle, scope)]
            collapsed = (gid in self._collapsed_groups) and not force_expand
            show_header = (not only_checked) and bool(matched)
            header.setVisible(show_header)
            header.set_collapsed(collapsed)
            header.set_count(len(matched))
            for row in g_rows:
                row.setVisible(show_header and (not collapsed) and (row in matched))

        any_visible_unchecked = False
        for gid, (header, g_rows) in self._open_group_map.items():
            matched = [r for r in g_rows if self._row_matches_filter(r, needle, scope)]
            collapsed = (gid in self._collapsed_groups) and not force_expand
            show_header = (not only_checked) and bool(matched)
            header.setVisible(show_header)
            header.set_collapsed(collapsed)
            header.set_count(len(matched))
            if show_header:
                any_visible_unchecked = True
            for row in g_rows:
                row.setVisible(show_header and (not collapsed) and (row in matched))

        any_visible_enabled = any(
            r.open_check.isChecked() and self._row_matches_filter(r, needle, scope)
            for r in self._open_rows
        )
        self._unchecked_divider.setVisible(any_visible_enabled and any_visible_unchecked)

    def _populate_quick_add_menu(self) -> None:
        self._quick_add_menu.clear()
        tab_idx = self.editor_tabs.currentIndex()
        if tab_idx == 2:
            act = self._quick_add_menu.addAction("請直接勾選要組合的 Routine")
            act.setEnabled(False)
            return

        target_label = "Sync & Pull" if tab_idx == 0 else "Open 開啟"
        if self._preselected_keys:
            self._quick_add_menu.addAction(
                f"☑ 加入目前選取的 {len(self._preselected_keys)} 個專案 → {target_label}",
                lambda: self._batch_set_tab(tab_idx, self._preselected_keys, True),
            )
            self._quick_add_menu.addSeparator()

        if self._pinned_keys:
            self._quick_add_menu.addAction(
                f"★ 加入全部已釘選 ({len(self._pinned_keys)}) → {target_label}",
                lambda: self._batch_set_tab(tab_idx, sorted(self._pinned_keys), True),
            )

        if self._config.folders:
            folder_menu = self._quick_add_menu.addMenu(f"📁 從資料夾加入 → {target_label}")
            for folder in self._config.folders:
                folder_menu.addAction(
                    f"{folder.name} ({len(folder.project_keys)})",
                    lambda _c=False, keys=folder.project_keys: self._batch_set_tab(
                        tab_idx, keys, True
                    ),
                )

        if self._categories:
            cat_menu = self._quick_add_menu.addMenu(f"分類加入 → {target_label}")
            for cat in self._categories:
                cat_keys = [p.key for p in self._projects if p.category == cat]
                cat_menu.addAction(
                    f"{cat} ({len(cat_keys)})",
                    lambda _c=False, ks=cat_keys: self._batch_set_tab(tab_idx, ks, True),
                )

        self._quick_add_menu.addSeparator()
        self._quick_add_menu.addAction(
            f"全選目前可見專案 → {target_label}",
            lambda: self._set_all_visible_current_tab(True),
        )
        self._quick_add_menu.addAction(
            f"清除「{target_label}」全部勾選",
            lambda: self._set_all_visible_current_tab(False, include_hidden=True),
        )

    def _batch_set_tab(self, tab_idx: int, keys: Sequence[str], checked: bool) -> None:
        if tab_idx == 0:
            for key in keys:
                self.set_project_sync(key, checked)
        elif tab_idx == 1:
            for key in keys:
                self.set_project_open(key, checked)

    def _batch_set_current_tab(self, keys: Sequence[str], checked: bool) -> None:
        self._batch_set_tab(self.editor_tabs.currentIndex(), keys, checked)

    def _set_all_visible_current_tab(self, checked: bool, *, include_hidden: bool = False) -> None:
        tab_idx = self.editor_tabs.currentIndex()
        if tab_idx == 0:
            for s_row in self._sync_rows:
                if include_hidden or s_row.isVisible():
                    s_row.sync_check.setChecked(checked)
        elif tab_idx == 1:
            for o_row in self._open_rows:
                if include_hidden or o_row.isVisible():
                    o_row.open_check.setChecked(checked)

    def _add_routine_prompt(self) -> None:
        text, ok = QInputDialog.getText(
            self,
            "新增 Routine",
            "輸入 Routine 名稱（例如 Daily Sync、Start Apps、Morning All）：",
        )
        if ok and text.strip():
            self.create_routine(text)

    def _rename_routine_prompt(self) -> None:
        if not (0 <= self._current_index < len(self._routines)):
            return
        cur = self._routines[self._current_index]
        text, ok = QInputDialog.getText(self, "重新命名 Routine", "新名稱：", text=cur.name)
        clean = text.strip()
        if ok and clean:
            self._flush_current_rows()
            updated = self._routines[self._current_index]
            self._routines[self._current_index] = RoutineDef(
                id=updated.id,
                name=clean,
                items=updated.items,
                include_routines=updated.include_routines,
            )
            self._refresh_routine_list()
            self.routine_list.setCurrentRow(self._current_index)

    def _delete_current_routine(self) -> None:
        if not (0 <= self._current_index < len(self._routines)):
            return
        cur = self._routines[self._current_index]
        answer = QMessageBox.question(
            self,
            "刪除 Routine",
            f"確定要刪除 Routine「{cur.name}」嗎？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        self._routines.pop(self._current_index)
        # Prune dangling sub-routine links
        self._routines = [
            RoutineDef(
                id=r.id,
                name=r.name,
                items=r.items,
                include_routines=tuple(ref for ref in r.include_routines if ref != cur.id),
            )
            for r in self._routines
        ]
        self._current_index = -1
        self._refresh_routine_list()
        if self._routines:
            self.routine_list.setCurrentRow(0)
        else:
            self._on_routine_row_changed(-1)

    def _copy_cli_command(self) -> None:
        text = self._cli_edit.text().strip()
        if text:
            QApplication.clipboard().setText(text)
