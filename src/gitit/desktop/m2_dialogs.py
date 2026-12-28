"""Milestone 2 dialogs: Project Init Wizard, GitHub Clone, and Global uv Tools Manager."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QStackedWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from gitit.config import ConfigSnapshot, InitPreferences, load_config, load_init_preferences
from gitit.desktop.workers import TaskRunner
from gitit.git_ops import GitClient
from gitit.github_api import FetchReposResult, GitHubClient, GitHubRepo
from gitit.project_init import (
    GIT_EXTRA_DIR_OPTIONS,
    PYTHON_EXTRA_DIR_OPTIONS,
    WEB_EXTRA_DIR_OPTIONS,
    GitInitOptions,
    ProjectScaffolder,
    PythonInitOptions,
    ReactInitOptions,
    ScaffoldResult,
    WebInitOptions,
    derive_package_name,
    validate_package_name,
    validate_project_name,
)
from gitit.routines_ops import DevPortEntry, list_dev_listening_ports, release_dev_port
from gitit.uv_ops import InstalledUvTool, UvClient, parse_uv_tool_list


@dataclass(frozen=True)
class InitProjectRequest:
    """Validated user request produced by ProjectInitWizardDialog."""

    stack: str  # "python" | "web" | "react" | "git"
    target_dir: Path
    options: PythonInitOptions | WebInitOptions | ReactInitOptions | GitInitOptions


class ProjectInitWizardDialog(QDialog):
    """Multi-type project scaffolding dialog pre-filled from `~/.config/gitit/config.toml`."""

    def __init__(
        self,
        *,
        default_parent_dir: Path | None = None,
        prefs: InitPreferences | None = None,
        scaffolder: ProjectScaffolder | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("建立全新專案 — Project Init Wizard")
        self.setMinimumWidth(580)

        resolved_prefs = prefs if prefs is not None else load_init_preferences()[0]
        self._prefs = resolved_prefs
        self._scaffolder = scaffolder if scaffolder is not None else ProjectScaffolder()
        self._runner = TaskRunner(self, max_threads=1)
        self._created_dir: Path | None = None
        self._manual_pkg_edit = False
        self._running = False

        layout = QVBoxLayout(self)
        layout.setSpacing(10)

        # Common fields
        common_form = QFormLayout()

        self.stack_combo = QComboBox()
        self.stack_combo.addItem("Python (uv)", "python")
        self.stack_combo.addItem("Zero-build Web (HTML/CSS/JS)", "web")
        self.stack_combo.addItem("React + Vite", "react")
        self.stack_combo.addItem("Blank Git Repository", "git")
        self.stack_combo.currentIndexChanged.connect(self._on_stack_changed)
        common_form.addRow("專案類型：", self.stack_combo)

        parent_row = QHBoxLayout()
        default_parent = (
            str(default_parent_dir)
            if default_parent_dir is not None and default_parent_dir.is_dir()
            else str(Path.home() / "projects")
        )
        self.parent_dir_edit = QLineEdit(default_parent)
        self.parent_dir_edit.textChanged.connect(self._validate_form)
        browse_btn = QPushButton("瀏覽…")
        browse_btn.clicked.connect(self._browse_parent)
        parent_row.addWidget(self.parent_dir_edit, 1)
        parent_row.addWidget(browse_btn)
        common_form.addRow("建立位置：", parent_row)

        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("例如 my-new-tool")
        self.name_edit.textChanged.connect(self._on_project_name_changed)
        common_form.addRow("專案名稱：", self.name_edit)
        layout.addLayout(common_form)

        # Stack-specific options card
        self._options_stack = QStackedWidget()
        self._options_stack.addWidget(self._build_python_options())
        self._options_stack.addWidget(self._build_web_options())
        self._options_stack.addWidget(self._build_react_options())
        self._options_stack.addWidget(self._build_git_options())
        layout.addWidget(self._options_stack)

        self.status_label = QLabel("")
        self.status_label.setObjectName("validationLabel")
        self.status_label.setProperty("status", "invalid")
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        self.create_btn = buttons.button(QDialogButtonBox.StandardButton.Ok)
        if self.create_btn is not None:
            self.create_btn.setText("Create Project")
            self.create_btn.setProperty("variant", "primary")
        self._cancel_btn = buttons.button(QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self._on_create_clicked)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self._validate_form()

    @property
    def created_dir(self) -> Path | None:
        return self._created_dir

    def _build_python_options(self) -> QWidget:
        card = QFrame()
        card.setObjectName("settingsCard")
        form = QFormLayout(card)
        form.setContentsMargins(12, 10, 12, 10)

        self.pkg_edit = QLineEdit()
        self.pkg_edit.setPlaceholderText("自動推導合法小寫 Python 套件名")
        self.pkg_edit.textEdited.connect(self._on_pkg_manually_edited)
        self.pkg_edit.textChanged.connect(self._validate_form)
        form.addRow("套件名稱：", self.pkg_edit)

        self.py_version_edit = QLineEdit(self._prefs.python_version)
        form.addRow("Python 版本：", self.py_version_edit)

        self.py_layout_combo = QComboBox()
        self.py_layout_combo.addItem("src/<pkg>/（移除根目錄 main.py）", "src")
        self.py_layout_combo.addItem("flat（保留根目錄 main.py）", "flat")
        idx = self.py_layout_combo.findData(self._prefs.python_layout)
        if idx >= 0:
            self.py_layout_combo.setCurrentIndex(idx)
        form.addRow("目錄結構：", self.py_layout_combo)

        self.cli_cmd_edit = QLineEdit()
        self.cli_cmd_edit.setPlaceholderText("選填：建立 [project.scripts] 指令名稱")
        form.addRow("CLI 指令（選填）：", self.cli_cmd_edit)

        self._py_dir_checks: dict[str, QCheckBox] = {}
        dir_row = QHBoxLayout()
        for folder, _desc in PYTHON_EXTRA_DIR_OPTIONS:
            cb = QCheckBox(folder)
            cb.setChecked(folder in self._prefs.python_extra_dirs)
            self._py_dir_checks[folder] = cb
            dir_row.addWidget(cb)
        dir_row.addStretch(1)
        form.addRow("額外資料夾：", dir_row)

        self.py_venv_check = QCheckBox("自動建立 .venv")
        self.py_venv_check.setChecked(self._prefs.python_create_venv)
        self.py_readme_check = QCheckBox("建立 README.md")
        self.py_readme_check.setChecked(self._prefs.python_create_readme)
        self.py_commit_check = QCheckBox("自動建立首次 Commit")
        self.py_commit_check.setChecked(self._prefs.python_initial_commit)
        flags_row = QHBoxLayout()
        flags_row.addWidget(self.py_venv_check)
        flags_row.addWidget(self.py_readme_check)
        flags_row.addWidget(self.py_commit_check)
        form.addRow("選項：", flags_row)
        return card

    def _build_web_options(self) -> QWidget:
        card = QFrame()
        card.setObjectName("settingsCard")
        form = QFormLayout(card)
        form.setContentsMargins(12, 10, 12, 10)

        self._web_dir_checks: dict[str, QCheckBox] = {}
        dir_row = QHBoxLayout()
        for folder, _desc in WEB_EXTRA_DIR_OPTIONS:
            cb = QCheckBox(folder)
            cb.setChecked(folder in self._prefs.web_extra_dirs)
            self._web_dir_checks[folder] = cb
            dir_row.addWidget(cb)
        dir_row.addStretch(1)
        form.addRow("額外資料夾：", dir_row)

        self.web_readme_check = QCheckBox("建立 README.md")
        self.web_readme_check.setChecked(self._prefs.web_create_readme)
        self.web_commit_check = QCheckBox("自動建立首次 Commit")
        self.web_commit_check.setChecked(self._prefs.web_initial_commit)
        row = QHBoxLayout()
        row.addWidget(self.web_readme_check)
        row.addWidget(self.web_commit_check)
        row.addStretch(1)
        form.addRow("選項：", row)
        return card

    def _build_react_options(self) -> QWidget:
        card = QFrame()
        card.setObjectName("settingsCard")
        form = QFormLayout(card)
        form.setContentsMargins(12, 10, 12, 10)

        self.react_ts_check = QCheckBox("使用 TypeScript (react-ts 範本)")
        self.react_ts_check.setChecked(self._prefs.react_typescript)
        self.react_commit_check = QCheckBox("自動建立首次 Commit")
        self.react_commit_check.setChecked(self._prefs.react_initial_commit)
        form.addRow("", self.react_ts_check)
        form.addRow("", self.react_commit_check)
        return card

    def _build_git_options(self) -> QWidget:
        card = QFrame()
        card.setObjectName("settingsCard")
        form = QFormLayout(card)
        form.setContentsMargins(12, 10, 12, 10)

        self._git_dir_checks: dict[str, QCheckBox] = {}
        dir_row = QHBoxLayout()
        for folder, _desc in GIT_EXTRA_DIR_OPTIONS:
            cb = QCheckBox(folder)
            cb.setChecked(folder in self._prefs.git_extra_dirs)
            self._git_dir_checks[folder] = cb
            dir_row.addWidget(cb)
        dir_row.addStretch(1)
        form.addRow("額外資料夾：", dir_row)

        self.git_readme_check = QCheckBox("建立 README.md")
        self.git_readme_check.setChecked(self._prefs.git_create_readme)
        self.git_commit_check = QCheckBox("自動建立首次 Commit")
        self.git_commit_check.setChecked(self._prefs.git_initial_commit)
        row = QHBoxLayout()
        row.addWidget(self.git_readme_check)
        row.addWidget(self.git_commit_check)
        row.addStretch(1)
        form.addRow("選項：", row)
        return card

    def _browse_parent(self) -> None:
        start = self.parent_dir_edit.text().strip() or str(Path.home())
        picked = QFileDialog.getExistingDirectory(self, "選擇新專案要建立在哪個資料夾下", start)
        if picked:
            self.parent_dir_edit.setText(picked)

    def _on_stack_changed(self, index: int) -> None:
        self._options_stack.setCurrentIndex(max(0, index))
        self._validate_form()

    def _on_project_name_changed(self, text: str) -> None:
        if not self._manual_pkg_edit:
            derived = derive_package_name(text) if text.strip() else ""
            self.pkg_edit.blockSignals(True)
            self.pkg_edit.setText(derived)
            self.pkg_edit.blockSignals(False)
        self._validate_form()

    def _on_pkg_manually_edited(self, _text: str) -> None:
        self._manual_pkg_edit = True

    def build_request(self) -> tuple[InitProjectRequest | None, str | None]:
        """Validate current form inputs and return `(request, error_message)`."""
        parent_raw = self.parent_dir_edit.text().strip()
        if not parent_raw:
            return None, "請選擇或輸入建立位置資料夾。"
        parent_dir = Path(parent_raw).expanduser()
        if not parent_dir.is_dir():
            return None, f"建立位置不存在：{parent_dir}"

        proj_name = self.name_edit.text().strip()
        name_err = validate_project_name(proj_name)
        if name_err is not None:
            return None, name_err

        target_dir = parent_dir / proj_name
        if target_dir.exists():
            return None, f"目標資料夾已存在：{target_dir}"

        stack = str(self.stack_combo.currentData() or "python")
        if stack == "python":
            pkg = self.pkg_edit.text().strip()
            pkg_err = validate_package_name(pkg)
            if pkg_err is not None:
                return None, f"Python 套件名稱錯誤：{pkg_err}"
            extras = tuple(k for k, cb in self._py_dir_checks.items() if cb.isChecked())
            cli_cmd = self.cli_cmd_edit.text().strip() or None
            opts: PythonInitOptions | WebInitOptions | ReactInitOptions | GitInitOptions = (
                PythonInitOptions(
                    project_name=proj_name,
                    package_name=pkg,
                    python_version=self.py_version_edit.text().strip() or "3.13",
                    layout=str(self.py_layout_combo.currentData() or "src"),
                    cli_command=cli_cmd,
                    extra_dirs=extras,
                    create_readme=self.py_readme_check.isChecked(),
                    create_venv=self.py_venv_check.isChecked(),
                    initial_commit=self.py_commit_check.isChecked(),
                )
            )
        elif stack == "web":
            extras = tuple(k for k, cb in self._web_dir_checks.items() if cb.isChecked())
            opts = WebInitOptions(
                project_name=proj_name,
                extra_dirs=extras,
                create_readme=self.web_readme_check.isChecked(),
                initial_commit=self.web_commit_check.isChecked(),
            )
        elif stack == "react":
            opts = ReactInitOptions(
                project_name=proj_name,
                typescript=self.react_ts_check.isChecked(),
                initial_commit=self.react_commit_check.isChecked(),
            )
        else:
            extras = tuple(k for k, cb in self._git_dir_checks.items() if cb.isChecked())
            opts = GitInitOptions(
                project_name=proj_name,
                extra_dirs=extras,
                create_readme=self.git_readme_check.isChecked(),
                initial_commit=self.git_commit_check.isChecked(),
            )

        return InitProjectRequest(stack=stack, target_dir=target_dir, options=opts), None

    def _validate_form(self) -> None:
        if self._running:
            return
        req, err = self.build_request()
        if err is not None:
            self.status_label.setText(err)
            self.status_label.setProperty("status", "invalid")
        else:
            assert req is not None
            self.status_label.setText(f"✓ 將建立於：{req.target_dir}")
            self.status_label.setProperty("status", "valid")
        self.status_label.style().unpolish(self.status_label)
        self.status_label.style().polish(self.status_label)
        if self.create_btn is not None:
            self.create_btn.setEnabled(req is not None)

    def _on_create_clicked(self) -> None:
        req, err = self.build_request()
        if req is None or err is not None:
            self._validate_form()
            return
        self._running = True
        if self.create_btn is not None:
            self.create_btn.setEnabled(False)
            self.create_btn.setText("建立中…")
        if self._cancel_btn is not None:
            self._cancel_btn.setEnabled(False)
        self.status_label.setText("正在初始化專案結構，請稍候…")

        def _worker() -> ScaffoldResult:
            if req.stack == "python" and isinstance(req.options, PythonInitOptions):
                return self._scaffolder.scaffold_python(req.target_dir, req.options)
            if req.stack == "web" and isinstance(req.options, WebInitOptions):
                return self._scaffolder.scaffold_web(req.target_dir, req.options)
            if req.stack == "react" and isinstance(req.options, ReactInitOptions):
                return self._scaffolder.scaffold_react(req.target_dir, req.options)
            assert isinstance(req.options, GitInitOptions)
            return self._scaffolder.scaffold_git(req.target_dir, req.options)

        def _on_ok(res: ScaffoldResult) -> None:
            self._running = False
            self._created_dir = res.target_dir
            self.accept()

        def _on_err(exc: Exception) -> None:
            self._running = False
            if self.create_btn is not None:
                self.create_btn.setEnabled(True)
                self.create_btn.setText("Create Project")
            if self._cancel_btn is not None:
                self._cancel_btn.setEnabled(True)
            self.status_label.setText(f"建立專案失敗：{exc}")
            self.status_label.setProperty("status", "invalid")
            self.status_label.style().unpolish(self.status_label)
            self.status_label.style().polish(self.status_label)

        self._runner.submit(_worker, on_success=_on_ok, on_error=_on_err)

    def done(self, result: int) -> None:  # noqa: N802
        self._runner.shutdown(timeout_ms=0)
        super().done(result)


class GitHubCloneDialog(QDialog):
    """Browse GitHub repositories or paste a clone URL and clone into a chosen folder."""

    def __init__(
        self,
        *,
        default_parent_dir: Path | None = None,
        github_client: Any | None = None,
        git_factory: Callable[[Path], GitClient] = GitClient,
        config_loader: Callable[..., ConfigSnapshot] = load_config,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Clone GitHub 專案")
        self.setMinimumSize(620, 460)

        self._github = github_client if github_client is not None else GitHubClient()
        self._git_factory = git_factory
        self._config_loader = config_loader
        self._runner = TaskRunner(self, max_threads=1)
        self._repos: list[GitHubRepo] = []
        self._cloned_dir: Path | None = None
        self._busy = False

        layout = QVBoxLayout(self)
        layout.setSpacing(10)

        # Fetch + Filter Row
        top_row = QHBoxLayout()
        self.filter_input = QLineEdit()
        self.filter_input.setPlaceholderText("篩選倉庫名稱，或直接貼上 https://github.com/...git")
        self.filter_input.textChanged.connect(self._on_filter_changed)
        self.fetch_btn = QPushButton("↻ 載入我的倉庫")
        self.fetch_btn.clicked.connect(self.fetch_repos)
        top_row.addWidget(self.filter_input, 1)
        top_row.addWidget(self.fetch_btn)
        layout.addLayout(top_row)

        self.repo_list = QListWidget()
        self.repo_list.currentItemChanged.connect(self._on_repo_selected)
        layout.addWidget(self.repo_list, 1)

        # Target folder form
        form = QFormLayout()
        parent_row = QHBoxLayout()
        default_parent = (
            str(default_parent_dir)
            if default_parent_dir is not None and default_parent_dir.is_dir()
            else str(Path.home() / "projects")
        )
        self.parent_dir_edit = QLineEdit(default_parent)
        self.parent_dir_edit.textChanged.connect(self._sync_clone_state)
        browse_btn = QPushButton("瀏覽…")
        browse_btn.clicked.connect(self._browse_parent)
        parent_row.addWidget(self.parent_dir_edit, 1)
        parent_row.addWidget(browse_btn)
        form.addRow("Clone 目標母目錄：", parent_row)

        self.url_edit = QLineEdit()
        self.url_edit.setPlaceholderText("https://github.com/<owner>/<repo>.git")
        self.url_edit.textChanged.connect(self._sync_clone_state)
        form.addRow("Clone URL：", self.url_edit)
        layout.addLayout(form)

        self.status_label = QLabel("點擊「載入我的倉庫」或直接貼上 GitHub Clone URL。")
        self.status_label.setObjectName("mutedText")
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        self.clone_btn = buttons.button(QDialogButtonBox.StandardButton.Ok)
        if self.clone_btn is not None:
            self.clone_btn.setText("Clone Repo")
            self.clone_btn.setProperty("variant", "primary")
        self._cancel_btn = buttons.button(QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self._on_clone_clicked)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self._sync_clone_state()
        self.fetch_repos()

    @property
    def cloned_dir(self) -> Path | None:
        return self._cloned_dir

    def fetch_repos(self) -> None:
        if self._busy:
            return
        snap = self._config_loader()
        if not snap.username and not snap.token:
            self.status_label.setText(
                "尚未設定 GITHUB_USERNAME / GITHUB_TOKEN，可直接貼上公開倉庫 URL 進行 Clone。"
            )
            return
        self.fetch_btn.setEnabled(False)
        self.status_label.setText("正在向 GitHub 取得倉庫清單…")

        def _worker() -> FetchReposResult:
            return self._github.fetch_repos(username=snap.username, token=snap.token)

        def _on_ok(res: FetchReposResult) -> None:
            self.fetch_btn.setEnabled(True)
            self._repos = list(res.repos)
            self._rebuild_repo_list()
            if res.error:
                self.status_label.setText(res.error)
            elif res.token_invalid_downgraded:
                self.status_label.setText(
                    f"Token 無效已自動改用公開模式，載入 {len(self._repos)} 個公開倉庫。"
                )
            else:
                self.status_label.setText(f"已載入 {len(self._repos)} 個 GitHub 倉庫。")

        def _on_err(exc: Exception) -> None:
            self.fetch_btn.setEnabled(True)
            self.status_label.setText(f"取得倉庫清單失敗：{exc}")

        self._runner.submit(_worker, on_success=_on_ok, on_error=_on_err)

    def _rebuild_repo_list(self) -> None:
        query = self.filter_input.text().strip().casefold()
        self.repo_list.clear()
        for repo in self._repos:
            if (
                query
                and query not in repo.name.casefold()
                and query not in repo.description.lower()
            ):
                continue
            vis = "Private" if repo.private else "Public"
            desc = f" — {repo.description}" if repo.description else ""
            item = QListWidgetItem(f"{repo.name}  [{vis}]{desc}")
            item.setData(Qt.ItemDataRole.UserRole, repo)
            self.repo_list.addItem(item)

    def _on_filter_changed(self, text: str) -> None:
        stripped = text.strip()
        if stripped.startswith(("https://", "http://", "git@")):
            self.url_edit.setText(stripped)
        self._rebuild_repo_list()

    def _on_repo_selected(
        self,
        current: QListWidgetItem | None,
        _previous: QListWidgetItem | None,
    ) -> None:
        if current is None:
            return
        repo = current.data(Qt.ItemDataRole.UserRole)
        if isinstance(repo, GitHubRepo):
            self.url_edit.setText(repo.clone_url)

    def _browse_parent(self) -> None:
        start = self.parent_dir_edit.text().strip() or str(Path.home())
        picked = QFileDialog.getExistingDirectory(self, "選擇 Clone 目標母目錄", start)
        if picked:
            self.parent_dir_edit.setText(picked)

    def _derive_target_dir(self) -> Path | None:
        parent_raw = self.parent_dir_edit.text().strip()
        url = self.url_edit.text().strip()
        if not parent_raw or not url:
            return None
        tail = url.rstrip("/").split("/")[-1].split(":")[-1]
        repo_name = tail[:-4] if tail.endswith(".git") else tail
        if not repo_name:
            return None
        return Path(parent_raw).expanduser() / repo_name

    def _sync_clone_state(self) -> None:
        target = self._derive_target_dir()
        parent_dir = Path(self.parent_dir_edit.text().strip()).expanduser()
        can_clone = bool(
            not self._busy and target is not None and parent_dir.is_dir() and not target.exists()
        )
        if target is not None and target.exists():
            self.status_label.setText(f"目標資料夾已存在：{target}")
        if self.clone_btn is not None:
            self.clone_btn.setEnabled(can_clone)

    def _on_clone_clicked(self) -> None:
        target = self._derive_target_dir()
        url = self.url_edit.text().strip()
        if target is None or not url or self._busy:
            return
        self._busy = True
        if self.clone_btn is not None:
            self.clone_btn.setEnabled(False)
            self.clone_btn.setText("Cloning…")
        if self._cancel_btn is not None:
            self._cancel_btn.setEnabled(False)
        self.status_label.setText(f"正在 Clone 至 {target}…")

        def _worker() -> Path:
            self._git_factory(target.parent).clone(url, target)
            return target

        def _on_ok(path: Path) -> None:
            self._busy = False
            self._cloned_dir = path
            self.accept()

        def _on_err(exc: Exception) -> None:
            self._busy = False
            if self.clone_btn is not None:
                self.clone_btn.setEnabled(True)
                self.clone_btn.setText("Clone Repo")
            if self._cancel_btn is not None:
                self._cancel_btn.setEnabled(True)
            self.status_label.setText(f"Clone 失敗：{exc}")

        self._runner.submit(_worker, on_success=_on_ok, on_error=_on_err)

    def done(self, result: int) -> None:  # noqa: N802
        self._runner.shutdown(timeout_ms=0)
        super().done(result)


class GlobalUvToolsDialog(QDialog):
    """Inspect, upgrade, and uninstall globally installed `uv tool` packages."""

    def __init__(
        self,
        *,
        uv_client: UvClient | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Global uv Tools Manager")
        self.setMinimumSize(600, 440)

        self._uv = uv_client if uv_client is not None else UvClient()
        self._runner = TaskRunner(self, max_threads=1)
        self._tools: list[InstalledUvTool] = []
        self._busy = False

        layout = QVBoxLayout(self)
        layout.setSpacing(10)

        header = QHBoxLayout()
        title = QLabel("已安裝的全域 Python 工具（uv tool list）")
        title.setObjectName("sectionHeading")
        self.refresh_btn = QPushButton("↻ Refresh")
        self.refresh_btn.clicked.connect(self.refresh_tools)
        self.upgrade_all_btn = QPushButton("↑ Upgrade All")
        self.upgrade_all_btn.clicked.connect(self._on_upgrade_all)
        header.addWidget(title)
        header.addStretch(1)
        header.addWidget(self.refresh_btn)
        header.addWidget(self.upgrade_all_btn)
        layout.addLayout(header)

        self.tools_list = QListWidget()
        self.tools_list.currentItemChanged.connect(lambda _c, _p: self._sync_buttons())
        layout.addWidget(self.tools_list, 1)

        action_row = QHBoxLayout()
        self.upgrade_btn = QPushButton("↑ Upgrade Selected")
        self.upgrade_btn.clicked.connect(self._on_upgrade_selected)
        self.uninstall_btn = QPushButton("Uninstall Selected")
        self.uninstall_btn.setProperty("variant", "danger")
        self.uninstall_btn.clicked.connect(self._on_uninstall_selected)
        close_btn = QPushButton("關閉")
        close_btn.clicked.connect(self.accept)
        action_row.addWidget(self.upgrade_btn)
        action_row.addWidget(self.uninstall_btn)
        action_row.addStretch(1)
        action_row.addWidget(close_btn)
        layout.addLayout(action_row)

        self.status_label = QLabel("")
        self.status_label.setObjectName("mutedText")
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)

        self.refresh_tools()

    @property
    def tools(self) -> tuple[InstalledUvTool, ...]:
        return tuple(self._tools)

    def refresh_tools(self) -> None:
        if self._busy:
            return
        self._set_busy(True, "正在讀取全域 uv 工具清單…")

        def _worker() -> list[InstalledUvTool]:
            return parse_uv_tool_list(self._uv.tool_list())

        def _on_ok(items: list[InstalledUvTool]) -> None:
            self._tools = items
            self.tools_list.clear()
            for tool in items:
                exes = ", ".join(tool.executables) if tool.executables else "(no executables)"
                row = QListWidgetItem(f"{tool.name} {tool.version}\n    executables: {exes}")
                row.setData(Qt.ItemDataRole.UserRole, tool)
                self.tools_list.addItem(row)
            self._set_busy(False, f"共偵測到 {len(items)} 個已安裝的全域 uv 工具。")

        def _on_err(exc: Exception) -> None:
            self._set_busy(False, f"讀取失敗：{exc}")

        self._runner.submit(_worker, on_success=_on_ok, on_error=_on_err)

    def _selected_tool(self) -> InstalledUvTool | None:
        item = self.tools_list.currentItem()
        if item is None:
            return None
        tool = item.data(Qt.ItemDataRole.UserRole)
        return tool if isinstance(tool, InstalledUvTool) else None

    def _set_busy(self, busy: bool, message: str) -> None:
        self._busy = busy
        self.status_label.setText(message)
        self._sync_buttons()

    def _sync_buttons(self) -> None:
        has_sel = self._selected_tool() is not None
        self.refresh_btn.setEnabled(not self._busy)
        self.upgrade_all_btn.setEnabled(not self._busy and len(self._tools) > 0)
        self.upgrade_btn.setEnabled(not self._busy and has_sel)
        self.uninstall_btn.setEnabled(not self._busy and has_sel)

    def _on_upgrade_selected(self) -> None:
        tool = self._selected_tool()
        if tool is None or self._busy:
            return
        self._run_mutation(f"uv tool upgrade {tool.name}", lambda: self._uv.tool_upgrade(tool.name))

    def _on_upgrade_all(self) -> None:
        if self._busy:
            return
        self._run_mutation("uv tool upgrade --all", self._uv.tool_upgrade_all)

    def _on_uninstall_selected(self) -> None:
        tool = self._selected_tool()
        if tool is None or self._busy:
            return
        answer = QMessageBox.question(
            self,
            "確認移除全域工具",
            f"確定要移除全域 uv 工具「{tool.name}」嗎？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        self._run_mutation(
            f"uv tool uninstall {tool.name}",
            lambda: self._uv.tool_uninstall(tool.name),
        )

    def _run_mutation(self, label: str, fn: Callable[[], str]) -> None:
        self._set_busy(True, f"正在執行 {label}…")

        def _on_ok(_out: str) -> None:
            self._busy = False
            self.refresh_tools()

        def _on_err(exc: Exception) -> None:
            self._set_busy(False, f"{label} 失敗：{exc}")

        self._runner.submit(fn, on_success=_on_ok, on_error=_on_err)

    def done(self, result: int) -> None:  # noqa: N802
        self._runner.shutdown(timeout_ms=0)
        super().done(result)


class DevPortsDialog(QDialog):
    """Inspect, open, and safely release listening local developer server ports."""

    def __init__(
        self,
        *,
        port_lister: Callable[[], list[DevPortEntry]] | None = None,
        port_releaser: Callable[[int], tuple[bool, str]] | None = None,
        url_opener: Callable[[str], Any] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Dev Ports — 本機開發伺服器管理")
        self.setMinimumSize(700, 420)

        self._port_lister = port_lister if port_lister is not None else list_dev_listening_ports
        self._port_releaser = port_releaser if port_releaser is not None else release_dev_port
        self._url_opener = (
            url_opener
            if url_opener is not None
            else (lambda url: QDesktopServices.openUrl(QUrl(url)))
        )
        self._runner = TaskRunner(self, max_threads=1)
        self._entries: list[DevPortEntry] = []
        self._busy = False

        layout = QVBoxLayout(self)
        layout.setSpacing(10)

        header = QHBoxLayout()
        title = QLabel("偵測到的本機開發伺服器 Port（已排除系統服務與 gitit 自身）")
        title.setObjectName("sectionHeading")
        self.refresh_btn = QPushButton("↻ 重新掃描")
        self.refresh_btn.clicked.connect(self.refresh_ports)
        self.release_all_btn = QPushButton("⏹ 全部釋放")
        self.release_all_btn.setProperty("variant", "danger")
        self.release_all_btn.clicked.connect(self._on_release_all)
        header.addWidget(title)
        header.addStretch(1)
        header.addWidget(self.refresh_btn)
        header.addWidget(self.release_all_btn)
        layout.addLayout(header)

        self.ports_tree = QTreeWidget()
        self.ports_tree.setHeaderLabels(["Port", "程序", "PID", "位址", "命令列"])
        self.ports_tree.setRootIsDecorated(False)
        self.ports_tree.setAlternatingRowColors(True)
        self.ports_tree.setUniformRowHeights(True)
        hdr = self.ports_tree.header()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        self.ports_tree.currentItemChanged.connect(lambda _c, _p: self._sync_buttons())
        self.ports_tree.itemDoubleClicked.connect(lambda _item, _col: self._on_open_selected())
        layout.addWidget(self.ports_tree, 1)

        action_row = QHBoxLayout()
        self.open_url_btn = QPushButton("🌐 開啟瀏覽器")
        self.open_url_btn.setProperty("variant", "accentSoft")
        self.open_url_btn.clicked.connect(self._on_open_selected)
        self.release_btn = QPushButton("⏹ 釋放選取 Port")
        self.release_btn.setProperty("variant", "danger")
        self.release_btn.clicked.connect(self._on_release_selected)
        close_btn = QPushButton("關閉")
        close_btn.clicked.connect(self.accept)
        action_row.addWidget(self.open_url_btn)
        action_row.addWidget(self.release_btn)
        action_row.addStretch(1)
        action_row.addWidget(close_btn)
        layout.addLayout(action_row)

        self.status_label = QLabel("")
        self.status_label.setObjectName("mutedText")
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)

        self.refresh_ports()

    @property
    def entries(self) -> tuple[DevPortEntry, ...]:
        return tuple(self._entries)

    def refresh_ports(self) -> None:
        if self._busy:
            return
        self._set_busy(True, "正在掃描本機開發伺服器 Port…")

        def _on_ok(items: list[DevPortEntry]) -> None:
            self._entries = list(items)
            self.ports_tree.clear()
            for entry in self._entries:
                cmd_text = entry.command_line or "(無法讀取命令列)"
                row = QTreeWidgetItem(
                    [
                        str(entry.port),
                        entry.process_name,
                        str(entry.pid),
                        entry.address,
                        cmd_text,
                    ]
                )
                row.setData(0, Qt.ItemDataRole.UserRole, entry)
                row.setToolTip(4, cmd_text)
                self.ports_tree.addTopLevelItem(row)
            if self._entries:
                self.ports_tree.setCurrentItem(self.ports_tree.topLevelItem(0))
                self._set_busy(False, f"共偵測到 {len(self._entries)} 個開發伺服器監聽 Port。")
            else:
                self._set_busy(False, "目前沒有偵測到殘留的本機開發伺服器 Port。")

        def _on_err(exc: Exception) -> None:
            self._set_busy(False, f"掃描失敗：{exc}")

        self._runner.submit(self._port_lister, on_success=_on_ok, on_error=_on_err)

    def _selected_entry(self) -> DevPortEntry | None:
        item = self.ports_tree.currentItem()
        if item is None:
            return None
        entry = item.data(0, Qt.ItemDataRole.UserRole)
        return entry if isinstance(entry, DevPortEntry) else None

    def _set_busy(self, busy: bool, message: str) -> None:
        self._busy = busy
        self.status_label.setText(message)
        self._sync_buttons()

    def _sync_buttons(self) -> None:
        has_sel = self._selected_entry() is not None
        self.refresh_btn.setEnabled(not self._busy)
        self.release_all_btn.setEnabled(not self._busy and len(self._entries) > 0)
        self.open_url_btn.setEnabled(not self._busy and has_sel)
        self.release_btn.setEnabled(not self._busy and has_sel)

    def _on_open_selected(self) -> None:
        entry = self._selected_entry()
        if entry is not None:
            self._url_opener(entry.url)

    def _on_release_selected(self) -> None:
        entry = self._selected_entry()
        if entry is None or self._busy:
            return
        self._set_busy(True, f"正在釋放 Port {entry.port}（PID {entry.pid}）…")

        def _on_ok(result: tuple[bool, str]) -> None:
            ok, msg = result
            self._busy = False
            self.status_label.setText(msg)
            if ok:
                self.refresh_ports()
            else:
                self._sync_buttons()

        def _on_err(exc: Exception) -> None:
            self._set_busy(False, f"釋放失敗：{exc}")

        self._runner.submit(
            lambda: self._port_releaser(entry.pid),
            on_success=_on_ok,
            on_error=_on_err,
        )

    def _on_release_all(self) -> None:
        if self._busy or not self._entries:
            return
        unique_pids = list(dict.fromkeys(entry.pid for entry in self._entries))
        answer = QMessageBox.question(
            self,
            "確認全部釋放",
            f"確定要中止目前列出的 {len(unique_pids)} 個開發伺服器行程樹"
            f"（共 {len(self._entries)} 個 Port）嗎？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        self._set_busy(True, f"正在釋放 {len(unique_pids)} 個開發伺服器行程樹…")

        def _worker() -> tuple[int, int]:
            ok_count = 0
            fail_count = 0
            for pid in unique_pids:
                ok, _msg = self._port_releaser(pid)
                if ok:
                    ok_count += 1
                else:
                    fail_count += 1
            return ok_count, fail_count

        def _on_ok(counts: tuple[int, int]) -> None:
            ok_count, fail_count = counts
            self._busy = False
            self.status_label.setText(
                f"已釋放 {ok_count} 個行程樹" + (f"，{fail_count} 個失敗。" if fail_count else "。")
            )
            self.refresh_ports()

        def _on_err(exc: Exception) -> None:
            self._set_busy(False, f"全部釋放失敗：{exc}")

        self._runner.submit(_worker, on_success=_on_ok, on_error=_on_err)

    def done(self, result: int) -> None:  # noqa: N802
        self._runner.shutdown(timeout_ms=0)
        super().done(result)
