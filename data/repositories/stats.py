from __future__ import annotations

import sqlite3

_TOP_DIR_SQL = (
    "CASE WHEN instr(rel_path, '/') > 0 "
    "THEN substr(rel_path, 1, instr(rel_path, '/') - 1) ELSE '' END"
)


def extension_breakdown(
    conn: sqlite3.Connection, workspace_id: int, limit: int = 20
) -> list[sqlite3.Row]:
    """Byte totals per extension, biggest first."""
    return list(
        conn.execute(
            "SELECT COALESCE(NULLIF(ext, ''), '(无扩展名)') AS key, "
            "COUNT(*) AS count, COALESCE(SUM(size), 0) AS bytes "
            "FROM file_entry WHERE workspace_id = ? "
            "GROUP BY key ORDER BY bytes DESC LIMIT ?",
            (workspace_id, int(limit)),
        )
    )


def directory_breakdown(
    conn: sqlite3.Connection, workspace_id: int, limit: int = 20
) -> list[sqlite3.Row]:
    """Byte totals per top-level directory; an empty key means files at the root."""
    return list(
        conn.execute(
            f"SELECT {_TOP_DIR_SQL} AS key, COUNT(*) AS count, "
            "COALESCE(SUM(size), 0) AS bytes "
            "FROM file_entry WHERE workspace_id = ? "
            "GROUP BY key ORDER BY bytes DESC LIMIT ?",
            (workspace_id, int(limit)),
        )
    )


def largest_files(
    conn: sqlite3.Connection, workspace_id: int, limit: int = 15
) -> list[sqlite3.Row]:
    return list(
        conn.execute(
            "SELECT rel_path AS key, size AS bytes, ext AS detail "
            "FROM file_entry WHERE workspace_id = ? ORDER BY size DESC LIMIT ?",
            (workspace_id, int(limit)),
        )
    )


def duplicate_breakdown(conn: sqlite3.Connection, workspace_id: int) -> list[sqlite3.Row]:
    """Cached SHA-256 groups with more than one member; nothing is hashed here."""
    return list(
        conn.execute(
            "SELECT MAX(size) AS bytes, COUNT(*) AS count, MAX(rel_path) AS key "
            "FROM file_entry WHERE workspace_id = ? AND sha256 IS NOT NULL "
            "GROUP BY sha256 HAVING COUNT(*) > 1 "
            "ORDER BY MAX(size) * (COUNT(*) - 1) DESC",
            (workspace_id,),
        )
    )


def hashed_coverage(conn: sqlite3.Connection, workspace_id: int) -> sqlite3.Row:
    return conn.execute(
        "SELECT COUNT(*) AS total, COALESCE(SUM(quick_hash IS NOT NULL), 0) AS quick, "
        "COALESCE(SUM(sha256 IS NOT NULL), 0) AS confirmed "
        "FROM file_entry WHERE workspace_id = ?",
        (workspace_id,),
    ).fetchone()


def operation_breakdown(conn: sqlite3.Connection, workspace_id: int) -> list[sqlite3.Row]:
    return list(
        conn.execute(
            "SELECT op_type || ' · ' || status AS key, COUNT(*) AS count "
            "FROM operation_log WHERE workspace_id = ? GROUP BY key ORDER BY key",
            (workspace_id,),
        )
    )


def plan_status_breakdown(
    conn: sqlite3.Connection, workspace_id: int
) -> list[sqlite3.Row]:
    return list(
        conn.execute(
            "SELECT status AS key, COUNT(*) AS count, COALESCE(SUM(item_count), 0) AS bytes "
            "FROM plan WHERE workspace_id = ? GROUP BY key ORDER BY key",
            (workspace_id,),
        )
    )


def snapshot_stats(conn: sqlite3.Connection, workspace_id: int) -> sqlite3.Row:
    return conn.execute(
        "SELECT COUNT(*) AS count, COALESCE(SUM(file_count), 0) AS bytes, "
        "MAX(committed_at) AS last_at FROM snapshot WHERE workspace_id = ?",
        (workspace_id,),
    ).fetchone()
