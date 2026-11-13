from __future__ import annotations

from PyQt6.QtCore import QPointF, QRectF
from PyQt6.QtGui import QColor, QLinearGradient, QPainter, QRadialGradient
from PyQt6.QtWidgets import QWidget

from ui.theme import current_tokens

_BLOBS = (
    (0.14, 0.16, 0.40, (54, 108, 255, 54)),
    (0.86, 0.10, 0.34, (56, 189, 248, 48)),
    (0.78, 0.86, 0.44, (150, 120, 255, 50)),
    (0.06, 0.88, 0.38, (45, 210, 190, 36)),
)


class GlassBackdrop(QWidget):
    """Aurora wash that the frosted panels float above in glass mode."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._mode = current_tokens().mode

    def set_mode(self, mode: str) -> None:
        if mode != self._mode:
            self._mode = mode
            self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        rect = QRectF(self.rect())
        if self._mode != "glass":
            painter.fillRect(rect, QColor(current_tokens().window))
            painter.end()
            return

        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        base = QLinearGradient(rect.topLeft(), rect.bottomRight())
        base.setColorAt(0.0, QColor("#F8FBFF"))
        base.setColorAt(0.55, QColor("#EAF1FC"))
        base.setColorAt(1.0, QColor("#E1EBFA"))
        painter.fillRect(rect, base)

        span = max(self.width(), self.height())
        for fx, fy, fr, (red, green, blue, alpha) in _BLOBS:
            center = QPointF(self.width() * fx, self.height() * fy)
            glow = QRadialGradient(center, span * fr)
            glow.setColorAt(0.0, QColor(red, green, blue, alpha))
            glow.setColorAt(0.62, QColor(red, green, blue, alpha // 3))
            glow.setColorAt(1.0, QColor(red, green, blue, 0))
            painter.fillRect(rect, glow)

        sheen = QLinearGradient(0.0, 0.0, 0.0, self.height() * 0.55)
        sheen.setColorAt(0.0, QColor(255, 255, 255, 110))
        sheen.setColorAt(1.0, QColor(255, 255, 255, 0))
        painter.fillRect(
            QRectF(0.0, 0.0, self.width(), self.height() * 0.55), sheen
        )
        painter.end()
