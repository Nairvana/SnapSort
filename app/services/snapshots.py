from __future__ import annotations

import time
from pathlib import Path

from common import paths
from core.vcs.git_cli import GitRepo
from core.vcs.rollback import RollbackResult, RollbackStatus, rollback_file
from core.vcs.snapshot import SnapshotManager, SnapshotResult, SnapshotTrigger
from core.vcs.whitelist import Whitelist
from data.db import Database
from data.repositories import settings as settings_repo
from data.repositories import snapshots as snapshot_repo
from data.repositories import workspaces


def _infer_trigger(subject: str) -> str:
    for trigger in SnapshotTrigger:
        if subject.startswith(f"[{trigger.value}]"):
            return trigger.value
    return SnapshotTrigger.MANUAL.value


class SnapshotService:
    def __init__(self, database: Database, workspace_id: int) -> None:
        self.database = database
        self.workspace_id = workspace_id

        with database.session() as conn:
            row = workspaces.get(conn, workspace_id)
            if row is None:
                raise LookupError(f"workspace not found: {workspace_id}")
            self.root = Path(row["root_path"])
            extensions = settings_repo.get(conn, "git.whitelist_extensions")

        if not self.root.is_dir():
            raise ValueError(f"workspace root is not available: {self.root}")

        whitelist = Whitelist(extensions) if extensions is not None else Whitelist()
        self.repo = GitRepo.init(paths.snapshot_repo_dir(workspace_id), self.root)
        self.manager = SnapshotManager(self.repo, whitelist)

    def take(self, trigger: SnapshotTrigger | str, message: str = "") -> SnapshotResult:
        result = self.manager.snapshot(trigger, message)
        if result.committed and result.commit_hash:
            with self.database.session() as conn:
                snapshot_repo.insert_snapshot(
                    conn,
                    self.workspace_id,
                    commit_hash=result.commit_hash,
                    trigger_type=result.trigger,
                    subject=result.subject,
                    message=message or None,
                    committed_at=result.committed_at or int(time.time()),
                    changes=[
                        (change.rel_path, change.old_rel_path, change.change_type)
                        for change in result.changes
                    ],
                )
        return result

    def refresh_history(self, limit: int = 200) -> int:
        commits = self.repo.history(limit)
        inserted = 0
        with self.database.session() as conn:
            existing = {
                row["commit_hash"]
                for row in snapshot_repo.list_snapshots(conn, self.workspace_id, limit=limit)
            }
            for commit in commits:
                if commit.commit_hash in existing:
                    continue
                changes = self.repo.changed_files(commit.commit_hash)
                snapshot_repo.insert_snapshot(
                    conn,
                    self.workspace_id,
                    commit_hash=commit.commit_hash,
                    trigger_type=_infer_trigger(commit.subject),
                    subject=commit.subject,
                    message=None,
                    committed_at=commit.committed_at,
                    changes=[
                        (change.rel_path, change.old_rel_path, change.change_type)
                        for change in changes
                    ],
                )
                inserted += 1
        return inserted

    def list_snapshots(self, limit: int = 100):
        with self.database.session() as conn:
            return snapshot_repo.list_snapshots(conn, self.workspace_id, limit)

    def list_files(self, snapshot_id: int):
        with self.database.session() as conn:
            return snapshot_repo.list_snapshot_files(conn, snapshot_id)

    def rollback(self, snapshot_id: int, rel_path: str) -> RollbackResult:
        with self.database.session() as conn:
            row = snapshot_repo.get_snapshot(conn, self.workspace_id, snapshot_id)
        if row is None:
            return RollbackResult(
                RollbackStatus.FAILED,
                rel_path,
                "",
                "快照不存在或不属于当前工作区",
            )
        return rollback_file(self.repo, row["commit_hash"], rel_path)
