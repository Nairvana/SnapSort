"""Apply a stored plan to disk, and roll it back item by item."""

from __future__ import annotations

import logging
import os
import shutil
import sqlite3
import stat
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Sequence

from common.errors import PathValidationError, SnapSortError
from common.naming import replace_leaf, with_suffix
from common.winpath import extended_path, safe_relative_path
from core.vcs.snapshot import SnapshotResult, SnapshotTrigger
from data.db import Database
from data.repositories import files as files_repo
from data.repositories import operations as op_repo
from data.repositories import plans as plan_repo
from data.repositories import settings as settings_repo

log = logging.getLogger(__name__)

ProgressCallback = Callable[[int, int], None]

_MAX_SUFFIX_ATTEMPTS = 500


class PlanStateError(SnapSortError):
    """The plan is missing, belongs to another workspace, or is in the wrong status."""


@dataclass
class ExecutionResult:
    plan_id: int
    moved: int = 0
    failed: int = 0
    skipped: int = 0
    cancelled: bool = False
    status: str = "completed"
    before_snapshot: SnapshotResult | None = None
    after_snapshot: SnapshotResult | None = None
    problems: list[str] = field(default_factory=list)

    @property
    def touched(self) -> int:
        return self.moved + self.failed + self.skipped


def _posix_join(parts: Sequence[str]) -> str:
    return "/".join(parts)


def _parent_of(rel_path: str) -> str:
    parent, _, _ = rel_path.rpartition("/")
    return parent


def _free_target(root: Path, dst_rel: str) -> str | None:
    """Push the destination name forward until nothing on disk occupies it."""
    parent, _, leaf = dst_rel.rpartition("/")
    for attempt in range(0, _MAX_SUFFIX_ATTEMPTS):
        candidate = dst_rel if attempt == 0 else replace_leaf(dst_rel, with_suffix(leaf, attempt))
        if not os.path.exists(extended_path(root / candidate)):
            return candidate
    return None


def _create_dirs(root: Path, rel_dir: str) -> list[str]:
    """mkdir level by level so only directories that were really absent get recorded."""
    created: list[str] = []
    parts: list[str] = []
    for part in [item for item in rel_dir.split("/") if item]:
        parts.append(part)
        absolute = root.joinpath(*parts)
        if os.path.isdir(extended_path(absolute)):
            continue
        os.mkdir(extended_path(absolute))
        created.append(_posix_join(parts))
    return created


def _remove_if_empty(root: Path, rel_dir: str) -> bool:
    absolute = root.joinpath(*[part for part in rel_dir.split("/") if part])
    try:
        if os.path.isdir(extended_path(absolute)) and not os.listdir(extended_path(absolute)):
            os.rmdir(extended_path(absolute))
            return True
    except OSError:
        return False
    return False


def _rename(src: Path, dst: Path) -> None:
    """Move across or within volumes; shutil handles the cross-device copy+delete."""
    shutil.move(extended_path(src), extended_path(dst))


@dataclass(frozen=True)
class _Item:
    item_id: int
    file_id: int | None
    src_rel: str
    dst_rel: str


@dataclass(frozen=True)
class _Freshness:
    size: int
    mtime_ns: int
    is_placeholder: bool


class PlanExecutor:
    def __init__(
        self,
        database: Database,
        workspace_id: int,
        root: Path,
        *,
        snapshot_service: object | None = None,
    ) -> None:
        self.database = database
        self.workspace_id = workspace_id
        self.root = Path(root)
        self.snapshot_service = snapshot_service

    # ---------------------------------------------------------------- shared helpers

    def _load_plan(self, plan_id: int, allowed: tuple[str, ...]) -> sqlite3.Row:
        with self.database.session() as conn:
            row = plan_repo.get_for_workspace(conn, self.workspace_id, plan_id)
        if row is None:
            raise PlanStateError(f"计划不存在: {plan_id}")
        if row["status"] not in allowed:
            raise PlanStateError(f"计划当前状态为 {row['status']}，无法执行该操作")
        return row

    def _items(self, plan_id: int, statuses: Sequence[str]) -> list[_Item]:
        with self.database.session() as conn:
            return [
                _Item(int(r["id"]), None if r["file_id"] is None else int(r["file_id"]),
                      str(r["src_rel"]), str(r["dst_rel"]))
                for r in plan_repo.items(conn, plan_id, statuses)
            ]

    def _freshness(self, ids: list[int]) -> dict[int, _Freshness]:
        if not ids:
            return {}
        found: list[sqlite3.Row] = []
        with self.database.session() as conn:
            for start in range(0, len(ids), 500):
                chunk = ids[start : start + 500]
                found.extend(
                    conn.execute(
                        "SELECT id, size, mtime_ns, is_placeholder FROM file_entry "
                        f"WHERE id IN ({', '.join('?' for _ in chunk)})",
                        chunk,
                    )
                )
        return {
            int(row["id"]): _Freshness(
                int(row["size"]), int(row["mtime_ns"]), bool(row["is_placeholder"])
            )
            for row in found
        }

    def _snapshot(self, trigger: SnapshotTrigger, message: str) -> SnapshotResult | None:
        if self.snapshot_service is None:
            return None
        setting = (
            "git.snapshot_before_plan"
            if trigger is SnapshotTrigger.BEFORE_PLAN
            else "git.snapshot_after_plan"
        )
        with self.database.session() as conn:
            if not settings_repo.get(conn, setting, True):
                return None
        try:
            return self.snapshot_service.take(trigger, message)  # type: ignore[attr-defined]
        except Exception as exc:  # a broken snapshot must not block file operations
            log.warning("快照失败(%s): %s", trigger.value, exc)
            return None

    def _log(
        self,
        conn: sqlite3.Connection,
        operation: op_repo.LoggedOperation,
        plan_id: int | None = None,
    ) -> None:
        op_repo.record(conn, self.workspace_id, operation, plan_id=plan_id)

    # ---------------------------------------------------------------- ---- execute

    def execute(
        self,
        plan_id: int,
        *,
        cancel_event: threading.Event | None = None,
        on_progress: ProgressCallback | None = None,
    ) -> ExecutionResult:
        self._load_plan(plan_id, ("draft", "approved", "failed"))
        items = self._items(plan_id, ("pending",))
        result = ExecutionResult(plan_id=plan_id)

        if not items:
            result.problems.append("计划中没有待执行的项目")
            with self.database.session() as conn:
                plan_repo.set_status(conn, plan_id, "completed")
            result.status = "completed"
            return result

        with self.database.session() as conn:
            plan_repo.set_status(conn, plan_id, "executing", touched="executed_at")
            self._log(
                conn,
                op_repo.LoggedOperation(
                    op_type=op_repo.OP_PLAN,
                    status="started",
                    message=f"开始执行，共 {len(items)} 项",
                ),
                plan_id,
            )

        result.before_snapshot = self._snapshot(
            SnapshotTrigger.BEFORE_PLAN, f"计划 #{plan_id} 执行前"
        )

        state = self._freshness([item.file_id for item in items if item.file_id is not None])
        created_dirs: list[str] = []

        conn = self.database.connect()
        try:
            total = len(items)
            for position, item in enumerate(items, start=1):
                if cancel_event is not None and cancel_event.is_set():
                    result.cancelled = True
                    result.skipped += 1
                    continue

                status, final_dst, error = self._apply_item(conn, item, state, created_dirs)
                plan_repo.update_item(
                    conn,
                    item.item_id,
                    status,
                    dst_rel=final_dst,
                    error=error,
                    stamp_executed=status == "done",
                )
                self._log(
                    conn,
                    op_repo.LoggedOperation(
                        op_type=op_repo.OP_MOVE,
                        status=status,
                        src_rel=item.src_rel,
                        dst_rel=final_dst,
                        message=error,
                        item_id=item.item_id,
                    ),
                    plan_id,
                )
                conn.commit()

                if status == "done":
                    result.moved += 1
                elif status == "failed":
                    result.failed += 1
                else:
                    result.skipped += 1
                if error:
                    result.problems.append(f"{item.src_rel}: {error}")
                if on_progress is not None:
                    on_progress(position, total)
        finally:
            if created_dirs:
                self._record_created_dirs(conn, created_dirs, plan_id)
            conn.commit()
            conn.close()

        result.after_snapshot = self._snapshot(
            SnapshotTrigger.AFTER_PLAN, f"计划 #{plan_id} 执行后"
        )
        with self.database.session() as conn:
            result.status = self._finish(conn, plan_id, result)
        return result

    def _apply_item(
        self,
        conn: sqlite3.Connection,
        item: _Item,
        state: dict[int, _Freshness],
        created_dirs: list[str],
    ) -> tuple[str, str, str | None]:
        try:
            src_rel = safe_relative_path(item.src_rel).as_posix()
            dst_rel = safe_relative_path(item.dst_rel).as_posix()
        except PathValidationError as exc:
            return "failed", item.dst_rel, f"路径非法: {exc}"

        if item.file_id is not None:
            record = state.get(item.file_id)
            if record is None:
                return "skipped", dst_rel, "索引中已无该文件，请重新扫描"
            if record.is_placeholder:
                return "skipped", dst_rel, "云端占位符，未下载到本地"

        src = self.root / src_rel
        try:
            info = os.stat(extended_path(src), follow_symlinks=False)
        except OSError:
            return "failed", dst_rel, "源文件不存在"
        if not stat.S_ISREG(info.st_mode):
            return "skipped", dst_rel, "不是普通文件（链接或目录），已跳过"

        if item.file_id is not None:
            record = state[item.file_id]
            if record.size != info.st_size or record.mtime_ns != info.st_mtime_ns:
                return "skipped", dst_rel, "文件在扫描后被修改，请重新扫描并生成计划"

        resolved = _free_target(self.root, dst_rel)
        if resolved is None:
            return "failed", dst_rel, "目标名称重复过多，无法避让"

        dst = self.root / resolved
        try:
            created_dirs.extend(_create_dirs(self.root, _parent_of(resolved)))
        except OSError as exc:
            return "failed", dst_rel, f"创建目录失败: {exc.strerror or exc}"

        try:
            _rename(src, dst)
        except OSError as exc:
            return "failed", dst_rel, f"移动失败: {exc.strerror or exc}"

        if item.file_id is not None:
            self._sync_index(conn, item.file_id, resolved)
        return "done", resolved, None

    def _sync_index(self, conn: sqlite3.Connection, file_id: int, rel_path: str) -> None:
        name = Path(rel_path).name
        error = files_repo.move_entry(
            conn,
            self.workspace_id,
            file_id,
            rel_path=rel_path,
            name=name,
            ext=Path(name).suffix.lower(),
        )
        if error:
            log.warning("索引未同步(%s): %s", rel_path, error)

    def _record_created_dirs(
        self, conn: sqlite3.Connection, created_dirs: list[str], plan_id: int
    ) -> None:
        seen: set[str] = set()
        for rel_dir in created_dirs:
            if rel_dir in seen:
                continue
            seen.add(rel_dir)
            self._log(
                conn,
                op_repo.LoggedOperation(
                    op_type=op_repo.OP_MKDIR, status="done", dst_rel=rel_dir
                ),
                plan_id,
            )

    def _finish(self, conn: sqlite3.Connection, plan_id: int, result: ExecutionResult) -> str:
        summary = plan_repo.summary(conn, plan_id)
        if result.cancelled:
            status = "failed"
            note = "已取消，剩余项目保持待执行"
        elif summary["failed"]:
            status = "failed"
            note = f"{summary['failed']} 项失败"
        else:
            status = "completed"
            note = None
        plan_repo.set_status(conn, plan_id, status, note=note)
        self._log(
            conn,
            op_repo.LoggedOperation(
                op_type=op_repo.OP_PLAN,
                status="done" if status == "completed" else "failed",
                message=(
                    f"移动 {result.moved} 项，失败 {result.failed} 项，"
                    f"跳过 {result.skipped} 项"
                ),
            ),
            plan_id,
        )
        return status

    # ---------------------------------------------------------------- ---- undo

    def undo(
        self,
        plan_id: int,
        *,
        cancel_event: threading.Event | None = None,
        on_progress: ProgressCallback | None = None,
    ) -> ExecutionResult:
        self._load_plan(plan_id, ("executing", "completed", "failed"))
        items = self._items(plan_id, ("done",))
        result = ExecutionResult(plan_id=plan_id)
        if not items:
            result.problems.append("没有可撤销的已执行项目")
            result.status = "undone"
            with self.database.session() as conn:
                plan_repo.set_status(conn, plan_id, "undone", touched="undone_at")
            return result

        created_dirs = [
            str(row["dst_rel"])
            for row in self._mkdir_rows(plan_id)
            if row["dst_rel"]
        ]

        conn = self.database.connect()
        try:
            total = len(items)
            for position, item in enumerate(reversed(items), start=1):
                if cancel_event is not None and cancel_event.is_set():
                    result.cancelled = True
                    break

                status, error = self._revert_item(conn, item)
                plan_repo.update_item(
                    conn, item.item_id, "pending" if status == "done" else status, error=error
                )
                self._log(
                    conn,
                    op_repo.LoggedOperation(
                        op_type=op_repo.OP_UNDO_MOVE,
                        status=status,
                        src_rel=item.dst_rel,
                        dst_rel=item.src_rel,
                        message=error,
                        item_id=item.item_id,
                    ),
                    plan_id,
                )
                conn.commit()

                if status == "done":
                    result.moved += 1
                elif status == "failed":
                    result.failed += 1
                    if error:
                        result.problems.append(f"{item.dst_rel}: {error}")
                else:
                    result.skipped += 1
                if on_progress is not None:
                    on_progress(position, total)

            self._clean_dirs(conn, created_dirs, plan_id)
            result.status = self._finish_undo(conn, plan_id, result)
            conn.commit()
        finally:
            conn.close()
        return result

    def _mkdir_rows(self, plan_id: int) -> list[sqlite3.Row]:
        with self.database.session() as conn:
            return list(
                conn.execute(
                    "SELECT id, dst_rel FROM operation_log "
                    "WHERE plan_id = ? AND op_type = ? ORDER BY id DESC",
                    (plan_id, op_repo.OP_MKDIR),
                )
            )

    def _revert_item(self, conn: sqlite3.Connection, item: _Item) -> tuple[str, str | None]:
        src = self.root / item.dst_rel
        original = self.root / item.src_rel
        if not os.path.isfile(extended_path(src)):
            return "skipped", "文件已不在目标位置，未撤销"
        if os.path.exists(extended_path(original)):
            return "failed", "原位置已被占用"
        try:
            _create_dirs(self.root, _parent_of(item.src_rel))
        except OSError as exc:
            return "failed", f"恢复目录失败: {exc.strerror or exc}"
        try:
            _rename(src, original)
        except OSError as exc:
            return "failed", f"撤销移动失败: {exc.strerror or exc}"
        if item.file_id is not None:
            self._sync_index(conn, item.file_id, item.src_rel)
        return "done", None

    def _clean_dirs(self, conn: sqlite3.Connection, created_dirs: list[str], plan_id: int) -> None:
        for rel_dir in sorted(set(created_dirs), key=lambda path: -path.count("/")):
            if _remove_if_empty(self.root, rel_dir):
                self._log(
                    conn,
                    op_repo.LoggedOperation(
                        op_type=op_repo.OP_RMDIR, status="done", dst_rel=rel_dir
                    ),
                    plan_id,
                )

    def _finish_undo(self, conn: sqlite3.Connection, plan_id: int, result: ExecutionResult) -> str:
        remaining = plan_repo.summary(conn, plan_id)["done"]
        if remaining == 0 and not result.cancelled:
            status = "undone" if result.failed == 0 else "partially_undone"
        else:
            status = "partially_undone"
        plan_repo.set_status(conn, plan_id, status, touched="undone_at")
        self._log(
            conn,
            op_repo.LoggedOperation(
                op_type=op_repo.OP_PLAN,
                status="done" if status == "undone" else "failed",
                message=f"撤销 {result.moved} 项，失败 {result.failed} 项，跳过 {result.skipped} 项",
            ),
            plan_id,
        )
        return status
