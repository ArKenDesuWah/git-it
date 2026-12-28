"""Project Hero Stage default Overview tab: responsive README lore, Quick Launch & Status."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QResizeEvent, QShowEvent
from PySide6.QtWidgets import (
    QApplication,
    QBoxLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from gitit.desktop.markdown_rich import MarkdownRichBrowser
from gitit.file_browser import read_project_readme
from gitit.git_ops import CommitEntry, RepoSummary
from gitit.project_icons import ProjectIconResolution
from gitit.scripts_ops import ProjectScript
from gitit.theme import TWILIGHT_FORGE, ThemeTokens
from gitit.workspace import DEFAULT_TEXT_ZOOM, ProjectEntry, clamp_text_zoom

_STACK_BREAKPOINT = 900


class ProjectOverviewView(QWidget):
    """Game-detail style landing tab shown when entering a project from the card wall."""

    run_script_inline_requested = Signal(list)  # list[str] command
    run_script_terminal_requested = Signal(list)  # list[str] command
    view_all_scripts_requested = Signal()
    status_message = Signal(str, str)  # message, tone
    zoom_step_requested = Signal(int)

    def __init__(
        self,
        tokens: ThemeTokens = TWILIGHT_FORGE,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._tokens = tokens
        self._zoom_percent = DEFAULT_TEXT_ZOOM
        self._current_path: Path | None = None
        self._readme_cache_key: tuple[str, int, str] | None = None

        root_layout = QVBoxLayout(self)
        root_layout.setContentsMargins(0, 0, 0, 0)

        self.scroll_area = QScrollArea()
        self.scroll_area.setObjectName("libraryScroll")
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        root_layout.addWidget(self.scroll_area)

        content = QWidget()
        content.setObjectName("overviewScrollHost")
        self._columns_layout = QBoxLayout(QBoxLayout.Direction.LeftToRight, content)
        self._columns_layout.setContentsMargins(20, 18, 20, 18)
        self._columns_layout.setSpacing(18)
        self.scroll_area.setWidget(content)

        # ==================== Left Column: README Lore Dossier ====================
        lore_card = QFrame()
        lore_card.setObjectName("dossierCard")
        lore_card.setMinimumHeight(280)
        lore_layout = QVBoxLayout(lore_card)
        lore_layout.setContentsMargins(0, 0, 0, 0)
        lore_layout.setSpacing(0)

        lore_head = QFrame()
        lore_head.setObjectName("dossierHeader")
        lore_head_layout = QHBoxLayout(lore_head)
        lore_head_layout.setContentsMargins(16, 10, 16, 10)
        self._lore_title = QLabel("📖 PROJECT LORE")
        self._lore_title.setObjectName("sectionTitle")
        self._lore_file_label = QLabel("README.md")
        self._lore_file_label.setObjectName("mutedText")
        lore_head_layout.addWidget(self._lore_title)
        lore_head_layout.addStretch(1)
        lore_head_layout.addWidget(self._lore_file_label)
        lore_layout.addWidget(lore_head)

        readme_wrap = QVBoxLayout()
        readme_wrap.setContentsMargins(14, 12, 14, 14)
        self.readme_browser = MarkdownRichBrowser(self._tokens)
        self.readme_browser.setObjectName("readmeBrowser")
        self.readme_browser.setOpenExternalLinks(True)
        self.readme_browser.zoom_step_requested.connect(self.zoom_step_requested.emit)
        readme_wrap.addWidget(self.readme_browser)
        lore_layout.addLayout(readme_wrap, 1)

        self._columns_layout.addWidget(lore_card, 7)

        # ==================== Right Column: Quick Launch + Sanctum Status ====================
        right_wrap = QWidget()
        right_col = QVBoxLayout(right_wrap)
        right_col.setContentsMargins(0, 0, 0, 0)
        right_col.setSpacing(16)

        # Card 1: Quick Launch Scripts
        ql_card = QFrame()
        ql_card.setObjectName("dossierCard")
        ql_layout = QVBoxLayout(ql_card)
        ql_layout.setContentsMargins(0, 0, 0, 0)
        ql_layout.setSpacing(0)

        ql_head = QFrame()
        ql_head.setObjectName("dossierHeader")
        ql_head_layout = QHBoxLayout(ql_head)
        ql_head_layout.setContentsMargins(16, 10, 16, 10)
        ql_title = QLabel("⚡ QUICK LAUNCH")
        ql_title.setObjectName("sectionTitle")
        self._view_all_btn = QPushButton("檢視全部 →")
        self._view_all_btn.setProperty("variant", "link")
        self._view_all_btn.clicked.connect(self.view_all_scripts_requested.emit)
        ql_head_layout.addWidget(ql_title)
        ql_head_layout.addStretch(1)
        ql_head_layout.addWidget(self._view_all_btn)
        ql_layout.addWidget(ql_head)

        self._scripts_container = QVBoxLayout()
        self._scripts_container.setContentsMargins(14, 12, 14, 14)
        self._scripts_container.setSpacing(10)
        ql_layout.addLayout(self._scripts_container)
        right_col.addWidget(ql_card)

        # Card 2: Sanctum Status
        status_card = QFrame()
        status_card.setObjectName("dossierCard")
        status_layout = QVBoxLayout(status_card)
        status_layout.setContentsMargins(0, 0, 0, 0)
        status_layout.setSpacing(0)

        status_head = QFrame()
        status_head.setObjectName("dossierHeader")
        status_head_layout = QHBoxLayout(status_head)
        status_head_layout.setContentsMargins(16, 10, 16, 10)
        st_title = QLabel("◈ SANCTUM STATUS")
        st_title.setObjectName("sectionTitle")
        self._sync_pill = QLabel("● Ready")
        status_head_layout.addWidget(st_title)
        status_head_layout.addStretch(1)
        status_head_layout.addWidget(self._sync_pill)
        status_layout.addWidget(status_head)

        st_body = QVBoxLayout()
        st_body.setContentsMargins(16, 14, 16, 14)
        st_body.setSpacing(12)

        commit_heading = QLabel("最近提交 (Latest Commit)")
        commit_heading.setObjectName("mutedText")
        self._commit_subject = QLabel("尚未讀取")
        self._commit_subject.setWordWrap(True)
        self._commit_meta = QLabel("")
        self._commit_meta.setObjectName("monoText")
        st_body.addWidget(commit_heading)
        st_body.addWidget(self._commit_subject)
        st_body.addWidget(self._commit_meta)

        st_body.addWidget(self._make_divider())

        runtime_heading = QLabel("技術棧與圖示來源 (Runtime & Icon)")
        runtime_heading.setObjectName("mutedText")
        self._runtime_label = QLabel("")
        self._runtime_label.setWordWrap(True)
        self._icon_source_label = QLabel("")
        self._icon_source_label.setObjectName("monoText")
        self._icon_source_label.setWordWrap(True)
        st_body.addWidget(runtime_heading)
        st_body.addWidget(self._runtime_label)
        st_body.addWidget(self._icon_source_label)

        st_body.addWidget(self._make_divider())

        path_row = QHBoxLayout()
        path_row.setSpacing(8)
        self.path_edit = QLineEdit()
        self.path_edit.setReadOnly(True)
        self.path_edit.setMinimumWidth(0)
        self.copy_path_btn = QPushButton("Copy")
        self.copy_path_btn.clicked.connect(self._copy_project_path)
        path_row.addWidget(self.path_edit, 1)
        path_row.addWidget(self.copy_path_btn)
        st_body.addLayout(path_row)

        status_layout.addLayout(st_body)
        right_col.addWidget(status_card)
        right_col.addStretch(1)

        self._columns_layout.addWidget(right_wrap, 5)
        self.apply_theme(tokens)

    @property
    def is_stacked(self) -> bool:
        """Return True when columns are stacked vertically for narrow window widths."""
        return self._columns_layout.direction() == QBoxLayout.Direction.TopToBottom

    def sync_responsive_layout(self, width: int | None = None) -> None:
        """Apply responsive stacked vs side-by-side layout for the given or current width."""
        w = width if width is not None and width > 0 else self.width()
        stacked = w < _STACK_BREAKPOINT
        target_dir = (
            QBoxLayout.Direction.TopToBottom if stacked else QBoxLayout.Direction.LeftToRight
        )
        if self._columns_layout.direction() != target_dir:
            self._columns_layout.setDirection(target_dir)
        horiz = 14 if stacked else 20
        self._columns_layout.setContentsMargins(horiz, 14 if stacked else 18, horiz, 18)

    def showEvent(self, event: QShowEvent) -> None:  # noqa: N802
        super().showEvent(event)
        self.sync_responsive_layout()

    def resizeEvent(self, event: QResizeEvent) -> None:  # noqa: N802
        super().resizeEvent(event)
        self.sync_responsive_layout()

    def _make_divider(self) -> QFrame:
        d = QFrame()
        d.setFixedHeight(1)
        d.setStyleSheet(f"background-color: {self._tokens.border_subtle}; border: none;")
        return d

    def set_zoom_percent(self, percent: int) -> None:
        """Scale README Markdown viewer typography and code blocks to match global text zoom."""
        self._zoom_percent = clamp_text_zoom(percent)
        font_px = max(9, round(14 * self._zoom_percent / 100))
        self.readme_browser.setStyleSheet(f"font-size: {font_px}px;")
        self.readme_browser.set_tokens(self._tokens, zoom_percent=self._zoom_percent)

    def apply_theme(self, tokens: ThemeTokens) -> None:
        self._tokens = tokens
        self._lore_title.setStyleSheet(f"color: {tokens.accent_primary};")
        self._sync_pill.setStyleSheet(
            f"color: {tokens.status_success}; font-size: 11px; font-weight: 600;"
        )
        self.set_zoom_percent(self._zoom_percent)
        self._readme_cache_key = None

    def set_project_overview(
        self,
        entry: ProjectEntry,
        *,
        summary: RepoSummary | None,
        commits: Sequence[CommitEntry],
        scripts: Sequence[ProjectScript],
        icon_resolution: ProjectIconResolution,
    ) -> None:
        """Populate README lore, top Quick Launch scripts, and compact Sanctum Status."""
        self._current_path = entry.path
        self.path_edit.setText(str(entry.path))
        self.path_edit.setCursorPosition(0)

        # Cache README parsing so pin/script reorders on the same project stay instant
        readme_name, readme_md = "", ""
        readme_mtime = -1
        for cand in (
            "README.md",
            "README.zh-TW.md",
            "README.zh-Hant.md",
            "readme.md",
            "README.MD",
            "README.txt",
        ):
            p = entry.path / cand
            try:
                if p.is_file():
                    readme_mtime = p.stat().st_mtime_ns
                    readme_name = cand
                    break
            except OSError:
                continue
        cache_key = (str(entry.path), readme_mtime, self._tokens.id)
        if self._readme_cache_key != cache_key:
            self._readme_cache_key = cache_key
            readme_name, readme_md = read_project_readme(entry.path)
            if readme_name:
                self._lore_file_label.setText(readme_name)
                self.readme_browser.set_rich_markdown(
                    readme_md,
                    self._tokens,
                    zoom_percent=self._zoom_percent,
                    base_dir=entry.path,
                )
            else:
                self._lore_file_label.setText("Project Dossier")
                tags = ", ".join(entry.stack_tags) if entry.stack_tags else "General"
                fallback_md = (
                    f"# {entry.name}\n\n"
                    f"此專案尚未建立 `README.md`。\n\n"
                    f"- **分類**：`{entry.category}`\n"
                    f"- **技術棧**：`{tags}`\n"
                    f"- **圖示來源**：`{icon_resolution.source_label}`\n"
                )
                self.readme_browser.set_rich_markdown(
                    fallback_md,
                    self._tokens,
                    zoom_percent=self._zoom_percent,
                    base_dir=entry.path,
                )

        # Quick launch top 3 scripts
        while self._scripts_container.count():
            item = self._scripts_container.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()

        top_scripts = list(scripts)[:3]
        self._view_all_btn.setText(f"檢視全部 ({len(scripts)}) →" if scripts else "前往新增 →")
        if top_scripts:
            for sc in top_scripts:
                row_card = QFrame()
                row_card.setObjectName("scriptRow")
                rl = QHBoxLayout(row_card)
                rl.setContentsMargins(12, 8, 10, 8)
                rl.setSpacing(8)

                info = QVBoxLayout()
                info.setSpacing(2)
                title_row = QHBoxLayout()
                name_lbl = QLabel(sc.display_name)
                nf = name_lbl.font()
                nf.setBold(True)
                name_lbl.setFont(nf)
                name_lbl.setMinimumWidth(0)
                name_lbl.setToolTip(f"原始腳本：{sc.name}" if sc.label else sc.name)
                src_lbl = QLabel(sc.source)
                src_lbl.setObjectName("badgeStack")
                title_row.addWidget(name_lbl)
                title_row.addWidget(src_lbl)
                title_row.addStretch(1)

                cmd_text = " ".join(sc.command)
                cmd_lbl = QLabel(cmd_text)
                cmd_lbl.setObjectName("monoText")
                cmd_lbl.setMinimumWidth(0)
                cmd_lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
                cmd_lbl.setToolTip(cmd_text)
                info.addLayout(title_row)
                info.addWidget(cmd_lbl)
                rl.addLayout(info, 1)

                cmd_list = list(sc.command)
                run_btn = QPushButton("▶ Run")
                run_btn.clicked.connect(
                    lambda _checked=False, c=cmd_list: self.run_script_inline_requested.emit(c)
                )
                term_btn = QPushButton("↗ Term")
                term_btn.setProperty("variant", "primary" if sc.prefer_terminal else "")
                term_btn.clicked.connect(
                    lambda _checked=False, c=cmd_list: self.run_script_terminal_requested.emit(c)
                )
                rl.addWidget(run_btn)
                rl.addWidget(term_btn)
                self._scripts_container.addWidget(row_card)
        else:
            empty_btn = QPushButton("尚未偵測到腳本 · 前往 Scripts & Env 新增 →")
            empty_btn.setProperty("variant", "link")
            empty_btn.clicked.connect(self.view_all_scripts_requested.emit)
            self._scripts_container.addWidget(empty_btn, 0, Qt.AlignmentFlag.AlignLeft)

        # Sanctum status card
        if summary is None:
            self._sync_pill.setText("○ Loading")
            self._sync_pill.setStyleSheet(f"color: {self._tokens.text_muted};")
            self._commit_subject.setText("正在讀取專案 Git 狀態…")
            self._commit_meta.setText("")
        elif not summary.is_repo:
            self._sync_pill.setText("○ Non-Git")
            self._sync_pill.setStyleSheet(f"color: {self._tokens.text_muted};")
            self._commit_subject.setText("此專案不是 Git 倉庫")
            self._commit_meta.setText("仍可使用 Overview / Files / Scripts & Env")
        elif commits:
            latest = commits[0]
            self._sync_pill.setText(
                f"● {summary.changed_count} changed" if summary.changed_count > 0 else "● Clean"
            )
            pill_color = (
                self._tokens.status_warning
                if summary.changed_count > 0
                else self._tokens.status_success
            )
            self._sync_pill.setStyleSheet(f"color: {pill_color}; font-weight: 600;")
            self._commit_subject.setText(latest.subject)
            self._commit_meta.setText(f"{latest.short_hash} · {latest.relative_date}")
        else:
            self._sync_pill.setText("○ 0 commits")
            self._sync_pill.setStyleSheet(f"color: {self._tokens.text_muted};")
            self._commit_subject.setText("倉庫尚未建立任何 Commit")
            self._commit_meta.setText("可前往 Changes 分頁建立首個 Commit")

        tags_text = " · ".join(entry.stack_tags) if entry.stack_tags else "General"
        self._runtime_label.setText(f"{tags_text}   ·   Category: {entry.category}")
        self._icon_source_label.setText(f"Icon: {icon_resolution.source_label}")

    def _copy_project_path(self) -> None:
        if self._current_path is None:
            return
        cb = QApplication.clipboard()
        if cb is not None:
            cb.setText(str(self._current_path))
        self.status_message.emit(f"已複製專案路徑：{self._current_path}", "info")
