from __future__ import annotations

import pytest

pytest.importorskip("PyQt6")

from PyQt6.QtWidgets import QApplication  # noqa: E402

from ui import theme  # noqa: E402
from ui.widgets.backdrop import GlassBackdrop  # noqa: E402


@pytest.fixture
def backdrop(qtbot):
    widget = GlassBackdrop()
    widget.resize(320, 220)
    qtbot.addWidget(widget)
    return widget


def test_backdrop_switches_between_plain_and_aurora(qapp, backdrop) -> None:
    try:
        theme.apply_theme(qapp, "light", stylesheet=False)
        backdrop.set_mode("light")
        plain = backdrop.grab().toImage().pixelColor(160, 110)
        assert plain.alpha() == 255

        theme.apply_theme(qapp, "glass", stylesheet=False)
        backdrop.set_mode("glass")
        aurora = backdrop.grab().toImage().pixelColor(160, 110)
        assert aurora.alpha() == 255
        assert (aurora.red(), aurora.green(), aurora.blue()) != (
            plain.red(),
            plain.green(),
            plain.blue(),
        )
    finally:
        theme.apply_theme(QApplication.instance(), "light", stylesheet=False)


def test_backdrop_clip_overshoots_bottom_edge(backdrop) -> None:
    path = backdrop._clip_path()
    assert path.boundingRect().bottom() > backdrop.height()


def test_backdrop_tracks_window_palette_outside_glass(qapp, backdrop) -> None:
    try:
        theme.apply_theme(qapp, "dark", stylesheet=False)
        backdrop.set_mode("dark")
        pixel = backdrop.grab().toImage().pixelColor(10, 10)
        assert pixel.name().lower() == theme.DARK.window.lower()
    finally:
        theme.apply_theme(QApplication.instance(), "light", stylesheet=False)
