from __future__ import annotations

from data.repositories import settings, snapshots, workspaces


def test_settings_roundtrip_with_types(database) -> None:
    with database.session() as conn:
        added = settings.ensure_defaults(
            conn, {"a": 1, "b": [1, 2], "c": {"x": True}}
        )
        assert added == ["a", "b", "c"]
        assert settings.get(conn, "a") == 1
        assert settings.get(conn, "b") == [1, 2]
        assert settings.get(conn, "c") == {"x": True}
        assert settings.get(conn, "missing", "fallback") == "fallback"

        settings.set(conn, "a", 5)
        assert settings.get(conn, "a") == 5
        assert settings.ensure_defaults(conn, {"a": 1}) == []


def test_workspace_get_or_create(database, tmp_path) -> None:
    root = tmp_path / "workspace"
    root.mkdir()

    with database.session() as conn:
        workspace_id = workspaces.get_or_create(conn, root)
        assert workspaces.get_or_create(conn, root) == workspace_id

        row = workspaces.get(conn, workspace_id)
        assert row["root_path"] == str(root.resolve())
        assert row["name"] == "workspace"

        workspaces.update_last_scan(conn, workspace_id, 123)
        assert workspaces.get(conn, workspace_id)["last_scan_at"] == 123
        assert len(workspaces.list_all(conn)) == 1


def test_snapshot_recording_is_idempotent(database, tmp_path) -> None:
    root = tmp_path / "workspace"
    root.mkdir()
    changes = [("a.txt", None, "A"), ("new.txt", "old.txt", "R")]

    with database.session() as conn:
        workspace_id = workspaces.get_or_create(conn, root)
        snapshot_id = snapshots.insert_snapshot(
            conn,
            workspace_id,
            commit_hash="abc123",
            trigger_type="manual",
            subject="[manual] demo",
            message=None,
            committed_at=100,
            changes=changes,
        )
        duplicate_id = snapshots.insert_snapshot(
            conn,
            workspace_id,
            commit_hash="abc123",
            trigger_type="manual",
            subject="[manual] demo",
            message=None,
            committed_at=100,
            changes=changes,
        )
        assert duplicate_id == snapshot_id

        files = snapshots.list_snapshot_files(conn, snapshot_id)
        assert {(row["rel_path"], row["change_type"]) for row in files} == {
            ("a.txt", "A"),
            ("new.txt", "R"),
        }
        latest = snapshots.latest_snapshot(conn, workspace_id)
        assert latest["commit_hash"] == "abc123"
        assert latest["file_count"] == 2
        assert len(snapshots.list_snapshots(conn, workspace_id)) == 1
