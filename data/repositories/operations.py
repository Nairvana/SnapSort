from __future__ import annotations

import sqlite3
import time
from dataclasses import dataclass

OP_MOVE = "move"
OP_UNDO_MOVE = "undo_move"
OP_MKDIR = "mkdir"
OP_RMDIR = "rmdir"
OP_PLAN = "plan"
OP_TRASH = "trash"

STATUS_DONE = "done"
STATUS_FAILED = "failed"
STATUS_SKIPPED = "skipped"


@dataclass(frozen=True)
class LoggedOperation:
    op_type: str
    status: str
    src_rel: str | None = None
    dst_rel: str | None = None
    message: str | None = None
    item_id: int | None = None


def record(
    conn: sqlite3.Connection,
    workspace_id: int,
    operation: LoggedOperation,
    *,
    plan_id: int | None = None,
) -> int:
    cur = conn.execute(
        "INSERT INTO operation_log(workspace_id, plan_id, item_id, op_type, status, "
        "src_rel, dst_rel, message, created_at) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            workspace_id,
            plan_id,
            operation.item_id,
            operation.op_type,
            operation.status,
            operation.src_rel,
            operation.dst_rel,
            operation.message,
            int(time.time()),
        ),
    )
    return int(cur.lastrowid)


def list_recent(
    conn: sqlite3.Connection,
    workspace_id: int,
    limit: int = 500,
    *,
    plan_id: int | None = None,
) -> list[sqlite3.Row]:
    sql = (
        "SELECT id, plan_id, item_id, op_type, status, src_rel, dst_rel, message, created_at "
        "FROM operation_log WHERE workspace_id = ?"
    )
    params: list[object] = [workspace_id]
    if plan_id is not None:
        sql += " AND plan_id = ?"
        params.append(plan_id)
    sql += " ORDER BY id DESC LIMIT ?"
    params.append(int(limit))
    return list(conn.execute(sql, params))
