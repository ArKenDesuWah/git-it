"""Focused modal dialogs for GitHub Publish and Workspace Root editing."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from gitit.workspace import (
    DEFAULT_CATEGORY,
    DEFAULT_EXCLUDE_PATTERNS,
    DEFAULT_PROJECT_MARKERS,
    RootScanMode,
    WorkspaceRoot,
)


@dataclass(frozen=True)
class PublishOptions:
    """User-confirmed GitHub Publish settings."""

    repo_name: str
    private: bool
    description: str
    default_branch: str = "main"


class PublishRepoDialog(QDialog):
    """Collects GitHub repository details before publishing a local repo."""

    def __init__(
        self,
        default_name: str,
        default_branch: str = "main",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Publish to GitHub")
        self.setMinimumWidth(440)

        layout = QVBoxLayout(self)
        form = QFormLayout()

        self._name_edit = QLineEdit(default_name)
        self._desc_edit = QLineEdit("Initialized by gitit")
        self._branch_edit = QLineEdit(default_branch or "main")
        self._private_check = QCheckBox("建立為私有倉庫 (Private)")
        self._private_check.setChecked(True)

        form.addRow("倉庫名稱：", self._name_edit)
        form.addRow("描述：", self._desc_edit)
        form.addRow("遠端主分支：", self._branch_edit)
        form.addRow("", self._private_check)
        layout.addLayout(form)

        self._error_label = QLabel("")
        self._error_label.setObjectName("validationLabel")
        self._error_label.setProperty("status", "invalid")
        layout.addWidget(self._error_label)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        ok_btn = buttons.button(QDialogButtonBox.StandardButton.Ok)
        if ok_btn is not None:
            ok_btn.setText("Publish")
            ok_btn.setProperty("variant", "primary")
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _on_accept(self) -> None:
        if not self._name_edit.text().strip():
            self._error_label.setText("倉庫名稱不可為空白。")
            return
        if not self._branch_edit.text().strip():
            self._error_label.setText("遠端主分支名稱不可為空白。")
            return
        self.accept()

    def result_options(self) -> PublishOptions:
        return PublishOptions(
            repo_name=self._name_edit.text().strip(),
            private=self._private_check.isChecked(),
            description=self._desc_edit.text().strip() or "Initialized by gitit",
            default_branch=self._branch_edit.text().strip() or "main",
        )


class WorkspaceRootDialog(QDialog):
    """Add or edit a workspace root directory and its folder scan structure."""

    def __init__(
        self,
        existing: WorkspaceRoot | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("編輯工作區根目錄" if existing else "新增工作區根目錄")
        self.setMinimumWidth(520)
        self._existing_id = existing.id if existing else f"root-{uuid.uuid4().hex[:8]}"

        layout = QVBoxLayout(self)
        form = QFormLayout()

        path_row = QHBoxLayout()
        self._path_edit = QLineEdit(existing.path if existing else "")
        browse_btn = QPushButton("瀏覽…")
        browse_btn.clicked.connect(self._browse_folder)
        path_row.addWidget(self._path_edit)
        path_row.addWidget(browse_btn)
        form.addRow("資料夾路徑：", path_row)

        self.mode_combo = QComboBox()
        self.mode_combo.addItem(
            "categorized（兩層：<root>/<category>/<project>）",
            RootScanMode.CATEGORIZED.value,
        )
        self.mode_combo.addItem("flat（單層：<root>/<project>）", RootScanMode.FLAT.value)
        self.mode_combo.addItem(
            "recursive（遞迴掃描，遇專案特徵即停）",
            RootScanMode.RECURSIVE.value,
        )
        if existing:
            idx = self.mode_combo.findData(existing.mode.value)
            if idx >= 0:
                self.mode_combo.setCurrentIndex(idx)
        self.mode_combo.currentIndexChanged.connect(self._sync_mode_fields)
        form.addRow("資料夾結構模式：", self.mode_combo)

        self.depth_spin = QSpinBox()
        self.depth_spin.setRange(1, 6)
        self.depth_spin.setValue(existing.max_depth if existing else 2)
        form.addRow("最大掃描深度：", self.depth_spin)

        self._default_cat_edit = QLineEdit(
            existing.default_category if existing else DEFAULT_CATEGORY
        )
        form.addRow("預設分類名稱：", self._default_cat_edit)

        excludes_text = ", ".join(
            existing.exclude_patterns if existing else DEFAULT_EXCLUDE_PATTERNS
        )
        self._excludes_edit = QLineEdit(excludes_text)
        form.addRow("排除規則（逗號分隔）：", self._excludes_edit)

        markers_text = ", ".join(existing.project_markers if existing else DEFAULT_PROJECT_MARKERS)
        self._markers_edit = QLineEdit(markers_text)
        form.addRow("專案特徵檔（逗號分隔）：", self._markers_edit)

        layout.addLayout(form)

        self._error_label = QLabel("")
        self._error_label.setObjectName("validationLabel")
        self._error_label.setProperty("status", "invalid")
        layout.addWidget(self._error_label)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        ok_btn = buttons.button(QDialogButtonBox.StandardButton.Ok)
        if ok_btn is not None:
            ok_btn.setProperty("variant", "primary")
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self._sync_mode_fields()

    def _browse_folder(self) -> None:
        start = self._path_edit.text().strip() or str(Path.home())
        picked = QFileDialog.getExistingDirectory(self, "選擇專案根目錄", start)
        if picked:
            self._path_edit.setText(picked)

    def _sync_mode_fields(self) -> None:
        raw_mode = str(self.mode_combo.currentData() or "")
        self.depth_spin.setEnabled(raw_mode == RootScanMode.RECURSIVE.value)

    def _on_accept(self) -> None:
        if not self._path_edit.text().strip():
            self._error_label.setText("請選擇或輸入有效的資料夾路徑。")
            return
        self.accept()

    def result_root(self) -> WorkspaceRoot:
        excludes = tuple(
            item.strip() for item in self._excludes_edit.text().split(",") if item.strip()
        )
        markers = tuple(
            item.strip() for item in self._markers_edit.text().split(",") if item.strip()
        )
        raw_mode = str(self.mode_combo.currentData() or RootScanMode.CATEGORIZED.value)
        try:
            mode = RootScanMode(raw_mode)
        except ValueError:
            mode = RootScanMode.CATEGORIZED
        return WorkspaceRoot(
            id=self._existing_id,
            path=self._path_edit.text().strip(),
            mode=mode,
            max_depth=int(self.depth_spin.value()),
            default_category=self._default_cat_edit.text().strip() or DEFAULT_CATEGORY,
            exclude_patterns=excludes,
            project_markers=markers or DEFAULT_PROJECT_MARKERS,
        )
