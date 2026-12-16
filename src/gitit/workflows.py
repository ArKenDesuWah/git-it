"""High-level interactive workflows orchestrated by gitit."""

from __future__ import annotations

from pathlib import Path
from typing import Protocol

from gitit.commit_rules import (
    COMMIT_TYPES,
    FIRST_COMMIT_DEFAULTS,
    format_commit_message,
    validate_description,
    validate_scope,
)
from gitit.config import (
    ConfigSnapshot,
    InitPreferences,
    load_init_preferences,
    mask_secret,
    write_env_template,
    write_prefs_template,
)
from gitit.git_ops import ChangedFile, CommitDetail, CommitEntry, GitClient, GitCommandError
from gitit.github_api import CreateRepoResult, FetchReposResult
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
from gitit.projects_cli import run_projects_workflow
from gitit.ui import Choice, Prompter, format_changed_file_label
from gitit.uv_ops import UvClient, UvProjectInfo, inspect_uv_project


class GitHubService(Protocol):
    """Minimal GitHub client interface consumed by workflows."""

    def fetch_repos(self, *, username: str | None, token: str | None) -> FetchReposResult: ...

    def create_repo(
        self,
        name: str,
        *,
        token: str,
        private: bool = True,
        description: str = "Initialized by gitit",
    ) -> CreateRepoResult: ...


def _notify_legacy_env_if_needed(ui: Prompter, config: ConfigSnapshot) -> None:
    if config.legacy_env_path is not None:
        ui.warning(
            f"💡 偵測到舊版設定檔 '{config.legacy_env_path}'，"
            f"建議遷移至標準路徑 '{config.global_config_path}'。"
        )


def _offer_env_template_creation(ui: Prompter, config: ConfigSnapshot) -> None:
    if config.global_config_path.exists():
        ui.info(f"💡 請開啟 '{config.global_config_path}' 並填入有效的 GitHub Token。")
        return

    should_create = ui.confirm(
        f"是否要在 '{config.global_config_path}' 建立設定檔範本？",
        default=True,
    )
    if should_create:
        path, created = write_env_template(config.global_config_path)
        if created:
            ui.success(f"✨ 已建立設定檔範本：{path}")
            ui.info("💡 請填入 GITHUB_USERNAME 與 GITHUB_TOKEN 後即可使用完整 GitHub 功能。")


def stage_files_workflow(
    ui: Prompter,
    git: GitClient,
    changed_files: list[ChangedFile],
) -> bool:
    """Guide the user to select files and synchronize Git's staging area."""
    choices = [
        Choice(label=format_changed_file_label(item), value=item.path, checked=True)
        for item in changed_files
    ]
    selected = ui.checkbox("請選擇本次要提交的檔案", choices)
    if not selected:
        ui.info("👋 未選擇任何檔案，已取消提交。")
        return False

    ui.info(f"📥 正在同步暫存區（共 {len(selected)} 個檔案）...")
    git.sync_staging(changed_files, selected)
    return True


def prompt_commit_message(ui: Prompter, *, is_first_commit: bool) -> str | None:
    """Prompt for commit type, required lowercase scope, and description."""
    if is_first_commit:
        ui.info("🎉 偵測到這是此專案的首次提交，已預選建議值（可自由切換類型或修改內容）。")

    type_choices = [Choice(label=item.label, value=item.prefix) for item in COMMIT_TYPES]
    default_type = FIRST_COMMIT_DEFAULTS.type_prefix if is_first_commit else COMMIT_TYPES[0].prefix

    selected_type = ui.select("請選擇 Commit 類型", type_choices, default=default_type)
    if not selected_type:
        ui.info("👋 已取消 Commit。")
        return None

    default_scope = FIRST_COMMIT_DEFAULTS.scope if is_first_commit else ""
    raw_scope = ui.text(
        "請輸入影響範圍 Scope（必填、小寫，例如 cli / core / docs）",
        default=default_scope,
        validate=validate_scope,
    )
    if raw_scope is None:
        ui.info("👋 已取消 Commit。")
        return None

    default_msg = FIRST_COMMIT_DEFAULTS.message if is_first_commit else ""
    raw_desc = ui.text(
        "請輸入 Commit 訊息",
        default=default_msg,
        validate=validate_description,
    )
    if raw_desc is None:
        ui.info("👋 已取消 Commit。")
        return None

    return format_commit_message(selected_type, raw_scope, raw_desc)


def run_push_workflow(
    ui: Prompter,
    git: GitClient,
    *,
    unpushed_commits: list[str] | None = None,
    confirm_before_push: bool = True,
) -> int:
    """Prompt to push local commits, handling missing upstream and non-fast-forward rejection."""
    if unpushed_commits:
        ui.info("💡 偵測到本地有尚未推送至遠端的提交：")
        for line in unpushed_commits:
            ui.info(f"   • {line}")
        ui.info("")

    branch = git.get_current_branch()
    upstream = git.get_upstream_branch()
    needs_upstream = upstream is None

    if needs_upstream and branch:
        ui.info(
            f"ℹ️ 目前分支 '{branch}' 尚未設定遠端 upstream，"
            f"推送時將自動執行 `git push -u origin {branch}`。"
        )

    if confirm_before_push:
        push_action = ui.select(
            "是否立刻推送到遠端倉庫 (git push)？",
            [
                Choice("🚀 立刻推送至遠端倉庫", "push"),
                Choice("👋 先保留在本地", "keep"),
            ],
            default="push",
        )
        if push_action != "push":
            ui.info("👋 已保留在本地倉庫，稍後可再執行 `gitit` 或 `git push` 同步。")
            return 0

    ui.info("📡 正在推送至遠端倉庫...")
    result = git.push(branch=branch, set_upstream=needs_upstream)

    if result.ok:
        if result.stdout:
            ui.info(result.stdout)
        ui.success("🚀 遠端同步成功！")
        return 0

    if result.rejected_non_fast_forward:
        ui.warning("⚠️ 推送遭拒：遠端分支已有新提交，本地進度落後。")
        pull_action = ui.select(
            "是否先執行標準 `git pull` 拉取並合併遠端更新？",
            [
                Choice("📥 是，執行 git pull 合併更新", "pull"),
                Choice("👋 先不用，我自己處理", "skip"),
            ],
            default="pull",
        )
        if pull_action != "pull":
            ui.info("👋 已取消拉取，請手動處理後再推送。")
            return 0

        if not branch:
            ui.error("❌ 無法辨識目前分支名稱，請手動執行 git pull。")
            return 1

        ui.info(f"📡 正在執行 git pull origin {branch}...")
        pull_res = git.pull(branch)
        if pull_res.ok:
            if pull_res.stdout:
                ui.info(pull_res.stdout)
            ui.success("🎉 已安全合併遠端更新！請再次執行 `gitit` 或 `git push` 完成推送。")
            return 0

        ui.error(f"❌ git pull 失敗或發生衝突：\n{pull_res.stderr or pull_res.stdout}")
        ui.info("💡 請在編輯器中手動解決衝突，gitit 不會進行任何強制覆蓋。")
        return 1

    ui.error(f"❌ Push 失敗：\n{result.stderr or result.stdout}")
    return 1


def run_publish_workflow(
    ui: Prompter,
    git: GitClient,
    github: GitHubService,
    config: ConfigSnapshot,
) -> int:
    """Guide the user to create a GitHub repository and push the current local repo."""
    if not git.has_commits():
        ui.warning("⚠️ 目前倉庫尚未有任何 Commit，請先完成首次提交後再 Publish 至 GitHub。")
        return 0

    repo_name = git.cwd.name
    visibility = ui.select(
        "偵測到此專案尚未綁定遠端倉庫 (origin)，是否要一鍵 Publish 至 GitHub？",
        [
            Choice(f"🔒 建立 GitHub 私有倉庫 (Private: {repo_name})", "private"),
            Choice(f"🌐 建立 GitHub 公開倉庫 (Public: {repo_name})", "public"),
            Choice("👋 先不用，保留在本地", "skip"),
        ],
        default="private",
    )
    if visibility in (None, "skip"):
        ui.info("👋 已保留在本地倉庫。")
        return 0

    if not config.has_github_token or config.token is None:
        ui.warning("⚠️ 未偵測到有效的 GITHUB_TOKEN，無法自動在 GitHub 建立倉庫。")
        _offer_env_template_creation(ui, config)
        return 0

    is_private = visibility == "private"
    label = "🔒 私有" if is_private else "🌐 公開"
    ui.info(f"📡 正在 GitHub 建立{label}倉庫 '{repo_name}'...")

    created = github.create_repo(repo_name, token=config.token, private=is_private)
    if not created.ok or not created.clone_url:
        ui.error(f"❌ {created.error or '建立 GitHub 倉庫失敗。'}")
        return 1

    ui.success("✅ GitHub 遠端倉庫建立成功！")
    ui.info("🔗 正在綁定 origin 並推送 main 分支...")
    git.add_remote_and_publish(created.clone_url, default_branch="main")
    ui.success(f"🎉 專案 '{repo_name}' 已成功 Publish 至 GitHub！")
    return 0


def _report_scaffold_done(ui: Prompter, project_name: str, result: ScaffoldResult) -> None:
    ui.success(f"🎉 專案 '{project_name}' 建立完成！")
    if result.initial_commit_created:
        ui.success("📝 已建立本地初始 Commit：🎉 init(project): initialize project baseline")
    elif result.initial_commit_warning:
        ui.warning(f"⚠️ 專案已建立，但未自動建立初始 Commit：{result.initial_commit_warning}")
    ui.info(f"💡 下一步：\n   cd {project_name}\n   gitit")


def _prompt_extra_dirs(
    ui: Prompter,
    options: tuple[tuple[str, str], ...],
    defaults: tuple[str, ...],
) -> tuple[str, ...] | None:
    default_set = set(defaults)
    choices = [
        Choice(label=label, value=key, checked=(key in default_set)) for key, label in options
    ]
    selected = ui.checkbox("請勾選要一併建立的額外資料夾（可全不選直接 Enter）", choices)
    if selected is None:
        return None
    return tuple(str(item) for item in selected)


def run_create_project_workflow(
    ui: Prompter,
    git: GitClient,
    *,
    scaffolder: ProjectScaffolder | None = None,
    prefs: InitPreferences | None = None,
) -> int:
    """Interactive multi-type project bootstrapper aligned with user init preferences."""
    active_scaffolder = scaffolder if scaffolder is not None else ProjectScaffolder()
    active_prefs = prefs if prefs is not None else load_init_preferences()[0]

    project_type = ui.select(
        "請選擇要建立的專案類型",
        [
            Choice("🐍 Python（uv）專案", "python"),
            Choice("🌐 靜態網頁（Zero-build HTML/CSS/JS）", "web"),
            Choice("⚛️ React + Vite 專案", "react"),
            Choice("📁 通用空白 Git 專案", "git"),
            Choice("👋 取消", "cancel"),
        ],
        default="python",
    )
    if project_type in (None, "cancel"):
        ui.info("👋 已取消建立專案。")
        return 0

    raw_name = ui.text(
        "請輸入新專案名稱（例如 my-awesome-app）",
        validate=validate_project_name,
    )
    if raw_name is None:
        ui.info("👋 已取消建立專案。")
        return 0

    project_name = raw_name.strip()
    target_dir = git.cwd / project_name
    if target_dir.exists():
        ui.warning(f"⚠️ 目前路徑下已存在 '{project_name}'，為避免覆蓋已中止操作。")
        return 1

    if project_type == "python":
        return _create_python_project(ui, active_scaffolder, target_dir, project_name, active_prefs)
    if project_type == "web":
        return _create_web_project(ui, active_scaffolder, target_dir, project_name, active_prefs)
    if project_type == "react":
        return _create_react_project(ui, active_scaffolder, target_dir, project_name, active_prefs)
    return _create_git_project(ui, active_scaffolder, target_dir, project_name, active_prefs)


def _create_python_project(
    ui: Prompter,
    scaffolder: ProjectScaffolder,
    target_dir: Path,
    project_name: str,
    prefs: InitPreferences,
) -> int:
    version_choices = [
        Choice("Python 3.13（預設最新）", "3.13"),
        Choice("Python 3.12", "3.12"),
        Choice("Python 3.11", "3.11"),
        Choice("自行輸入其他版本", "__custom__"),
    ]
    default_ver = (
        prefs.python_version if prefs.python_version in ("3.13", "3.12", "3.11") else "3.13"
    )
    selected_ver = ui.select("請選擇目標 Python 版本", version_choices, default=default_ver)
    if selected_ver is None:
        ui.info("👋 已取消建立專案。")
        return 0
    if selected_ver == "__custom__":
        custom_ver = ui.text(
            "請輸入 Python 版本（例如 3.10）",
            default=prefs.python_version,
            validate=lambda v: None if v.strip() else "請輸入有效的 Python 版本號。",
        )
        if custom_ver is None:
            ui.info("👋 已取消建立專案。")
            return 0
        python_version = custom_ver.strip()
    else:
        python_version = str(selected_ver)

    layout = ui.select(
        "請選擇專案目錄結構",
        [
            Choice("📦 src/<package>/ 套件結構（推薦，不建立根目錄 main.py）", "src"),
            Choice("📄 平坦腳本結構（保留根目錄 main.py）", "flat"),
        ],
        default=prefs.python_layout,
    )
    if layout is None:
        ui.info("👋 已取消建立專案。")
        return 0

    package_name = derive_package_name(project_name)
    cli_command: str | None = None
    if layout == "src":
        raw_pkg = ui.text(
            "請確認 Python 套件目錄名稱（src/<package>/）",
            default=package_name,
            validate=validate_package_name,
        )
        if raw_pkg is None:
            ui.info("👋 已取消建立專案。")
            return 0
        package_name = raw_pkg.strip()

        wants_cli = ui.confirm("是否需要設定 CLI 指令入口（[project.scripts]）？", default=False)
        if wants_cli is None:
            ui.info("👋 已取消建立專案。")
            return 0
        if wants_cli:
            raw_cmd = ui.text(
                "請輸入 CLI 指令名稱",
                default=project_name,
                validate=lambda v: (
                    None if v.strip() and " " not in v.strip() else "請輸入不含空白的指令名稱。"
                ),
            )
            if raw_cmd is None:
                ui.info("👋 已取消建立專案。")
                return 0
            cli_command = raw_cmd.strip()

    extra_dirs = _prompt_extra_dirs(ui, PYTHON_EXTRA_DIR_OPTIONS, prefs.python_extra_dirs)
    if extra_dirs is None:
        ui.info("👋 已取消建立專案。")
        return 0

    create_venv = ui.confirm("是否順便建立虛擬環境 (.venv)？", default=prefs.python_create_venv)
    if create_venv is None:
        ui.info("👋 已取消建立專案。")
        return 0

    initial_commit = ui.confirm(
        "是否建立第一筆本地初始化 Commit（不自動 push）？",
        default=prefs.python_initial_commit,
    )
    if initial_commit is None:
        ui.info("👋 已取消建立專案。")
        return 0

    ui.info(f"🚀 正在透過 uv 建立 Python 專案 '{project_name}'（Python {python_version}）...")
    options = PythonInitOptions(
        project_name=project_name,
        package_name=package_name,
        python_version=python_version,
        layout=str(layout),
        cli_command=cli_command,
        extra_dirs=extra_dirs,
        create_readme=prefs.python_create_readme,
        create_venv=create_venv,
        initial_commit=initial_commit,
    )
    try:
        result = scaffolder.scaffold_python(target_dir, options)
        _report_scaffold_done(ui, project_name, result)
        return 0
    except (FileNotFoundError, GitCommandError) as exc:
        ui.warning(f"⚠️ 無法使用 uv 初始化專案（{exc}）。")
        fallback = ui.confirm(
            "是否降級改用標準 `git init` 建立空白 Git 專案？",
            default=True,
        )
        if not fallback:
            ui.info("👋 已取消建立專案。")
            return 0
        result = scaffolder.scaffold_git(
            target_dir,
            GitInitOptions(
                project_name=project_name,
                extra_dirs=extra_dirs,
                create_readme=prefs.python_create_readme,
                initial_commit=initial_commit,
            ),
        )
        _report_scaffold_done(ui, project_name, result)
        return 0


def _create_web_project(
    ui: Prompter,
    scaffolder: ProjectScaffolder,
    target_dir: Path,
    project_name: str,
    prefs: InitPreferences,
) -> int:
    extra_dirs = _prompt_extra_dirs(ui, WEB_EXTRA_DIR_OPTIONS, prefs.web_extra_dirs)
    if extra_dirs is None:
        ui.info("👋 已取消建立專案。")
        return 0

    initial_commit = ui.confirm(
        "是否建立第一筆本地初始化 Commit（不自動 push）？",
        default=prefs.web_initial_commit,
    )
    if initial_commit is None:
        ui.info("👋 已取消建立專案。")
        return 0

    ui.info(f"🌐 正在建立 Zero-build 靜態網頁專案 '{project_name}'...")
    result = scaffolder.scaffold_web(
        target_dir,
        WebInitOptions(
            project_name=project_name,
            extra_dirs=extra_dirs,
            create_readme=prefs.web_create_readme,
            initial_commit=initial_commit,
        ),
    )
    _report_scaffold_done(ui, project_name, result)
    return 0


def _create_react_project(
    ui: Prompter,
    scaffolder: ProjectScaffolder,
    target_dir: Path,
    project_name: str,
    prefs: InitPreferences,
) -> int:
    use_ts = ui.select(
        "請選擇 React + Vite 語言範本",
        [
            Choice("JavaScript / JSX（預設）", False),
            Choice("TypeScript / TSX", True),
        ],
        default=prefs.react_typescript,
    )
    if use_ts is None:
        ui.info("👋 已取消建立專案。")
        return 0

    initial_commit = ui.confirm(
        "是否建立第一筆本地初始化 Commit（不自動 push）？",
        default=prefs.react_initial_commit,
    )
    if initial_commit is None:
        ui.info("👋 已取消建立專案。")
        return 0

    ui.info(f"⚛️ 正在透過 Vite 建立 React 專案 '{project_name}'...")
    try:
        result = scaffolder.scaffold_react(
            target_dir,
            ReactInitOptions(
                project_name=project_name,
                typescript=bool(use_ts),
                initial_commit=initial_commit,
            ),
        )
        _report_scaffold_done(ui, project_name, result)
        return 0
    except (FileNotFoundError, GitCommandError) as exc:
        ui.error(f"❌ 建立 React + Vite 專案失敗（請確認已安裝 Node.js / npm）：{exc}")
        return 1


def _create_git_project(
    ui: Prompter,
    scaffolder: ProjectScaffolder,
    target_dir: Path,
    project_name: str,
    prefs: InitPreferences,
) -> int:
    extra_dirs = _prompt_extra_dirs(ui, GIT_EXTRA_DIR_OPTIONS, prefs.git_extra_dirs)
    if extra_dirs is None:
        ui.info("👋 已取消建立專案。")
        return 0

    initial_commit = ui.confirm(
        "是否建立第一筆本地初始化 Commit（不自動 push）？",
        default=prefs.git_initial_commit,
    )
    if initial_commit is None:
        ui.info("👋 已取消建立專案。")
        return 0

    ui.info(f"📁 正在建立通用 Git 專案 '{project_name}'...")
    result = scaffolder.scaffold_git(
        target_dir,
        GitInitOptions(
            project_name=project_name,
            extra_dirs=extra_dirs,
            create_readme=prefs.git_create_readme,
            initial_commit=initial_commit,
        ),
    )
    _report_scaffold_done(ui, project_name, result)
    return 0


def _display_uv_tool_list(ui: Prompter, uv_client: UvClient) -> None:
    ui.info("📋 正在查詢本機全域已安裝的 uv 工具 (uv tool list)...")
    try:
        output = uv_client.tool_list()
    except GitCommandError as exc:
        ui.error(f"❌ 查詢失敗：{exc.message}")
        return
    if output:
        ui.info(f"\n{output}\n")
    else:
        ui.info("ℹ️ 目前尚未透過 `uv tool` 安裝任何全域工具。")


def run_uv_workflow(
    ui: Prompter,
    uv_client: UvClient,
    project_info: UvProjectInfo,
    *,
    back_label: str = "↩️ 返回主選單",
) -> int:
    """Interactive Python/uv environment and dependency management with safety confirmations."""
    current_info = project_info
    if not current_info.is_uv_project:
        ui.warning("⚠️ 目前目錄找不到有效的 pyproject.toml，無法使用 Python / uv 管理功能。")
        return 1

    while True:
        name = current_info.project_name or uv_client.cwd.name
        venv_status = "已建立" if current_info.has_venv else "尚未建立"
        ui.info(f"📦 [gitit] Python / uv 管理 — 專案：{name}｜.venv：{venv_status}")

        choices = [
            Choice("➕ 新增套件依賴 (uv add)", "add"),
            Choice("➖ 移除套件依賴 (uv remove)", "remove"),
            Choice("🔄 同步環境與鎖檔 (uv sync --dev)", "sync"),
            Choice("🐍 建立／重建虛擬環境 (uv venv)", "venv"),
        ]
        if current_info.has_scripts:
            choices.append(
                Choice(
                    "🛠️ 本機全域可編輯安裝 (uv tool install --editable . --force)", "tool_install"
                )
            )
        choices.append(Choice("📋 查看已安裝的全域工具 (uv tool list)", "tool_list"))
        choices.append(Choice(back_label, "back"))

        action = ui.select("請選擇 uv 操作", choices, default="sync")
        if action in (None, "back"):
            return 0

        if action == "tool_list":
            _display_uv_tool_list(ui, uv_client)
        elif action == "add":
            raw_pkgs = ui.text(
                "請輸入要安裝的套件名稱（多個套件請用空白分隔）",
                validate=lambda v: None if v.strip() else "請輸入至少一個套件名稱。",
            )
            if raw_pkgs is None:
                ui.info("👋 已取消操作。")
                continue
            packages = raw_pkgs.strip().split()
            group = ui.select(
                "要加入到哪個依賴群組？",
                [
                    Choice("📦 一般執行依賴 (dependencies)", False),
                    Choice("🧪 開發依賴 (--dev)", True),
                ],
                default=False,
            )
            if group is None:
                ui.info("👋 已取消操作。")
                continue
            ui.info(f"📥 正在安裝 {', '.join(packages)}...")
            output = uv_client.add(packages, dev=bool(group))
            if output:
                ui.info(output)
            ui.success("✅ 套件新增完成！")
        elif action == "remove":
            dep_choices: list[Choice] = [
                Choice(f"📦 {pkg}（一般依賴）", (pkg, False)) for pkg in current_info.dependencies
            ]
            dep_choices.extend(
                Choice(f"🧪 {pkg}（--dev 開發依賴）", (pkg, True))
                for pkg in current_info.dev_dependencies
            )
            dep_choices.append(Choice("⌨️ 手動輸入其他套件名稱", ("__manual__", False)))
            dep_choices.append(Choice("↩️ 返回上一頁", ("__cancel__", False)))

            picked = ui.select("請選擇要移除的套件", dep_choices)
            if picked is None or picked[0] == "__cancel__":
                ui.info("👋 已取消操作。")
                continue

            pkg_name, is_dev = picked
            if pkg_name == "__manual__":
                raw_pkg = ui.text(
                    "請輸入要移除的套件名稱",
                    validate=lambda v: None if v.strip() else "請輸入套件名稱。",
                )
                if raw_pkg is None:
                    ui.info("👋 已取消操作。")
                    continue
                pkg_name = raw_pkg.strip()
                dev_ans = ui.confirm("此套件是否位於 --dev 開發依賴群組？", default=False)
                if dev_ans is None:
                    ui.info("👋 已取消操作。")
                    continue
                is_dev = dev_ans

            confirmed = ui.confirm(
                f"⚠️ 確定要從專案移除套件 '{pkg_name}'（{'--dev' if is_dev else '一般依賴'}）嗎？",
                default=False,
            )
            if not confirmed:
                ui.info("👋 已取消移除。")
                continue

            ui.info(f"🗑️ 正在移除 {pkg_name}...")
            output = uv_client.remove([pkg_name], dev=is_dev)
            if output:
                ui.info(output)
            ui.success(f"✅ 已移除套件 '{pkg_name}'！")
        elif action == "sync":
            ui.info("🔄 正在同步環境與依賴 (uv sync --dev)...")
            output = uv_client.sync(dev=True)
            if output:
                ui.info(output)
            ui.success("✅ 環境同步完成！")
        elif action == "venv":
            clear = False
            if current_info.has_venv:
                confirmed = ui.confirm(
                    "⚠️ 偵測到 .venv 已存在，確定要清空並重建虛擬環境嗎？",
                    default=False,
                )
                if not confirmed:
                    ui.info("👋 已取消重建 .venv。")
                    continue
                clear = True
            ui.info("🐍 正在建立虛擬環境 (uv venv)...")
            output = uv_client.venv(clear=clear)
            if output:
                ui.info(output)
            ui.success("✅ 虛擬環境 .venv 準備完成！")
        elif action == "tool_install":
            confirmed = ui.confirm(
                "⚠️ 這會以 --force 覆寫全域已安裝的 CLI 工具，確定要執行嗎？",
                default=False,
            )
            if not confirmed:
                ui.info("👋 已取消安裝。")
                continue
            ui.info("🛠️ 正在執行本機全域可編輯安裝 (uv tool install --editable . --force)...")
            output = uv_client.tool_install_editable()
            if output:
                ui.info(output)
            ui.success("✅ 全域可編輯安裝完成！")

        refreshed = inspect_uv_project(uv_client.cwd)
        if refreshed.is_uv_project:
            current_info = refreshed


def _run_clone_workflow(
    ui: Prompter,
    git: GitClient,
    github: GitHubService,
    config: ConfigSnapshot,
) -> int:
    username = config.username
    if not username:
        raw_user = ui.text(
            "請輸入 GitHub 使用者帳號",
            validate=lambda v: None if v.strip() else "請輸入 GitHub 帳號名稱。",
        )
        if raw_user is None:
            ui.info("👋 已取消操作。")
            return 0
        username = raw_user.strip()
    else:
        ui.info(f"👤 使用 GitHub 帳號：{username}")

    if config.has_github_token:
        ui.info("🔑 偵測到 GITHUB_TOKEN，將載入包含私有倉庫的專案清單...")
    else:
        ui.info("🌐 未設定 GITHUB_TOKEN，將以公開模式載入倉庫清單...")

    fetch_res = github.fetch_repos(username=username, token=config.token)
    if fetch_res.token_invalid_downgraded:
        ui.warning(
            "⚠️ GITHUB_TOKEN 認證失敗（HTTP 401），已自動降級為匿名公開模式。"
            f"請更新 '{config.global_config_path}' 中的 Token。"
        )

    if fetch_res.error:
        ui.error(f"❌ {fetch_res.error}")
        return 1

    if not fetch_res.repos:
        ui.info("ℹ️ 找不到任何可讀取的倉庫。")
        return 0

    repo_choices = [
        Choice(
            label=f"{'🔒' if repo.private else '📦'} {repo.name} - {repo.description or '無描述'}",
            value=(repo.name, repo.clone_url),
        )
        for repo in fetch_res.repos
    ]
    selected = ui.select("請選擇要 Clone 的專案", repo_choices)
    if not selected:
        ui.info("👋 已取消操作。")
        return 0

    repo_name, clone_url = selected
    target_dir = git.cwd / repo_name
    if target_dir.exists():
        ui.warning(f"⚠️ 資料夾 '{repo_name}' 已存在，為避免覆蓋已取消下載。")
        return 1

    ui.info(f"🚀 正在 Clone '{repo_name}'...")
    git.clone(clone_url, target_dir)
    ui.success(f"🎉 專案 '{repo_name}' 下載完成！")
    ui.info(f"💡 下一步：\n   cd {repo_name}")
    return 0


def run_non_repo_workflow(
    ui: Prompter,
    git: GitClient,
    github: GitHubService,
    config: ConfigSnapshot,
    *,
    scaffolder: ProjectScaffolder | None = None,
    uv_client: UvClient | None = None,
    prefs: InitPreferences | None = None,
    prefs_path: Path | None = None,
) -> int:
    """Entry workflow when the current working directory is outside a Git repository."""
    ui.info("🔍 目前目錄不是 Git 倉庫。")
    while True:
        action = ui.select(
            "請選擇要執行的操作",
            [
                Choice("📥 複製現有的 GitHub 遠端專案 (Clone)", "clone"),
                Choice("✨ 建立全新專案 (Python / Web / React / Git)", "create"),
                Choice("🗂️ 專案切換與快速開啟 (Projects)", "projects"),
                Choice("📋 查看已安裝的全域工具 (uv tool list)", "tool_list"),
                Choice("⚙️ 設定與偏好管理 (Config)", "config"),
                Choice("👋 離開", "exit"),
            ],
            default="clone",
        )
        if action == "create":
            run_create_project_workflow(ui, git, scaffolder=scaffolder, prefs=prefs)
        elif action == "clone":
            _run_clone_workflow(ui, git, github, config)
        elif action == "projects":
            run_projects_workflow(
                ui,
                enter_project_workflow=lambda target: run_smart_workflow(
                    ui=ui,
                    git=GitClient(cwd=target),
                    github=github,
                    config=config,
                    scaffolder=scaffolder,
                    prefs=prefs,
                    prefs_path=prefs_path,
                ),
                back_label="↩️ 返回主選單",
            )
        elif action == "tool_list":
            active_uv = uv_client if uv_client is not None else UvClient(cwd=git.cwd)
            _display_uv_tool_list(ui, active_uv)
        elif action == "config":
            run_config_workflow(ui, config, init_only=False, prefs_path=prefs_path)
        else:
            ui.info("👋 已離開。")
            return 0


def run_config_workflow(
    ui: Prompter,
    config: ConfigSnapshot,
    *,
    init_only: bool = False,
    prefs_path: Path | None = None,
) -> int:
    """Inspect current gitit configuration and optionally initialize `.env` and `config.toml`."""
    resolved_prefs_path = (
        prefs_path if prefs_path is not None else config.global_config_path.parent / "config.toml"
    )
    if init_only:
        env_path, env_created = write_env_template(config.global_config_path)
        if env_created:
            ui.success(f"✨ 已建立全域認證檔範本：{env_path}")
        else:
            ui.info(f"ℹ️ 全域認證檔已存在：{env_path}（未覆蓋原有內容）")

        toml_path, toml_created = write_prefs_template(resolved_prefs_path)
        if toml_created:
            ui.success(f"✨ 已建立初始化偏好檔範本：{toml_path}")
        else:
            ui.info(f"ℹ️ 初始化偏好檔已存在：{toml_path}（未覆蓋原有內容）")
        return 0

    ui.info("🐙 [gitit] 設定與偏好狀態")
    ui.info(
        f"📂 GitHub 認證檔：{config.global_config_path} "
        f"({'已建立' if config.global_config_path.exists() else '尚未建立'})"
    )
    ui.info(
        f"🧩 專案初始化偏好檔：{resolved_prefs_path} "
        f"({'已建立' if resolved_prefs_path.exists() else '尚未建立'})"
    )
    if config.loaded_from:
        sources = ", ".join(str(p) for p in config.loaded_from)
        ui.info(f"📄 已載入認證來源：{sources}")
    else:
        ui.info("📄 已載入認證來源：無（僅檢查環境變數）")

    ui.info(f"👤 GITHUB_USERNAME：{config.username or '未設定'}")
    ui.info(f"🔑 GITHUB_TOKEN   ：{mask_secret(config.token)}")
    _notify_legacy_env_if_needed(ui, config)

    if not config.global_config_path.exists():
        _offer_env_template_creation(ui, config)

    if not resolved_prefs_path.exists():
        should_create_prefs = ui.confirm(
            f"是否要在 '{resolved_prefs_path}' 建立專案初始化偏好檔 (config.toml)？",
            default=True,
        )
        if should_create_prefs:
            path, created = write_prefs_template(resolved_prefs_path)
            if created:
                ui.success(f"✨ 已建立初始化偏好檔：{path}")
                ui.info("💡 你可以自由編輯該檔，自訂預設 Python 版本、目錄結構與額外資料夾。")
    return 0


def format_log_line(entry: CommitEntry) -> str:
    """Format a compact single-line summary for `gitit log`."""
    refs_part = f"({entry.refs}) " if entry.refs else ""
    return f"{entry.short_hash}  {entry.iso_date}  {refs_part}{entry.subject}"


def _print_commit_detail(ui: Prompter, detail: CommitDetail) -> None:
    divider = "─" * 60
    ui.info(f"\n{divider}")
    ui.info(f"Commit : {detail.full_hash}")
    if detail.refs:
        ui.info(f"Refs   : {detail.refs}")
    ui.info(f"Author : {detail.author}")
    ui.info(f"Date   : {detail.iso_date}")
    ui.info("")
    ui.info(detail.body)
    if detail.stat:
        ui.info("\n變更統計：")
        ui.info(detail.stat)
    ui.info(f"{divider}\n")


def _format_active_filter_summary(
    *,
    all_branches: bool,
    commit_type: str | None,
    search: str | None,
) -> str:
    parts: list[str] = []
    if commit_type:
        parts.append(f"類型={commit_type}")
    if search:
        parts.append(f'關鍵字="{search}"')
    if all_branches:
        parts.append("所有分支")
    return "、".join(parts)


def _prompt_log_filters(
    ui: Prompter,
    *,
    all_branches: bool,
    commit_type: str | None,
    search: str | None,
) -> tuple[bool, str | None, str | None]:
    action = ui.select(
        "設定歷史紀錄篩選條件",
        [
            Choice(f"🏷️ 依 Commit 類型篩選（目前：{commit_type or '全部'}）", "type"),
            Choice(f"🔎 依關鍵字搜尋（目前：{search or '無'}）", "search"),
            Choice(
                f"🌿 分支範圍切換（目前：{'所有分支' if all_branches else '僅目前分支'}）",
                "all",
            ),
            Choice("🔄 清除全部篩選條件", "clear"),
            Choice("↩️ 返回 Commit 清單", "back"),
        ],
        default="type",
    )
    if action == "type":
        type_choices = [Choice("🌐 全部類型（不篩選）", "")]
        type_choices.extend(Choice(label=item.label, value=item.code) for item in COMMIT_TYPES)
        picked = ui.select("請選擇要篩選的 Commit 類型", type_choices, default=commit_type or "")
        if picked is not None:
            commit_type = picked or None
    elif action == "search":
        raw_keyword = ui.text(
            "請輸入要搜尋的關鍵字（留空可清除）",
            default=search or "",
        )
        if raw_keyword is not None:
            search = raw_keyword.strip() or None
    elif action == "all":
        all_branches = not all_branches
    elif action == "clear":
        all_branches = False
        commit_type = None
        search = None
    return all_branches, commit_type, search


def run_log_workflow(
    ui: Prompter,
    git: GitClient,
    *,
    limit: int = 20,
    all_branches: bool = False,
    commit_type: str | None = None,
    search: str | None = None,
    plain: bool = False,
    back_label: str = "👋 離開",
) -> int:
    """Inspect repository commit history interactively or in plain-text mode."""
    if not git.is_repository():
        ui.warning("⚠️ 目前目錄不是 Git 倉庫，無法查看提交紀錄。")
        return 1

    if not git.has_commits():
        ui.info("ℹ️ 目前倉庫尚未有任何 Commit 紀錄。")
        return 0

    if plain:
        entries = git.get_commit_log(
            limit=limit,
            all_branches=all_branches,
            commit_type=commit_type,
            search=search,
        )
        if not entries:
            ui.info("ℹ️ 找不到符合條件的 Commit 紀錄。")
            return 0
        for entry in entries:
            ui.info(format_log_line(entry))
        return 0

    active_all = all_branches
    active_type = commit_type
    active_search = search

    while True:
        entries = git.get_commit_log(
            limit=limit,
            all_branches=active_all,
            commit_type=active_type,
            search=active_search,
        )
        filter_summary = _format_active_filter_summary(
            all_branches=active_all,
            commit_type=active_type,
            search=active_search,
        )
        if filter_summary:
            ui.info(f"🐙 [gitit] Commit 歷史紀錄（顯示 {len(entries)} 筆｜篩選：{filter_summary}）")
        else:
            ui.info(f"🐙 [gitit] Commit 歷史紀錄（顯示 {len(entries)} 筆）")

        if not entries:
            ui.info("ℹ️ 找不到符合目前篩選條件的 Commit 紀錄。")

        filter_label = (
            f"🔍 篩選／搜尋紀錄（{filter_summary}）" if filter_summary else "🔍 篩選／搜尋紀錄"
        )
        choices = [Choice(label=filter_label, value="__filter__")]
        choices.extend(
            Choice(label=format_log_line(entry), value=entry.full_hash) for entry in entries
        )
        choices.append(Choice(label=back_label, value="__exit__"))

        default_choice = entries[0].full_hash if entries else "__filter__"
        selected = ui.select("請選擇要檢視的 Commit", choices, default=default_choice)
        if selected in (None, "__exit__"):
            return 0

        if selected == "__filter__":
            active_all, active_type, active_search = _prompt_log_filters(
                ui,
                all_branches=active_all,
                commit_type=active_type,
                search=active_search,
            )
            continue

        detail = git.get_commit_detail(selected)
        _print_commit_detail(ui, detail)

        action = ui.select(
            "下一步操作",
            [
                Choice("📄 查看完整 diff", "diff"),
                Choice("↩️ 返回 Commit 清單", "back"),
                Choice("👋 離開", "exit"),
            ],
            default="back",
        )
        if action == "diff":
            diff_text = git.get_commit_diff(selected)
            if diff_text:
                ui.info(f"\n{diff_text}\n")
            else:
                ui.info("ℹ️ 此 Commit 沒有檔案內容差異。")

            post_diff = ui.select(
                "檢視完畢，接下來要？",
                [
                    Choice("↩️ 返回 Commit 清單", "back"),
                    Choice("👋 離開", "exit"),
                ],
                default="back",
            )
            if post_diff != "back":
                return 0
        elif action != "back":
            return 0


def _run_commit_and_sync_workflow(
    ui: Prompter,
    git: GitClient,
    github: GitHubService,
    config: ConfigSnapshot,
    *,
    changed_files: list[ChangedFile],
    is_first_commit: bool,
) -> int:
    if not stage_files_workflow(ui, git, changed_files):
        return 0

    commit_msg = prompt_commit_message(ui, is_first_commit=is_first_commit)
    if not commit_msg:
        return 0

    ui.info(f'📝 正在執行：git commit -m "{commit_msg}"')
    git.commit(commit_msg)
    ui.success("🎉 本地 Commit 成功完成！")

    if not git.has_remote("origin"):
        return run_publish_workflow(ui, git, github, config)

    return run_push_workflow(ui, git, confirm_before_push=True)


def run_smart_workflow(
    ui: Prompter,
    git: GitClient,
    github: GitHubService,
    config: ConfigSnapshot,
    *,
    scaffolder: ProjectScaffolder | None = None,
    uv_client: UvClient | None = None,
    prefs: InitPreferences | None = None,
    prefs_path: Path | None = None,
) -> int:
    """Default no-argument `gitit` interactive hub with context-aware defaults."""
    ui.info("🐙 [gitit] 互動式開發工作流工具（Git / Init / uv）")
    _notify_legacy_env_if_needed(ui, config)

    resolved_prefs_path = (
        prefs_path if prefs_path is not None else config.global_config_path.parent / "config.toml"
    )

    if not git.is_repository():
        return run_non_repo_workflow(
            ui,
            git,
            github,
            config,
            scaffolder=scaffolder,
            uv_client=uv_client,
            prefs=prefs,
            prefs_path=resolved_prefs_path,
        )

    while True:
        is_first_commit = not git.has_commits()
        changed_files = git.get_changed_files()
        has_origin = git.has_remote("origin")
        unpushed = git.get_unpushed_commits() if (not is_first_commit and has_origin) else []
        branch = git.get_current_branch() or "HEAD"
        uv_info = inspect_uv_project(git.cwd)

        if is_first_commit and not changed_files:
            ui.info(
                "ℹ️ 目前是尚未有任何 Commit 的全新倉庫，且工作區沒有變更。"
                "請先新增檔案後再執行 `gitit` 完成首次提交。"
            )
        elif not changed_files and not is_first_commit and has_origin and not unpushed:
            ui.success(f"✅ 分支 '{branch}' 工作區乾淨，且所有進度皆已與遠端同步。")
        else:
            status_parts = [f"分支：{branch}"]
            if changed_files:
                status_parts.append(f"異動：{len(changed_files)} 個檔案")
            else:
                status_parts.append("工作區乾淨")
            if unpushed:
                status_parts.append(f"未推送：{len(unpushed)} 筆")
            elif not is_first_commit and not has_origin:
                status_parts.append("尚未綁定 origin")
            ui.info(f"📍 {'｜'.join(status_parts)}")

        choices: list[Choice] = []
        if changed_files:
            choices.append(
                Choice(f"📝 暫存並提交變更（共 {len(changed_files)} 個異動檔案）", "commit")
            )
        if not is_first_commit and not has_origin:
            choices.append(Choice("☁️ 一鍵發布至 GitHub (Publish)", "publish"))
        if unpushed:
            choices.append(Choice(f"🚀 推送未同步提交（共 {len(unpushed)} 筆）", "push"))
        if not is_first_commit:
            choices.append(Choice("📜 查看提交紀錄 (Log)", "log"))
        if uv_info.is_uv_project:
            choices.append(Choice("📦 Python / uv 環境與套件管理", "uv"))
        choices.append(Choice("🗂️ 專案切換與快速開啟 (Projects)", "projects"))
        choices.append(Choice("⚙️ 設定與偏好管理 (Config)", "config"))
        choices.append(Choice("👋 離開", "exit"))

        action = ui.select("請選擇要執行的操作", choices, default=choices[0].value)
        if action in (None, "exit"):
            return 0
        if action == "commit":
            _run_commit_and_sync_workflow(
                ui,
                git,
                github,
                config,
                changed_files=changed_files,
                is_first_commit=is_first_commit,
            )
        elif action == "publish":
            run_publish_workflow(ui, git, github, config)
        elif action == "push":
            run_push_workflow(
                ui,
                git,
                unpushed_commits=unpushed,
                confirm_before_push=False,
            )
        elif action == "log":
            run_log_workflow(ui, git, plain=False, back_label="↩️ 返回主選單")
        elif action == "uv":
            active_uv = uv_client if uv_client is not None else UvClient(cwd=git.cwd)
            run_uv_workflow(ui, active_uv, uv_info, back_label="↩️ 返回主選單")
        elif action == "projects":
            run_projects_workflow(
                ui,
                enter_project_workflow=lambda target: run_smart_workflow(
                    ui=ui,
                    git=GitClient(cwd=target),
                    github=github,
                    config=config,
                    scaffolder=scaffolder,
                    prefs=prefs,
                    prefs_path=resolved_prefs_path,
                ),
                back_label="↩️ 返回主選單",
            )
        elif action == "config":
            run_config_workflow(ui, config, init_only=False, prefs_path=resolved_prefs_path)
