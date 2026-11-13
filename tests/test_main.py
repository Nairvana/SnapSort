from __future__ import annotations

from main import _check_transfer_stack


def test_transfer_stack_check_covers_uvicorn_and_qr() -> None:
    report = _check_transfer_stack()

    assert report.startswith("uvicorn ")
    assert "二维码" in report
