from __future__ import annotations

from PyQt6.QtCore import QRect, Qt
from PyQt6.QtGui import QColor, QFont
from PyQt6.QtWidgets import QStyleOptionViewItem, QStyledItemDelegate

from ui.theme import current_tokens

_GROUP_GAP = 26


class NavDelegate(QStyledItemDelegate):
    """Flat navigation list that paints section captions above marked rows."""

    def __init__(self, groups: dict[int, str], parent=None) -> None:
        super().__init__(parent)
        self._groups = dict(groups)

    def sizeHint(self, option, index):  # noqa: N802
        size = super().sizeHint(option, index)
        size.setHeight(max(size.height(), 34) + (self._gap(index.row())))
        return size

    def paint(self, painter, option, index) -> None:
        gap = self._gap(index.row())
        if gap:
            tokens = current_tokens()
            rect = option.rect
            painter.save()
            font = QFont(option.font)
            font.setPixelSize(11)
            font.setBold(True)
            painter.setFont(font)
            painter.setPen(QColor(tokens.text_muted))
            painter.drawText(
                QRect(rect.left() + 20, rect.top(), rect.width() - 30, gap - 6),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignBottom,
                self._groups[index.row()],
            )
            painter.restore()

        shifted = QStyleOptionViewItem(option)
        shifted.rect = option.rect.adjusted(0, gap, 0, 0)
        super().paint(painter, shifted, index)

    def _gap(self, row: int) -> int:
        return _GROUP_GAP if row in self._groups else 0
