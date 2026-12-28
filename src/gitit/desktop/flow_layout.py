"""Reusable wrapping FlowLayout for responsive filter chips and tool button rows."""

from __future__ import annotations

from PySide6.QtCore import QPoint, QRect, QSize, Qt
from PySide6.QtWidgets import QLayout, QLayoutItem, QSizePolicy, QWidget


class FlowLayout(QLayout):
    """Lays out child widgets left-to-right and wraps cleanly onto additional rows."""

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        margin: int = 0,
        h_spacing: int = 8,
        v_spacing: int = 8,
        align_right: bool = False,
    ) -> None:
        super().__init__(parent)
        self._items: list[QLayoutItem] = []
        self._h_space = h_spacing
        self._v_space = v_spacing
        self._align_right = align_right
        self.setContentsMargins(margin, margin, margin, margin)

    def set_align_right(self, align_right: bool) -> None:
        if self._align_right != align_right:
            self._align_right = align_right
            self.invalidate()

    def __del__(self) -> None:
        while self._items:
            self.takeAt(0)

    def addItem(self, item: QLayoutItem) -> None:  # noqa: N802
        self._items.append(item)

    def horizontalSpacing(self) -> int:  # noqa: N802
        return self._h_space

    def verticalSpacing(self) -> int:  # noqa: N802
        return self._v_space

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, index: int) -> QLayoutItem | None:  # noqa: N802
        if 0 <= index < len(self._items):
            return self._items[index]
        return None

    def takeAt(self, index: int) -> QLayoutItem | None:  # noqa: N802
        if 0 <= index < len(self._items):
            return self._items.pop(index)
        return None

    def expandingDirections(self) -> Qt.Orientation:  # noqa: N802
        return Qt.Orientation(0)

    def hasHeightForWidth(self) -> bool:  # noqa: N802
        return True

    def heightForWidth(self, width: int) -> int:  # noqa: N802
        return self._do_layout(QRect(0, 0, max(1, width), 0), test_only=True)

    def setGeometry(self, rect: QRect) -> None:  # noqa: N802
        super().setGeometry(rect)
        self._do_layout(rect, test_only=False)

    def sizeHint(self) -> QSize:  # noqa: N802
        total_width = 0
        max_height = 0
        prev_spacing = 0
        seen_any = False
        for item in self._items:
            if not self._is_visible_item(item):
                continue
            hint = item.sizeHint()
            if seen_any:
                total_width += prev_spacing
            total_width += hint.width()
            max_height = max(max_height, hint.height())
            prev_spacing = self._spacing_for(item, Qt.Orientation.Horizontal)
            seen_any = True
        margins = self.contentsMargins()
        return QSize(
            total_width + margins.left() + margins.right(),
            max_height + margins.top() + margins.bottom(),
        )

    @staticmethod
    def _is_visible_item(item: QLayoutItem) -> bool:
        if item.isEmpty():
            return False
        widget = item.widget()
        return widget is None or not widget.isHidden()

    def minimumSize(self) -> QSize:  # noqa: N802
        size = QSize()
        for item in self._items:
            if not self._is_visible_item(item):
                continue
            size = size.expandedTo(item.minimumSize())
        margins = self.contentsMargins()
        size += QSize(margins.left() + margins.right(), margins.top() + margins.bottom())
        return size

    def _spacing_for(self, item: QLayoutItem, orientation: Qt.Orientation) -> int:
        widget = item.widget()
        if widget is None:
            return self._h_space if orientation == Qt.Orientation.Horizontal else self._v_space
        if orientation == Qt.Orientation.Horizontal:
            if self._h_space >= 0:
                return self._h_space
            return widget.style().layoutSpacing(
                QSizePolicy.ControlType.PushButton,
                QSizePolicy.ControlType.PushButton,
                Qt.Orientation.Horizontal,
            )
        if self._v_space >= 0:
            return self._v_space
        return widget.style().layoutSpacing(
            QSizePolicy.ControlType.PushButton,
            QSizePolicy.ControlType.PushButton,
            Qt.Orientation.Vertical,
        )

    def _do_layout(self, rect: QRect, *, test_only: bool) -> int:
        margins = self.contentsMargins()
        effective = rect.adjusted(
            margins.left(), margins.top(), -margins.right(), -margins.bottom()
        )
        rows: list[tuple[list[tuple[QLayoutItem, QSize, int]], int, int, int]] = []
        current_items: list[tuple[QLayoutItem, QSize, int]] = []
        next_rel_x = 0
        row_height = 0
        row_v_space = 0

        for item in self._items:
            if not self._is_visible_item(item):
                continue
            hint = item.sizeHint()
            space_x = self._spacing_for(item, Qt.Orientation.Horizontal)
            space_y = self._spacing_for(item, Qt.Orientation.Vertical)
            rel_x = next_rel_x
            if current_items and rel_x + hint.width() > effective.width():
                _last_item, last_hint, last_x = current_items[-1]
                rows.append((current_items, last_x + last_hint.width(), row_height, row_v_space))
                current_items = []
                next_rel_x = 0
                row_height = 0
                row_v_space = 0
                rel_x = 0

            current_items.append((item, hint, rel_x))
            next_rel_x = rel_x + hint.width() + space_x
            row_height = max(row_height, hint.height())
            row_v_space = max(row_v_space, space_y)

        if current_items:
            _last_item, last_hint, last_x = current_items[-1]
            rows.append((current_items, last_x + last_hint.width(), row_height, row_v_space))

        y = effective.y()
        for row_idx, (row_items, used_width, height, v_space) in enumerate(rows):
            if self._align_right:
                start_x = max(effective.x(), effective.x() + effective.width() - used_width)
            else:
                start_x = effective.x()
            if not test_only:
                for item, hint, rel_x in row_items:
                    item.setGeometry(QRect(QPoint(start_x + rel_x, y), hint))
            y += height
            if row_idx < len(rows) - 1:
                y += v_space

        return y - rect.y() + margins.bottom()
