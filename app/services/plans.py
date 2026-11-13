from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from pathlib import Path

from core.executor import ExecutionResult, PlanExecutor, ProgressCallback
from core.planner import PlanPreview, build_preview
from core.rules import Rule
from data.db import Database
from data.models import IndexedFile
from data.repositories import files as files_repo
from data.repositories import plans as plan_repo
from data.repositories import rules as rule_repo
from data.repositories import workspaces as workspace_repo

log = logging.getLogger(__name__)


@dataclass
class PlanJob:
    """Handle for a background execute/undo so the UI thread can poll or cancel it."""

    cancel_event: threading.Event
    thread: threading.Thread | None = None
    result: ExecutionResult | None = None
    error: BaseException | None = None

    def cancel(self) -> None:
        self.cancel_event.set()

    @property
    def finished(self) -> bool:
        return self.thread is None or not self.thread.is_alive()

    def wait(self, timeout: float | None = None) -> bool:
        if self.thread is None:
            return True
        self.thread.join(timeout)
        return not self.thread.is_alive()


class PlanService:
    def __init__(self, database: Database) -> None:
        self.database = database

    # ------------------------------------------------------------------ reads

    def root(self, workspace_id: int) -> Path:
        with self.database.session() as conn:
            row = workspace_repo.get(conn, workspace_id)
        if row is None:
            raise LookupError(f"工作区不存在: {workspace_id}")
        path = Path(row["root_path"])
        if not path.is_dir():
            raise ValueError(f"工作区目录不可用: {path}")
        return path

    def rules(self, workspace_id: int) -> list[Rule]:
        with self.database.session() as conn:
            return rule_repo.list_rules(conn, workspace_id)

    def entries(self, workspace_id: int) -> list[IndexedFile]:
        with self.database.session() as conn:
            return [
                IndexedFile.from_row(row)
                for row in files_repo.list_entries(conn, workspace_id, limit=None)
            ]

    def preview(self, workspace_id: int) -> PlanPreview:
        return build_preview(self.entries(workspace_id), self.rules(workspace_id))

    def list_plans(self, workspace_id: int, limit: int = 50):
        with self.database.session() as conn:
            return plan_repo.list_plans(conn, workspace_id, limit)

    def plan(self, workspace_id: int, plan_id: int):
        with self.database.session() as conn:
            return plan_repo.get_for_workspace(conn, workspace_id, plan_id)

    def plan_items(self, plan_id: int):
        with self.database.session() as conn:
            return plan_repo.items(conn, plan_id)

    def plan_summary(self, plan_id: int) -> dict[str, int]:
        with self.database.session() as conn:
            return plan_repo.summary(conn, plan_id)

    # ------------------------------------------------------------------ writes

    def save_plan(self, workspace_id: int, preview: PlanPreview, note: str | None = None) -> int:
        with self.database.session() as conn:
            return plan_repo.create(conn, workspace_id, preview.items, note)

    def generate(self, workspace_id: int, note: str | None = None) -> tuple[int, PlanPreview]:
        """Build the preview and persist it as a draft plan in one step."""
        preview = self.preview(workspace_id)
        plan_id = self.save_plan(workspace_id, preview, note)
        return plan_id, preview

    def discard(self, workspace_id: int, plan_id: int) -> None:
        """Delete a draft plan that was never executed."""
        with self.database.session() as conn:
            row = plan_repo.get_for_workspace(conn, workspace_id, plan_id)
            if row is not None and row["status"] in ("draft", "approved", "failed"):
                conn.execute("DELETE FROM plan WHERE id = ?", (plan_id,))

    def confirm(self, workspace_id: int, plan_id: int) -> None:
        with self.database.session() as conn:
            if plan_repo.get_for_workspace(conn, workspace_id, plan_id) is not None:
                plan_repo.set_status(conn, plan_id, "approved", touched="approved_at")

    # ----------------------------------------------------------------- running

    def _executor(self, workspace_id: int) -> PlanExecutor:
        from app.services.snapshots import SnapshotService

        root = self.root(workspace_id)
        try:
            service: object | None = SnapshotService(self.database, workspace_id)
        except Exception as exc:  # git missing or the repo could not be prepared
            log.warning("快照服务不可用，本次整理不建快照: %s", exc)
            service = None
        return PlanExecutor(self.database, workspace_id, root, snapshot_service=service)

    def execute(self, workspace_id: int, plan_id: int, **kwargs) -> ExecutionResult:
        return self._executor(workspace_id).execute(plan_id, **kwargs)

    def undo(self, workspace_id: int, plan_id: int, **kwargs) -> ExecutionResult:
        return self._executor(workspace_id).undo(plan_id, **kwargs)

    def start(
        self,
        workspace_id: int,
        plan_id: int,
        *,
        undo: bool = False,
        on_progress: ProgressCallback | None = None,
    ) -> PlanJob:
        cancel_event = threading.Event()
        job = PlanJob(cancel_event)
        action = self.undo if undo else self.execute

        def runner() -> None:
            try:
                job.result = action(
                    workspace_id,
                    plan_id,
                    cancel_event=cancel_event,
                    on_progress=on_progress,
                )
            except BaseException as exc:  # reported to the UI through job.error
                job.error = exc

        thread = threading.Thread(
            target=runner,
            name=f"snapsort-plan-{plan_id}-{'undo' if undo else 'run'}",
            daemon=True,
        )
        job.thread = thread
        thread.start()
        return job
