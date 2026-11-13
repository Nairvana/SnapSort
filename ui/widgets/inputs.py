from __future__ import annotations

from PyQt6.QtCore import QRect, Qt
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import (
    QComboBox,
    QDoubleSpinBox,
    QSpinBox,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
)

from ui.theme import current_tokens


class _NoWheel:
    """Value changes only by keyboard or dropdown; the wheel scrolls the page."""

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def wheelEvent(self, event) -> None:  # noqa: N802
        event.ignore()


class _PopupItemDelegate(QStyledItemDelegate):
    """Paints popup rows with theme tokens; the app palette would otherwise win."""

    def paint(self, painter, option, index) -> None:
        tokens = current_tokens()
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)

        painter.save()
        painter.fillRect(opt.rect, QColor(tokens.card))

        selected = bool(opt.state & QStyle.StateFlag.State_Selected)
        hovered = bool(opt.state & QStyle.StateFlag.State_MouseOver)
        body = QRect(opt.rect).adjusted(2, 1, -2, -1)
        if selected or hovered:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(
                QColor(tokens.accent_soft if selected else tokens.hover)
            )
            painter.drawRoundedRect(body, 4, 4)

        painter.setFont(opt.font)
        painter.setPen(QColor(tokens.text))
        painter.drawText(
            body.adjusted(8, 0, -8, 0),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            opt.text,
        )
        painter.restore()


class QuietSpinBox(_NoWheel, QSpinBox):
    pass


class QuietDoubleSpinBox(_NoWheel, QDoubleSpinBox):
    pass


class QuietComboBox(_NoWheel, QComboBox):
    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.setItemDelegate(_PopupItemDelegate(self))
