from __future__ import annotations

from PyQt6.QtCore import QObject, QTimer, pyqtSignal

from app.services.duplicates import DuplicateService
from core.duplicates import DuplicateEntry
from data.db import Database


class DuplicateController(QObject):
    """Runs detection and cleanup on a worker thread, reporting through queued signals."""

    progress = pyqtSignal(object)
    detected = pyqtSignal(object)
    cleaned = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(self, database: Database, parent=None) -> None:
        super().__init__(parent)
        self.service = DuplicateService(database)
        self._job = None
        self._kind = ""
        self._timer = QTimer(self)
        self._timer.setInterval(150)
        self._timer.timeout.connect(self._poll)

    @property
    def running(self) -> bool:
        return self._job is not None

    def start_detect(self, workspace_id: int, keep_policy: str) -> bool:
        if self.running:
            return False
        self._job = self.service.start(
            workspace_id, keep_policy=keep_policy, on_progress=self.progress.emit
        )
        self._kind = "detect"
        self._timer.start()
        return True

    def start_cleanup(self, workspace_id: int, entries: list[DuplicateEntry]) -> bool:
        if self.running:
            return False
        self._job = self.service.start_cleanup(workspace_id, entries)
        self._kind = "cleanup"
        self._timer.start()
        return True

    def cancel(self) -> None:
        if self._job is not None:
            self._job.cancel()

    def _poll(self) -> None:
        job = self._job
        if job is None:
            self._timer.stop()
            return
        if not job.finished:
            return

        self._timer.stop()
        self._job = None
        kind, self._kind = self._kind, ""
        if job.error is not None:
            self.failed.emit(f"{type(job.error).__name__}: {job.error}")
        elif kind == "detect":
            if job.report is None:
                self.failed.emit("重复检测未返回结果")
            else:
                self.detected.emit(job.report)
        elif kind == "cleanup":
            if job.result is None:
                self.failed.emit("清理任务未返回结果")
            else:
                self.cleaned.emit(job.result)
        else:
            self.failed.emit("未知的后台任务")
