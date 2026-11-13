from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from core.scanner import ScanRules, ScanStats, iter_files
from data.db import Database
from data.models import FileRecord
from data.repositories import files as files_repo
from data.repositories import settings as settings_repo
from data.repositories import workspaces as workspace_repo

BATCH_SIZE = 500


@dataclass(frozen=True)
class ScanProgress:
    files_seen: int
    written: int
    inserted: int
    updated: int
    unchanged: int
    directories: int
    errors: int
    current_path: str


@dataclass(frozen=True)
class ScanOutcome:
    status: str
    scanned_files: int
    directories: int
    inserted: int
    updated: int
    unchanged: int
    removed: int
    errors: int
    excluded_dirs: int
    excluded_files: int
    skipped_links: int
    duration_seconds: float
    warnings: tuple[str, ...]


class ScanJob:
    """Handle for a background scan; safe to cancel from the UI thread."""

    def __init__(self, cancel_event: threading.Event) -> None:
        self.cancel_event = cancel_event
        self.thread: threading.Thread | None = None
        self.outcome: ScanOutcome | None = None
        self.error: BaseException | None = None

    def cancel(self) -> None:
        self.cancel_event.set()

    def wait(self, timeout: float | None = None) -> bool:
        if self.thread is None:
            return True
        self.thread.join(timeout)
        return not self.thread.is_alive()

    @property
    def finished(self) -> bool:
        return self.thread is None or not self.thread.is_alive()


class ScanService:
    def __init__(self, database: Database) -> None:
        self.database = database

    def scan(
        self,
        workspace_id: int,
        *,
        rules: ScanRules | None = None,
        on_progress: Callable[[ScanProgress], None] | None = None,
        cancel_event: threading.Event | None = None,
        prune_missing: bool = True,
    ) -> ScanOutcome:
        """Index the workspace root.

        ``on_progress`` is invoked from the calling thread once per batch; when the scan
        runs through ``start`` it fires on the worker thread and must be marshalled by the UI.
        """
        started = time.monotonic()
        conn = self.database.connect()
        try:
            workspace = workspace_repo.get(conn, workspace_id)
            if workspace is None:
                raise LookupError(f"workspace not found: {workspace_id}")
            root = Path(workspace["root_path"])
            if not root.is_dir():
                raise ValueError(f"workspace root is not available: {root}")

            effective_rules = rules or self._rules(conn)
            session_id = files_repo.create_scan_session(conn, workspace_id)
            conn.commit()

            index = files_repo.load_index(conn, workspace_id)
            stats = ScanStats()
            cancel = cancel_event.is_set if cancel_event is not None else None

            totals = {"inserted": 0, "updated": 0, "unchanged": 0, "written": 0}
            batch: list[FileRecord] = []

            def flush(records: list[FileRecord]) -> None:
                counts = files_repo.upsert_batch(
                    conn, workspace_id, session_id, records, index
                )
                totals["inserted"] += counts.inserted
                totals["updated"] += counts.updated
                totals["unchanged"] += counts.unchanged
                totals["written"] += counts.inserted + counts.updated
                conn.commit()
                if on_progress is not None:
                    on_progress(
                        ScanProgress(
                            files_seen=stats.files,
                            written=totals["written"],
                            inserted=totals["inserted"],
                            updated=totals["updated"],
                            unchanged=totals["unchanged"],
                            directories=stats.directories,
                            errors=stats.errors,
                            current_path=records[-1].rel_path,
                        )
                    )

            for record in iter_files(root, effective_rules, stats, should_cancel=cancel):
                batch.append(record)
                if len(batch) >= BATCH_SIZE:
                    flush(batch)
                    batch = []
            if batch:
                flush(batch)

            cancelled = cancel_event is not None and cancel_event.is_set()
            removed = 0
            if not cancelled and prune_missing:
                removed = files_repo.prune_missing(conn, index)

            status = "cancelled" if cancelled else "completed"
            files_repo.finish_scan_session(
                conn, session_id, status, stats.files, stats.errors
            )
            if not cancelled:
                workspace_repo.update_last_scan(conn, workspace_id)
            conn.commit()

            return ScanOutcome(
                status=status,
                scanned_files=stats.files,
                directories=stats.directories,
                inserted=totals["inserted"],
                updated=totals["updated"],
                unchanged=totals["unchanged"],
                removed=removed,
                errors=stats.errors,
                excluded_dirs=stats.excluded_dirs,
                excluded_files=stats.excluded_files,
                skipped_links=stats.skipped_links,
                duration_seconds=time.monotonic() - started,
                warnings=tuple(stats.warnings),
            )
        finally:
            conn.close()

    def start(
        self,
        workspace_id: int,
        *,
        rules: ScanRules | None = None,
        on_progress: Callable[[ScanProgress], None] | None = None,
        prune_missing: bool = True,
    ) -> ScanJob:
        cancel_event = threading.Event()
        job = ScanJob(cancel_event)

        def runner() -> None:
            try:
                job.outcome = self.scan(
                    workspace_id,
                    rules=rules,
                    on_progress=on_progress,
                    cancel_event=cancel_event,
                    prune_missing=prune_missing,
                )
            except BaseException as exc:  # surfaced to the UI through job.error
                job.error = exc

        thread = threading.Thread(
            target=runner,
            name=f"snapsort-scan-{workspace_id}",
            daemon=True,
        )
        job.thread = thread
        thread.start()
        return job

    def _rules(self, conn) -> ScanRules:
        return ScanRules.from_settings(
            settings_repo.get(conn, "scan.exclude_names"),
            settings_repo.get(conn, "scan.exclude_patterns"),
        )
