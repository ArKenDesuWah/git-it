"""Streaming ANSI escape sequence parser and QPlainTextEdit renderer for live console output."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace

from PySide6.QtGui import QColor, QFont, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import QPlainTextEdit

from gitit.theme import ThemeTokens

_MAX_PENDING_LEN = 256

# Standard 16-color terminal palettes tuned for readability on dark and light surfaces.
ANSI_DARK_PALETTE: tuple[str, ...] = (
    "#484F58",  # 0 black (brightened slightly for dark background visibility)
    "#F85149",  # 1 red
    "#3FB950",  # 2 green
    "#E3B341",  # 3 yellow
    "#58A6FF",  # 4 blue
    "#BC8CFF",  # 5 magenta
    "#39C5CF",  # 6 cyan
    "#D2D8E0",  # 7 white
    "#6E7681",  # 8 bright black
    "#FF7B72",  # 9 bright red
    "#56D364",  # 10 bright green
    "#F2CC60",  # 11 bright yellow
    "#79C0FF",  # 12 bright blue
    "#D2A8FF",  # 13 bright magenta
    "#56D4DD",  # 14 bright cyan
    "#F0F6FC",  # 15 bright white
)

ANSI_LIGHT_PALETTE: tuple[str, ...] = (
    "#24292F",  # 0 black
    "#CF222E",  # 1 red
    "#1A7F37",  # 2 green
    "#9A6700",  # 3 yellow
    "#0969DA",  # 4 blue
    "#8250DF",  # 5 magenta
    "#0E7490",  # 6 cyan
    "#57606A",  # 7 white
    "#6E7781",  # 8 bright black
    "#A40E26",  # 9 bright red
    "#116329",  # 10 bright green
    "#7D4E00",  # 11 bright yellow
    "#218BFF",  # 12 bright blue
    "#A475F9",  # 13 bright magenta
    "#0891B2",  # 14 bright cyan
    "#8C959F",  # 15 bright white
)

_CUBE_LEVELS: tuple[int, ...] = (0, 95, 135, 175, 215, 255)


@dataclass(frozen=True)
class AnsiStyle:
    """Resolved SGR style state attached to a span of console text."""

    fg: str | None = None
    bg: str | None = None
    bold: bool = False
    dim: bool = False
    italic: bool = False
    underline: bool = False
    strikethrough: bool = False


@dataclass(frozen=True)
class AnsiSpan:
    """A plain text chunk paired with its active style and optional line-overwrite flag."""

    text: str
    style: AnsiStyle
    carriage_return: bool = False


def xterm_256_to_hex(index: int, *, dark: bool = True) -> str:
    """Convert an xterm 256-color index (0..255) into a `#RRGGBB` hex string."""
    idx = max(0, min(255, index))
    if idx < 16:
        palette = ANSI_DARK_PALETTE if dark else ANSI_LIGHT_PALETTE
        return palette[idx]
    if idx < 232:
        cube = idx - 16
        r = _CUBE_LEVELS[cube // 36]
        g = _CUBE_LEVELS[(cube % 36) // 6]
        b = _CUBE_LEVELS[cube % 6]
        return f"#{r:02x}{g:02x}{b:02x}"
    gray = 8 + (idx - 232) * 10
    return f"#{gray:02x}{gray:02x}{gray:02x}"


def _resolve_color(color_spec: str | None, *, dark: bool) -> QColor | None:
    if not color_spec:
        return None
    if color_spec.startswith("ansi:"):
        try:
            idx = int(color_spec[5:])
        except ValueError:
            return None
        palette = ANSI_DARK_PALETTE if dark else ANSI_LIGHT_PALETTE
        if 0 <= idx < len(palette):
            return QColor(palette[idx])
        return QColor(xterm_256_to_hex(idx, dark=dark))
    qcolor = QColor(color_spec)
    return qcolor if qcolor.isValid() else None


class AnsiStreamParser:
    """Incremental ANSI/VT sequence parser safe for arbitrary streaming chunk boundaries."""

    def __init__(self) -> None:
        self._style = AnsiStyle()
        self._pending = ""
        self._pending_cr = False

    @property
    def current_style(self) -> AnsiStyle:
        """Return the currently active SGR style."""
        return self._style

    def reset(self) -> None:
        """Clear accumulated style state and any buffered escape fragment."""
        self._style = AnsiStyle()
        self._pending = ""
        self._pending_cr = False

    def flush(self) -> list[AnsiSpan]:
        """Finalize any buffered state at process exit without leaking raw ESC bytes."""
        self._pending = ""
        self._pending_cr = False
        return []

    def feed(self, chunk: str) -> list[AnsiSpan]:
        """Parse `chunk`, preserving style and incomplete escapes across calls."""
        if not chunk:
            return []
        data = self._pending + chunk
        self._pending = ""

        spans: list[AnsiSpan] = []
        buf: list[str] = []
        n = len(data)
        i = 0

        def _flush_buf() -> None:
            if not buf:
                return
            text = "".join(buf)
            buf.clear()
            spans.append(
                AnsiSpan(
                    text=text,
                    style=self._style,
                    carriage_return=self._pending_cr,
                )
            )
            self._pending_cr = False

        while i < n:
            ch = data[i]

            if ch == "\x1b":
                if i + 1 >= n:
                    self._pending = data[i:]
                    break
                nxt = data[i + 1]
                if nxt == "[":
                    j = i + 2
                    while j < n and not (0x40 <= ord(data[j]) <= 0x7E):
                        j += 1
                    if j >= n:
                        if n - i <= _MAX_PENDING_LEN:
                            self._pending = data[i:]
                            break
                        i += 1
                        continue
                    _flush_buf()
                    if data[j] == "m":
                        self._apply_sgr(data[i + 2 : j])
                    i = j + 1
                    continue
                if nxt == "]":
                    j = i + 2
                    end_idx = -1
                    while j < n:
                        if data[j] == "\x07":
                            end_idx = j + 1
                            break
                        if data[j] == "\x1b" and j + 1 < n and data[j + 1] == "\\":
                            end_idx = j + 2
                            break
                        j += 1
                    if end_idx < 0:
                        if n - i <= _MAX_PENDING_LEN:
                            self._pending = data[i:]
                            break
                        i += 1
                        continue
                    i = end_idx
                    continue
                if nxt in ("(", ")", "*", "+", "-", ".", "/", "%", "#"):
                    if i + 2 >= n:
                        self._pending = data[i:]
                        break
                    i += 3
                    continue
                i += 2
                continue

            if ch == "\r":
                _flush_buf()
                if i + 1 < n:
                    if data[i + 1] == "\n":
                        buf.append("\n")
                        self._pending_cr = False
                        i += 2
                    else:
                        self._pending_cr = True
                        i += 1
                else:
                    self._pending_cr = True
                    i += 1
                continue

            if ch == "\n":
                if self._pending_cr:
                    self._pending_cr = False
                buf.append("\n")
                i += 1
                continue

            if ch in ("\x00", "\x07"):
                i += 1
                continue

            if self._pending_cr:
                # Flush so this span starts cleanly with carriage_return=True
                _flush_buf()
            buf.append(ch)
            i += 1

        _flush_buf()
        return spans

    def _apply_sgr(self, raw_params: str) -> None:
        if not raw_params:
            self._style = AnsiStyle()
            return

        codes: list[int] = []
        for part in raw_params.split(";"):
            head = part.split(":", 1)[0].strip()
            if not head:
                codes.append(0)
                continue
            try:
                codes.append(int(head))
            except ValueError:
                continue

        style = self._style
        idx = 0
        count = len(codes)
        while idx < count:
            code = codes[idx]
            if code == 0:
                style = AnsiStyle()
            elif code == 1:
                style = replace(style, bold=True)
            elif code == 2:
                style = replace(style, dim=True)
            elif code == 3:
                style = replace(style, italic=True)
            elif code == 4:
                style = replace(style, underline=True)
            elif code == 9:
                style = replace(style, strikethrough=True)
            elif code == 22:
                style = replace(style, bold=False, dim=False)
            elif code == 23:
                style = replace(style, italic=False)
            elif code == 24:
                style = replace(style, underline=False)
            elif code == 29:
                style = replace(style, strikethrough=False)
            elif 30 <= code <= 37:
                style = replace(style, fg=f"ansi:{code - 30}")
            elif code == 39:
                style = replace(style, fg=None)
            elif 40 <= code <= 47:
                style = replace(style, bg=f"ansi:{code - 40}")
            elif code == 49:
                style = replace(style, bg=None)
            elif 90 <= code <= 97:
                style = replace(style, fg=f"ansi:{code - 90 + 8}")
            elif 100 <= code <= 107:
                style = replace(style, bg=f"ansi:{code - 100 + 8}")
            elif code in (38, 48) and idx + 1 < count:
                mode = codes[idx + 1]
                target = "fg" if code == 38 else "bg"
                if mode == 5 and idx + 2 < count:
                    color_idx = codes[idx + 2]
                    if 0 <= color_idx < 16:
                        spec = f"ansi:{color_idx}"
                    else:
                        spec = xterm_256_to_hex(color_idx)
                    style = replace(style, **{target: spec})
                    idx += 2
                elif mode == 2 and idx + 4 < count:
                    r = max(0, min(255, codes[idx + 2]))
                    g = max(0, min(255, codes[idx + 3]))
                    b = max(0, min(255, codes[idx + 4]))
                    style = replace(style, **{target: f"#{r:02x}{g:02x}{b:02x}"})
                    idx += 4
            idx += 1

        self._style = style


def build_char_format(style: AnsiStyle, tokens: ThemeTokens) -> QTextCharFormat:
    """Translate an `AnsiStyle` into a Qt `QTextCharFormat` using active theme tokens."""
    dark = tokens.mode == "dark"
    fmt = QTextCharFormat()

    fg_color = _resolve_color(style.fg, dark=dark)
    if fg_color is None:
        fg_color = QColor(tokens.text_muted if style.dim else tokens.text_primary)
    elif style.dim:
        fg_color = QColor(fg_color)
        fg_color.setAlpha(165)
    fmt.setForeground(fg_color)

    bg_color = _resolve_color(style.bg, dark=dark)
    if bg_color is not None:
        fmt.setBackground(bg_color)

    fmt.setFontWeight(QFont.Weight.Bold if style.bold else QFont.Weight.Normal)
    fmt.setFontItalic(style.italic)
    fmt.setFontUnderline(style.underline)
    fmt.setFontStrikeOut(style.strikethrough)
    return fmt


def append_ansi_spans(
    viewer: QPlainTextEdit,
    spans: Sequence[AnsiSpan],
    *,
    tokens: ThemeTokens,
) -> None:
    """Append styled ANSI spans to a `QPlainTextEdit`, supporting `\\r` line overwrites."""
    if not spans:
        return
    cursor = viewer.textCursor()
    cursor.movePosition(QTextCursor.MoveOperation.End)
    for span in spans:
        if span.carriage_return:
            cursor.movePosition(QTextCursor.MoveOperation.StartOfBlock)
            cursor.movePosition(
                QTextCursor.MoveOperation.EndOfBlock,
                QTextCursor.MoveMode.KeepAnchor,
            )
            cursor.removeSelectedText()
        if span.text:
            fmt = build_char_format(span.style, tokens)
            cursor.insertText(span.text, fmt)
    viewer.setTextCursor(cursor)
    viewer.ensureCursorVisible()
