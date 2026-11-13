from __future__ import annotations

import sqlite3
import time
from typing import Sequence

from core.planner import PlannedMove

_PLAN_SELECT = (
    "SELECT id, workspace_id, status, item_count, note, created_at, approved_at, "
    "executed_at, undone_at FROM plan"
)
_ITEM_SELECT = (
    "SELECT id, plan_id, file_id, action, src_rel, dst_rel, status, error, executed_at "
    "FROM plan_item"
)


def create(
    conn: sqlite3.Connection,
    workspace_id: int,
    items: Sequence[PlannedMove],
    note: str | None = None,
) -> int:
    """Persist a draft plan and its items in one transaction."""
    cur = conn.execute(
        "INSERT INTO plan(workspace_id, status, item_count, note, created_at) "
        "VALUES(?, 'draft', ?, ?, ?)",
        (workspace_id, len(items), note, int(time.time())),
    )
    plan_id = int(cur.lastrowid)
    conn.executemany(
        "INSERT INTO plan_item(plan_id, file_id, action, src_rel, dst_rel, status) "
        "VALUES(?, ?, 'move', ?, ?, 'pending')",
        [(plan_id, item.file_id, item.src_rel, item.dst_rel) for item in items],
    )
    return plan_id


def get(conn: sqlite3.Connection, plan_id: int) -> sqlite3.Row | None:
    return conn.execute(f"{_PLAN_SELECT} WHERE id = ?", (plan_id,)).fetchone()


def get_for_workspace(
    conn: sqlite3.Connection, workspace_id: int, plan_id: int
) -> sqlite3.Row | None:
    return conn.execute(
        f"{_PLAN_SELECT} WHERE id = ? AND workspace_id = ?", (plan_id, workspace_id)
    ).fetchone()


def list_plans(
    conn: sqlite3.Connection, workspace_id: int, limit: int = 50
) -> list[sqlite3.Row]:
    return list(
        conn.execute(
            f"{_PLAN_SELECT} WHERE workspace_id = ? ORDER BY created_at DESC, id DESC LIMIT ?",
            (workspace_id, int(limit)),
        )
    )


def latest(conn: sqlite3.Connection, workspace_id: int) -> sqlite3.Row | None:
    rows = list_plans(conn, workspace_id, 1)
    return rows[0] if rows else None


def items(
    conn: sqlite3.Connection, plan_id: int, statuses: Sequence[str] | None = None
) -> list[sqlite3.Row]:
    sql = f"{_ITEM_SELECT} WHERE plan_id = ?"
    params: list[object] = [plan_id]
    if statuses:
        sql += f" AND status IN ({', '.join('?' for _ in statuses)})"
        params.extend(statuses)
    sql += " ORDER BY id ASC"
    return list(conn.execute(sql, params))


def summary(conn: sqlite3.Connection, plan_id: int) -> dict[str, int]:
    rows = conn.execute(
        "SELECT status, COUNT(*) AS total FROM plan_item WHERE plan_id = ? GROUP BY status",
        (plan_id,),
    )
    counts = {row["status"]: int(row["total"]) for row in rows}
    return {
        "pending": counts.get("pending", 0),
        "done": counts.get("done", 0),
        "failed": counts.get("failed", 0),
        "skipped": counts.get("skipped", 0),
    }


def set_status(
    conn: sqlite3.Connection,
    plan_id: int,
    status: str,
    *,
    note: str | None = None,
    touched: str | None = None,
) -> None:
    sql = "UPDATE plan SET status = ?"
    params: list[object] = [status]
    if touched in ("approved_at", "executed_at", "undone_at"):
        sql += f", {touched} = ?"
        params.append(int(time.time()))
    if note is not None:
        sql += ", note = ?"
        params.append(note)
    sql += " WHERE id = ?"
    params.append(plan_id)
    conn.execute(sql, params)


def update_item(
    conn: sqlite3.Connection,
    item_id: int,
    status: str,
    *,
    dst_rel: str | None = None,
    error: str | None = None,
    stamp_executed: bool = False,
) -> None:
    sql = "UPDATE plan_item SET status = ?, error = ?"
    params: list[object] = [status, error]
    if dst_rel is not None:
        sql += ", dst_rel = ?"
        params.append(dst_rel)
    if stamp_executed:
        sql += ", executed_at = ?"
        params.append(int(time.time()))
    sql += " WHERE id = ?"
    params.append(item_id)
    conn.execute(sql, params)
