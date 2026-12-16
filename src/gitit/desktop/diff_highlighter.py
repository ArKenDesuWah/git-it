"""Theme-driven QSyntaxHighlighter for unified Git diffs."""

from __future__ import annotations

from PySide6.QtGui import QColor, QFont, QSyntaxHighlighter, QTextCharFormat, QTextDocument

from gitit.theme import ThemeTokens


class UnifiedDiffHighlighter(QSyntaxHighlighter):
    """Highlights unified diff lines using semantic colors from ThemeTokens."""

    def __init__(self, document: QTextDocument, tokens: ThemeTokens) -> None:
        super().__init__(document)
        self._tokens = tokens
        self._rebuild_formats()

    def update_theme(self, tokens: ThemeTokens) -> None:
        """Recompute line formats when the user switches theme."""
        self._tokens = tokens
        self._rebuild_formats()
        self.rehighlight()

    def _rebuild_formats(self) -> None:
        t = self._tokens

        self._fmt_add = QTextCharFormat()
        self._fmt_add.setForeground(QColor(t.diff_add_fg))
        self._fmt_add.setBackground(QColor(t.diff_add_bg))

        self._fmt_del = QTextCharFormat()
        self._fmt_del.setForeground(QColor(t.diff_del_fg))
        self._fmt_del.setBackground(QColor(t.diff_del_bg))

        self._fmt_hunk = QTextCharFormat()
        self._fmt_hunk.setForeground(QColor(t.diff_hunk_fg))
        self._fmt_hunk.setBackground(QColor(t.diff_hunk_bg))
        self._fmt_hunk.setFontWeight(QFont.Weight.DemiBold)

        self._fmt_meta = QTextCharFormat()
        self._fmt_meta.setForeground(QColor(t.text_muted))
        self._fmt_meta.setFontWeight(QFont.Weight.DemiBold)

    def highlightBlock(self, text: str) -> None:  # noqa: N802 (Qt override)
        if not text:
            return
        if text.startswith("@@"):
            self.setFormat(0, len(text), self._fmt_hunk)
        elif text.startswith(("diff --git", "index ", "--- ", "+++ ", "# --- ", "new file")):
            self.setFormat(0, len(text), self._fmt_meta)
        elif text.startswith("+"):
            self.setFormat(0, len(text), self._fmt_add)
        elif text.startswith("-"):
            self.setFormat(0, len(text), self._fmt_del)
