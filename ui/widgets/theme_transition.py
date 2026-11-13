from __future__ import annotations

from PyQt6.QtCore import (
    QEasingCurve,
    QPointF,
    QPropertyAnimation,
    QRectF,
    Qt,
    pyqtProperty,
    pyqtSignal,
)
from PyQt6.QtGui import QColor, QImage, QLinearGradient, QPainter, QPixmap
from PyQt6.QtWidgets import QWidget

_FEATHER = 40


class ThemeWipe(QWidget):
    """Covers the window with the old theme and reveals the new one left to right."""

    finished = pyqtSignal()

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._pixmap = QPixmap()
        self._progress = 0.0
        self._animation = QPropertyAnimation(self, b"progress", self)
        self._animation.setDuration(320)
        self._animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._animation.finished.connect(self._on_finished)

    def set_snapshot(self, pixmap: QPixmap) -> None:
        self._pixmap = pixmap
        self.update()

    @pyqtProperty(float)
    def progress(self) -> float:
        return self._progress

    @progress.setter
    def progress(self, value: float) -> None:
        self._progress = value
        self.update()

    def reveal(self) -> None:
        self._animation.stop()
        self._animation.setStartValue(0.0)
        self._animation.setEndValue(1.0)
        self._animation.start()

    def paintEvent(self, event) -> None:  # noqa: N802
        if self._pixmap.isNull():
            return
        width, height = self.width(), self.height()
        offset = int(width * self._progress)
        if offset >= width:
            return

        painter = QPainter(self)
        start = max(0, offset - _FEATHER)
        band = offset - start
        if band > 0:
            painter.drawImage(QPointF(start, 0), self._feather_band(start, band, height))

        painter.setClipRect(offset, 0, width - offset, height)
        painter.drawPixmap(self.rect(), self._pixmap)
        painter.end()

    def _feather_band(self, start: int, band: int, height: int) -> QImage:
        ratio = self._pixmap.devicePixelRatio() or 1.0
        image = QImage(
            round(band * ratio),
            round(height * ratio),
            QImage.Format.Format_ARGB32_Premultiplied,
        )
        image.setDevicePixelRatio(ratio)
        image.fill(Qt.GlobalColor.transparent)

        band_painter = QPainter(image)
        band_painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        band_painter.drawPixmap(
            QRectF(0, 0, band, height),
            self._pixmap,
            QRectF(start * ratio, 0, band * ratio, height * ratio),
        )
        gradient = QLinearGradient(0, 0, band, 0)
        gradient.setColorAt(0.0, QColor(0, 0, 0, 0))
        gradient.setColorAt(1.0, QColor(0, 0, 0, 255))
        band_painter.setCompositionMode(
            QPainter.CompositionMode.CompositionMode_DestinationIn
        )
        band_painter.fillRect(QRectF(0, 0, band, height), gradient)
        band_painter.end()
        return image

    def _on_finished(self) -> None:
        self.hide()
        self.finished.emit()
