from __future__ import annotations

from PyQt6.QtCore import QObject, QTimer, pyqtSignal

from app.services.plans import PlanService
from data.db import Database


class PlanController(QObject):
    """Runs execute/undo on a worker thread and reports back through queued signals."""

    progress = pyqtSignal(int, int)
    completed = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(self, database: Database, parent=None) -> None:
        super().__init__(parent)
        self.database = database
        self._job = None
        self._timer = QTimer(self)
        self._timer.setInterval(150)
        self._timer.timeout.connect(self._poll)

    @property
    def running(self) -> bool:
        return self._job is not None

    def start(self, workspace_id: int, plan_id: int, *, undo: bool = False) -> bool:
        if self.running:
            return False
        self._job = PlanService(self.database).start(
            workspace_id, plan_id, undo=undo, on_progress=self.progress.emit
        )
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
        if job.error is not None:
            self.failed.emit(f"{type(job.error).__name__}: {job.error}")
        elif job.result is not None:
            self.completed.emit(job.result)
        else:
            self.failed.emit("整理任务未返回结果")
