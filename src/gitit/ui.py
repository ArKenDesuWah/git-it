"""Interactive terminal UI adapter (questionary) and centralized zh-Hant copy."""

from __future__ import annotations

import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

import questionary
from questionary import Style

from gitit.git_ops import ChangedFile

STATUS_LABELS: dict[str, str] = {
    "M ": "M  - 已暫存修改",
    " M": " M - 未暫存修改",
    "MM": "MM - 雙重修改",
    "A ": "A  - 已暫存新增",
    "AM": "AM - 新增後修改",
    "??": "?? - 未追蹤新檔",
    "D ": "D  - 已暫存刪除",
    " D": " D - 未暫存刪除",
    "R ": "R  - 重新命名",
    "RM": "RM - 改名後修改",
    "C ": "C  - 複製檔案",
    "UU": "UU - 合併衝突",
}

GITIT_STYLE = Style(
    [
        ("qmark", "fg:#6c5ce7 bold"),
        ("question", "bold"),
        ("answer", "fg:#00b894 bold"),
        ("pointer", "fg:#6c5ce7 bold"),
        ("highlighted", "fg:#6c5ce7 bold"),
        ("selected", "fg:#00b894"),
        ("instruction", "fg:#888888"),
    ]
)


def format_changed_file_label(item: ChangedFile) -> str:
    """Format a ChangedFile for checkbox display without coupling logic to display text."""
    status_label = STATUS_LABELS.get(item.code, f"{item.code.strip() or '?'} - 異動")
    return f"[{status_label}] {item.display_path}"


@dataclass(frozen=True)
class Choice:
    """Adapter-neutral choice item for select/checkbox prompts."""

    label: str
    value: Any
    checked: bool = False


class Prompter(Protocol):
    """Seam between gitit workflows and terminal interaction."""

    def info(self, message: str) -> None: ...

    def success(self, message: str) -> None: ...

    def warning(self, message: str) -> None: ...

    def error(self, message: str) -> None: ...

    def select(
        self,
        message: str,
        choices: Sequence[Choice],
        *,
        default: Any = None,
    ) -> Any | None: ...

    def checkbox(
        self,
        message: str,
        choices: Sequence[Choice],
    ) -> list[Any] | None: ...

    def text(
        self,
        message: str,
        *,
        default: str = "",
        validate: Callable[[str], str | None] | None = None,
    ) -> str | None: ...

    def confirm(self, message: str, *, default: bool = True) -> bool | None: ...


def ensure_utf8_stdio() -> None:
    """Ensure stdout/stderr use UTF-8 on Windows consoles without spawning subshells."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        encoding = getattr(stream, "encoding", "") or ""
        if callable(reconfigure) and encoding.lower().replace("-", "") != "utf8":
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


class QuestionaryUI:
    """Questionary-backed terminal UI adapter implementing `Prompter`."""

    def __init__(self) -> None:
        ensure_utf8_stdio()

    def info(self, message: str) -> None:
        print(message, flush=True)

    def success(self, message: str) -> None:
        print(message, flush=True)

    def warning(self, message: str) -> None:
        print(message, flush=True)

    def error(self, message: str) -> None:
        print(message, file=sys.stderr, flush=True)

    def select(
        self,
        message: str,
        choices: Sequence[Choice],
        *,
        default: Any = None,
    ) -> Any | None:
        q_choices = [questionary.Choice(title=c.label, value=c.value) for c in choices]
        default_choice = next((c for c in q_choices if c.value == default), None)
        try:
            return questionary.select(
                message,
                choices=q_choices,
                default=default_choice,
                style=GITIT_STYLE,
                instruction="（上下鍵選擇，Enter 確認）",
            ).ask()
        except KeyboardInterrupt:
            return None

    def checkbox(
        self,
        message: str,
        choices: Sequence[Choice],
    ) -> list[Any] | None:
        q_choices = [
            questionary.Choice(title=c.label, value=c.value, checked=c.checked) for c in choices
        ]
        try:
            return questionary.checkbox(
                message,
                choices=q_choices,
                style=GITIT_STYLE,
                instruction="（空白鍵勾選/取消，A 全選，Enter 確認）",
            ).ask()
        except KeyboardInterrupt:
            return None

    def text(
        self,
        message: str,
        *,
        default: str = "",
        validate: Callable[[str], str | None] | None = None,
    ) -> str | None:
        q_validate: Callable[[str], bool | str] | None = None
        if validate is not None:

            def _validator(raw: str) -> bool | str:
                err = validate(raw)
                return True if err is None else err

            q_validate = _validator

        try:
            return questionary.text(
                message,
                default=default,
                validate=q_validate,
                style=GITIT_STYLE,
            ).ask()
        except KeyboardInterrupt:
            return None

    def confirm(self, message: str, *, default: bool = True) -> bool | None:
        try:
            return questionary.confirm(
                message,
                default=default,
                style=GITIT_STYLE,
            ).ask()
        except KeyboardInterrupt:
            return None
