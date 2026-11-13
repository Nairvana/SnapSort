from __future__ import annotations

from PyQt6.QtWidgets import QLabel, QSizePolicy


class StatusBadge(QLabel):
    """Compact pill label whose colour follows the level property."""

    def __init__(self, text: str = "", level: str = "neutral", parent=None) -> None:
        super().__init__(text, parent)
        self.setToolTip(text)
        self.setProperty("role", "badge")
        self.setProperty("level", level)
        self.setSizePolicy(
            QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed
        )

    def set_level(self, level: str) -> None:
        if self.property("level") == level:
            return
        self.setProperty("level", level)
        self.style().unpolish(self)
        self.style().polish(self)

    def set_status(self, text: str, level: str = "neutral") -> None:
        self.setText(text)
        self.setToolTip(text)
        self.set_level(level)
