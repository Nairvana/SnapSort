from __future__ import annotations

import os
import threading

import pytest

from app.services.scanning import ScanProgress, ScanService
from core.scanner import ScanRules
from data.repositories import files as files_repo
from data.repositories import settings as settings_repo
from data.repositories import workspaces


@pytest.fixture
def workspace(database, tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    with database.session() as conn:
        workspace_id = workspaces.get_or_create(conn, root)
    return workspace_id, root


def _rows(database, workspace_id) -> dict[str, dict]:
    conn = database.connect()
    try:
        cursor = conn.execute(
            "SELECT rel_path, name, ext, size, mtime_ns, sha256, is_placeholder "
            "FROM file_entry WHERE workspace_id = ?",
            (workspace_id,),
        )
        return {row["rel_path"]: dict(row) for row in cursor}
    finally:
        conn.close()


def test_first_scan_indexes_files(database, workspace) -> None:
    workspace_id, root = workspace
    (root / "a.txt").write_text("hello", encoding="utf-8")
    sub = root / "b"
    sub.mkdir()
    (sub / "c.MD").write_text("x", encoding="utf-8")

    outcome = ScanService(database).scan(workspace_id)

    assert outcome.status == "completed"
    assert outcome.inserted == 2
    assert outcome.updated == 0
    assert outcome.unchanged == 0

    rows = _rows(database, workspace_id)
    assert set(rows) == {"a.txt", "b/c.MD"}
    assert rows["b/c.MD"]["ext"] == ".md"

    conn = database.connect()
    try:
        session = conn.execute(
            "SELECT * FROM scan_session WHERE workspace_id = ? ORDER BY id DESC LIMIT 1",
            (workspace_id,),
        ).fetchone()
        assert session["status"] == "completed"
        assert session["scanned_count"] == 2
        assert workspaces.get(conn, workspace_id)["last_scan_at"] is not None
    finally:
        conn.close()


def test_rescan_writes_nothing_when_unchanged(database, workspace) -> None:
    workspace_id, root = workspace
    (root / "a.txt").write_text("hello", encoding="utf-8")
    (root / "b.txt").write_text("world", encoding="utf-8")
    service = ScanService(database)

    service.scan(workspace_id)
    second = service.scan(workspace_id)

    assert second.inserted == 0
    assert second.updated == 0
    assert second.unchanged == 2
    assert second.removed == 0
    assert _rows(database, workspace_id)["a.txt"]["size"] == 5


def test_modified_file_updates_and_clears_cached_hashes(database, workspace) -> None:
    workspace_id, root = workspace
    target = root / "a.txt"
    target.write_text("short", encoding="utf-8")
    service = ScanService(database)
    service.scan(workspace_id)

    conn = database.connect()
    try:
        conn.execute("UPDATE file_entry SET sha256 = 'cached' WHERE rel_path = 'a.txt'")
        conn.commit()
    finally:
        conn.close()

    target.write_text("a much longer body", encoding="utf-8")
    outcome = service.scan(workspace_id)

    assert outcome.updated == 1
    assert _rows(database, workspace_id)["a.txt"]["sha256"] is None


def test_touch_only_mtime_triggers_update(database, workspace) -> None:
    workspace_id, root = workspace
    target = root / "a.txt"
    target.write_text("same", encoding="utf-8")
    ScanService(database).scan(workspace_id)

    stat = target.stat()
    os.utime(target, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000_000))
    outcome = ScanService(database).scan(workspace_id)

    assert outcome.updated == 1


def test_deleted_file_is_pruned(database, workspace) -> None:
    workspace_id, root = workspace
    (root / "a.txt").write_text("1", encoding="utf-8")
    (root / "b.txt").write_text("2", encoding="utf-8")
    service = ScanService(database)
    service.scan(workspace_id)

    (root / "a.txt").unlink()
    outcome = service.scan(workspace_id)

    assert outcome.removed == 1
    assert set(_rows(database, workspace_id)) == {"b.txt"}


def test_prune_can_be_disabled(database, workspace) -> None:
    workspace_id, root = workspace
    (root / "a.txt").write_text("1", encoding="utf-8")
    service = ScanService(database)
    service.scan(workspace_id)

    (root / "a.txt").unlink()
    outcome = service.scan(workspace_id, prune_missing=False)

    assert outcome.removed == 0
    assert set(_rows(database, workspace_id)) == {"a.txt"}


def test_cancellation_keeps_existing_index(database, workspace) -> None:
    workspace_id, root = workspace
    (root / "a.txt").write_text("1", encoding="utf-8")
    service = ScanService(database)
    service.scan(workspace_id)
    (root / "a.txt").unlink()

    cancel_event = threading.Event()
    cancel_event.set()
    outcome = service.scan(workspace_id, cancel_event=cancel_event)

    assert outcome.status == "cancelled"
    assert outcome.scanned_files == 0
    assert outcome.removed == 0
    assert set(_rows(database, workspace_id)) == {"a.txt"}

    conn = database.connect()
    try:
        session = conn.execute(
            "SELECT status FROM scan_session ORDER BY id DESC LIMIT 1"
        ).fetchone()
        assert session["status"] == "cancelled"
    finally:
        conn.close()


def test_progress_callback_fires_per_batch(database, workspace, monkeypatch) -> None:
    workspace_id, root = workspace
    for index in range(25):
        (root / f"file{index}.txt").write_text("x", encoding="utf-8")
    monkeypatch.setattr("app.services.scanning.BATCH_SIZE", 10)

    calls: list[ScanProgress] = []
    outcome = ScanService(database).scan(workspace_id, on_progress=calls.append)

    assert [call.files_seen for call in calls] == [10, 20, 25]
    assert calls[-1].written == 25
    assert calls[-1].current_path
    assert outcome.inserted == 25


def test_rules_come_from_settings(database, workspace) -> None:
    workspace_id, root = workspace
    secret = root / "secret"
    secret.mkdir()
    (secret / "note.txt").write_text("x", encoding="utf-8")
    (root / "keep.txt").write_text("x", encoding="utf-8")

    with database.session() as conn:
        settings_repo.set(conn, "scan.exclude_names", ["secret"])

    outcome = ScanService(database).scan(workspace_id)

    assert outcome.excluded_dirs == 1
    assert set(_rows(database, workspace_id)) == {"keep.txt"}


def test_explicit_rules_override_settings(database, workspace) -> None:
    workspace_id, root = workspace
    (root / "junk.tmp").write_text("x", encoding="utf-8")
    (root / "keep.txt").write_text("x", encoding="utf-8")

    outcome = ScanService(database).scan(
        workspace_id, rules=ScanRules(excluded_file_patterns=("*.tmp",))
    )

    assert outcome.excluded_files == 1
    assert set(_rows(database, workspace_id)) == {"keep.txt"}


def test_background_job_completes(database, workspace) -> None:
    workspace_id, root = workspace
    (root / "a.txt").write_text("x", encoding="utf-8")

    job = ScanService(database).start(workspace_id)

    assert job.wait(60)
    assert job.error is None
    assert job.finished
    assert job.outcome is not None
    assert job.outcome.status == "completed"


def test_unknown_workspace_raises_lookup(database, tmp_path) -> None:
    with pytest.raises(LookupError):
        ScanService(database).scan(999_999)


def test_missing_root_raises_value_error(database, tmp_path) -> None:
    root = tmp_path / "gone"
    root.mkdir()
    with database.session() as conn:
        workspace_id = workspaces.get_or_create(conn, root)
    root.rmdir()

    with pytest.raises(ValueError):
        ScanService(database).scan(workspace_id)


def test_stats_and_exclusion_defaults(database, workspace) -> None:
    workspace_id, root = workspace
    (root / "a.txt").write_text("12345", encoding="utf-8")
    ScanService(database).scan(workspace_id)

    conn = database.connect()
    try:
        assert files_repo.stats(conn, workspace_id) == {
            "total": 1,
            "total_size": 5,
            "placeholders": 0,
        }
    finally:
        conn.close()

    assert ".git" in ScanRules().excluded_dir_names
