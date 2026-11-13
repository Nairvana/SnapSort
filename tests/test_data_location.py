from __future__ import annotations

from pathlib import Path

import pytest

from app import data_location
from common import paths
from data.db import Database
from data.repositories import settings as settings_repo


def _seed_source(root: Path) -> Database:
    root.mkdir(parents=True, exist_ok=True)
    database = Database(root / paths.DB_FILENAME)
    database.initialize()
    with database.session() as conn:
        settings_repo.set(conn, "demo.value", "迁移值")
    snapshot = root / "snapshots" / "7"
    snapshot.mkdir(parents=True)
    (snapshot / "note.txt").write_text("snapshot", encoding="utf-8")
    logs = root / "logs"
    logs.mkdir()
    (logs / "snapsort.log").write_text("2026-11-01 10:00:00 INFO app: ok\n", encoding="utf-8")
    return database


def test_target_problem_rejects_conflicts(tmp_path) -> None:
    current = tmp_path / "current"
    current.mkdir()
    assert "相同" in data_location.target_problem(current, current)

    occupied = tmp_path / "occupied"
    (occupied / "snapshots").mkdir(parents=True)
    message = data_location.target_problem(occupied, current)
    assert message is not None and "SnapSort 数据" in message

    fresh = tmp_path / "fresh"
    assert data_location.target_problem(fresh, current) is None
    assert fresh.is_dir()


def test_migrate_copies_database_snapshots_and_logs(tmp_path) -> None:
    source = tmp_path / "source"
    _seed_source(source)
    target = tmp_path / "target"

    data_location.migrate(source, target, persist=False)

    assert (target / "snapshots" / "7" / "note.txt").read_text(encoding="utf-8") == "snapshot"
    assert (target / "logs" / "snapsort.log").is_file()

    copied = Database(target / paths.DB_FILENAME)
    conn = copied.connect()
    try:
        assert settings_repo.get(conn, "demo.value") == "迁移值"
    finally:
        conn.close()
    with copied.session() as conn:
        assert settings_repo.get(conn, "demo.value") == "迁移值"


def test_migrate_persists_location(tmp_path, monkeypatch) -> None:
    source = tmp_path / "source"
    _seed_source(source)
    target = tmp_path / "target"
    recorded: list[Path | None] = []
    monkeypatch.setattr(paths, "default_app_data_dir", lambda: tmp_path / "default")
    monkeypatch.setattr(paths, "set_custom_data_dir", recorded.append)

    data_location.migrate(source, target)

    assert recorded == [target]


def test_migrate_backs_up_existing_destination(tmp_path) -> None:
    source = tmp_path / "source"
    _seed_source(source)
    target = tmp_path / "default-appdata"
    target.mkdir()
    (target / "logs").mkdir()
    (target / "logs" / "old.log").write_text("old", encoding="utf-8")

    data_location.migrate(source, target, backup_existing=True, persist=False)

    backups = list(target.glob("backup-*"))
    assert len(backups) == 1
    assert (backups[0] / "logs" / "old.log").read_text(encoding="utf-8") == "old"
    assert (target / "logs" / "snapsort.log").is_file()


def test_migrate_failure_cleans_partial_copy(tmp_path, monkeypatch) -> None:
    source = tmp_path / "source"
    _seed_source(source)
    target = tmp_path / "target"

    def broken_copy(*_args, **_kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(data_location, "_copy_database", broken_copy)
    with pytest.raises(data_location.DataLocationError):
        data_location.migrate(source, target, persist=False)
    assert not (target / paths.DB_FILENAME).exists()
