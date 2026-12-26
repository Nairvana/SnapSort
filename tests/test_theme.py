from __future__ import annotations

import pytest

pytest.importorskip("PyQt6")

from pathlib import Path  # noqa: E402

from PyQt6.QtCore import Qt  # noqa: E402
from PyQt6.QtGui import QPalette  # noqa: E402
from PyQt6.QtWidgets import QTableWidget  # noqa: E402

from ui import icons, theme  # noqa: E402
from ui.widgets.page_header import PageHeader  # noqa: E402


def test_stylesheet_resolves_every_token() -> None:
    for tokens in (theme.LIGHT, theme.DARK, theme.GLASS):
        qss = theme.build_stylesheet(tokens)
        assert "@" not in qss
        assert tokens.accent in qss
        assert tokens.window in qss
        assert "QListWidget#nav" in qss
        assert 'QPushButton[variant="primary"]' in qss
        assert "border-top-left-radius: 14px" in qss
        assert 'QWidget#titleBar[windowMaximized="true"]' in qss


def test_palette_follows_tokens() -> None:
    palette = theme.build_palette(theme.DARK)
    assert palette.color(QPalette.ColorRole.Window).name().lower() == theme.DARK.window.lower()
    assert palette.color(QPalette.ColorRole.Base).name().lower() == theme.DARK.input.lower()
    assert palette.color(QPalette.ColorRole.Highlight).name().lower() == theme.DARK.accent.lower()
    assert palette.color(QPalette.ColorRole.Text).name().lower() == theme.DARK.text.lower()


def test_unknown_mode_falls_back_to_light() -> None:
    assert theme.tokens_for("sepia") is theme.LIGHT
    assert theme.tokens_for("dark") is theme.DARK
    assert theme.tokens_for("glass") is theme.GLASS


def test_glass_stylesheet_frosts_surfaces() -> None:
    qss = theme.build_stylesheet(theme.GLASS)
    assert "qlineargradient" in qss
    assert "QWidget#footerBar, QStackedWidget" in qss
    assert "background-color: transparent" in qss
    assert (
        "QStatusBar {\n"
        "    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,\n"
        "        stop:0 #E9F0F9, stop:0.3 #F0F5FC, stop:1 #F0F5FC);\n"
        "    border-top: none;"
    ) in qss
    palette = theme.build_palette(theme.GLASS)
    assert palette.color(QPalette.ColorRole.Window).alpha() == 255
    assert palette.color(QPalette.ColorRole.Base).alpha() == 255
    assert palette.color(QPalette.ColorRole.ToolTipBase).alpha() == 255


def test_glass_tokens_keep_text_opaque() -> None:
    for value in (theme.GLASS.text, theme.GLASS.window, theme.GLASS.accent):
        assert len(value) == 7


def test_apply_theme_switches_tokens(qapp) -> None:
    try:
        tokens = theme.apply_theme(qapp, "dark")
        assert tokens is theme.DARK
        assert theme.current_tokens() is theme.DARK
        assert "QMainWindow" in qapp.styleSheet()
        dark_window = qapp.palette().color(QPalette.ColorRole.Window).name().lower()
        assert dark_window == theme.DARK.window.lower()
    finally:
        theme.apply_theme(qapp, "light")


def test_nav_icons_and_app_icon_render(qapp) -> None:
    icon = icons.nav_icon("scan", "#525B69", "#3563E9", "#8A93A2")
    assert not icon.isNull()
    pixmap = icon.pixmap(18, 18)
    assert not pixmap.isNull()

    app_icon = icons.app_icon()
    assert not app_icon.isNull()
    assert not app_icon.pixmap(64, 64).isNull()
    assert set(icons.icon_names()) >= {"scan", "rules", "plan", "transfer"}


def test_page_header_exposes_actions(qapp) -> None:
    header = PageHeader("测试页", "说明文字")
    assert header.title_label.text() == "测试页"
    assert header.subtitle_label.text() == "说明文字"
    assert not header.subtitle_label.isHidden()

    header.set_subtitle("")
    assert header.subtitle_label.isHidden()


def test_style_views_enables_soft_table_style(qapp) -> None:
    table = QTableWidget(3, 2)
    theme.style_views(table)
    assert table.alternatingRowColors()
    assert not table.showGrid()
    assert table.verticalHeader().defaultSectionSize() == 30
    assert table.horizontalHeader().defaultAlignment() & Qt.AlignmentFlag.AlignLeft


def test_theme_assets_materialize() -> None:
    assert Path(icons.check_asset("#FFFFFF")).is_file()
    assert Path(icons.chevron_asset("#525B69")).is_file()


def test_theme_wipe_animates_and_hides(qapp, qtbot) -> None:
    from PyQt6.QtGui import QPixmap
    from PyQt6.QtWidgets import QWidget

    from ui.widgets.theme_transition import ThemeWipe

    host = QWidget()
    qtbot.addWidget(host)
    host.resize(200, 120)
    host.show()

    wipe = ThemeWipe(host)
    wipe.setGeometry(host.rect())
    snapshot = QPixmap(200, 120)
    snapshot.fill(Qt.GlobalColor.black)
    wipe.set_snapshot(snapshot)
    wipe.show()

    wipe.progress = 0.5
    assert wipe.progress == 0.5

    wipe.reveal()
    qtbot.waitUntil(wipe.isHidden, timeout=2000)
