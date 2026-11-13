from __future__ import annotations

import logging
import time
from pathlib import Path

from core.reporter import (
    Breakdown,
    DuplicateSummary,
    SnapshotSummary,
    WorkspaceReport,
    write_csv,
    write_html,
)
from data.db import Database
from data.repositories import files as files_repo
from data.repositories import stats as stats_repo
from data.repositories import workspaces as workspace_repo

log = logging.getLogger(__name__)

class UnknownFormat(Exception):
    """Raised when the caller asks for an export format we do not produce."""


class ReportService:
    def __init__(self, database: Database) -> None:
        self.database = database

    def build(self, workspace_id: int) -> WorkspaceReport:
        conn = self.database.connect()
        try:
            workspace = workspace_repo.get(conn, workspace_id)
            if workspace is None:
                raise LookupError(f"workspace not found: {workspace_id}")

            totals = files_repo.stats(conn, workspace_id)
            coverage = stats_repo.hashed_coverage(conn, workspace_id)
            duplicates = list(stats_repo.duplicate_breakdown(conn, workspace_id))
            snapshot_row = stats_repo.snapshot_stats(conn, workspace_id)
            return WorkspaceReport(
                workspace_id=workspace_id,
                root_path=str(workspace["root_path"]),
                generated_at=int(time.time()),
                last_scan_at=workspace["last_scan_at"],
                files=totals["total"],
                total_bytes=totals["total_size"],
                placeholders=totals["placeholders"],
                extensions=tuple(
                    Breakdown(str(row["key"]), int(row["count"]), int(row["bytes"]))
                    for row in stats_repo.extension_breakdown(conn, workspace_id)
                ),
                directories=tuple(
                    Breakdown(str(row["key"]), int(row["count"]), int(row["bytes"]))
                    for row in stats_repo.directory_breakdown(conn, workspace_id)
                ),
                largest=tuple(
                    Breakdown(str(row["key"]), 1, int(row["bytes"]))
                    for row in stats_repo.largest_files(conn, workspace_id)
                ),
                duplicates=DuplicateSummary(
                    groups=len(duplicates),
                    files=sum(int(row["count"]) for row in duplicates),
                    reclaimable_bytes=sum(
                        int(row["bytes"]) * (int(row["count"]) - 1) for row in duplicates
                    ),
                    confirmed=int(coverage["confirmed"]),
                    indexed=int(coverage["total"]),
                ),
                plans=tuple(
                    Breakdown(str(row["key"]), int(row["count"]), int(row["bytes"]))
                    for row in stats_repo.plan_status_breakdown(conn, workspace_id)
                ),
                operations=tuple(
                    Breakdown(str(row["key"]), int(row["count"]), 0)
                    for row in stats_repo.operation_breakdown(conn, workspace_id)
                ),
                snapshots=SnapshotSummary(
                    count=int(snapshot_row["count"]),
                    changed_files=int(snapshot_row["bytes"]),
                    last_at=snapshot_row["last_at"],
                ),
            )
        finally:
            conn.close()

    def export(self, workspace_id: int, path: str | Path, *, kind: str = "csv") -> Path:
        writer = {"csv": write_csv, "html": write_html}.get(kind.lower().strip())
        if writer is None:
            raise UnknownFormat(f"不支持的导出格式：{kind}")
        written = writer(self.build(workspace_id), path)
        log.info("已导出 %s 报表: %s", kind.upper(), written)
        return written
