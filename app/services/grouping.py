from __future__ import annotations

from app.services.plans import PlanService
from core.planner import PlanPreview
from data.db import Database
from data.models import IndexedFile
from data.repositories import files as files_repo


class GroupingService:
    def __init__(self, database: Database) -> None:
        self.database = database

    def entries(self, workspace_id: int) -> list[IndexedFile]:
        with self.database.session() as conn:
            return [
                IndexedFile.from_row(row)
                for row in files_repo.list_entries(conn, workspace_id, limit=None)
            ]

    def save_plan(
        self,
        workspace_id: int,
        preview: PlanPreview,
        note: str | None = None,
    ) -> int:
        if not preview.items:
            raise ValueError("没有可移动的文件")
        return PlanService(self.database).save_plan(workspace_id, preview, note)