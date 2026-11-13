from __future__ import annotations

import sqlite3
import time

DIRECTION_UPLOAD = "upload"
DIRECTION_DOWNLOAD = "download"

STATUS_DONE = "done"
STATUS_FAILED = "failed"


def record(
    conn: sqlite3.Connection,
    workspace_id: int,
    *,
    direction: str,
    client_ip: str | None,
    file_name: str,
    status: str,
    rel_path: str | None = None,
    size: int | None = None,
    sha256: str | None = None,
    created_at: int | None = None,
) -> int:
    cur = conn.execute(
        "INSERT INTO transfer_record("
        "workspace_id, direction, client_ip, file_name, rel_path, size, sha256, "
        "status, created_at"
        ") VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            workspace_id,
            direction,
            client_ip or None,
            file_name,
            rel_path,
            size,
            sha256,
            status,
            created_at or int(time.time()),
        ),
    )
    return int(cur.lastrowid)


def list_recent(
    conn: sqlite3.Connection, workspace_id: int, limit: int = 50
) -> list[sqlite3.Row]:
    return list(
        conn.execute(
            "SELECT id, direction, client_ip, file_name, rel_path, size, sha256, "
            "status, created_at FROM transfer_record WHERE workspace_id = ? "
            "ORDER BY created_at DESC, id DESC LIMIT ?",
            (workspace_id, max(1, limit)),
        )
    )
