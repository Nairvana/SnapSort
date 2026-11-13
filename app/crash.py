from __future__ import annotations

import faulthandler
import logging
import os
import platform
import sys
import threading
import traceback
from datetime import datetime
from pathlib import Path

from app import __version__

log = logging.getLogger(__name__)

_fault_handle = None
_fault_path: Path | None = None


def write_report(
    directory: str | Path,
    exc_type: type[BaseException],
    exc: BaseException | None,
    tb,
    *,
    thread: str = "主线程",
) -> Path | None:
    """Write one crash report and return its path; never raise."""
    try:
        folder = Path(directory)
        folder.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")[:-3]
        path = folder / f"crash-{stamp}.log"
        trace = "".join(traceback.format_exception(exc_type, exc, tb))
        text = "\n".join(
            (
                f"SnapSort {__version__}",
                f"时间: {datetime.now().isoformat(sep=' ', timespec='seconds')}",
                f"线程: {thread}",
                f"Python: {sys.version.splitlines()[0]}",
                f"系统: {platform.platform()}",
                f"打包运行: {'是' if getattr(sys, 'frozen', False) else '否'}",
                f"可执行文件: {sys.executable}",
                "",
                trace,
            )
        )
        path.write_text(text, encoding="utf-8")
        return path
    except Exception:  # noqa: BLE001 - reporting must never raise
        return None


def _main_hook(exc_type, exc, tb) -> None:
    if issubclass(exc_type, KeyboardInterrupt):
        _safe_default_hook(exc_type, exc, tb)
        return
    path = write_report(
        _logs_dir(), exc_type, exc, tb, thread=threading.current_thread().name
    )
    log.error(
        "未捕获异常%s",
        f"，已写入 {path}" if path else "",
        exc_info=(exc_type, exc, tb),
    )
    _safe_default_hook(exc_type, exc, tb)


def _thread_hook(args: threading.ExceptHookArgs) -> None:
    if args.exc_type is SystemExit:
        return
    name = args.thread.name if args.thread is not None else "未知线程"
    path = write_report(
        _logs_dir(), args.exc_type, args.exc_value, args.exc_traceback, thread=name
    )
    log.error(
        "线程 %s 未捕获异常%s",
        name,
        f"，已写入 {path}" if path else "",
        exc_info=(args.exc_type, args.exc_value, args.exc_traceback),
    )


def _safe_default_hook(exc_type, exc, tb) -> None:
    """Windowed builds have no stderr; the default hook would fail there."""
    try:
        sys.__excepthook__(exc_type, exc, tb)
    except Exception:  # noqa: BLE001
        pass


def _logs_dir() -> Path:
    return _fault_path.parent if _fault_path is not None else Path.cwd() / "logs"


def install(directory: str | Path) -> Path:
    """Route uncaught and fatal errors into ``directory`` for packaged builds."""
    global _fault_handle, _fault_path
    folder = Path(directory)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "fatal.log"

    if _fault_handle is not None and _fault_path == path:
        sys.excepthook = _main_hook
        threading.excepthook = _thread_hook
        return path

    if _fault_handle is not None:
        faulthandler.disable()
        try:
            _fault_handle.close()
        except OSError:
            pass
        _fault_handle = None

    handle = open(path, "a", encoding="utf-8", buffering=1)
    handle.write(
        f"\n=== {datetime.now().isoformat(sep=' ', timespec='seconds')} "
        f"SnapSort {__version__} pid={os.getpid()} ===\n"
    )
    faulthandler.enable(file=handle, all_threads=True)
    _fault_handle = handle
    _fault_path = path

    sys.excepthook = _main_hook
    threading.excepthook = _thread_hook
    return path
