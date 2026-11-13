from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QColor, QFont, QPainter
from PyQt6.QtWidgets import QTableView, QTableWidget, QTreeView, QTreeWidget

from ui.theme import current_tokens


def _row_count(view) -> int:
    if isinstance(view, QTreeWidget):
        return view.topLevelItemCount()
    if isinstance(view, QTableWidget):
        return view.rowCount()
    model = view.model()
    return 0 if model is None else model.rowCount()


class _EmptyHintMixin:
    _empty_text = ""

    def set_empty_text(self, text: str) -> None:
        self._empty_text = text
        self.viewport().update()

    def paintEvent(self, event) -> None:  # noqa: N802
        super().paintEvent(event)
        if not self._empty_text or _row_count(self):
            return
        painter = QPainter(self.viewport())
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        font = QFont(self.font())
        font.setPixelSize(13)
        painter.setFont(font)
        painter.setPen(QColor(current_tokens().text_muted))
        rect = self.viewport().rect().adjusted(28, 0, -28, 0)
        painter.drawText(
            rect,
            Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap,
            self._empty_text,
        )


class EmptyTableView(_EmptyHintMixin, QTableView):
    pass


class EmptyTableWidget(_EmptyHintMixin, QTableWidget):
    pass


class EmptyTreeView(_EmptyHintMixin, QTreeView):
    pass


class EmptyTreeWidget(_EmptyHintMixin, QTreeWidget):
    pass
