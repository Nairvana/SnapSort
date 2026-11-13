from __future__ import annotations

from app.services.snapshots import SnapshotService
from core.vcs.rollback import RollbackStatus
from core.vcs.snapshot import SnapshotTrigger
from data.repositories import workspaces


def _make_service(database, tmp_path, monkeypatch, require_git) -> tuple[SnapshotService, object]:
    monkeypatch.setenv("SNAPSORT_DATA_DIR", str(tmp_path / "data"))
    root = tmp_path / "root"
    root.mkdir()
    with database.session() as conn:
        workspace_id = workspaces.get_or_create(conn, root)
    return SnapshotService(database, workspace_id), root


def test_service_records_snapshots_in_database(
    database, tmp_path, monkeypatch, require_git
) -> None:
    service, root = _make_service(database, tmp_path, monkeypatch, require_git)
    (root / "notes.txt").write_text("v1", encoding="utf-8")

    first = service.take(SnapshotTrigger.MANUAL, "第一次")
    assert first.committed
    assert not (root / ".git").exists()

    records = service.list_snapshots()
    assert len(records) == 1
    assert records[0]["commit_hash"] == first.commit_hash
    assert records[0]["trigger_type"] == "manual"
    assert records[0]["file_count"] == 1

    files = service.list_files(records[0]["id"])
    assert [(row["rel_path"], row["change_type"]) for row in files] == [("notes.txt", "A")]


def test_service_rollback_restores_older_snapshot(
    database, tmp_path, monkeypatch, require_git
) -> None:
    service, root = _make_service(database, tmp_path, monkeypatch, require_git)
    target = root / "history.txt"
    target.write_text("v1", encoding="utf-8")
    service.take("manual", "v1")

    target.write_text("v2", encoding="utf-8")
    service.take("after_plan", "v2")

    records = service.list_snapshots()
    assert len(records) == 2
    oldest = records[-1]

    result = service.rollback(oldest["id"], "history.txt")
    assert result.status == RollbackStatus.RESTORED
    assert target.read_text(encoding="utf-8") == "v1"


def test_service_rejects_snapshot_from_other_workspace(
    database, tmp_path, monkeypatch, require_git
) -> None:
    service, root = _make_service(database, tmp_path, monkeypatch, require_git)
    (root / "a.txt").write_text("v1", encoding="utf-8")
    service.take("manual", "v1")

    result = service.rollback(999_999, "a.txt")
    assert result.status == RollbackStatus.FAILED


def test_refresh_history_imports_commits_made_outside_service(
    database, tmp_path, monkeypatch, require_git
) -> None:
    service, root = _make_service(database, tmp_path, monkeypatch, require_git)
    (root / "a.txt").write_text("v1", encoding="utf-8")

    service.manager.snapshot("manual", "直接提交")
    assert service.list_snapshots() == []

    assert service.refresh_history() == 1
    records = service.list_snapshots()
    assert len(records) == 1
    assert records[0]["trigger_type"] == "manual"
    assert service.refresh_history() == 0
