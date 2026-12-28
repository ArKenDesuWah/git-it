"""3-tab dialog for managing Sync-only, Open-only, Mixed, and Combined Routines."""

from __future__ import annotations

from collections.abc import Sequence

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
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
from gitit.scripts_ops import discover_project_scripts, parse_command_args
from gitit.workspace import (
    ProjectEntry,
    RoutineDef,
    RoutineItemDef,
    WorkspaceConfig,
    get_project_custom_scripts,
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


class _SyncProjectRow(QFrame):
    """Lightweight checkbox row for Tab 0: Sync & Pull project set."""

    changed = Signal()

    def __init__(
        self,
        entry: ProjectEntry,
        checked: bool,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.entry = entry
        self.setObjectName("scriptRow")

        row = QHBoxLayout(self)
        row.setContentsMargins(10, 7, 10, 7)
        row.setSpacing(8)

        self.sync_check = QCheckBox(f"{entry.name}")
        nf = self.sync_check.font()
        nf.setBold(True)
        self.sync_check.setFont(nf)
        self.sync_check.setChecked(checked)
        self.sync_check.toggled.connect(lambda _c: self.changed.emit())
        row.addWidget(self.sync_check)

        cat_lbl = QLabel(entry.category)
        cat_lbl.setObjectName("mutedText")
        row.addWidget(cat_lbl)
        row.addStretch(1)

        if entry.stack_tags:
            badge = QLabel(entry.stack_tags[0])
            badge.setObjectName("badgeStack")
            row.addWidget(badge)


class _OpenProjectRow(QFrame):
    """Launch configuration row for Tab 1: Open project apps/scripts with Check Alive."""

    changed = Signal()

    def __init__(
        self,
        entry: ProjectEntry,
        config: WorkspaceConfig,
        existing: RoutineItemDef | None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.entry = entry
        self.setObjectName("scriptRow")

        outer = QVBoxLayout(self)
        outer.setContentsMargins(10, 7, 10, 7)
        outer.setSpacing(6)

        top = QHBoxLayout()
        top.setSpacing(8)
        self.open_check = QCheckBox(f"{entry.name}")
        nf = self.open_check.font()
        nf.setBold(True)
        self.open_check.setFont(nf)
        self.open_check.setChecked(bool(existing is not None and existing.launch_enabled))
        top.addWidget(self.open_check)

        cat_lbl = QLabel(entry.category)
        cat_lbl.setObjectName("mutedText")
        top.addWidget(cat_lbl)
        top.addStretch(1)

        self.term_check = QCheckBox("開終端機")
        self.term_check.setToolTip("勾選後在可見終端機執行；未勾選則於背景常駐啟動 (Dock Launch)")
        self.term_check.setChecked(
            bool(existing is not None and existing.launch_enabled and existing.launch_in_terminal)
        )
        top.addWidget(self.term_check)
        outer.addLayout(top)

        self._detail_wrap = QWidget()
        detail = QHBoxLayout(self._detail_wrap)
        detail.setContentsMargins(22, 0, 0, 0)
        detail.setSpacing(8)

        self.cmd_combo = QComboBox()
        self.cmd_combo.setEditable(True)
        self.cmd_combo.setMinimumWidth(220)
        scripts = discover_project_scripts(
            entry.path,
            custom_scripts=get_project_custom_scripts(config, entry.key),
            script_order=get_project_script_order(config, entry.key),
        )
        for sc in scripts:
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

        self.alive_edit = QLineEdit(existing.alive_match if existing is not None else "")
        derived = derive_alive_signature(parse_command_args(self.cmd_combo.currentText()))
        self.alive_edit.setPlaceholderText(f"Alive 特徵（預設：{derived or entry.name}）")
        self.alive_edit.setMaximumWidth(200)

        detail.addWidget(QLabel("指令："))
        detail.addWidget(self.cmd_combo, 1)
        detail.addWidget(QLabel("Alive："))
        detail.addWidget(self.alive_edit)
        outer.addWidget(self._detail_wrap)

        self.open_check.toggled.connect(self._on_toggled)
        self._sync_enabled()

    def _on_toggled(self, _checked: bool) -> None:
        self._sync_enabled()
        self.changed.emit()

    def _sync_enabled(self) -> None:
        on = self.open_check.isChecked()
        self.term_check.setEnabled(on)
        self._detail_wrap.setVisible(on)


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
        preselected_keys: Sequence[str] = (),
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("管理 Routines — gitit Application Dock")
        self.setMinimumSize(900, 620)

        self._config = config
        self._projects = list(projects)
        self._preselected_keys = [
            normalize_project_key(k) for k in preselected_keys if str(k).strip()
        ]
        self._routines: list[RoutineDef] = list(config.routines)
        self._sync_rows: list[_SyncProjectRow] = []
        self._sync_row_map: dict[str, _SyncProjectRow] = {}
        self._open_rows: list[_OpenProjectRow] = []
        self._open_row_map: dict[str, _OpenProjectRow] = {}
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
        self.filter_input.setPlaceholderText("搜尋專案名稱或分類…")
        self.filter_input.setClearButtonEnabled(True)
        self.filter_input.textChanged.connect(self._apply_project_filter)
        self.only_checked_check = QCheckBox("僅顯示已勾選")
        self.only_checked_check.toggled.connect(
            lambda _c: self._apply_project_filter(self.filter_input.text())
        )
        self._quick_add_btn = QPushButton("+ 快速加入 ▾")
        self._quick_add_menu = QMenu(self._quick_add_btn)
        self._quick_add_menu.aboutToShow.connect(self._populate_quick_add_menu)
        self._quick_add_btn.setMenu(self._quick_add_menu)

        tools_row.addWidget(self.filter_input, 1)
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

        # Tab 1: ② Open 開啟
        open_scroll = QScrollArea()
        open_scroll.setWidgetResizable(True)
        open_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._open_host = QWidget()
        self._open_layout = QVBoxLayout(self._open_host)
        self._open_layout.setContentsMargins(2, 6, 8, 6)
        self._open_layout.setSpacing(6)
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

    # ==================== Public Seams ====================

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
        alive_match: str | None = None,
    ) -> bool:
        """Toggle and optionally configure a project inside Tab 1 (`Open 開啟`)."""
        row = self._open_row_map.get(normalize_project_key(project_key))
        if row is None:
            return False
        row.open_check.setChecked(enabled)
        if command is not None:
            row.cmd_combo.setEditText(" ".join(command))
        if in_terminal is not None:
            row.term_check.setChecked(in_terminal)
        if alive_match is not None:
            row.alive_edit.setText(alive_match)
        return True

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
        open_rows_checked = {r.entry.key: r for r in self._open_rows if r.open_check.isChecked()}

        merged_items: list[RoutineItemDef] = []
        for entry in self._projects:
            do_sync = entry.key in sync_keys
            open_row = open_rows_checked.get(entry.key)
            do_open = open_row is not None
            if not do_sync and not do_open:
                continue
            cmd = parse_command_args(open_row.cmd_combo.currentText()) if open_row else ()
            merged_items.append(
                RoutineItemDef(
                    project_key=entry.key,
                    sync_git=do_sync,
                    launch_enabled=do_open,
                    launch_command=cmd if do_open else (),
                    launch_in_terminal=open_row.term_check.isChecked() if open_row else False,
                    alive_match=open_row.alive_edit.text().strip() if open_row else "",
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

        # Tab 0: Sync & Pull (checked projects float to top)
        sync_ordered = sorted(
            self._projects,
            key=lambda e: (
                0 if ((it := existing_map.get(e.key)) and it.sync_git) else 1,
                e.name.casefold(),
            ),
        )
        for entry in sync_ordered:
            it = existing_map.get(entry.key)
            s_row = _SyncProjectRow(entry, checked=bool(it and it.sync_git))
            s_row.changed.connect(self._update_tab_counts)
            self._sync_rows.append(s_row)
            self._sync_row_map[entry.key] = s_row
            self._sync_layout.addWidget(s_row)
        self._sync_layout.addStretch(1)

        # Tab 1: Open 開啟 (checked projects float to top)
        open_ordered = sorted(
            self._projects,
            key=lambda e: (
                0 if ((it := existing_map.get(e.key)) and it.launch_enabled) else 1,
                e.name.casefold(),
            ),
        )
        for entry in open_ordered:
            it = existing_map.get(entry.key)
            o_row = _OpenProjectRow(entry, self._config, it)
            o_row.changed.connect(self._update_tab_counts)
            self._open_rows.append(o_row)
            self._open_row_map[entry.key] = o_row
            self._open_layout.addWidget(o_row)
        self._open_layout.addStretch(1)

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

    def _apply_project_filter(self, text: str) -> None:
        needle = text.strip().casefold()
        only_checked = self.only_checked_check.isChecked()
        for s_row in self._sync_rows:
            hay = f"{s_row.entry.name} {s_row.entry.category}".casefold()
            match_txt = (not needle) or (needle in hay)
            match_chk = (not only_checked) or s_row.sync_check.isChecked()
            s_row.setVisible(match_txt and match_chk)
        for o_row in self._open_rows:
            hay = f"{o_row.entry.name} {o_row.entry.category}".casefold()
            match_txt = (not needle) or (needle in hay)
            match_chk = (not only_checked) or o_row.open_check.isChecked()
            o_row.setVisible(match_txt and match_chk)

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
                lambda: self._batch_set_current_tab(self._preselected_keys, True),
            )
            self._quick_add_menu.addSeparator()

        if self._config.folders:
            folder_menu = self._quick_add_menu.addMenu(f"📁 從資料夾加入 → {target_label}")
            for folder in self._config.folders:
                folder_menu.addAction(
                    f"{folder.name} ({len(folder.project_keys)})",
                    lambda _c=False, keys=folder.project_keys: self._batch_set_current_tab(
                        keys, True
                    ),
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

    def _batch_set_current_tab(self, keys: Sequence[str], checked: bool) -> None:
        tab_idx = self.editor_tabs.currentIndex()
        if tab_idx == 0:
            for key in keys:
                self.set_project_sync(key, checked)
        elif tab_idx == 1:
            for key in keys:
                self.set_project_open(key, checked)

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
