from __future__ import annotations

from PyQt6.QtCore import QPointF, QRectF
from PyQt6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QRadialGradient
from PyQt6.QtWidgets import QWidget

from ui.theme import current_tokens

_WINDOW_RADIUS = 14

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
        self._rounded = True

    def set_mode(self, mode: str) -> None:
        if mode != self._mode:
            self._mode = mode
            self.update()

    def set_rounded(self, rounded: bool) -> None:
        if rounded != self._rounded:
            self._rounded = rounded
            self.update()

    def _clip_path(self) -> QPainterPath:
        width = float(self.width())
        height = float(self.height())
        radius = min(float(_WINDOW_RADIUS), width / 2, height / 2) if self._rounded else 0.0
        # Overshoot the square bottom edge so fractional DPI scaling cannot leave
        # a partially transparent row between the backdrop and the status bar.
        bottom = height + 2.0
        path = QPainterPath()
        path.moveTo(0.0, bottom)
        path.lineTo(0.0, radius)
        path.quadTo(0.0, 0.0, radius, 0.0)
        path.lineTo(width - radius, 0.0)
        path.quadTo(width, 0.0, width, radius)
        path.lineTo(width, bottom)
        path.closeSubpath()
        return path

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setClipPath(self._clip_path())
        rect = QRectF(self.rect())
        if self._mode != "glass":
            painter.fillRect(rect, QColor(current_tokens().window))
            painter.end()
            return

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
