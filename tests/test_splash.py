from __future__ import annotations

import pytest

pytest.importorskip("PyQt6")

from PyQt6.QtGui import QColor  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

from ui.widgets.splash import SplashScreen  # noqa: E402


@pytest.fixture
def splash(qtbot):
    widget = SplashScreen()
    qtbot.addWidget(widget)
    return widget


def test_intro_progress_clamps_to_unit_range(splash) -> None:
    splash.introProgress = 1.5
    assert splash.introProgress == 1.0
    splash.introProgress = -0.4
    assert splash.introProgress == 0.0


def test_card_paints_opaque_center_on_translucent_window(splash) -> None:
    splash.introProgress = 1.0
    image = splash.grab().toImage()
    assert image.hasAlphaChannel()
    assert image.pixelColor(3, 3).alpha() == 0
    card_pixel = image.pixelColor(60, 210)
    assert card_pixel.alpha() == 255
    assert card_pixel.red() > 200


def test_show_starts_intro_and_finish_fades_out(qtbot, splash) -> None:
    splash.show()
    qtbot.waitUntil(lambda: splash.introProgress > 0.1, timeout=1000)
    splash.finish()
    qtbot.waitUntil(lambda: not splash.isVisible(), timeout=2000)
    assert QApplication.instance() is not None
    assert splash.windowOpacity() == 0.0


def test_loop_starts_after_intro(qtbot, splash) -> None:
    splash.show()
    qtbot.waitUntil(lambda: splash._loop_active, timeout=2500)
    assert splash.introProgress == 1.0
