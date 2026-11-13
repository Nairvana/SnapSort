from __future__ import annotations

import json
import sqlite3
import time
from typing import Any, Mapping


def get(conn: sqlite3.Connection, key: str, default: Any = None) -> Any:
    row = conn.execute("SELECT value FROM setting WHERE key = ?", (key,)).fetchone()
    if row is None:
        return default
    raw = row["value"]
    try:
        return json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return raw


def set(conn: sqlite3.Connection, key: str, value: Any) -> None:
    payload = json.dumps(value, ensure_ascii=False)
    conn.execute(
        "INSERT INTO setting(key, value, updated_at) VALUES(?, ?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value, "
        "updated_at = excluded.updated_at",
        (key, payload, int(time.time())),
    )


def delete(conn: sqlite3.Connection, key: str) -> None:
    conn.execute("DELETE FROM setting WHERE key = ?", (key,))


def get_all(conn: sqlite3.Connection) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for row in conn.execute("SELECT key, value FROM setting ORDER BY key"):
        try:
            result[row["key"]] = json.loads(row["value"])
        except (json.JSONDecodeError, TypeError):
            result[row["key"]] = row["value"]
    return result


def ensure_defaults(conn: sqlite3.Connection, defaults: Mapping[str, Any]) -> list[str]:
    added: list[str] = []
    for key, value in defaults.items():
        exists = conn.execute("SELECT 1 FROM setting WHERE key = ?", (key,)).fetchone()
        if exists is None:
            set(conn, key, value)
            added.append(key)
    return added
