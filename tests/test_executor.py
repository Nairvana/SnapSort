from __future__ import annotations

import dataclasses
import os
import threading
import time

import pytest

from core.executor import PlanExecutor, PlanStateError
from core.planner import build_preview
from core.rules import Rule, RuleMatch
from core.vcs.rollback import RollbackStatus
from core.vcs.snapshot import SnapshotResult
from data.models import FileRecord, IndexedFile
from data.repositories import files as files_repo
from data.repositories import plans as plan_repo
from data.repositories import workspaces


def touch(root, rel: str, content: str = "hello") -> IndexedFile:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    info = path.stat()
    name = rel.rsplit("/", 1)[-1]
    return IndexedFile(
        file_id=0,
        rel_path=rel,
        name=name,
        ext=path.suffix.lower(),
        size=info.st_size,
        mtime_ns=info.st_mtime_ns,
    )


def index(database, workspace_id: int, records: list[IndexedFile]) -> dict[str, int]:
    """Write the file index the way the scanner would and return rel_path -> file_id."""
    rows = [
        FileRecord(
            rel_path=record.rel_path,
            name=record.name,
            ext=record.ext,
            size=record.size,
            mtime_ns=record.mtime_ns,
            is_placeholder=record.is_placeholder,
            device=None,
            inode=None,
        )
        for record in records
    ]
    with database.session() as conn:
        session_id = files_repo.create_scan_session(conn, workspace_id)
        index_map = files_repo.load_index(conn, workspace_id)
        files_repo.upsert_batch(conn, workspace_id, session_id, rows, index_map)
    with database.session() as conn:
        return {
            row["rel_path"].lower(): int(row["id"])
            for row in conn.execute(
                "SELECT id, rel_path FROM file_entry WHERE workspace_id = ?", (workspace_id,)
            )
        }


def make_plan(database, workspace_id: int, rules: list[Rule], records: list[IndexedFile], ids):
    stamped = [
        dataclasses.replace(record, file_id=ids[record.rel_path.lower()]) for record in records
    ]
    preview = build_preview(stamped, rules)
    with database.session() as conn:
        return plan_repo.create(conn, workspace_id, preview.items), preview


def workspace(database, tmp_path):
    root = tmp_path / "files"
    root.mkdir()
    with database.session() as conn:
        return workspaces.get_or_create(conn, root), root


def rule(template: str, name: str = "all", **conditions) -> Rule:
    return Rule(None, name, 1, True, RuleMatch(**conditions), template)


class RecordingSnapshots:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def take(self, trigger, message: str = "") -> SnapshotResult:
        self.calls.append(trigger.value)
        return SnapshotResult(
            committed=True,
            commit_hash="deadbeef",
            committed_at=int(time.time()),
            subject=message,
            trigger=trigger.value,
        )


def test_execute_moves_files_and_updates_index(database, tmp_path) -> None:
    workspace_id, root = workspace(database, tmp_path)
    records = [touch(root, "report.txt"), touch(root, "sub/photo.jpg")]
    ids = index(database, workspace_id, records)
    plan_id, preview = make_plan(
        database, workspace_id, [rule("{ext}/{name}")], records, ids
    )
    assert preview.move_count == 2

    executor = PlanExecutor(database, workspace_id, root)
    result = executor.execute(plan_id)

    assert result.moved == 2
    assert result.status == "completed"
    assert (root / "txt" / "report.txt").read_text(encoding="utf-8") == "hello"
    assert (root / "jpg" / "photo.jpg").exists()
    assert not (root / "sub" / "photo.jpg").exists()

    with database.session() as conn:
        paths = {
            row["rel_path"]
            for row in conn.execute(
                "SELECT rel_path FROM file_entry WHERE workspace_id = ?", (workspace_id,)
            )
        }
        assert paths == {"txt/report.txt", "jpg/photo.jpg"}
        summary = plan_repo.summary(conn, plan_id)
        assert summary["done"] == 2 and summary["pending"] == 0
        assert plan_repo.get(conn, plan_id)["status"] == "completed"


def test_execute_renames_when_target_is_occupied(database, tmp_path) -> None:
    workspace_id, root = workspace(database, tmp_path)
    incoming = touch(root, "in/a.txt", "new")
    blocker = touch(root, "keep/a.txt", "keep")
    ids = index(database, workspace_id, [incoming, blocker])
    plan_id, _ = make_plan(database, workspace_id, [rule("keep/{name}", exts=(".txt",))],
                           [incoming], ids)

    result = PlanExecutor(database, workspace_id, root).execute(plan_id)

    assert result.moved == 1
    assert (root / "keep" / "a.txt").read_text(encoding="utf-8") == "keep"
    assert (root / "keep" / "a (1).txt").read_text(encoding="utf-8") == "new"


def test_execute_skips_files_changed_after_scan(database, tmp_path) -> None:
    workspace_id, root = workspace(database, tmp_path)
    record = touch(root, "a.txt")
    ids = index(database, workspace_id, [record])
    plan_id, _ = make_plan(database, workspace_id, [rule("docs/{name}")], [record], ids)

    time.sleep(0.01)
    (root / "a.txt").write_text("changed content", encoding="utf-8")

    result = PlanExecutor(database, workspace_id, root).execute(plan_id)

    assert result.skipped == 1
    assert "扫描后被修改" in result.problems[0]
    assert (root / "a.txt").exists()
    with database.session() as conn:
        assert plan_repo.summary(conn, plan_id)["skipped"] == 1


def test_execute_reports_missing_source(database, tmp_path) -> None:
    workspace_id, root = workspace(database, tmp_path)
    record = touch(root, "gone.txt")
    ids = index(database, workspace_id, [record])
    plan_id, _ = make_plan(database, workspace_id, [rule("docs/{name}")], [record], ids)
    os.remove(root / "gone.txt")

    result = PlanExecutor(database, workspace_id, root).execute(plan_id)

    assert result.failed == 1
    assert "源文件不存在" in result.problems[0]
    with database.session() as conn:
        assert plan_repo.get(conn, plan_id)["status"] == "failed"


def test_execute_honours_cancel(database, tmp_path) -> None:
    workspace_id, root = workspace(database, tmp_path)
    records = [touch(root, f"f{i}.txt") for i in range(4)]
    ids = index(database, workspace_id, records)
    plan_id, _ = make_plan(database, workspace_id, [rule("docs/{name}")], records, ids)

    cancel = threading.Event()
    cancel.set()
    result = PlanExecutor(database, workspace_id, root).execute(plan_id, cancel_event=cancel)

    assert result.cancelled is True
    assert result.moved == 0
    assert not (root / "docs").exists()
    with database.session() as conn:
        assert plan_repo.summary(conn, plan_id)["pending"] == 4


def test_undo_restores_everything(database, tmp_path) -> None:
    workspace_id, root = workspace(database, tmp_path)
    records = [touch(root, "a.txt"), touch(root, "b.md", "doc")]
    ids = index(database, workspace_id, records)
    plan_id, _ = make_plan(
        database, workspace_id,
        [rule("docs/today/{name}", exts=(".txt",)), rule("mds/{name}", exts=(".md",))],
        records, ids,
    )

    executor = PlanExecutor(database, workspace_id, root)
    assert executor.execute(plan_id).moved == 2
    result = executor.undo(plan_id)

    assert result.moved == 2
    assert result.status == "undone"
    assert (root / "a.txt").read_text(encoding="utf-8") == "hello"
    assert (root / "b.md").exists()
    assert not (root / "docs").exists()
    assert not (root / "mds").exists()

    with database.session() as conn:
        paths = {
            row["rel_path"]
            for row in conn.execute(
                "SELECT rel_path FROM file_entry WHERE workspace_id = ?", (workspace_id,)
            )
        }
        assert paths == {"a.txt", "b.md"}
        ops = [row["op_type"] for row in conn.execute(
            "SELECT op_type FROM operation_log WHERE plan_id = ? ORDER BY id", (plan_id,)
        )]
        assert "mkdir" in ops and "rmdir" in ops


def test_undo_keeps_items_that_cannot_be_restored(database, tmp_path) -> None:
    workspace_id, root = workspace(database, tmp_path)
    record = touch(root, "a.txt")
    ids = index(database, workspace_id, [record])
    plan_id, _ = make_plan(database, workspace_id, [rule("docs/{name}")], [record], ids)

    executor = PlanExecutor(database, workspace_id, root)
    executor.execute(plan_id)
    (root / "a.txt").write_text("someone else", encoding="utf-8")

    result = executor.undo(plan_id)

    assert result.failed == 1
    assert result.status == "partially_undone"
    assert (root / "docs" / "a.txt").exists()


def test_execute_takes_snapshots_when_available(database, tmp_path) -> None:
    workspace_id, root = workspace(database, tmp_path)
    record = touch(root, "a.txt")
    ids = index(database, workspace_id, [record])
    plan_id, _ = make_plan(database, workspace_id, [rule("docs/{name}")], [record], ids)

    service = RecordingSnapshots()
    result = PlanExecutor(database, workspace_id, root, snapshot_service=service).execute(plan_id)

    assert service.calls == ["before_plan", "after_plan"]
    assert result.before_snapshot is not None and result.after_snapshot is not None


def test_snapshot_failures_do_not_block_execution(database, tmp_path) -> None:
    workspace_id, root = workspace(database, tmp_path)
    record = touch(root, "a.txt")
    ids = index(database, workspace_id, [record])
    plan_id, _ = make_plan(database, workspace_id, [rule("docs/{name}")], [record], ids)

    class Broken:
        def take(self, trigger, message: str = ""):
            raise RuntimeError("git missing")

    result = PlanExecutor(database, workspace_id, root, snapshot_service=Broken()).execute(plan_id)
    assert result.moved == 1
    assert (root / "docs" / "a.txt").exists()


def test_rejects_wrong_plan_state_or_owner(database, tmp_path) -> None:
    workspace_id, root = workspace(database, tmp_path)
    other_root = tmp_path / "other"
    other_root.mkdir()
    with database.session() as conn:
        other_id = workspaces.get_or_create(conn, other_root)

    executor = PlanExecutor(database, other_id, other_root)
    with pytest.raises(PlanStateError):
        executor.execute(9999)

    record = touch(root, "a.txt")
    ids = index(database, workspace_id, [record])
    plan_id, _ = make_plan(database, workspace_id, [rule("docs/{name}")], [record], ids)
    with pytest.raises(PlanStateError):
        executor.undo(plan_id)

    done = PlanExecutor(database, workspace_id, root).execute(plan_id)
    assert done.moved == 1
    with pytest.raises(PlanStateError):
        PlanExecutor(database, workspace_id, root).execute(plan_id)


def test_re_execute_after_undo(database, tmp_path) -> None:
    workspace_id, root = workspace(database, tmp_path)
    record = touch(root, "a.txt")
    ids = index(database, workspace_id, [record])
    plan_id, _ = make_plan(database, workspace_id, [rule("docs/{name}")], [record], ids)

    executor = PlanExecutor(database, workspace_id, root)
    executor.execute(plan_id)
    executor.undo(plan_id)
    # An undone plan is closed; the user regenerates a plan instead of rerunning it.
    with pytest.raises(PlanStateError):
        executor.execute(plan_id)


def test_execute_records_real_git_snapshots(database, tmp_path, require_git) -> None:
    from data.repositories import snapshots as snapshot_repo
    from app.services.snapshots import SnapshotService

    workspace_id, root = workspace(database, tmp_path)
    record = touch(root, "notes.txt", "first version")
    ids = index(database, workspace_id, [record])
    plan_id, _ = make_plan(database, workspace_id, [rule("docs/{name}")], [record], ids)

    service = SnapshotService(database, workspace_id)
    result = PlanExecutor(
        database, workspace_id, root, snapshot_service=service
    ).execute(plan_id)

    assert result.before_snapshot is not None
    assert result.moved == 1

    with database.session() as conn:
        stored = snapshot_repo.list_snapshots(conn, workspace_id)
        by_trigger = {row["trigger_type"]: row for row in stored}
        assert set(by_trigger) == {"before_plan", "after_plan"}
        assert result.before_snapshot.commit_hash == by_trigger["before_plan"]["commit_hash"]
        assert result.after_snapshot.commit_hash == by_trigger["after_plan"]["commit_hash"]

        before_files = snapshot_repo.list_snapshot_files(conn, by_trigger["before_plan"]["id"])
        assert {row["rel_path"] for row in before_files} == {"notes.txt"}
        after_files = snapshot_repo.list_snapshot_files(conn, by_trigger["after_plan"]["id"])
        assert "docs/notes.txt" in {row["rel_path"] for row in after_files}

    (root / "docs" / "notes.txt").write_text("second version", encoding="utf-8")
    outcome = service.rollback(by_trigger["before_plan"]["id"], "notes.txt")
    assert outcome.status is RollbackStatus.RESTORED
    assert (root / "notes.txt").read_text(encoding="utf-8") == "first version"
    assert (root / "docs" / "notes.txt").read_text(encoding="utf-8") == "second version"
