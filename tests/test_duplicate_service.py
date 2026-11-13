from __future__ import annotations

import os
import shutil

import pytest

from app.services import duplicates as duplicates_module
from app.services.duplicates import DuplicateService
from app.services.scanning import ScanService
from core.duplicates import DuplicateEntry, absolute_path, entries_to_remove
from data.repositories import files as files_repo
from data.repositories import operations as op_repo
from data.repositories import workspaces


@pytest.fixture
def workspace(database, tmp_path):
    root = tmp_path / "files"
    payload = b"duplicate payload " * 32
    copies = {
        "docs/report.txt": 3_000_000_000,
        "backup/2024/copy.txt": 2_000_000_000,
        "archive/deep/in/nested.txt": 1_000_000_000,
    }
    for rel_path, mtime_ns in copies.items():
        path = root.joinpath(*rel_path.split("/"))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(payload)
        os.utime(path, ns=(mtime_ns, mtime_ns))
    (root / "docs" / "notes.txt").write_bytes(b"only one of me")
    (root / "other").mkdir()
    (root / "other" / "a.bin").write_bytes(b"a" * 100)
    (root / "other" / "b.bin").write_bytes(b"b" * 100)

    with database.session() as conn:
        workspace_id = workspaces.get_or_create(conn, root)
    ScanService(database).scan(workspace_id)
    return database, workspace_id, root


@pytest.fixture
def trashed(monkeypatch):
    calls: list[str] = []

    def fake_send2trash(path: str) -> None:
        calls.append(path)
        os.unlink(path)

    monkeypatch.setattr(duplicates_module, "send2trash", fake_send2trash)
    return calls


def test_detect_groups_indexed_duplicates(workspace) -> None:
    database, workspace_id, root = workspace
    report = DuplicateService(database).detect(workspace_id)
    assert report.candidates == 5
    assert len(report.groups) == 1
    group = report.groups[0]
    assert len(group.entries) == 3
    assert group.size == len(b"duplicate payload " * 32)
    assert report.redundant_files == 2
    assert report.reclaimable_bytes == group.size * 2


def test_detect_caches_hashes_back_into_the_index(workspace) -> None:
    database, workspace_id, _root = workspace
    service = DuplicateService(database)
    report = service.detect(workspace_id)
    paths = {entry.rel_path for entry in entries_to_remove(report)} | {
        report.groups[0].entries[0].rel_path
    }
    with database.session() as conn:
        rows = {
            row["rel_path"]: row
            for row in conn.execute(
                "SELECT rel_path, quick_hash, sha256 FROM file_entry WHERE workspace_id = ?",
                (workspace_id,),
            )
        }
    assert all(rows[path]["quick_hash"] for path in paths)
    assert all(rows[path]["sha256"] for path in paths)


def test_second_detect_reuses_cached_hashes(workspace) -> None:
    database, workspace_id, _root = workspace
    service = DuplicateService(database)
    first = service.detect(workspace_id)
    second = service.detect(workspace_id)
    assert first.hashed > 0
    assert second.hashed == 0
    assert second.updates == ()
    assert second.reclaimable_bytes == first.reclaimable_bytes


def test_placeholders_are_excluded_from_candidates(workspace) -> None:
    database, workspace_id, root = workspace
    with database.session() as conn:
        conn.execute(
            "UPDATE file_entry SET is_placeholder = 1 WHERE rel_path = ?",
            ("docs/report.txt",),
        )
    with database.session() as conn:
        rows = files_repo.list_candidates(conn, workspace_id, min_size=1)
    assert "docs/report.txt" not in {row["rel_path"] for row in rows}

    report = DuplicateService(database).detect(workspace_id)
    assert len(report.groups) == 1
    paths = {entry.rel_path for entry in report.groups[0].entries}
    assert paths == {"backup/2024/copy.txt", "archive/deep/in/nested.txt"}
    assert root.exists()


def test_keep_policy_selects_by_policy(workspace) -> None:
    database, workspace_id, _root = workspace
    service = DuplicateService(database)
    earliest = service.detect(workspace_id, keep_policy="earliest")
    shallowest = service.detect(workspace_id, keep_policy="shallowest")
    assert earliest.groups[0].entries[0].rel_path == "archive/deep/in/nested.txt"
    assert shallowest.groups[0].entries[0].rel_path == "docs/report.txt"


def test_cleanup_trashes_duplicates_and_prunes_index(workspace, trashed) -> None:
    database, workspace_id, root = workspace
    service = DuplicateService(database)
    report = service.detect(workspace_id)
    doomed = entries_to_remove(report)
    result = service.cleanup(workspace_id, doomed)

    assert result.trashed == 2
    assert result.failed == 0
    assert result.reclaimed_bytes == report.groups[0].size * 2
    assert len(trashed) == 2

    assert (root / "archive" / "deep" / "in" / "nested.txt").exists()
    assert not (root / "docs" / "report.txt").exists()
    assert not (root / "backup" / "2024" / "copy.txt").exists()

    with database.session() as conn:
        remaining = {
            row["rel_path"]
            for row in conn.execute(
                "SELECT rel_path FROM file_entry WHERE workspace_id = ?",
                (workspace_id,),
            )
        }
    assert "backup/2024/copy.txt" not in remaining
    assert "archive/deep/in/nested.txt" in remaining


def test_cleanup_records_operation_log(workspace, trashed) -> None:
    database, workspace_id, _root = workspace
    service = DuplicateService(database)
    report = service.detect(workspace_id)
    service.cleanup(workspace_id, entries_to_remove(report))

    with database.session() as conn:
        rows = op_repo.list_recent(conn, workspace_id)
    trash_rows = [row for row in rows if row["op_type"] == op_repo.OP_TRASH]
    assert len(trash_rows) == 2
    assert {row["status"] for row in trash_rows} == {op_repo.STATUS_DONE}
    assert all(row["src_rel"] for row in trash_rows)


def test_cleanup_removes_directories_left_empty(workspace, trashed) -> None:
    database, workspace_id, root = workspace
    service = DuplicateService(database)
    report = service.detect(workspace_id)
    doomed = [entry for entry in entries_to_remove(report) if entry.rel_path.startswith("backup/")]
    assert doomed
    service.cleanup(workspace_id, doomed)
    assert not (root / "backup").exists()


def test_cleanup_of_the_kept_copy_only_removes_the_other_duplicate(workspace, trashed) -> None:
    database, workspace_id, root = workspace
    service = DuplicateService(database)
    report = service.detect(workspace_id)
    entries = report.groups[0].entries
    target = next(entry for entry in entries if not entry.keep)
    result = service.cleanup(workspace_id, [target])
    assert result.trashed == 1
    assert (root / "archive" / "deep" / "in" / "nested.txt").exists()
    assert not absolute_path(root, target.rel_path).exists()


def test_cleanup_drops_index_rows_for_missing_files(workspace, trashed) -> None:
    database, workspace_id, root = workspace
    service = DuplicateService(database)
    report = service.detect(workspace_id)
    doomed = entries_to_remove(report)
    (root / "backup" / "2024" / "copy.txt").unlink()

    result = service.cleanup(workspace_id, doomed)
    assert result.trashed == 1
    assert result.skipped == 1
    assert any("已不存在" in problem for problem in result.problems)
    with database.session() as conn:
        count = conn.execute(
            "SELECT COUNT(*) FROM file_entry WHERE rel_path = ?",
            ("backup/2024/copy.txt",),
        ).fetchone()[0]
    assert count == 0


def test_cleanup_tolerates_unknown_file_ids(workspace, trashed) -> None:
    database, workspace_id, _root = workspace
    service = DuplicateService(database)
    ghost = DuplicateEntry(
        file_id=999_999, rel_path="nowhere.txt", size=1, mtime_ns=0, keep=False
    )
    result = service.cleanup(workspace_id, [ghost])
    assert result.skipped == 1
    assert result.failed == 0
    assert not trashed


def test_detect_rejects_missing_root(workspace) -> None:
    database, workspace_id, root = workspace
    shutil.rmtree(root)
    with pytest.raises(ValueError):
        DuplicateService(database).detect(workspace_id)


def test_detect_rejects_unknown_workspace(database) -> None:
    with pytest.raises(LookupError):
        DuplicateService(database).detect(4242)


def test_start_reports_through_the_job(workspace) -> None:
    database, workspace_id, _root = workspace
    job = DuplicateService(database).start(workspace_id)
    assert job.wait(30)
    assert job.error is None
    assert job.report is not None
    assert job.report.groups


def test_start_surfaces_errors_on_the_job(database) -> None:
    job = DuplicateService(database).start(777)
    assert job.wait(10)
    assert isinstance(job.error, LookupError)
