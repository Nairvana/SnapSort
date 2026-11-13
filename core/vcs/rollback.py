from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from common.errors import GitCommandError, PathValidationError
from common.winpath import safe_relative_path
from core.vcs.git_cli import GitRepo


class RollbackStatus(str, Enum):
    RESTORED = "restored"
    UNCHANGED = "unchanged"
    NOT_IN_SNAPSHOT = "not_in_snapshot"
    FAILED = "failed"


@dataclass(frozen=True)
class RollbackResult:
    status: RollbackStatus
    rel_path: str
    commit_hash: str
    message: str = ""


def rollback_file(repo: GitRepo, commit_hash: str, rel_path: str) -> RollbackResult:
    try:
        rel = safe_relative_path(rel_path).as_posix()
    except PathValidationError as exc:
        return RollbackResult(RollbackStatus.FAILED, str(rel_path), commit_hash, str(exc))

    try:
        if not repo.path_in_commit(commit_hash, rel):
            return RollbackResult(
                RollbackStatus.NOT_IN_SNAPSHOT,
                rel,
                commit_hash,
                "该快照中不存在此文件",
            )
        if not repo.differs_from_commit(commit_hash, rel):
            return RollbackResult(
                RollbackStatus.UNCHANGED,
                rel,
                commit_hash,
                "当前内容与该快照一致，无需恢复",
            )
        result = repo.restore_file(commit_hash, rel)
        if not result.ok:
            return RollbackResult(
                RollbackStatus.FAILED,
                rel,
                commit_hash,
                result.error_text(),
            )
        return RollbackResult(RollbackStatus.RESTORED, rel, commit_hash, "已恢复")
    except GitCommandError as exc:
        return RollbackResult(RollbackStatus.FAILED, rel, commit_hash, str(exc))
