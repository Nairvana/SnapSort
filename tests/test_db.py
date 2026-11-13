from __future__ import annotations

EXPECTED_TABLES = {
    "schema_version",
    "workspace",
    "scan_session",
    "file_entry",
    "rule",
    "plan",
    "plan_item",
    "operation_log",
    "transfer_record",
    "setting",
    "snapshot",
    "snapshot_file",
}


def _table_names(conn) -> set[str]:
    rows = conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
    ).fetchall()
    return {row["name"] for row in rows}


def test_initialize_creates_full_schema(database) -> None:
    conn = database.connect()
    try:
        assert EXPECTED_TABLES <= _table_names(conn)
    finally:
        conn.close()
    assert database.schema_version() == 1


def test_initialize_is_idempotent(database) -> None:
    assert database.initialize() == 1
    assert database.schema_version() == 1


def test_wal_mode_enabled(database) -> None:
    conn = database.connect()
    try:
        mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
    finally:
        conn.close()
    assert mode.lower() == "wal"


def test_foreign_keys_cascade(database) -> None:
    conn = database.connect()
    try:
        cur = conn.execute(
            "INSERT INTO workspace(name, root_path, created_at) VALUES(?, ?, ?)",
            ("demo", "D:\\demo", 0),
        )
        workspace_id = cur.lastrowid
        conn.execute(
            "INSERT INTO scan_session(workspace_id, started_at) VALUES(?, ?)",
            (workspace_id, 0),
        )
        conn.commit()

        conn.execute("DELETE FROM workspace WHERE id = ?", (workspace_id,))
        conn.commit()
        remaining = conn.execute("SELECT COUNT(*) FROM scan_session").fetchone()[0]
        assert remaining == 0
    finally:
        conn.close()
