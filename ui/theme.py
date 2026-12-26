from __future__ import annotations

import os
from dataclasses import asdict, dataclass

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QColor, QFont, QPalette
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QTableView,
    QToolTip,
    QTreeView,
    QWidget,
)

from ui.icons import check_asset, chevron_asset


@dataclass(frozen=True)
class Tokens:
    mode: str
    window: str
    sidebar: str
    card: str
    input: str
    hover: str
    pressed: str
    border: str
    border_strong: str
    text: str
    text_secondary: str
    text_muted: str
    accent: str
    accent_hover: str
    accent_pressed: str
    accent_soft: str
    on_accent: str
    success: str
    success_soft: str
    warning: str
    warning_soft: str
    danger: str
    danger_soft: str
    selection: str
    alternate: str
    scroll: str


LIGHT = Tokens(
    mode="light",
    window="#F4F6F9",
    sidebar="#FFFFFF",
    card="#FFFFFF",
    input="#FFFFFF",
    hover="#EEF1F6",
    pressed="#E3E8F1",
    border="#E2E6EE",
    border_strong="#C9D0DC",
    text="#1B1F27",
    text_secondary="#525B69",
    text_muted="#8A93A2",
    accent="#3563E9",
    accent_hover="#2C55CE",
    accent_pressed="#2447B0",
    accent_soft="#E8EEFD",
    on_accent="#FFFFFF",
    success="#178A55",
    success_soft="#E7F5EE",
    warning="#B26A00",
    warning_soft="#FBF1E2",
    danger="#D14343",
    danger_soft="#FCEBEB",
    selection="#E8EEFD",
    alternate="#FAFBFD",
    scroll="#CBD2DE",
)

DARK = Tokens(
    mode="dark",
    window="#15171C",    sidebar="#1B1E25",
    card="#20242C",
    input="#191C23",
    hover="#262B35",
    pressed="#2E3440",
    border="#2B303A",
    border_strong="#3B4250",
    text="#E8EBF1",
    text_secondary="#A9B1BF",
    text_muted="#767F8E",
    accent="#7C9DFF",
    accent_hover="#91AEFF",
    accent_pressed="#A6C0FF",
    accent_soft="#25314D",
    on_accent="#0E1420",
    success="#46C08A",
    success_soft="#1D3329",
    warning="#E0A458",
    warning_soft="#3A2E1D",
    danger="#F07C7C",
    danger_soft="#3A2226",
    selection="#2A3A5E",
    alternate="#1C2027",
    scroll="#3E4552",
)

GLASS = Tokens(
    mode="glass",
    window="#EDF2FB",
    sidebar="#B8FFFFFF",
    card="#C7FFFFFF",
    input="#B3FFFFFF",
    hover="#8CFFFFFF",
    pressed="#C7C9D8F2",
    border="#8CFFFFFF",
    border_strong="#BFFFFFFF",
    text="#17233D",
    text_secondary="#3B4A66",
    text_muted="#6B7A93",
    accent="#2F6BFF",
    accent_hover="#245CE6",
    accent_pressed="#1B49BF",
    accent_soft="#332F6BFF",
    on_accent="#FFFFFF",
    success="#0F8A5B",
    success_soft="#331F9E6C",
    warning="#A86400",
    warning_soft="#33F0B34D",
    danger="#C63B3B",
    danger_soft="#33F27A7A",
    selection="#3D2F6BFF",
    alternate="#40FFFFFF",
    scroll="#8C93A6C2",
)

# Windows DirectWrite resolves every entry of a multi-family list on the first
# text layout (~2s); one preferred family keeps startup immediate and Qt still
# falls back for glyphs it lacks.
_FONT_FAMILIES = ("Microsoft YaHei UI",)

_tokens: Tokens | None = None
_style_ready = False


def app_font(size: int, weight: QFont.Weight = QFont.Weight.Normal) -> QFont:
    font = QFont()
    font.setFamilies(list(_FONT_FAMILIES))
    font.setPixelSize(size)
    font.setWeight(weight)
    return font


def tokens_for(mode: str) -> Tokens:
    if mode == "dark":
        return DARK
    if mode == "glass":
        return GLASS
    return LIGHT


def current_tokens() -> Tokens:
    if _tokens is not None:
        return _tokens
    app = QApplication.instance()
    return tokens_for(detect_mode(app) if app is not None else "light")


def detect_mode(app: QApplication) -> str:
    override = os.environ.get("SNAPSORT_THEME", "").strip().lower()
    if override in ("light", "dark", "glass"):
        return override
    hints = app.styleHints()
    scheme = getattr(hints, "colorScheme", None)
    if scheme is not None:
        value = hints.colorScheme()
        if value == Qt.ColorScheme.Dark:
            return "dark"
        if value == Qt.ColorScheme.Light:
            return "light"
    window = app.palette().color(QPalette.ColorRole.Window)
    return "dark" if window.lightness() < 128 else "light"


def _flatten(value: str, base: str) -> QColor:
    """Composite a translucent token onto the window color for palette roles."""
    top = QColor(value)
    if top.alpha() == 255:
        return top
    under = QColor(base)
    alpha = top.alphaF()
    return QColor(
        round(top.red() * alpha + under.red() * (1.0 - alpha)),
        round(top.green() * alpha + under.green() * (1.0 - alpha)),
        round(top.blue() * alpha + under.blue() * (1.0 - alpha)),
    )


def build_palette(tokens: Tokens) -> QPalette:
    color = QColor
    role = QPalette.ColorRole
    group = QPalette.ColorGroup

    window = color(tokens.window)
    card = _flatten(tokens.card, tokens.window)
    base = _flatten(tokens.input, tokens.window)
    alternate = _flatten(tokens.alternate, tokens.window)

    palette = QPalette()
    palette.setColor(role.Window, window)
    palette.setColor(role.WindowText, color(tokens.text))
    palette.setColor(role.Base, base)
    palette.setColor(role.AlternateBase, alternate)
    palette.setColor(role.Text, color(tokens.text))
    palette.setColor(role.Button, card)
    palette.setColor(role.ButtonText, color(tokens.text))
    palette.setColor(role.BrightText, color(tokens.danger))
    palette.setColor(role.Highlight, color(tokens.accent))
    palette.setColor(role.HighlightedText, color(tokens.on_accent))
    palette.setColor(role.ToolTipBase, card)
    palette.setColor(role.ToolTipText, color(tokens.text))
    palette.setColor(role.PlaceholderText, color(tokens.text_secondary))
    palette.setColor(role.Link, color(tokens.accent))
    for disabled in (
        role.WindowText,
        role.Text,
        role.ButtonText,
        role.PlaceholderText,
    ):
        palette.setColor(group.Disabled, disabled, color(tokens.text_muted))
    palette.setColor(group.Disabled, role.Highlight, color(tokens.accent_soft))
    palette.setColor(group.Disabled, role.HighlightedText, color(tokens.text_muted))
    return palette


def build_stylesheet(tokens: Tokens) -> str:
    values = asdict(tokens)
    qss = _QSS + (_GLASS_QSS if tokens.mode == "glass" else "")
    for key in sorted(values, key=len, reverse=True):
        qss = qss.replace("@" + key, str(values[key]))
    qss = qss.replace("@check", check_asset(tokens.on_accent))
    return qss.replace("@chevron", chevron_asset(tokens.text_muted))


def apply_theme(
    app: QApplication, mode: str | None = None, *, stylesheet: bool = True
) -> Tokens:
    global _tokens, _style_ready
    if not _style_ready:
        app.setStyle("Fusion")
        _style_ready = True
    resolved = mode if mode in ("light", "dark", "glass") else detect_mode(app)
    _tokens = tokens_for(resolved)

    palette = build_palette(_tokens)
    app.setPalette(palette)
    # Platform tooltips otherwise keep the OS palette, which clashes in light modes.
    QToolTip.setPalette(palette)
    if app.font().pixelSize() != 13 or app.font().families() != list(_FONT_FAMILIES):
        app.setFont(app_font(13))
    if stylesheet:
        app.setStyleSheet(build_stylesheet(_tokens))
    return _tokens


def current_stylesheet() -> str:
    return build_stylesheet(current_tokens())


def restyle(widget, stylesheet: str | None = None) -> None:
    widget.setStyleSheet(stylesheet or current_stylesheet())


def style_views(root: QWidget) -> None:
    views = [root] if isinstance(root, QAbstractItemView) else []
    views.extend(root.findChildren(QAbstractItemView))
    for view in views:
        if not isinstance(view, (QTableView, QTreeView)):
            continue
        view.setAlternatingRowColors(True)
        view.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        view.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        header = view.horizontalHeader() if isinstance(view, QTableView) else view.header()
        header.setDefaultAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        )
        if isinstance(view, QTableView):
            view.setShowGrid(False)
            view.verticalHeader().setDefaultSectionSize(30)


_QSS = """
* {
    outline: none;
}
QWidget {
    color: @text;
    font-size: 13px;
}
QMainWindow, QDialog {
    background-color: @window;
}
QMainWindow {
    background-color: transparent;
    border: none;
}
QStackedWidget {
    background-color: @window;
}

QWidget#titleBar {
    background-color: @sidebar;
    border-bottom: 1px solid @border;
    border-top-left-radius: 14px;
    border-top-right-radius: 14px;
}
QWidget#titleBar[windowMaximized="true"] {
    border-top-left-radius: 0px;
    border-top-right-radius: 0px;
}
QLabel#titleText {
    font-size: 14px;
    font-weight: 600;
    color: @text;
}
QLabel#titleSubtitle {
    font-size: 11px;
    color: @text_muted;
}
QWidget#resizeHandle {
    background: transparent;
}

QWidget#sidebar {
    background-color: @sidebar;
    border-right: 1px solid @border;
}
QWidget#footerBar {
    background-color: @window;
    border-top: 1px solid @border;
}
QLabel#brandVersion {
    font-size: 11px;
    color: @text_muted;
}
QLabel#pageTitle {
    font-size: 20px;
    font-weight: 700;
    color: @text;
}
QLabel#pageSubtitle {
    font-size: 12px;
    color: @text_muted;
}
QLabel[role="hint"] {
    color: @text_muted;
    font-size: 12px;
}
QLabel[role="section"] {
    color: @text_secondary;
    font-weight: 600;
}
QLabel[role="status"] {
    color: @text_secondary;
}
QLabel[level="success"] {
    color: @success;
}
QLabel[level="warning"] {
    color: @warning;
}
QLabel[level="danger"] {
    color: @danger;
}
QLabel[role="badge"] {
    border-radius: 9px;
    padding: 1px 9px;
    font-size: 12px;
    font-weight: 600;
    background-color: @hover;
    color: @text_secondary;
}
QLabel[role="badge"][level="accent"] {
    background-color: @accent_soft;
    color: @accent;
}
QLabel[role="badge"][level="success"] {
    background-color: @success_soft;
    color: @success;
}
QLabel[role="badge"][level="warning"] {
    background-color: @warning_soft;
    color: @warning;
}
QLabel[role="badge"][level="danger"] {
    background-color: @danger_soft;
    color: @danger;
}
QLabel#qrPlaceholder {
    background-color: @window;
    border: 1px dashed @border_strong;
    border-radius: 10px;
    color: @text_muted;
}
QFrame#kpiCard {
    background-color: @card;
    border: 1px solid @border;
    border-radius: 10px;
}
QLabel#kpiTitle {
    color: @text_muted;
    font-size: 12px;
}
QLabel#kpiValue {
    color: @text;
    font-size: 22px;
    font-weight: 700;
}
QLabel#kpiValue[level="accent"] {
    color: @accent;
}
QLabel#kpiValue[level="success"] {
    color: @success;
}
QLabel#kpiValue[level="warning"] {
    color: @warning;
}
QLabel#kpiCaption {
    color: @text_muted;
    font-size: 11px;
}
QPlainTextEdit#logView {
    background-color: @card;
    border: 1px solid @border;
    border-radius: 10px;
    padding: 6px 8px;
    font-family: Consolas, "Cascadia Mono", "Courier New", monospace;
    font-size: 12px;
}

QPushButton {
    background-color: @card;
    color: @text;
    border: 1px solid @border;
    border-radius: 6px;
    padding: 4px 14px;
    min-height: 24px;
}
QPushButton:hover {
    background-color: @hover;
    border-color: @border_strong;
}
QPushButton:pressed {
    background-color: @pressed;
}
QPushButton:focus {
    border-color: @accent;
}
QPushButton:disabled {
    color: @text_muted;
    background-color: @card;
    border-color: @border;
}
QPushButton[variant="primary"] {
    background-color: @accent;
    border-color: @accent;
    color: @on_accent;
    font-weight: 600;
}
QPushButton[variant="primary"]:hover {
    background-color: @accent_hover;
    border-color: @accent_hover;
}
QPushButton[variant="primary"]:pressed {
    background-color: @accent_pressed;
    border-color: @accent_pressed;
}
QPushButton[variant="primary"]:disabled {
    background-color: @accent_soft;
    border-color: @accent_soft;
    color: @text_muted;
}
QPushButton[variant="danger"] {
    color: @danger;
}
QPushButton[variant="danger"]:hover {
    background-color: @danger_soft;
    border-color: @danger;
}
QPushButton[variant="danger"]:pressed {
    background-color: @danger_soft;
    border-color: @danger;
    color: @danger;
}
QPushButton[variant="danger"]:disabled {
    color: @text_muted;
}
QPushButton[variant="ghost"] {
    background-color: transparent;
    border-color: transparent;
    color: @text_secondary;
}
QPushButton[variant="ghost"]:hover {
    background-color: @hover;
    color: @text;
}
QPushButton[variant="ghost"]:pressed {
    background-color: @pressed;
    color: @text;
}
QPushButton[variant="chip"] {
    background-color: transparent;
    border: 1px solid @border;
    border-radius: 11px;
    padding: 1px 12px;
    min-height: 20px;
    font-size: 12px;
    color: @text_secondary;
}
QPushButton[variant="chip"]:hover {
    background-color: @hover;
    border-color: @border_strong;
    color: @text;
}
QPushButton[variant="chip"]:pressed {
    background-color: @pressed;
}

QLineEdit, QPlainTextEdit, QTextEdit, QSpinBox, QDoubleSpinBox, QComboBox {
    background-color: @input;
    color: @text;
    border: 1px solid @border;
    border-radius: 6px;
    padding: 4px 8px;
    min-height: 22px;
    selection-background-color: @accent;
    selection-color: @on_accent;
}
QLineEdit:hover, QPlainTextEdit:hover, QTextEdit:hover,
QSpinBox:hover, QDoubleSpinBox:hover, QComboBox:hover {
    border-color: @border_strong;
}
QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus,
QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus {
    border-color: @accent;
}
QLineEdit:read-only {
    color: @text_secondary;
    background-color: @window;
}
QLineEdit:read-only:hover {
    border-color: @border;
}
QLineEdit:disabled, QPlainTextEdit:disabled, QTextEdit:disabled,
QSpinBox:disabled, QDoubleSpinBox:disabled, QComboBox:disabled {
    color: @text_muted;
    background-color: @window;
}
QLineEdit:disabled:hover, QPlainTextEdit:disabled:hover, QTextEdit:disabled:hover,
QSpinBox:disabled:hover, QDoubleSpinBox:disabled:hover, QComboBox:disabled:hover {
    border-color: @border;
}
QSpinBox::up-button, QSpinBox::down-button,
QDoubleSpinBox::up-button, QDoubleSpinBox::down-button {
    width: 0px;
    border: none;
    background: transparent;
}
QComboBox::drop-down {
    border: none;
    width: 22px;
    background-color: transparent;
}
QComboBox::down-arrow {
    image: url("@chevron");
    width: 10px;
    height: 7px;
    margin-right: 8px;
}
QComboBox QAbstractItemView {
    background-color: @card;
    border: 1px solid @border;
    border-radius: 6px;
    padding: 4px;
    selection-background-color: @accent_soft;
    selection-color: @text;
}
QComboBox QAbstractItemView::item {
    min-height: 24px;
    padding: 3px 8px;
}

QCheckBox {
    spacing: 8px;
}
QCheckBox::indicator, QTreeView::indicator {
    width: 15px;
    height: 15px;
    border: 1px solid @border_strong;
    border-radius: 4px;
    background-color: @input;
}
QCheckBox::indicator:hover, QTreeView::indicator:hover {
    border-color: @accent;
}
QCheckBox::indicator:checked, QTreeView::indicator:checked {
    background-color: @accent;
    border-color: @accent;
    image: url("@check");
}
QCheckBox::indicator:checked:hover, QTreeView::indicator:checked:hover {
    background-color: @accent_hover;
    border-color: @accent_hover;
}
QCheckBox::indicator:checked:pressed, QTreeView::indicator:checked:pressed {
    background-color: @accent_pressed;
    border-color: @accent_pressed;
}
QCheckBox::indicator:disabled, QTreeView::indicator:disabled {
    background-color: @window;
    border-color: @border;
}

QGroupBox {
    background-color: @card;
    border: 1px solid @border;
    border-radius: 10px;
    margin-top: 16px;
    padding: 14px 12px 10px 12px;
    font-weight: 600;
}
QGroupBox[variant="compact"] {
    margin-top: 14px;
    padding: 8px 10px 6px 10px;
}
QGroupBox::title {
    subcontrol-origin: margin;
    subcontrol-position: top left;
    left: 12px;
    padding: 0 6px;
    background-color: @window;
    color: @text_secondary;
    font-size: 12px;
    font-weight: 600;
}

QTableView, QTableWidget, QTreeView, QTreeWidget, QListView {
    background-color: @card;
    alternate-background-color: @alternate;
    border: 1px solid @border;
    border-radius: 10px;
    selection-background-color: @selection;
    selection-color: @text;
}
QTableView::item, QTreeView::item, QListView::item {
    padding: 0 6px;
    border: none;
}
QTableView::item:hover, QTreeView::item:hover, QListView::item:hover {
    background-color: @hover;
}
QTableView::item:selected, QTreeView::item:selected, QListView::item:selected {
    background-color: @selection;
    color: @text;
}
QTableView::item:selected:hover, QTreeView::item:selected:hover,
QListView::item:selected:hover {
    background-color: @selection;
    color: @text;
}
QHeaderView {
    background-color: transparent;
}
QHeaderView::section {
    background-color: @card;
    color: @text_muted;
    border: none;
    border-bottom: 1px solid @border;
    padding: 6px 8px;
    font-size: 12px;
    font-weight: 600;
}
QTableCornerButton::section {
    background-color: @card;
    border: none;
}

QListWidget#nav {
    background-color: transparent;
    border: none;
    padding: 2px 0;
}
QListWidget#nav::item {
    height: 34px;
    margin: 1px 10px;
    padding-left: 10px;
    border-radius: 7px;
    color: @text_secondary;
}
QListWidget#nav::item:hover {
    background-color: @hover;
    color: @text;
}
QListWidget#nav::item:pressed {
    background-color: @pressed;
    color: @text;
}
QListWidget#nav::item:selected {
    background-color: @accent_soft;
    color: @accent;
    font-weight: 600;
}
QListWidget#nav::item:selected:hover {
    background-color: @accent_soft;
    color: @accent;
}

QScrollArea {
    border: none;
    background-color: transparent;
}
QWidget#scrollBody {
    background-color: transparent;
}
QScrollBar:vertical {
    background: transparent;
    width: 10px;
    margin: 2px;
}
QScrollBar::handle:vertical {
    background-color: @scroll;
    min-height: 28px;
    border-radius: 3px;
}
QScrollBar::handle:vertical:hover {
    background-color: @text_muted;
}
QScrollBar::handle:vertical:pressed {
    background-color: @text_secondary;
}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0;
}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {
    background: transparent;
}
QScrollBar:horizontal {
    background: transparent;
    height: 10px;
    margin: 2px;
}
QScrollBar::handle:horizontal {
    background-color: @scroll;
    min-width: 28px;
    border-radius: 3px;
}
QScrollBar::handle:horizontal:hover {
    background-color: @text_muted;
}
QScrollBar::handle:horizontal:pressed {
    background-color: @text_secondary;
}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {
    width: 0;
}
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {
    background: transparent;
}

QProgressBar {
    background-color: @hover;
    border: none;
    border-radius: 4px;
    min-height: 8px;
    max-height: 8px;
    color: transparent;
}
QProgressBar::chunk {
    background-color: @accent;
    border-radius: 4px;
}

QTextBrowser {
    background-color: @card;
    border: 1px solid @border;
    border-radius: 10px;
    padding: 4px;
}

QStatusBar {
    background-color: @card;
    border-top: 1px solid @border;
    border-bottom-left-radius: 14px;
    border-bottom-right-radius: 14px;
    color: @text_muted;
    font-size: 11px;
}
QStatusBar[windowMaximized="true"] {
    border-bottom-left-radius: 0px;
    border-bottom-right-radius: 0px;
}
QStatusBar::item {
    border: none;
}
QSizeGrip {
    background: transparent;
}

QToolTip {
    background-color: @card;
    color: @text;
    border: 1px solid @border_strong;
    border-radius: 6px;
    padding: 6px 8px;
    font-size: 12px;
}
QMenu {
    background-color: @card;
    border: 1px solid @border;
    border-radius: 8px;
    padding: 4px;
}
QMenu::item {
    padding: 6px 18px;
    border-radius: 4px;
}
QMenu::item:selected {
    background-color: @accent_soft;
    color: @text;
}
"""

_GLASS_QSS = """
QWidget#titleBar {
    background-color: #6EFFFFFF;
    border-bottom: 1px solid #8CFFFFFF;
}
QWidget#sidebar {
    background-color: #5CFFFFFF;
    border-right: 1px solid #8CFFFFFF;
}
QWidget#footerBar, QStackedWidget {
    background-color: transparent;
}
QStatusBar {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 #E9F0F9, stop:0.3 #F0F5FC, stop:1 #F0F5FC);
    border-top: none;
}

QGroupBox {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 #D2FFFFFF, stop:1 #A8FFFFFF);
    border: 1px solid #D9FFFFFF;
    border-radius: 12px;
}
QGroupBox::title {
    background-color: #DCFAFBFF;
    color: @text_secondary;
}
QFrame#kpiCard {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 #D9FFFFFF, stop:1 #A6FFFFFF);
    border: 1px solid #E6FFFFFF;
    border-radius: 12px;
}
QLabel#qrPlaceholder {
    background-color: #96FFFFFF;
    border: 1px dashed #AAA0B4D2;
    border-radius: 12px;
}

QPushButton {
    background-color: #A6FFFFFF;
    border: 1px solid #CCFFFFFF;
    border-radius: 8px;
}
QPushButton:hover {
    background-color: #C2FFFFFF;
    border-color: #E6FFFFFF;
}
QPushButton:pressed {
    background-color: #D9D7E4F7;
    border-color: #E6FFFFFF;
}
QPushButton:disabled {
    background-color: #66FFFFFF;
    border-color: #80FFFFFF;
}
QPushButton[variant="primary"]:disabled {
    background-color: @accent_soft;
    border-color: @accent_soft;
}
QPushButton[variant="ghost"] {
    background-color: transparent;
    border-color: transparent;
}
QPushButton[variant="ghost"]:hover {
    background-color: #8CFFFFFF;
}

QLineEdit, QPlainTextEdit, QTextEdit, QSpinBox, QDoubleSpinBox, QComboBox {
    background-color: #96FFFFFF;
    border: 1px solid #C2FFFFFF;
    border-radius: 8px;
}
QLineEdit:hover, QPlainTextEdit:hover, QTextEdit:hover,
QSpinBox:hover, QDoubleSpinBox:hover, QComboBox:hover {
    border-color: #E6FFFFFF;
}
QLineEdit:read-only, QLineEdit:disabled, QPlainTextEdit:disabled,
QTextEdit:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled,
QComboBox:disabled {
    background-color: #78FFFFFF;
}
QComboBox QAbstractItemView {
    background-color: #F7FAFF;
    border: 1px solid #B4C6DF;
    border-radius: 8px;
}
QComboBox QAbstractItemView::item {
    min-height: 26px;
    padding: 3px 10px;
}

QCheckBox::indicator, QTreeView::indicator {
    background-color: #96FFFFFF;
    border: 1px solid #B8CBE2;
    border-radius: 5px;
}
QCheckBox::indicator:checked, QTreeView::indicator:checked {
    background-color: @accent;
    border-color: @accent;
}

QTableView, QTableWidget, QTreeView, QTreeWidget, QListView {
    background-color: #A8FFFFFF;
    border: 1px solid #D2FFFFFF;
    border-radius: 12px;
}
QHeaderView::section {
    background-color: transparent;
    border-bottom: 1px solid #B8FFFFFF;
}
QTableView::item:hover, QTreeView::item:hover, QListView::item:hover {
    background-color: #66FFFFFF;
}
QTableView::item:selected, QTreeView::item:selected, QListView::item:selected {
    background-color: @selection;
}
QTableCornerButton::section {
    background-color: transparent;
}

QListWidget#nav::item {
    border-radius: 9px;
}
QListWidget#nav::item:hover {
    background-color: #70FFFFFF;
}
QListWidget#nav::item:selected {
    background-color: #3D2F6BFF;
    color: @accent;
}

QScrollBar::handle:vertical, QScrollBar::handle:horizontal {
    background-color: #6E5A6E8C;
}
QScrollBar::handle:vertical:hover, QScrollBar::handle:horizontal:hover {
    background-color: #965A6E8C;
}
QScrollBar::handle:vertical:pressed, QScrollBar::handle:horizontal:pressed {
    background-color: #B45A6E8C;
}

QProgressBar {
    background-color: #96FFFFFF;
}
QTextBrowser {
    background-color: #A8FFFFFF;
    border: 1px solid #D2FFFFFF;
    border-radius: 12px;
}
QPlainTextEdit#logView {
    background-color: #B3FFFFFF;
    border: 1px solid #D2FFFFFF;
    border-radius: 12px;
}
QMenu {
    background-color: #F7FAFF;
    border: 1px solid #B4C6DF;
    border-radius: 9px;
}
"""

