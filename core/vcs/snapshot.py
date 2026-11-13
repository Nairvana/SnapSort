from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from pathlib import Path, PurePosixPath

from common.winpath import is_reparse_point
from core.vcs.git_cli import FileChange, GitCommandError, GitRepo
from core.vcs.whitelist import Whitelist

DEFAULT_EXCLUDED_DIRS = frozenset(
    {
        ".git",
        ".hg",
        ".svn",
        "node_modules",
        ".venv",
        "venv",
        "__pycache__",
        ".idea",
        ".vs",
    }
)


class SnapshotTrigger(str, Enum):
    BEFORE_PLAN = "before_plan"
    AFTER_PLAN = "after_plan"
    AFTER_UPLOAD = "after_upload"
    MANUAL = "manual"


_TRIGGER_LABELS = {
    SnapshotTrigger.BEFORE_PLAN: "整理前快照",
    SnapshotTrigger.AFTER_PLAN: "整理完成快照",
    SnapshotTrigger.AFTER_UPLOAD: "手机上传后快照",
    SnapshotTrigger.MANUAL: "手动快照",
}


@dataclass(frozen=True)
class SnapshotResult:
    committed: bool
    commit_hash: str | None
    committed_at: int | None
    subject: str
    trigger: str
    changes: tuple[FileChange, ...] = ()
    warnings: tuple[str, ...] = ()

    @property
    def file_count(self) -> int:
        return len(self.changes)


class SnapshotManager:
    def __init__(
        self,
        repo: GitRepo,
        whitelist: Whitelist | None = None,
        excluded_dirs: frozenset[str] | set[str] | None = None,
    ) -> None:
        self.repo = repo
        self.root = repo.work_tree
        self.whitelist = whitelist or Whitelist()
        source = DEFAULT_EXCLUDED_DIRS if excluded_dirs is None else excluded_dirs
        self.excluded_dirs = frozenset(name.lower() for name in source)

    def collect(self) -> tuple[list[str], list[str], list[str]]:
        """Return (files to add, tracked files missing from disk, warnings)."""
        files: list[str] = []
        warnings: list[str] = []
        stack: list[Path] = [self.root]

        while stack:
            current = stack.pop()
            try:
                with os.scandir(current) as entries:
                    for entry in entries:
                        try:
                            st = entry.stat(follow_symlinks=False)
                        except OSError as exc:
                            warnings.append(f"{entry.path}: {exc}")
                            continue
                        if is_reparse_point(st):
                            continue
                        try:
                            if entry.is_dir(follow_symlinks=False):
                                if entry.name.lower() in self.excluded_dirs:
                                    continue
                                stack.append(Path(entry.path))
                            elif entry.is_file(follow_symlinks=False):
                                if self.whitelist.allows_name(entry.name):
                                    rel = Path(entry.path).relative_to(self.root).as_posix()
                                    files.append(rel)
                        except OSError as exc:
                            warnings.append(f"{entry.path}: {exc}")
            except OSError as exc:
                warnings.append(f"{current}: {exc}")

        files.sort()
        existing = set(files)
        deletions = sorted(
            rel
            for rel in set(self.repo.tracked_paths())
            if rel not in existing and not self._absolute(rel).exists()
        )
        return files, deletions, warnings

    def snapshot(self, trigger: SnapshotTrigger | str, message: str = "") -> SnapshotResult:
        trigger_enum = trigger if isinstance(trigger, SnapshotTrigger) else SnapshotTrigger(str(trigger))
        files, deletions, warnings = self.collect()

        if not files and not deletions:
            return SnapshotResult(
                committed=False,
                commit_hash=None,
                committed_at=None,
                subject="",
                trigger=trigger_enum.value,
                warnings=tuple(warnings),
            )

        results = self.repo.stage(files, deletions)
        for result in results:
            if not result.ok:
                warnings.append(result.error_text())

        staged = self.repo.staged_paths()
        if not staged:
            return SnapshotResult(
                committed=False,
                commit_hash=None,
                committed_at=None,
                subject="",
                trigger=trigger_enum.value,
                warnings=tuple(warnings),
            )

        subject = self._subject(trigger_enum, message)
        commit_result = self.repo.commit(subject)
        if not commit_result.ok:
            raise GitCommandError(f"git commit failed: {commit_result.error_text()}", commit_result)

        commit_hash = self.repo.head()
        info = self.repo.commit_info(commit_hash)
        changes = tuple(self.repo.changed_files(commit_hash))
        return SnapshotResult(
            committed=True,
            commit_hash=commit_hash,
            committed_at=info.committed_at,
            subject=subject,
            trigger=trigger_enum.value,
            changes=changes,
            warnings=tuple(warnings),
        )

    def _absolute(self, rel_path: str) -> Path:
        return self.root.joinpath(*PurePosixPath(rel_path).parts)

    def _subject(self, trigger: SnapshotTrigger, message: str) -> str:
        label = " ".join(message.split()) or _TRIGGER_LABELS[trigger]
        label = label[:120]
        stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        return f"[{trigger.value}] {label} ({stamp})"
