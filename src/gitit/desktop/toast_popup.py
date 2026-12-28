"""Non-intrusive floating toast popup widget replacing layout-shifting inline banners."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QEnterEvent
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

_TONE_GLYPHS: dict[str, str] = {
    "info": "✦",
    "success": "✔",
    "warning": "⚠",
    "error": "✖",
}

_AUTO_DISMISS_MS: dict[str, int] = {
    "info": 4000,
    "success": 4000,
    "warning": 6500,
}


class ToastPopup(QFrame):
    """Floating overlay notification card anchored at bottom-right with zero layout shift."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("toastPopup")
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setVisible(False)

        self._tone = "info"
        self._retry_action: Callable[[], None] | None = None
        self._hovered = False

        self._dismiss_timer = QTimer(self)
        self._dismiss_timer.setSingleShot(True)
        self._dismiss_timer.timeout.connect(self._on_auto_dismiss_timeout)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(14, 10, 12, 10)
        outer.setSpacing(8)

        row = QHBoxLayout()
        row.setSpacing(8)

        self._tone_label = QLabel("✦")
        self._tone_label.setObjectName("toastToneGlyph")
        self._tone_label.setFixedWidth(18)
        self._tone_label.setAlignment(Qt.AlignmentFlag.AlignCenter | Qt.AlignmentFlag.AlignTop)

        self._message_label = QLabel("")
        self._message_label.setWordWrap(True)
        self._message_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)

        self._retry_btn = QPushButton("重試")
        self._retry_btn.setVisible(False)
        self._retry_btn.clicked.connect(self._on_retry_clicked)

        self._detail_toggle_btn = QPushButton("詳情 ▾")
        self._detail_toggle_btn.setVisible(False)
        self._detail_toggle_btn.clicked.connect(self._toggle_detail)

        self.close_btn = QPushButton("✕")
        self.close_btn.setObjectName("toastCloseBtn")
        self.close_btn.setToolTip("關閉通知")
        self.close_btn.clicked.connect(self.dismiss)

        row.addWidget(self._tone_label, 0, Qt.AlignmentFlag.AlignTop)
        row.addWidget(self._message_label, 1, Qt.AlignmentFlag.AlignVCenter)
        row.addWidget(self._retry_btn, 0, Qt.AlignmentFlag.AlignVCenter)
        row.addWidget(self._detail_toggle_btn, 0, Qt.AlignmentFlag.AlignVCenter)
        row.addWidget(self.close_btn, 0, Qt.AlignmentFlag.AlignTop)
        outer.addLayout(row)

        self._detail_viewer = QPlainTextEdit()
        self._detail_viewer.setObjectName("errorDetailViewer")
        self._detail_viewer.setReadOnly(True)
        self._detail_viewer.setMaximumHeight(120)
        self._detail_viewer.setVisible(False)
        outer.addWidget(self._detail_viewer)

    @property
    def message_text(self) -> str:
        """Return the currently displayed notification message."""
        return self._message_label.text()

    @property
    def tone(self) -> str:
        """Return the active notification tone (`info`, `success`, `warning`, `error`)."""
        return self._tone

    def show_toast(
        self,
        message: str,
        *,
        tone: str = "info",
        detail: str | None = None,
        retry: Callable[[], None] | None = None,
    ) -> None:
        """Show or update the floating popup notification without altering parent layout."""
        clean_tone = tone if tone in _TONE_GLYPHS else "info"
        self._tone = clean_tone
        self._tone_label.setText(_TONE_GLYPHS[clean_tone])
        self._message_label.setText(message)

        self.setProperty("tone", clean_tone)
        self.style().unpolish(self)
        self.style().polish(self)
        self._tone_label.style().unpolish(self._tone_label)
        self._tone_label.style().polish(self._tone_label)

        clean_detail = detail.strip() if detail else ""
        self._detail_viewer.setPlainText(clean_detail)
        self._detail_viewer.setVisible(False)
        self._detail_toggle_btn.setText("詳情 ▾")
        self._detail_toggle_btn.setVisible(bool(clean_detail))

        self._retry_action = retry
        self._retry_btn.setVisible(retry is not None)

        self.setVisible(True)
        self.reposition()
        self.raise_()
        self._schedule_auto_dismiss()

    def dismiss(self) -> None:
        """Hide the popup and clear pending timers and retry callbacks."""
        self._dismiss_timer.stop()
        self._retry_action = None
        self._detail_viewer.setVisible(False)
        self.setVisible(False)

    def shutdown(self) -> None:
        """Stop timers cleanly during parent window teardown."""
        self._dismiss_timer.stop()

    def reposition(self) -> None:
        """Anchor popup flush to the parent's bottom-right corner above footer chrome."""
        parent = self.parentWidget()
        if parent is None:
            return
        max_w = min(460, max(280, parent.width() - 48))
        self.setFixedWidth(max_w)
        layout = self.layout()
        if layout is not None:
            layout.activate()
        target_h = max(44, self.sizeHint().height())
        if self.hasHeightForWidth():
            target_h = max(target_h, self.heightForWidth(max_w))
        self.resize(max_w, target_h)
        x = max(12, parent.width() - max_w - 24)
        y = max(52, parent.height() - target_h - 36)
        self.move(x, y)

    def _schedule_auto_dismiss(self) -> None:
        self._dismiss_timer.stop()
        if self._hovered or self._detail_viewer.isVisible() or self._retry_action is not None:
            return
        timeout_ms = _AUTO_DISMISS_MS.get(self._tone)
        if timeout_ms:
            self._dismiss_timer.start(timeout_ms)

    def _on_auto_dismiss_timeout(self) -> None:
        if not self._hovered and not self._detail_viewer.isVisible() and self._retry_action is None:
            self.dismiss()

    def _toggle_detail(self) -> None:
        visible = not self._detail_viewer.isVisible()
        self._detail_viewer.setVisible(visible)
        self._detail_toggle_btn.setText("收合 ▴" if visible else "詳情 ▾")
        self.reposition()
        self._schedule_auto_dismiss()

    def _on_retry_clicked(self) -> None:
        action = self._retry_action
        self.dismiss()
        if action is not None:
            action()

    def enterEvent(self, event: QEnterEvent) -> None:  # noqa: N802
        self._hovered = True
        self._dismiss_timer.stop()
        super().enterEvent(event)

    def leaveEvent(self, event: object) -> None:  # noqa: N802
        self._hovered = False
        self._schedule_auto_dismiss()
        super().leaveEvent(event)  # type: ignore[arg-type]
