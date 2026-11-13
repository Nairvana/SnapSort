from __future__ import annotations

import math
import time

from PyQt6.QtCore import (
    QEasingCurve,
    QPointF,
    QPropertyAnimation,
    QRectF,
    Qt,
    QVariantAnimation,
    pyqtProperty,
)
from PyQt6.QtGui import (
    QColor,
    QFont,
    QFontMetricsF,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QRadialGradient,
)
from PyQt6.QtWidgets import QApplication, QWidget

from ui.theme import app_font, current_tokens

_WINDOW_W = 508
_WINDOW_H = 348
_MARGIN = 24
_CARD_RADIUS = 20
_TILE = 34
_STEP = 47
_INTRO_MS = 1050
_LOOP_MS = 1700
_FADE_MS = 220

_GRID_CENTER_Y = 170
_ROTATIONS = (-24.0, 16.0, -14.0, 20.0, -18.0, 12.0, -20.0, 22.0, -10.0)
_SCATTER = (
    (-168.0, -72.0),
    (-46.0, -136.0),
    (142.0, -112.0),
    (-186.0, 30.0),
    (176.0, 4.0),
    (-140.0, 124.0),
    (46.0, 142.0),
    (184.0, 104.0),
    (-6.0, 152.0),
)
_ACCENT_TILES = (4, 8)


def _clamp01(value: float) -> float:
    if value < 0.0:
        return 0.0
    if value > 1.0:
        return 1.0
    return value


def _out_cubic(value: float) -> float:
    return 1.0 - (1.0 - value) ** 3


def _out_back(value: float) -> float:
    shifted = value - 1.0
    return 1.0 + shifted * shifted * (2.70158 * shifted + 1.70158)


class SplashScreen(QWidget):
    """Startup card: scattered file tiles snap into a grid while the app boots."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowFlags(
            Qt.WindowType.SplashScreen
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setWindowTitle("SnapSort 正在启动")
        self.setFixedSize(_WINDOW_W, _WINDOW_H)

        self._intro_value = 0.0
        self._loop_value = 0.0
        self._shown_at: float | None = None
        self._loop_active = False
        self._fade: QPropertyAnimation | None = None

        self._intro = QVariantAnimation(self)
        self._intro.setStartValue(0.0)
        self._intro.setEndValue(1.0)
        self._intro.setDuration(_INTRO_MS)
        self._intro.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._intro.valueChanged.connect(self._set_intro)
        self._intro.finished.connect(self._start_loop)

        self._loop = QVariantAnimation(self)
        self._loop.setStartValue(0.0)
        self._loop.setEndValue(1.0)
        self._loop.setDuration(_LOOP_MS)
        self._loop.setLoopCount(-1)
        self._loop.valueChanged.connect(self._set_loop)

    @pyqtProperty(float)
    def introProgress(self) -> float:
        return self._intro_value

    @introProgress.setter
    def introProgress(self, value: float) -> None:
        self._intro_value = _clamp01(value)
        self.update()

    def show_centered(self) -> None:
        screen = QApplication.primaryScreen()
        if screen is not None:
            area = screen.availableGeometry()
            self.move(area.center() - self.rect().center())
        self.show()

    def elapsed_ms(self) -> int:
        if self._shown_at is None:
            return 0
        return int((time.monotonic() - self._shown_at) * 1000)

    def refresh(self) -> None:
        self.update()

    def finish(self) -> None:
        if self._fade is not None:
            return
        self._intro.stop()
        self._loop.stop()
        fade = QPropertyAnimation(self, b"windowOpacity", self)
        fade.setDuration(_FADE_MS)
        fade.setStartValue(max(0.0, float(self.windowOpacity())))
        fade.setEndValue(0.0)
        fade.setEasingCurve(QEasingCurve.Type.InCubic)
        fade.finished.connect(self.close)
        self._fade = fade
        fade.start()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        if self._shown_at is None:
            self._shown_at = time.monotonic()
            self._intro.start()

    def _set_intro(self, value: object) -> None:
        self._intro_value = float(value)
        self.update()

    def _set_loop(self, value: object) -> None:
        self._loop_value = float(value)
        self.update()

    def _start_loop(self) -> None:
        if self._fade is not None:
            return
        self._loop_active = True
        self._loop.start()

    # ---------------------------------------------------------------- painting

    def paintEvent(self, event) -> None:  # noqa: N802
        tokens = current_tokens()
        painter = QPainter(self)
        painter.setRenderHints(
            QPainter.RenderHint.Antialiasing
            | QPainter.RenderHint.TextAntialiasing
            | QPainter.RenderHint.SmoothPixmapTransform
        )
        card = QRectF(self.rect()).adjusted(_MARGIN, _MARGIN, -_MARGIN, -_MARGIN)
        path = QPainterPath()
        path.addRoundedRect(card, _CARD_RADIUS, _CARD_RADIUS)

        self._draw_shadow(painter, card)
        painter.fillPath(path, QColor(tokens.window))
        painter.fillPath(path, QColor(tokens.card))
        painter.setPen(QPen(QColor(tokens.border), 1.0))
        painter.drawPath(path)

        hero = QPointF(card.center().x(), card.top() + _GRID_CENTER_Y)
        painter.save()
        painter.setClipPath(path)
        self._draw_glow(painter, hero, tokens)
        self._draw_tiles(painter, hero, tokens)
        self._draw_ring(painter, hero, tokens)
        self._draw_sheen(painter, card, tokens)
        painter.restore()

        self._draw_header(painter, card, tokens)
        self._draw_footer(painter, card, tokens)
        painter.end()

    def _draw_shadow(self, painter: QPainter, card: QRectF) -> None:
        painter.setPen(Qt.PenStyle.NoPen)
        for step in range(10, 0, -1):
            alpha = int(7 * (1.0 - step / 11.0))
            if alpha <= 0:
                continue
            painter.setBrush(QColor(8, 12, 20, alpha))
            painter.drawRoundedRect(
                card.adjusted(-step, -step + 4, step, step + 4),
                _CARD_RADIUS + step,
                _CARD_RADIUS + step,
            )

    def _draw_glow(self, painter: QPainter, hero: QPointF, tokens) -> None:
        glow = QColor(tokens.accent)
        glow.setAlpha(34 if tokens.mode == "dark" else 18)
        gradient = QRadialGradient(hero, 132.0)
        gradient.setColorAt(0.0, glow)
        gradient.setColorAt(1.0, QColor(0, 0, 0, 0))
        painter.fillRect(self.rect(), gradient)

    def _draw_tiles(self, painter: QPainter, hero: QPointF, tokens) -> None:
        progress = self._intro_value
        for index, (sx, sy) in enumerate(_SCATTER):
            start = 0.04 + index * 0.032
            local = _clamp01((progress - start) / 0.55)
            if local <= 0.0:
                continue
            eased = _out_back(local)
            settle = _out_cubic(local)
            column = index % 3 - 1
            row = index // 3 - 1
            center = QPointF(
                hero.x() + column * _STEP + sx * (1.0 - eased),
                hero.y() + row * _STEP + sy * (1.0 - eased),
            )
            scale = 0.5 + 0.5 * eased
            alpha = _clamp01(local * 2.2)

            painter.save()
            painter.setOpacity(alpha)
            painter.translate(center)
            painter.rotate(_ROTATIONS[index] * (1.0 - settle))
            painter.scale(scale, scale)
            self._draw_tile(painter, index in _ACCENT_TILES, tokens)
            painter.restore()

    def _draw_tile(self, painter: QPainter, accent: bool, tokens) -> None:
        rect = QRectF(-_TILE / 2, -_TILE / 2, _TILE, _TILE)
        if accent:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(tokens.accent))
            painter.drawRoundedRect(rect, 8.0, 8.0)
            line = QColor(tokens.on_accent)
        else:
            # On a dark card the plain input fill sinks into the background.
            fill = tokens.hover if tokens.mode == "dark" else tokens.input
            painter.setBrush(QColor(fill))
            painter.setPen(QPen(QColor(tokens.border_strong), 1.0))
            painter.drawRoundedRect(rect, 8.0, 8.0)
            line = QColor(tokens.text_muted)
        line.setAlpha(210 if accent else 150)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(line)
        painter.drawRoundedRect(QRectF(-8.0, 5.0, 16.0, 2.6), 1.3, 1.3)
        painter.drawRoundedRect(QRectF(-8.0, 11.0, 10.0, 2.6), 1.3, 1.3)

    def _draw_ring(self, painter: QPainter, hero: QPointF, tokens) -> None:
        progress = self._intro_value
        if progress <= 0.74:
            return
        wave = (progress - 0.74) / 0.26
        color = QColor(tokens.accent)
        color.setAlpha(int(90 * (1.0 - wave)))
        painter.setPen(QPen(color, 2.0))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        radius = 56.0 + 54.0 * wave
        painter.drawEllipse(hero, radius, radius)

    def _draw_sheen(self, painter: QPainter, card: QRectF, tokens) -> None:
        if not self._loop_active:
            return
        start = card.left() - 200.0 + (card.width() + 400.0) * self._loop_value
        sheen = QColor(255, 255, 255, 16) if tokens.mode == "dark" else QColor(
            tokens.accent
        )
        if tokens.mode != "dark":
            sheen.setAlpha(9)
        gradient = QLinearGradient(start, card.top(), start + 170.0, card.bottom())
        gradient.setColorAt(0.0, QColor(0, 0, 0, 0))
        gradient.setColorAt(0.5, sheen)
        gradient.setColorAt(1.0, QColor(0, 0, 0, 0))
        painter.fillRect(card, gradient)

    def _draw_header(self, painter: QPainter, card: QRectF, tokens) -> None:
        progress = self._intro_value
        reveal = _clamp01((progress - 0.28) / 0.32)
        if reveal <= 0.0:
            return
        offset = (1.0 - _out_cubic(reveal)) * 6.0
        title_font = app_font(19, QFont.Weight.DemiBold)
        title = "SnapSort"
        mark = 32.0
        gap = 11.0
        title_width = QFontMetricsF(title_font).horizontalAdvance(title)
        group_width = mark + gap + title_width
        left = card.center().x() - group_width / 2.0
        top = card.top() + 24.0 + offset - 3.0

        painter.setOpacity(reveal)
        self._draw_mark(painter, QRectF(left, top + 3.0, mark, mark), tokens)
        painter.setFont(title_font)
        painter.setPen(QColor(tokens.text))
        painter.drawText(
            QRectF(left + mark + gap, top, title_width + 4.0, mark + 6.0),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            title,
        )

        subtitle_reveal = _clamp01((progress - 0.4) / 0.3)
        if subtitle_reveal > 0.0:
            subtitle_font = app_font(11)
            subtitle = "本地文件整理工作台"
            width = QFontMetricsF(subtitle_font).horizontalAdvance(subtitle)
            painter.setOpacity(subtitle_reveal)
            painter.setFont(subtitle_font)
            painter.setPen(QColor(tokens.text_secondary))
            painter.drawText(
                QRectF(
                    card.center().x() - width / 2.0,
                    top + mark + 8.0,
                    width + 2.0,
                    16.0,
                ),
                Qt.AlignmentFlag.AlignCenter,
                subtitle,
            )
        painter.setOpacity(1.0)

    def _draw_mark(self, painter: QPainter, rect: QRectF, tokens) -> None:
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(tokens.accent))
        painter.drawRoundedRect(rect, 8.0, 8.0)
        bar_height = rect.height() * 0.102
        radius = bar_height / 2.0
        widths = (0.5, 0.36, 0.219)
        tops = (0.281, 0.453, 0.625)
        alphas = (255, 209, 163)
        for index, (width, top, alpha) in enumerate(zip(widths, tops, alphas)):
            local = _clamp01((self._intro_value - 0.12 - index * 0.1) / 0.45)
            bar_width = rect.width() * width * (0.15 + 0.85 * _out_cubic(local))
            painter.setBrush(QColor(255, 255, 255, alpha))
            painter.drawRoundedRect(
                QRectF(
                    rect.left() + rect.width() * 0.25,
                    rect.top() + rect.height() * top,
                    bar_width,
                    bar_height,
                ),
                radius,
                radius,
            )

    def _draw_footer(self, painter: QPainter, card: QRectF, tokens) -> None:
        reveal = _clamp01((self._intro_value - 0.45) / 0.3)
        status_font = app_font(11)
        painter.setOpacity(reveal)
        painter.setFont(status_font)
        metrics = QFontMetricsF(status_font)
        label = "正在准备本地工作区"
        label_width = metrics.horizontalAdvance(label)
        phrase_width = label_width + 26.0
        baseline = card.bottom() - 44.0
        painter.setPen(QColor(tokens.text_muted))
        painter.drawText(
            QRectF(card.center().x() - phrase_width / 2.0, baseline, label_width + 2.0, 16.0),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            label,
        )
        dot_color = QColor(tokens.accent)
        for index in range(3):
            pulse = 0.5 + 0.5 * math.sin(
                self._loop_value * 2.0 * math.pi - index * 0.9
            )
            dot_color.setAlpha(int(60 + 150 * pulse))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(dot_color)
            painter.drawEllipse(
                QPointF(
                    card.center().x() - phrase_width / 2.0 + label_width + 8.0 + index * 7.0,
                    baseline + 8.0,
                ),
                1.8,
                1.8,
            )

        track = QRectF(card.center().x() - 66.0, card.bottom() - 22.0, 132.0, 3.0)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(tokens.border))
        painter.drawRoundedRect(track, 1.5, 1.5)

        head = QRectF(track.left() - 46.0 + (track.width() + 46.0) * self._loop_value,
                      track.top(), 46.0, track.height())
        clip = QPainterPath()
        clip.addRoundedRect(track, 1.5, 1.5)
        painter.save()
        painter.setClipPath(clip)
        gradient = QLinearGradient(head.left(), 0.0, head.right(), 0.0)
        accent = QColor(tokens.accent)
        gradient.setColorAt(0.0, QColor(accent.red(), accent.green(), accent.blue(), 0))
        gradient.setColorAt(0.55, accent)
        gradient.setColorAt(1.0, QColor(accent.red(), accent.green(), accent.blue(), 0))
        painter.fillRect(head, gradient)
        painter.restore()
        painter.setOpacity(1.0)
