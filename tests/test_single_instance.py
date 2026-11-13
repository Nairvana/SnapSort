from __future__ import annotations

import time
import uuid

import pytest

pytest.importorskip("PyQt6")

from ui.single_instance import SingleInstance  # noqa: E402


def test_second_instance_activates_the_first(qapp) -> None:
    name = f"SnapSort-test-{uuid.uuid4().hex}"
    primary = SingleInstance(name)
    secondary = SingleInstance(name)
    events: list[bool] = []
    primary.activated.connect(lambda: events.append(True))
    try:
        assert primary.acquire() is True

        assert secondary.acquire() is False

        deadline = time.monotonic() + 3.0
        while not events and time.monotonic() < deadline:
            qapp.processEvents()
            time.sleep(0.01)
        assert events == [True]
    finally:
        primary.close()
        secondary.close()
