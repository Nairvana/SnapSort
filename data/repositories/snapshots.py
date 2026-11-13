from __future__ import annotations

import sqlite3
import time
from typing import Iterable

Change = tuple[str, str | None, str]


def insert_snapshot(
    conn: sqlite3.Connection,
    workspace_id: int,
    *,
    commit_hash: str,
    trigger_type: str,
    subject: str,
    message: str | None,
    committed_at: int,
    changes: Iterable[Change],
) -> int:
    existing = conn.execute(
        "SELECT id FROM snapshot WHERE workspace_id = ? AND commit_hash = ?",
        (workspace_id, commit_hash),
    ).fetchone()
    if existing is not None:
        return int(existing["id"])

    change_list = list(changes)
    cur = conn.execute(
        "INSERT INTO snapshot("
        "workspace_id, commit_hash, trigger_type, subject, message, "
        "file_count, committed_at, recorded_at"
        ") VALUES(?, ?, ?, ?, ?, ?, ?, ?)",
        (
            workspace_id,
            commit_hash,
            trigger_type,
            subject,
            message or None,
            len(change_list),
            committed_at,
            int(time.time()),
        ),
    )
    snapshot_id = int(cur.lastrowid)
    if change_list:
        conn.executemany(
            "INSERT OR IGNORE INTO snapshot_file("
            "snapshot_id, rel_path, old_rel_path, change_type"
            ") VALUES(?, ?, ?, ?)",
            [
                (snapshot_id, rel_path, old_rel_path, change_type)
                for rel_path, old_rel_path, change_type in change_list
            ],
        )
    return snapshot_id


def get_snapshot(
    conn: sqlite3.Connection, workspace_id: int, snapshot_id: int
) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM snapshot WHERE id = ? AND workspace_id = ?",
        (snapshot_id, workspace_id),
    ).fetchone()


def latest_snapshot(conn: sqlite3.Connection, workspace_id: int) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM snapshot WHERE workspace_id = ? "
        "ORDER BY committed_at DESC, id DESC LIMIT 1",
        (workspace_id,),
    ).fetchone()


def list_snapshots(
    conn: sqlite3.Connection, workspace_id: int, limit: int = 100
) -> list[sqlite3.Row]:
    return list(
        conn.execute(
            "SELECT * FROM snapshot WHERE workspace_id = ? "
            "ORDER BY committed_at DESC, id DESC LIMIT ?",
            (workspace_id, max(1, limit)),
        )
    )


def list_snapshot_files(conn: sqlite3.Connection, snapshot_id: int) -> list[sqlite3.Row]:
    return list(
        conn.execute(
            "SELECT * FROM snapshot_file WHERE snapshot_id = ? ORDER BY id",
            (snapshot_id,),
        )
    )
