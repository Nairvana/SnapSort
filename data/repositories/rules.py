from __future__ import annotations

import json
import sqlite3
import time
from typing import Sequence

from core.rules import Rule, match_to_dict, rule_from_row

_SELECT = (
    "SELECT id, workspace_id, name, priority, enabled, match_json, target_template, created_at "
    "FROM rule"
)


def list_rules(conn: sqlite3.Connection, workspace_id: int) -> list[Rule]:
    cursor = conn.execute(
        f"{_SELECT} WHERE workspace_id = ? ORDER BY priority ASC, id ASC", (workspace_id,)
    )
    return [rule_from_row(row) for row in cursor]


def list_rows(conn: sqlite3.Connection, workspace_id: int) -> list[sqlite3.Row]:
    cursor = conn.execute(f"{_SELECT} WHERE workspace_id = ? ORDER BY priority ASC, id ASC",
                          (workspace_id,))
    return list(cursor)


def get(conn: sqlite3.Connection, rule_id: int) -> sqlite3.Row | None:
    return conn.execute(f"{_SELECT} WHERE id = ?", (rule_id,)).fetchone()


def save(conn: sqlite3.Connection, workspace_id: int, rule: Rule) -> int:
    """Insert when the rule has no id, otherwise update the existing row."""
    payload = match_to_dict(rule.match)
    match_json = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    name = rule.name.strip() or "未命名规则"
    template = rule.target_template.strip()
    if not template:
        raise ValueError("目标模板不能为空")

    if rule.id is None:
        cur = conn.execute(
            "INSERT INTO rule(workspace_id, name, priority, enabled, match_json, "
            "target_template, created_at) VALUES(?, ?, ?, ?, ?, ?, ?)",
            (
                workspace_id,
                name,
                int(rule.priority),
                1 if rule.enabled else 0,
                match_json,
                template,
                int(time.time()),
            ),
        )
        return int(cur.lastrowid)

    conn.execute(
        "UPDATE rule SET name = ?, priority = ?, enabled = ?, match_json = ?, "
        "target_template = ? WHERE id = ?",
        (name, int(rule.priority), 1 if rule.enabled else 0, match_json, template, rule.id),
    )
    return int(rule.id)


def delete(conn: sqlite3.Connection, workspace_id: int, rule_id: int) -> bool:
    cur = conn.execute(
        "DELETE FROM rule WHERE id = ? AND workspace_id = ?", (rule_id, workspace_id)
    )
    return cur.rowcount > 0


def set_enabled(conn: sqlite3.Connection, workspace_id: int, rule_id: int, enabled: bool) -> None:
    conn.execute(
        "UPDATE rule SET enabled = ? WHERE id = ? AND workspace_id = ?",
        (1 if enabled else 0, rule_id, workspace_id),
    )


def resequence(conn: sqlite3.Connection, workspace_id: int, ordered_ids: Sequence[int]) -> None:
    """Rewrite priorities from an ordered list of rule ids (step 10 keeps room for inserts)."""
    for position, rule_id in enumerate(ordered_ids):
        conn.execute(
            "UPDATE rule SET priority = ? WHERE id = ? AND workspace_id = ?",
            ((position + 1) * 10, int(rule_id), workspace_id),
        )


def count(conn: sqlite3.Connection, workspace_id: int) -> int:
    row = conn.execute(
        "SELECT COUNT(*) FROM rule WHERE workspace_id = ?", (workspace_id,)
    ).fetchone()
    return int(row[0])
