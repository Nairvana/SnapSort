from __future__ import annotations

import sqlite3
import time
from pathlib import Path


def normalize_root(path: str | Path) -> str:
    resolved = Path(path).expanduser().resolve()
    if not resolved.is_dir():
        raise ValueError(f"workspace root is not a directory: {resolved}")
    return str(resolved)


def create(conn: sqlite3.Connection, root_path: str | Path, name: str | None = None) -> int:
    normalized = normalize_root(root_path)
    workspace_name = (name or Path(normalized).name or normalized).strip()
    cur = conn.execute(
        "INSERT INTO workspace(name, root_path, created_at) VALUES(?, ?, ?)",
        (workspace_name, normalized, int(time.time())),
    )
    return int(cur.lastrowid)


def find_by_root(conn: sqlite3.Connection, root_path: str | Path) -> sqlite3.Row | None:
    normalized = str(Path(root_path).expanduser().resolve())
    return conn.execute(
        "SELECT * FROM workspace WHERE root_path = ? COLLATE NOCASE",
        (normalized,),
    ).fetchone()


def get_or_create(conn: sqlite3.Connection, root_path: str | Path, name: str | None = None) -> int:
    row = find_by_root(conn, root_path)
    if row is not None:
        return int(row["id"])
    return create(conn, root_path, name)


def get(conn: sqlite3.Connection, workspace_id: int) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM workspace WHERE id = ?", (workspace_id,)).fetchone()


def list_all(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return list(conn.execute("SELECT * FROM workspace ORDER BY created_at DESC"))


def update_last_scan(
    conn: sqlite3.Connection, workspace_id: int, scanned_at: int | None = None
) -> None:
    conn.execute(
        "UPDATE workspace SET last_scan_at = ? WHERE id = ?",
        (scanned_at if scanned_at is not None else int(time.time()), workspace_id),
    )
