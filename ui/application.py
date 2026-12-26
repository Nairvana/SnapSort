from __future__ import annotations

import logging
import sys
import threading

from PyQt6.QtCore import QEventLoop, QTimer
from PyQt6.QtWidgets import QApplication, QMessageBox

from app import __version__
from app.bootstrap import bootstrap
from app.crash import install as install_crash_reports
from common import paths
from data.db import Database
from data.repositories import settings as settings_repo
from ui.icons import app_icon
from ui.main_window import MainWindow
from ui.single_instance import SingleInstance
from ui.theme import apply_theme
from ui.widgets.splash import SplashScreen

log = logging.getLogger(__name__)

_MIN_SPLASH_MS = 1150
_BOOTSTRAP_POLL_MS = 25


def _saved_theme(database: Database) -> str:
    conn = database.connect()
    try:
        return str(settings_repo.get(conn, "ui.theme") or "auto")
    finally:
        conn.close()


def _wait_ms(milliseconds: int) -> None:
    loop = QEventLoop()
    QTimer.singleShot(milliseconds, loop.quit)
    loop.exec()


def run(argv: list[str] | None = None) -> int:
    app = QApplication.instance() or QApplication(
        argv if argv is not None else sys.argv
    )
    app.setApplicationName("SnapSort")
    app.setApplicationVersion(__version__)
    app.setWindowIcon(app_icon())

    paths.activate()
    paths.ensure_app_dirs()

    instance = SingleInstance()
    if not instance.acquire():
        log.info("已有 SnapSort 实例在运行，已请求激活其窗口")
        return 0

    try:
        install_crash_reports(paths.logs_dir())
    except OSError:
        log.exception("无法启用崩溃日志")

    activated_early: list[bool] = []
    instance.activated.connect(lambda: activated_early.append(True))

    splash = SplashScreen()
    splash.setWindowIcon(app.windowIcon())
    splash.show_centered()
    app.processEvents()

    outcome: dict[str, object] = {}

    def _bootstrap() -> None:
        try:
            outcome["value"] = bootstrap()
        except BaseException as exc:
            outcome["error"] = exc
            log.exception("启动初始化失败")

    worker = threading.Thread(target=_bootstrap, name="snapsort-bootstrap", daemon=True)
    worker.start()

    wait = QEventLoop()
    poller = QTimer()
    poller.setInterval(_BOOTSTRAP_POLL_MS)

    def _poll() -> None:
        if worker.is_alive():
            return
        poller.stop()
        wait.quit()

    poller.timeout.connect(_poll)
    poller.start()
    wait.exec()

    error = outcome.get("error")
    if error is not None:
        splash.close()
        QMessageBox.critical(
            None,
            "SnapSort 启动失败",
            f"无法完成启动初始化：\n\n{error}",
        )
        return 1

    database, report = outcome["value"]  # type: ignore[misc]
    tokens = apply_theme(app, _saved_theme(database), stylesheet=False)
    app.setWindowIcon(app_icon(tokens.accent))
    splash.refresh()

    remaining = _MIN_SPLASH_MS - splash.elapsed_ms()
    if remaining > 0:
        _wait_ms(remaining)

    window = MainWindow(database, report)
    window.show()
    splash.finish()

    def _activate_window() -> None:
        if window.isMinimized():
            window.showNormal()
        else:
            window.show()
        window.raise_()
        window.activateWindow()

    instance.activated.connect(_activate_window)
    if activated_early:
        _activate_window()

    return app.exec()
