from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from tempfile import gettempdir

from PyQt6.QtCore import QByteArray, QSize, Qt
from PyQt6.QtGui import QIcon, QPainter, QPixmap
from PyQt6.QtSvg import QSvgRenderer

_CHECK_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16">'
    '<path d="M3.6 8.6l3 2.9 5.8-6.9" fill="none" stroke="{color}" '
    'stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round"/></svg>'
)

_CHEVRON_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 12 8">'
    '<path d="M1.4 1.6l4.6 4.5 4.6-4.5" fill="none" stroke="{color}" '
    'stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/></svg>'
)

_ICONS = {
    "scan": (
        '<circle cx="10.5" cy="10.5" r="6.5"/>'
        '<path d="M15.4 15.4 20.5 20.5"/>'
        '<path d="M8 8.5h5M8 12h3.5"/>'
    ),
    "rules": (
        '<path d="M4 6h16M4 12h16M4 18h16"/>'
        '<circle cx="9" cy="6" r="2.1"/>'
        '<circle cx="15" cy="12" r="2.1"/>'
        '<circle cx="7" cy="18" r="2.1"/>'
    ),
    "plan": (
        '<rect x="5" y="3.5" width="14" height="17" rx="2.5"/>'
        '<path d="M9 3.5h6v4H9z"/>'
        '<path d="M8.5 11h7M8.5 15h5.5"/>'
    ),
    "group": (
        '<rect x="3.5" y="4" width="7.5" height="6.5" rx="1.8"/>'
        '<rect x="13" y="4" width="7.5" height="6.5" rx="1.8"/>'
        '<rect x="3.5" y="13.5" width="7.5" height="6.5" rx="1.8"/>'
        '<rect x="13" y="13.5" width="7.5" height="6.5" rx="1.8"/>'
    ),
    "duplicates": (
        '<rect x="8.5" y="3.5" width="12" height="12" rx="2.5"/>'
        '<path d="M15.5 15.5v3a2 2 0 0 1-2 2h-7a2 2 0 0 1-2-2v-7a2 2 0 0 1 2-2h3"/>'
    ),
    "history": (
        '<circle cx="12" cy="12" r="8"/>'
        '<path d="M12 7.5V12l3.2 2"/>'
    ),
    "report": (
        '<path d="M4 20h16"/>'
        '<path d="M7 20v-6M12 20V6M17 20v-9"/>'
    ),
    "settings": (
        '<circle cx="12" cy="12" r="3"/>'
        '<path d="M12 2.8v2.4M12 18.8v2.4M2.8 12h2.4M18.8 12h2.4'
        'M5.5 5.5l1.7 1.7M16.8 16.8l1.7 1.7M18.5 5.5l-1.7 1.7M7.2 16.8l-1.7 1.7"/>'
    ),
    "transfer": (
        '<rect x="7" y="2.5" width="10" height="19" rx="2.5"/>'
        '<path d="M10.5 18.5h3"/>'
        '<path d="M12 13.5V8.5M9.6 10.9 12 8.5l2.4 2.4"/>'
    ),
    "logs": (
        '<rect x="3" y="4.5" width="18" height="15" rx="2.5"/>'
        '<path d="M7 9l3 3-3 3M12.5 15H17"/>'
    ),
    "folder": (
        '<path d="M3.5 7.5a2 2 0 0 1 2-2h3.7l2 2.4h7.3a2 2 0 0 1 2 2v7.6'
        'a2 2 0 0 1-2 2h-13a2 2 0 0 1-2-2z"/>'
    ),
    "file": (
        '<path d="M6 3.5h7l5 5v12a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2v-15'
        'a2 2 0 0 1 2-2z"/>'
        '<path d="M13 3.5v5h5"/>'
    ),
}

_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" '
    'fill="none" stroke="@color" stroke-width="1.6" '
    'stroke-linecap="round" stroke-linejoin="round">@body</svg>'
)

_LOGO = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">'
    '<rect x="1.5" y="1.5" width="61" height="61" rx="15" fill="@color"/>'
    '<rect x="16" y="18" width="32" height="6.5" rx="3.25" fill="#FFFFFF"/>'
    '<rect x="16" y="29" width="23" height="6.5" rx="3.25" fill="#FFFFFF" opacity="0.82"/>'
    '<rect x="16" y="40" width="14" height="6.5" rx="3.25" fill="#FFFFFF" opacity="0.64"/>'
    "</svg>"
)


def _asset(name: str, svg: str, color: str) -> str:
    """Materialize a themed SVG that QSS can reference via url()."""
    directory = Path(gettempdir()) / "snapsort-theme"
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{name}-{color.lstrip('#').lower()}.svg"
    if not path.exists():
        path.write_text(svg.format(color=color), encoding="utf-8")
    return path.as_posix()


@lru_cache(maxsize=8)
def check_asset(color: str) -> str:
    return _asset("check", _CHECK_SVG, color)


@lru_cache(maxsize=8)
def chevron_asset(color: str) -> str:
    return _asset("chevron", _CHEVRON_SVG, color)


def _svg_pixmap(svg: str, size: int) -> QPixmap:
    renderer = QSvgRenderer(QByteArray(svg.encode("utf-8")))
    scale = 2
    pixmap = QPixmap(size * scale, size * scale)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    renderer.render(painter)
    painter.end()
    pixmap.setDevicePixelRatio(scale)
    return pixmap


@lru_cache(maxsize=64)
def _glyph(name: str, color: str, size: int) -> QPixmap:
    body = _ICONS.get(name, _ICONS["scan"])
    return _svg_pixmap(
        _SVG.replace("@color", color).replace("@body", body), size
    )


@lru_cache(maxsize=64)
def glyph_icon(name: str, color: str, size: int = 16) -> QIcon:
    return QIcon(_glyph(name, color, size))


def nav_icon(name: str, normal: str, selected: str, disabled: str, size: int = 18) -> QIcon:
    icon = QIcon()
    icon.addPixmap(_glyph(name, normal, size), QIcon.Mode.Normal)
    icon.addPixmap(_glyph(name, selected, size), QIcon.Mode.Selected)
    icon.addPixmap(_glyph(name, disabled, size), QIcon.Mode.Disabled)
    icon.addPixmap(_glyph(name, normal, size), QIcon.Mode.Active)
    return icon


@lru_cache(maxsize=4)
def app_icon(color: str = "#3563E9") -> QIcon:
    icon = QIcon()
    for size in (16, 24, 32, 48, 64, 128, 256):
        icon.addPixmap(_svg_pixmap(_LOGO.replace("@color", color), size))
    return icon


def logo_pixmap(color: str, size: int = 32) -> QPixmap:
    return _svg_pixmap(_LOGO.replace("@color", color), size)


def icon_names() -> tuple[str, ...]:
    return tuple(_ICONS)


def icon_size(size: int = 18) -> QSize:
    return QSize(size, size)
