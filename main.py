from __future__ import annotations

import argparse
import logging
import sys

from app import __version__


def _check_transfer_stack() -> str:
    """Import the LAN server pieces so packaged builds fail self-check loudly."""
    import io

    import qrcode
    import uvicorn
    import uvicorn.lifespan.on  # noqa: F401
    import uvicorn.loops.auto  # noqa: F401
    import uvicorn.protocols.http.auto  # noqa: F401
    import uvicorn.protocols.websockets.auto  # noqa: F401
    from fastapi import FastAPI  # noqa: F401

    buffer = io.BytesIO()
    qrcode.make("http://127.0.0.1/health").save(buffer, format="PNG")
    return f"uvicorn {uvicorn.__version__} · 二维码 {len(buffer.getvalue())} 字节"


def run_check() -> int:
    from app.bootstrap import bootstrap

    try:
        _, report = bootstrap()
    except Exception:
        logging.getLogger("snapsort").exception("启动自检失败")
        return 1

    try:
        transfer = _check_transfer_stack()
    except Exception as exc:
        transfer = f"不可用 ({exc})"
        transfer_ok = False
    else:
        transfer_ok = True

    print(f"SnapSort {__version__}")
    print(f"数据目录: {report.data_dir}")
    print(f"数据库: {report.database_path} (schema v{report.schema_version})")
    print(f"日志: {report.log_file}")
    if report.git.available:
        print(f"Git: {report.git.raw_version} ({report.git.executable})")
        if not report.git.supports_restore:
            print("Git: 版本过低，单文件回滚不可用")
    else:
        print(f"Git: 不可用，快照功能降级 ({report.git.error})")
    print(f"传输组件: {transfer}")
    if not transfer_ok:
        print("自检未通过")
        return 1
    print("自检通过")
    return 0


def _configure_console() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass


def main(argv: list[str] | None = None) -> int:
    _configure_console()
    parser = argparse.ArgumentParser(
        prog="snapsort",
        description="面向 Windows 的本地文件整理与版本快照工具",
    )
    parser.add_argument("--version", action="version", version=f"SnapSort {__version__}")
    parser.add_argument("--check", action="store_true", help="初始化环境并输出自检结果")
    args = parser.parse_args(argv)

    if args.check:
        return run_check()

    try:
        from ui.application import run
    except ImportError as exc:
        print(f"GUI 依赖缺失（请先安装 PyQt6）：{exc}")
        return 2
    return run()


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
