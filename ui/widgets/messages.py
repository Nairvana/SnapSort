from __future__ import annotations

from PyQt6.QtWidgets import QLabel


def set_message(label: QLabel, text: str, level: str = "neutral") -> None:
    """Set text plus a semantic colour level (success / warning / danger)."""
    label.setText(text)
    if label.property("level") == level:
        return
    label.setProperty("level", level)
    label.style().unpolish(label)
    label.style().polish(label)
