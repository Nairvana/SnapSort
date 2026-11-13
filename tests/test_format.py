from __future__ import annotations

import re

from common.format import format_size, format_time


def test_format_size() -> None:
    assert format_size(None) == "0 B"
    assert format_size(0) == "0 B"
    assert format_size(512) == "512 B"
    assert format_size(1024) == "1.0 KB"
    assert format_size(1024 * 1024) == "1.0 MB"
    assert format_size(1024**3) == "1.0 GB"


def test_format_time() -> None:
    assert format_time(None) == ""
    assert format_time(0) == ""
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}", format_time(1_700_000_000))
