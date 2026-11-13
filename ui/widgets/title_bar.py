from __future__ import annotations

from PyQt6.QtCore import QPoint, QRectF, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QPainter, QPen
from PyQt6.QtWidgets import QAbstractButton, QHBoxLayout, QLabel, QWidget

from ui.icons import logo_pixmap
from ui.theme import current_tokens


class WindowButton(QAbstractButton):
    """Caption button drawn from theme tokens so it follows light/dark switches."""

    def __init__(self, symbol: str, tooltip: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._symbol = symbol
        self._hover = False
        self.setFixedSize(42, 28)
        self.setToolTip(tooltip)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)

    def set_symbol(self, symbol: str) -> None:
        if symbol != self._symbol:
            self._symbol = symbol
            self.update()

    def enterEvent(self, event) -> None:  # noqa: N802
        self._hover = True
        super().enterEvent(event)
        self.update()

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hover = False
        super().leaveEvent(event)
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        tokens = current_tokens()
        is_close = self._symbol == "close"
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        active = self._hover or self.isDown()
        background = None
        if is_close and active:
            background = tokens.danger
        elif self.isDown():
            background = tokens.pressed
        elif self._hover:
            background = tokens.hover
        if background is not None:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(background))
            painter.drawRoundedRect(
                QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 6, 6
            )

        color = tokens.on_accent if is_close and active else tokens.text
        pen = QPen(QColor(color), 1.25)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)

        center = QRectF(self.rect()).center()
        cx, cy = center.x(), center.y()
        if self._symbol == "minimize":
            painter.drawLine(int(cx - 4), int(cy), int(cx + 4), int(cy))
        elif self._symbol == "maximize":
            painter.drawRect(QRectF(cx - 3.5, cy - 3.5, 7, 7))
        elif self._symbol == "restore":
            painter.drawRect(QRectF(cx - 4, cy - 3, 7, 7))
            painter.drawLine(int(cx - 1), int(cy - 5), int(cx + 4), int(cy - 5))
            painter.drawLine(int(cx + 4), int(cy - 5), int(cx + 4), int(cy))
        else:
            painter.drawLine(int(cx - 3.5), int(cy - 3.5), int(cx + 3.5), int(cy + 3.5))
            painter.drawLine(int(cx + 3.5), int(cy - 3.5), int(cx - 3.5), int(cy + 3.5))
        painter.end()


class TitleBar(QWidget):
    minimize_requested = pyqtSignal()
    maximize_requested = pyqtSignal()
    close_requested = pyqtSignal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("titleBar")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setFixedHeight(40)
        self._press_pos: QPoint | None = None
        self._drag_offset = QPoint()
        self._dragging = False

        layout = QHBoxLayout(self)
        layout.setContentsMargins(14, 0, 6, 0)
        layout.setSpacing(8)

        self.logo = QLabel(self)
        self.logo.setFixedSize(22, 22)
        layout.addWidget(self.logo, 0, Qt.AlignmentFlag.AlignVCenter)
        self.title_label = QLabel("SnapSort", self)
        self.title_label.setObjectName("titleText")
        layout.addWidget(self.title_label, 0, Qt.AlignmentFlag.AlignVCenter)
        self.subtitle_label = QLabel("本地文件整理工作台", self)
        self.subtitle_label.setObjectName("titleSubtitle")
        layout.addWidget(self.subtitle_label, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addStretch(1)

        self.min_button = WindowButton("minimize", "最小化", self)
        self.max_button = WindowButton("maximize", "最大化", self)
        self.close_button = WindowButton("close", "关闭", self)
        layout.addWidget(self.min_button)
        layout.addWidget(self.max_button)
        layout.addWidget(self.close_button)

        self.min_button.clicked.connect(self.minimize_requested)
        self.max_button.clicked.connect(self.maximize_requested)
        self.close_button.clicked.connect(self.close_requested)
        self.refresh()

    def refresh(self) -> None:
        self.logo.setPixmap(logo_pixmap(current_tokens().accent, 22))
        for button in (self.min_button, self.max_button, self.close_button):
            button.update()

    def set_maximized(self, maximized: bool) -> None:
        self.max_button.set_symbol("restore" if maximized else "maximize")
        self.max_button.setToolTip("还原" if maximized else "最大化")

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._press_pos = event.globalPosition().toPoint()
            self._drag_offset = self._press_pos - self.window().frameGeometry().topLeft()
            self._dragging = False
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._press_pos is None or not (event.buttons() & Qt.MouseButton.LeftButton):
            super().mouseMoveEvent(event)
            return
        current = event.globalPosition().toPoint()
        if not self._dragging and (current - self._press_pos).manhattanLength() < 4:
            return
        self._dragging = True
        self._press_pos = None
        handle = self.window().windowHandle()
        if handle is not None and handle.startSystemMove():
            return
        self.window().move(current - self._drag_offset)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        self._press_pos = None
        self._dragging = False
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self.maximize_requested.emit()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)
