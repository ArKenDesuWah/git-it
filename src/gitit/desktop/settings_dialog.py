"""Settings dialog: flexible Roots, Categories, Quick Open tools, Theme, and GitHub status."""

from __future__ import annotations

import shlex
from dataclasses import replace
from pathlib import Path

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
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
    QMessageBox,
    QPushButton,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from gitit.config import (
    get_global_config_path,
    get_global_prefs_path,
    load_config,
    mask_secret,
    write_env_template,
    write_prefs_template,
)
from gitit.desktop.dialogs import WorkspaceRootDialog
from gitit.platform.launcher import open_in_explorer
from gitit.theme import BUILTIN_THEMES, load_theme_pack
from gitit.workspace import (
    AppearanceConfig,
    CategoryDef,
    TerminalProfile,
    ToolsConfig,
    WorkspaceConfig,
    WorkspaceRoot,
)


def _format_cmd(parts: tuple[str, ...]) -> str:
    return " ".join(parts)


def _parse_cmd(raw: str, fallback: tuple[str, ...]) -> tuple[str, ...]:
    text = raw.strip()
    if not text:
        return fallback
    try:
        tokens = tuple(shlex.split(text, posix=False))
    except ValueError:
        tokens = tuple(text.split())
    return tokens or fallback


class SettingsDialog(QDialog):
    """Tabbed settings editor returning an updated immutable WorkspaceConfig."""

    def __init__(self, config: WorkspaceConfig, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Settings — gitit Dev Manager")
        self.setMinimumSize(780, 560)

        self._roots: list[WorkspaceRoot] = list(config.roots)
        self._categories: list[CategoryDef] = list(config.categories)
        self._manual_projects: list[str] = list(config.manual_projects)
        self._overrides = dict(config.project_overrides)
        self._base_config = config

        layout = QVBoxLayout(self)
        tabs = QTabWidget()
        layout.addWidget(tabs, 1)

        tabs.addTab(self._build_workspaces_tab(), "Workspaces && Categories")
        tabs.addTab(self._build_appearance_tab(), "Appearance && Theme")
        tabs.addTab(self._build_tools_tab(), "Quick Open Tools")
        tabs.addTab(self._build_github_tab(), "GitHub && Init Prefs")

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        save_btn = buttons.button(QDialogButtonBox.StandardButton.Save)
        if save_btn is not None:
            save_btn.setText("Save && Apply")
            save_btn.setProperty("variant", "primary")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _build_workspaces_tab(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(10)

        # Roots section
        roots_header = QHBoxLayout()
        roots_title = QLabel("工作區根目錄（可各自選擇 categorized / flat / recursive 模式）")
        roots_title.setObjectName("sectionHeading")
        add_root_btn = QPushButton("+ Add Root")
        add_root_btn.setProperty("variant", "primary")
        add_root_btn.clicked.connect(self._add_root)
        edit_root_btn = QPushButton("Edit")
        edit_root_btn.clicked.connect(self._edit_root)
        remove_root_btn = QPushButton("Remove")
        remove_root_btn.clicked.connect(self._remove_root)
        roots_header.addWidget(roots_title)
        roots_header.addStretch(1)
        roots_header.addWidget(add_root_btn)
        roots_header.addWidget(edit_root_btn)
        roots_header.addWidget(remove_root_btn)
        layout.addLayout(roots_header)

        self._roots_list = QListWidget()
        self._roots_list.setMaximumHeight(160)
        self._refresh_roots_list()
        layout.addWidget(self._roots_list)

        # Categories section
        cat_header = QHBoxLayout()
        cat_title = QLabel("自訂分類與顯示順序（改分類不搬動磁碟資料夾）")
        cat_title.setObjectName("sectionHeading")
        add_cat_btn = QPushButton("+ New Category")
        add_cat_btn.clicked.connect(self._add_category)
        rename_cat_btn = QPushButton("Rename")
        rename_cat_btn.clicked.connect(self._rename_category_prompt)
        up_cat_btn = QPushButton("↑")
        up_cat_btn.setFixedWidth(34)
        up_cat_btn.clicked.connect(lambda: self._move_category(-1))
        down_cat_btn = QPushButton("↓")
        down_cat_btn.setFixedWidth(34)
        down_cat_btn.clicked.connect(lambda: self._move_category(1))
        rm_cat_btn = QPushButton("Remove")
        rm_cat_btn.clicked.connect(self._remove_category)
        cat_header.addWidget(cat_title)
        cat_header.addStretch(1)
        cat_header.addWidget(add_cat_btn)
        cat_header.addWidget(rename_cat_btn)
        cat_header.addWidget(up_cat_btn)
        cat_header.addWidget(down_cat_btn)
        cat_header.addWidget(rm_cat_btn)
        layout.addLayout(cat_header)

        self._cat_list = QListWidget()
        self._cat_list.setMaximumHeight(130)
        self._refresh_categories_list()
        layout.addWidget(self._cat_list)

        # Manual + Hidden helpers
        extra_row = QHBoxLayout()
        add_manual_btn = QPushButton("+ 手動加入單一專案資料夾")
        add_manual_btn.clicked.connect(self._add_manual_project)
        hidden_count = sum(1 for ov in self._overrides.values() if ov.hidden)
        self._restore_hidden_btn = QPushButton(f"還原全部隱藏專案 ({hidden_count})")
        self._restore_hidden_btn.setEnabled(hidden_count > 0)
        self._restore_hidden_btn.clicked.connect(self._restore_hidden)
        extra_row.addWidget(add_manual_btn)
        extra_row.addWidget(self._restore_hidden_btn)
        extra_row.addStretch(1)
        layout.addLayout(extra_row)

        return tab

    def _build_appearance_tab(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(12)

        form = QFormLayout()
        self._theme_combo = QComboBox()
        for theme_id, tokens in BUILTIN_THEMES.items():
            self._theme_combo.addItem(f"{tokens.name} ({tokens.mode})", theme_id)
        idx = self._theme_combo.findData(self._base_config.appearance.active_theme_id)
        if idx >= 0:
            self._theme_combo.setCurrentIndex(idx)
        form.addRow("內建主題：", self._theme_combo)

        pack_row = QHBoxLayout()
        self._pack_edit = QLineEdit(self._base_config.appearance.external_theme_pack_path or "")
        self._pack_edit.setPlaceholderText("選填：指向含 theme.json 的本機 Theme Pack 目錄")
        pick_pack_btn = QPushButton("選擇資料夾…")
        pick_pack_btn.clicked.connect(self._pick_theme_pack)
        clear_pack_btn = QPushButton("清除")
        clear_pack_btn.clicked.connect(self._pack_edit.clear)
        pack_row.addWidget(self._pack_edit, 1)
        pack_row.addWidget(pick_pack_btn)
        pack_row.addWidget(clear_pack_btn)
        form.addRow("外部 Theme Pack：", pack_row)

        self._focus_refresh_check = QCheckBox("視窗重新聚焦時自動刷新目前專案（500ms 防抖）")
        self._focus_refresh_check.setChecked(self._base_config.appearance.refresh_on_focus)
        form.addRow("", self._focus_refresh_check)

        self._startup_sync_check = QCheckBox(
            "啟動時自動同步全部專案 Git 狀態（預設關閉，改由手動點擊 ↻ 同步或點選專案時更新）"
        )
        self._startup_sync_check.setChecked(self._base_config.appearance.sync_portfolio_on_startup)
        form.addRow("", self._startup_sync_check)

        self._close_to_tray_check = QCheckBox(
            "啟用系統匣常駐模式（關閉視窗時縮小至系統匣，可獨立作為 Application Dock 使用）"
        )
        self._close_to_tray_check.setChecked(self._base_config.appearance.close_to_tray)
        form.addRow("", self._close_to_tray_check)
        layout.addLayout(form)

        note = QFrame()
        note.setObjectName("settingsCard")
        note_layout = QVBoxLayout(note)
        note_layout.setContentsMargins(12, 10, 12, 10)
        lbl = QLabel(
            "Theme Pack 接縫已預留：未來外部主題管理器定案後，"
            "可透過本機 Theme Pack 目錄或 QLocalServer IPC（apply_theme）即時套用共用主題。"
        )
        lbl.setObjectName("mutedText")
        lbl.setWordWrap(True)
        note_layout.addWidget(lbl)
        layout.addWidget(note)
        layout.addStretch(1)
        return tab

    def _build_tools_tab(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(10)

        form = QFormLayout()
        self._default_term_combo = QComboBox()
        self._default_term_combo.addItem("Windows Terminal (wt)", TerminalProfile.WT.value)
        self._default_term_combo.addItem("CMD (cmd.exe)", TerminalProfile.CMD.value)
        self._default_term_combo.addItem("PowerShell (pwsh)", TerminalProfile.PWSH.value)
        idx = self._default_term_combo.findData(self._base_config.tools.default_terminal.value)
        if idx >= 0:
            self._default_term_combo.setCurrentIndex(idx)

        self._editor_edit = QLineEdit(_format_cmd(self._base_config.tools.editor_command))
        self._terminal_edit = QLineEdit(_format_cmd(self._base_config.tools.terminal_command))
        self._cmd_edit = QLineEdit(_format_cmd(self._base_config.tools.cmd_command))
        self._pwsh_edit = QLineEdit(_format_cmd(self._base_config.tools.pwsh_command))
        self._fallback_edit = QLineEdit(_format_cmd(self._base_config.tools.terminal_fallback))

        form.addRow("預設終端機 Profile：", self._default_term_combo)
        form.addRow("Editor 指令：", self._editor_edit)
        form.addRow("Windows Terminal (wt) 指令：", self._terminal_edit)
        form.addRow("CMD 指令：", self._cmd_edit)
        form.addRow("PowerShell (pwsh) 指令：", self._pwsh_edit)
        form.addRow("Terminal 備援指令：", self._fallback_edit)
        layout.addLayout(form)

        hint = QLabel(
            "使用 {path} 代表專案路徑、{name} 或 {title} 代表終端機標題"
            "（未指定時會自動套用專案名稱）；所有外部指令均採安全陣列參數啟動"
            "（不使用 shell=True）。"
        )
        hint.setObjectName("mutedText")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        layout.addStretch(1)
        return tab

    def _build_github_tab(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(10)

        snap = load_config()
        env_path = get_global_config_path()
        prefs_path = get_global_prefs_path()

        card = QFrame()
        card.setObjectName("settingsCard")
        card_layout = QFormLayout(card)
        card_layout.setContentsMargins(12, 12, 12, 12)
        card_layout.addRow("GITHUB_USERNAME：", QLabel(snap.username or "未設定"))
        card_layout.addRow("GITHUB_TOKEN：", QLabel(mask_secret(snap.token)))
        card_layout.addRow("全域認證檔 (.env)：", QLabel(str(env_path)))
        card_layout.addRow("個人初始化偏好 (config.toml)：", QLabel(str(prefs_path)))
        layout.addWidget(card)

        btn_row = QHBoxLayout()
        init_btn = QPushButton("建立預設 .env / config.toml 範本")
        init_btn.clicked.connect(self._create_templates)
        open_dir_btn = QPushButton("開啟 ~/.config/gitit 資料夾")
        open_dir_btn.clicked.connect(lambda: open_in_explorer(env_path.parent))
        btn_row.addWidget(init_btn)
        btn_row.addWidget(open_dir_btn)
        btn_row.addStretch(1)
        layout.addLayout(btn_row)
        layout.addStretch(1)
        return tab

    def _refresh_roots_list(self) -> None:
        self._roots_list.clear()
        for root in self._roots:
            depth_info = f", depth={root.max_depth}" if root.mode.value == "recursive" else ""
            item = QListWidgetItem(f"{root.path}   [{root.mode.value}{depth_info}]")
            self._roots_list.addItem(item)

    def _refresh_categories_list(self) -> None:
        self._cat_list.clear()
        for cat in self._categories:
            self._cat_list.addItem(cat.label)

    def _add_root(self) -> None:
        dlg = WorkspaceRootDialog(parent=self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self._roots.append(dlg.result_root())
            self._refresh_roots_list()

    def _edit_root(self) -> None:
        row = self._roots_list.currentRow()
        if row < 0 or row >= len(self._roots):
            return
        dlg = WorkspaceRootDialog(existing=self._roots[row], parent=self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self._roots[row] = dlg.result_root()
            self._refresh_roots_list()

    def _remove_root(self) -> None:
        row = self._roots_list.currentRow()
        if 0 <= row < len(self._roots):
            self._roots.pop(row)
            self._refresh_roots_list()

    def _add_category(self) -> None:
        label, ok = QInputDialog.getText(self, "新增分類", "輸入分類名稱：")
        clean = label.strip()
        if ok and clean and not any(c.label == clean for c in self._categories):
            self._categories.append(CategoryDef(id=clean, label=clean, order=len(self._categories)))
            self._refresh_categories_list()

    def rename_category(self, row: int, new_label: str) -> bool:
        """Rename a custom category and update project overrides referencing it."""
        clean = new_label.strip()
        if row < 0 or row >= len(self._categories) or not clean:
            return False
        old_label = self._categories[row].label
        if clean == old_label:
            return True
        if any(c.label == clean for idx, c in enumerate(self._categories) if idx != row):
            return False
        self._categories[row] = CategoryDef(id=clean, label=clean, order=row)
        for key, ov in list(self._overrides.items()):
            if ov.category == old_label:
                self._overrides[key] = replace(ov, category=clean)
        self._refresh_categories_list()
        self._cat_list.setCurrentRow(row)
        return True

    def _rename_category_prompt(self) -> None:
        row = self._cat_list.currentRow()
        if row < 0 or row >= len(self._categories):
            return
        current = self._categories[row].label
        new_name, ok = QInputDialog.getText(
            self,
            "重新命名分類",
            "輸入新的分類名稱：",
            text=current,
        )
        if ok and new_name.strip() and not self.rename_category(row, new_name):
            QMessageBox.warning(self, "無法重新命名", f"分類「{new_name.strip()}」已存在。")

    def _move_category(self, delta: int) -> None:
        row = self._cat_list.currentRow()
        target = row + delta
        if 0 <= row < len(self._categories) and 0 <= target < len(self._categories):
            self._categories[row], self._categories[target] = (
                self._categories[target],
                self._categories[row],
            )
            self._refresh_categories_list()
            self._cat_list.setCurrentRow(target)

    def _remove_category(self) -> None:
        row = self._cat_list.currentRow()
        if 0 <= row < len(self._categories):
            self._categories.pop(row)
            self._refresh_categories_list()

    def _add_manual_project(self) -> None:
        picked = QFileDialog.getExistingDirectory(
            self, "選擇要手動加入的專案資料夾", str(Path.home())
        )
        if picked and picked not in self._manual_projects:
            self._manual_projects.append(picked)
            QMessageBox.information(self, "已加入專案", f"已將 {picked} 加入手動專案清單。")

    def _restore_hidden(self) -> None:
        for key, ov in list(self._overrides.items()):
            if ov.hidden:
                self._overrides[key] = replace(ov, hidden=False)
        self._restore_hidden_btn.setText("還原全部隱藏專案 (0)")
        self._restore_hidden_btn.setEnabled(False)

    def _pick_theme_pack(self) -> None:
        picked = QFileDialog.getExistingDirectory(self, "選擇 Theme Pack 資料夾", str(Path.home()))
        if not picked:
            return
        tokens, err = load_theme_pack(Path(picked))
        if tokens is None:
            QMessageBox.warning(self, "無效的 Theme Pack", err or "無法載入該目錄的 theme.json。")
            return
        self._pack_edit.setText(picked)

    def _create_templates(self) -> None:
        env_path, env_created = write_env_template()
        prefs_path, prefs_created = write_prefs_template()
        msg = (
            f".env: {'已建立' if env_created else '已存在'} ({env_path})\n"
            f"config.toml: {'已建立' if prefs_created else '已存在'} ({prefs_path})"
        )
        QMessageBox.information(self, "設定範本", msg)

    def select_default_terminal(self, profile: TerminalProfile) -> bool:
        """Select the default terminal profile in the Tools tab dropdown."""
        idx = self._default_term_combo.findData(profile.value)
        if idx < 0:
            return False
        self._default_term_combo.setCurrentIndex(idx)
        return True

    def result_config(self) -> WorkspaceConfig:
        ordered_cats = tuple(
            CategoryDef(id=c.id, label=c.label, order=idx) for idx, c in enumerate(self._categories)
        )
        pack_raw = self._pack_edit.text().strip() or None
        raw_term = str(
            self._default_term_combo.currentData() or self._base_config.tools.default_terminal.value
        )
        try:
            default_terminal = TerminalProfile(raw_term)
        except ValueError:
            default_terminal = self._base_config.tools.default_terminal
        return WorkspaceConfig(
            roots=tuple(self._roots),
            categories=ordered_cats,
            manual_projects=tuple(self._manual_projects),
            project_overrides=self._overrides,
            tools=ToolsConfig(
                default_terminal=default_terminal,
                editor_command=_parse_cmd(
                    self._editor_edit.text(), self._base_config.tools.editor_command
                ),
                terminal_command=_parse_cmd(
                    self._terminal_edit.text(), self._base_config.tools.terminal_command
                ),
                terminal_fallback=_parse_cmd(
                    self._fallback_edit.text(), self._base_config.tools.terminal_fallback
                ),
                cmd_command=_parse_cmd(self._cmd_edit.text(), self._base_config.tools.cmd_command),
                pwsh_command=_parse_cmd(
                    self._pwsh_edit.text(), self._base_config.tools.pwsh_command
                ),
                pwsh_fallback=self._base_config.tools.pwsh_fallback,
            ),
            appearance=AppearanceConfig(
                active_theme_id=str(self._theme_combo.currentData() or "twilight-forge"),
                external_theme_pack_path=pack_raw,
                refresh_on_focus=self._focus_refresh_check.isChecked(),
                sync_portfolio_on_startup=self._startup_sync_check.isChecked(),
                close_to_tray=self._close_to_tray_check.isChecked(),
            ),
            ui_state=self._base_config.ui_state,
        )
