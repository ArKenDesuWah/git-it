"""Conventional Commits and Gitmoji rules for gitit."""

from __future__ import annotations

import re
from dataclasses import dataclass

_SCOPE_PATTERN = re.compile(r"^[a-z0-9][a-z0-9/_-]{0,39}$")


@dataclass(frozen=True)
class CommitType:
    """Definition of a supported Gitmoji + Conventional Commit type."""

    emoji: str
    code: str
    description: str

    @property
    def prefix(self) -> str:
        return f"{self.emoji} {self.code}"

    @property
    def label(self) -> str:
        return f"{self.emoji} {self.code:<10} {self.description}"


@dataclass(frozen=True)
class FirstCommitDefaults:
    """Suggested defaults for the initial commit of an empty repository."""

    type_prefix: str = "🎉 init"
    scope: str = "init"
    message: str = "initial commit"


FIRST_COMMIT_DEFAULTS = FirstCommitDefaults()

COMMIT_TYPES: tuple[CommitType, ...] = (
    CommitType("✨", "feat", "新增功能 / 注入新欄位或新模組"),
    CommitType("🐛", "fix", "修正 Bug / 排查解決程式錯誤"),
    CommitType("♻️", "refactor", "程式碼重構（非修 Bug 也非新增功能）"),
    CommitType("📝", "docs", "修改 README、註解或說明文件"),
    CommitType("🎨", "style", "調整程式碼格式與排版（不影響邏輯）"),
    CommitType("🍱", "assets", "新增靜態資產 / 圖片、字型、多媒體檔案"),
    CommitType("⚡", "perf", "效能優化 / 提升執行速度"),
    CommitType("🔧", "config", "修改設定檔（如 pyproject.toml / cliff.toml）"),
    CommitType("⚙️", "chore", "日常維護 / .gitignore 與開發腳本"),
    CommitType("🐙", "ci", "打包、uv 設定、GitHub Actions CI/CD"),
    CommitType("🚀", "deploy", "準備發布新版本 / 建置發行檔"),
    CommitType("🔥", "remove", "刪除不再使用的程式碼、檔案或功能"),
    CommitType("➕", "add_dep", "新增第三方套件依賴（例如 uv add）"),
    CommitType("➖", "rm_dep", "移除第三方套件依賴（例如 uv remove）"),
    CommitType("🛡️", "security", "安全性修補與防護強化"),
    CommitType("◀️", "revert", "版本回滾 / 撤銷先前的 Commit"),
    CommitType("🎉", "init", "初始化專案 / 建立初始架構與 Commit"),
)


def normalize_scope(raw: str) -> str:
    """Normalize a commit scope by trimming whitespace and lowercasing."""
    return raw.strip().lower()


def validate_scope(raw: str) -> str | None:
    """Return an error message when scope is invalid, or None if valid."""
    normalized = normalize_scope(raw)
    if not normalized:
        return "Scope 為必填，請輸入簡短小寫範圍（例如 cli、core、docs）。"
    if not _SCOPE_PATTERN.match(normalized):
        return "Scope 只能包含小寫英數字及 - _ /，且需以英數字開頭（最長 40 字元）。"
    return None


def validate_description(raw: str) -> str | None:
    """Return an error message when commit description is invalid, or None if valid."""
    if "\n" in raw or "\r" in raw:
        return "Commit 訊息標題需為單行文字。"
    if not raw.strip():
        return "Commit 訊息不能為空白。"
    return None


def format_commit_message(commit_type: str, scope: str, description: str) -> str:
    """Validate inputs and assemble `<gitmoji> <type>(<scope>): <description>`."""
    scope_error = validate_scope(scope)
    if scope_error is not None:
        raise ValueError(scope_error)

    desc_error = validate_description(description)
    if desc_error is not None:
        raise ValueError(desc_error)

    normalized_scope = normalize_scope(scope)
    normalized_desc = description.strip()
    return f"{commit_type.strip()}({normalized_scope}): {normalized_desc}"


def matches_commit_type(subject: str, commit_type: str) -> bool:
    """Return True if a commit subject starts with the given commit type (with optional gitmoji)."""
    normalized = commit_type.strip().lower()
    if not normalized:
        return False
    pattern = rf"^[^a-zA-Z0-9]*{re.escape(normalized)}(?:\([^)]+\))?!?:"
    return re.match(pattern, subject.strip(), flags=re.IGNORECASE) is not None
