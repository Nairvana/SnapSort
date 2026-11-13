from __future__ import annotations

import logging
import os
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Sequence

from send2trash import send2trash

from common.winpath import extended_path
from core.duplicates import (
    DEFAULT_KEEP_POLICY,
    DuplicateEntry,
    DuplicateReport,
    absolute_path,
    detect,
)
from data.db import Database
from data.models import CandidateFile
from data.repositories import files as files_repo
from data.repositories import operations as op_repo
from data.repositories import workspaces as workspace_repo

log = logging.getLogger(__name__)


class DuplicateJob:
    """Handle for a background scan for duplicates; cancel from the UI thread."""

    def __init__(self, cancel_event: threading.Event) -> None:
        self.cancel_event = cancel_event
        self.thread: threading.Thread | None = None
        self.report: DuplicateReport | None = None
        self.error: BaseException | None = None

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


@dataclass(frozen=True)
class CleanupResult:
    trashed: int
    skipped: int
    failed: int
    reclaimed_bytes: int
    problems: tuple[str, ...]
    cancelled: bool = False

    @property
    def handled(self) -> int:
        return self.trashed + self.skipped + self.failed


class CleanupJob:
    """Handle for a background cleanup; cancel stops before the next file."""

    def __init__(self, cancel_event: threading.Event) -> None:
        self.cancel_event = cancel_event
        self.thread: threading.Thread | None = None
        self.result: CleanupResult | None = None
        self.error: BaseException | None = None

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


class DuplicateService:
    def __init__(self, database: Database) -> None:
        self.database = database

    def detect(
        self,
        workspace_id: int,
        *,
        keep_policy: str = DEFAULT_KEEP_POLICY,
        min_size: int = 1,
        on_progress: Callable[[object], None] | None = None,
        cancel_event: threading.Event | None = None,
    ) -> DuplicateReport:
        """Hash the index and group identical files; cached fingerprints are written back.

        ``on_progress`` fires on the calling thread, so through ``start`` it must be
        marshalled by the UI.
        """
        conn = self.database.connect()
        try:
            workspace = workspace_repo.get(conn, workspace_id)
            if workspace is None:
                raise LookupError(f"workspace not found: {workspace_id}")
            root = Path(workspace["root_path"])
            if not root.is_dir():
                raise ValueError(f"workspace root is not available: {root}")

            rows = files_repo.list_candidates(conn, workspace_id, min_size=min_size)
            candidates = [CandidateFile.from_row(row) for row in rows]

            report = detect(
                root,
                candidates,
                keep_policy=keep_policy,
                on_progress=on_progress,
                should_cancel=(cancel_event.is_set if cancel_event is not None else None),
            )

            for update in report.updates:
                files_repo.set_hashes(
                    conn,
                    update.file_id,
                    quick_hash=update.quick_hash,
                    sha256=update.sha256,
                )
            conn.commit()
            return report
        finally:
            conn.close()

    def start(
        self,
        workspace_id: int,
        *,
        keep_policy: str = DEFAULT_KEEP_POLICY,
        min_size: int = 1,
        on_progress: Callable[[object], None] | None = None,
    ) -> DuplicateJob:
        cancel_event = threading.Event()
        job = DuplicateJob(cancel_event)

        def runner() -> None:
            try:
                job.report = self.detect(
                    workspace_id,
                    keep_policy=keep_policy,
                    min_size=min_size,
                    on_progress=on_progress,
                    cancel_event=cancel_event,
                )
            except BaseException as exc:  # surfaced to the UI through job.error
                job.error = exc

        thread = threading.Thread(
            target=runner,
            name=f"snapsort-duplicates-{workspace_id}",
            daemon=True,
        )
        job.thread = thread
        thread.start()
        return job

    def cleanup(
        self,
        workspace_id: int,
        entries: Sequence[DuplicateEntry],
        *,
        cancel_event: threading.Event | None = None,
    ) -> CleanupResult:
        """Move the marked duplicates to the Recycle Bin and drop them from the index."""
        trashed = 0
        skipped = 0
        failed = 0
        reclaimed = 0
        cancelled = False
        problems: list[str] = []

        conn = self.database.connect()
        try:
            workspace = workspace_repo.get(conn, workspace_id)
            if workspace is None:
                raise LookupError(f"workspace not found: {workspace_id}")
            root = Path(workspace["root_path"])

            for entry in entries:
                if cancel_event is not None and cancel_event.is_set():
                    cancelled = True
                    problems.append("已取消，剩余文件未处理")
                    break
                row = files_repo.get_entry(conn, workspace_id, entry.file_id)
                if row is None:
                    skipped += 1
                    problems.append(f"{entry.rel_path}：索引中已无该文件")
                    continue
                rel_path = str(row["rel_path"])
                size = int(row["size"] or 0)
                target = absolute_path(root, rel_path)

                if not target.exists():
                    files_repo.delete_ids(conn, [entry.file_id])
                    op_repo.record(
                        conn,
                        workspace_id,
                        op_repo.LoggedOperation(
                            op_repo.OP_TRASH,
                            op_repo.STATUS_SKIPPED,
                            src_rel=rel_path,
                            message="磁盘上已不存在，仅移除索引",
                        ),
                    )
                    conn.commit()
                    skipped += 1
                    problems.append(f"{rel_path}：磁盘上已不存在，仅移除索引")
                    continue

                try:
                    send2trash(extended_path(target))
                except OSError as exc:
                    failed += 1
                    problems.append(f"{rel_path}：{exc}")
                    log.warning("移入回收站失败: %s (%s)", rel_path, exc)
                    continue

                _remove_empty_parents(root, rel_path)
                files_repo.delete_ids(conn, [entry.file_id])
                op_repo.record(
                    conn,
                    workspace_id,
                    op_repo.LoggedOperation(
                        op_repo.OP_TRASH,
                        op_repo.STATUS_DONE,
                        src_rel=rel_path,
                        message="已移入回收站",
                    ),
                )
                conn.commit()
                trashed += 1
                reclaimed += size
        finally:
            conn.close()

        return CleanupResult(
            trashed=trashed,
            skipped=skipped,
            failed=failed,
            reclaimed_bytes=reclaimed,
            problems=tuple(problems),
            cancelled=cancelled,
        )

    def start_cleanup(
        self,
        workspace_id: int,
        entries: Sequence[DuplicateEntry],
    ) -> CleanupJob:
        cancel_event = threading.Event()
        job = CleanupJob(cancel_event)

        def runner() -> None:
            try:
                job.result = self.cleanup(
                    workspace_id, entries, cancel_event=cancel_event
                )
            except BaseException as exc:  # surfaced to the UI through job.error
                job.error = exc

        thread = threading.Thread(
            target=runner,
            name=f"snapsort-cleanup-{workspace_id}",
            daemon=True,
        )
        job.thread = thread
        thread.start()
        return job


def _remove_empty_parents(root: Path, rel_path: str) -> None:
    """Drop directories the deleted file left behind, stopping at the workspace root."""
    current = root
    for name in rel_path.split("/")[:-1]:
        current = current / name
    while current != root:
        try:
            if not current.is_dir() or any(os.scandir(current)):
                break
            current.rmdir()
        except OSError:
            break
        current = current.parent
