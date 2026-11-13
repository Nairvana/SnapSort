from __future__ import annotations

import faulthandler
import sys
import threading

from app import __version__
from app import crash


def _captured_error(message: str):
    try:
        raise RuntimeError(message)
    except RuntimeError:
        return sys.exc_info()


def test_write_report_contains_context(tmp_path) -> None:
    exc_type, exc, tb = _captured_error("boom")

    path = crash.write_report(tmp_path, exc_type, exc, tb, thread="worker-1")

    assert path is not None and path.is_file()
    text = path.read_text(encoding="utf-8")
    assert f"SnapSort {__version__}" in text
    assert "RuntimeError: boom" in text
    assert "worker-1" in text
    assert "打包运行" in text


def test_install_writes_main_and_thread_reports(tmp_path) -> None:
    original_main = sys.excepthook
    original_thread = threading.excepthook
    try:
        fatal = crash.install(tmp_path)
        assert fatal.is_file()
        assert sys.excepthook is not original_main
        assert threading.excepthook is not original_thread

        exc_type, exc, tb = _captured_error("main boom")
        sys.excepthook(exc_type, exc, tb)

        try:
            raise ValueError("thread boom")
        except ValueError as error:
            args = threading.ExceptHookArgs(
                (type(error), error, error.__traceback__, threading.current_thread())
            )
        threading.excepthook(args)

        reports = sorted(tmp_path.glob("crash-*.log"))
        assert len(reports) == 2
        combined = "\n".join(item.read_text(encoding="utf-8") for item in reports)
        assert "main boom" in combined
        assert "thread boom" in combined
    finally:
        sys.excepthook = original_main
        threading.excepthook = original_thread
        faulthandler.disable()
        if crash._fault_handle is not None:
            crash._fault_handle.close()
        crash._fault_handle = None
        crash._fault_path = None
