from __future__ import annotations

import sqlite3
import time
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Sequence

from data.models import FileRecord

Index = dict[str, sqlite3.Row]

_DELETE_CHUNK = 500


@dataclass(frozen=True)
class UpsertCounts:
    inserted: int = 0
    updated: int = 0
    unchanged: int = 0


def create_scan_session(conn: sqlite3.Connection, workspace_id: int) -> int:
    cur = conn.execute(
        "INSERT INTO scan_session(workspace_id, status, started_at) VALUES(?, 'running', ?)",
        (workspace_id, int(time.time())),
    )
    return int(cur.lastrowid)


def finish_scan_session(
    conn: sqlite3.Connection,
    session_id: int,
    status: str,
    scanned_count: int,
    error_count: int,
    message: str | None = None,
) -> None:
    conn.execute(
        "UPDATE scan_session "
        "SET status = ?, finished_at = ?, scanned_count = ?, error_count = ?, message = ? "
        "WHERE id = ?",
        (status, int(time.time()), scanned_count, error_count, message, session_id),
    )


def load_index(conn: sqlite3.Connection, workspace_id: int) -> Index:
    """Previous scan state keyed by case-folded relative path."""
    cursor = conn.execute(
        "SELECT id, rel_path, size, mtime_ns FROM file_entry WHERE workspace_id = ?",
        (workspace_id,),
    )
    return {row["rel_path"].lower(): row for row in cursor}


def upsert_batch(
    conn: sqlite3.Connection,
    workspace_id: int,
    scan_session_id: int,
    records: Sequence[FileRecord],
    index: Index,
) -> UpsertCounts:
    """Write one batch. Entries are popped from index, so whatever is left afterwards
    is a file that disappeared from disk."""
    inserted = 0
    updated = 0
    unchanged = 0
    now = int(time.time())

    for record in records:
        row = index.pop(record.rel_path.lower(), None)
        if row is None:
            conn.execute(
                "INSERT INTO file_entry("
                "workspace_id, scan_session_id, rel_path, name, ext, size, mtime_ns, "
                "is_placeholder, device, inode, indexed_at"
                ") VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    workspace_id,
                    scan_session_id,
                    record.rel_path,
                    record.name,
                    record.ext,
                    record.size,
                    record.mtime_ns,
                    1 if record.is_placeholder else 0,
                    record.device,
                    record.inode,
                    now,
                ),
            )
            inserted += 1
            continue

        if row["size"] == record.size and row["mtime_ns"] == record.mtime_ns:
            unchanged += 1
            continue

        conn.execute(
            "UPDATE file_entry "
            "SET scan_session_id = ?, name = ?, ext = ?, size = ?, mtime_ns = ?, "
            "quick_hash = NULL, sha256 = NULL, is_placeholder = ?, device = ?, inode = ?, "
            "indexed_at = ? WHERE id = ?",
            (
                scan_session_id,
                record.name,
                record.ext,
                record.size,
                record.mtime_ns,
                1 if record.is_placeholder else 0,
                record.device,
                record.inode,
                now,
                row["id"],
            ),
        )
        updated += 1

    return UpsertCounts(inserted=inserted, updated=updated, unchanged=unchanged)


def move_entry(
    conn: sqlite3.Connection,
    workspace_id: int,
    file_id: int,
    *,
    rel_path: str,
    name: str,
    ext: str,
) -> str | None:
    """Repoint an indexed file after a move; content hashes stay valid so they survive.

    Returns None on success, otherwise a human-readable reason the index is stale.
    """
    try:
        cur = conn.execute(
            "UPDATE file_entry SET rel_path = ?, name = ?, ext = ?, indexed_at = ? "
            "WHERE id = ? AND workspace_id = ?",
            (rel_path, name, ext, int(time.time()), file_id, workspace_id),
        )
    except sqlite3.IntegrityError:
        return "目标路径已在索引中，请重新扫描"
    if cur.rowcount == 0:
        return "索引条目已不存在，请重新扫描"
    return None


def record_upload(
    conn: sqlite3.Connection,
    workspace_id: int,
    *,
    rel_path: str,
    size: int,
    mtime_ns: int,
) -> None:
    """Index a file written by the transfer service so it is searchable before the next scan."""
    now = int(time.time())
    row = conn.execute(
        "SELECT id, size, mtime_ns FROM file_entry "
        "WHERE workspace_id = ? AND rel_path = ? COLLATE NOCASE",
        (workspace_id, rel_path),
    ).fetchone()
    if row is not None:
        if row["size"] == size and row["mtime_ns"] == mtime_ns:
            return
        conn.execute(
            "UPDATE file_entry SET size = ?, mtime_ns = ?, quick_hash = NULL, "
            "sha256 = NULL, is_placeholder = 0, indexed_at = ? WHERE id = ?",
            (size, mtime_ns, now, row["id"]),
        )
        return
    name = PurePosixPath(rel_path).name
    conn.execute(
        "INSERT INTO file_entry("
        "workspace_id, rel_path, name, ext, size, mtime_ns, indexed_at"
        ") VALUES(?, ?, ?, ?, ?, ?, ?)",
        (
            workspace_id,
            rel_path,
            name,
            PurePosixPath(name).suffix.lower(),
            size,
            mtime_ns,
            now,
        ),
    )


def prune_missing(conn: sqlite3.Connection, index: Index) -> int:
    leftover = [row["id"] for row in index.values()]
    return delete_ids(conn, leftover)


def delete_ids(conn: sqlite3.Connection, ids: Sequence[int]) -> int:
    total = 0
    pending = list(ids)
    for start in range(0, len(pending), _DELETE_CHUNK):
        chunk = pending[start : start + _DELETE_CHUNK]
        placeholders = ", ".join("?" for _ in chunk)
        cur = conn.execute(
            f"DELETE FROM file_entry WHERE id IN ({placeholders})",
            chunk,
        )
        total += max(0, cur.rowcount)
    return total


def get_entry(
    conn: sqlite3.Connection, workspace_id: int, file_id: int
) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT id, rel_path, name, ext, size, mtime_ns, quick_hash, sha256, is_placeholder "
        "FROM file_entry WHERE id = ? AND workspace_id = ?",
        (file_id, workspace_id),
    ).fetchone()


def set_hashes(
    conn: sqlite3.Connection,
    file_id: int,
    *,
    quick_hash: str | None = None,
    sha256: str | None = None,
) -> None:
    """Cache content fingerprints so later runs can skip the work."""
    assignments: list[str] = []
    values: list[object] = []
    if quick_hash is not None:
        assignments.append("quick_hash = ?")
        values.append(quick_hash)
    if sha256 is not None:
        assignments.append("sha256 = ?")
        values.append(sha256)
    if not assignments:
        return
    values.append(file_id)
    conn.execute(
        f"UPDATE file_entry SET {', '.join(assignments)} WHERE id = ?",
        values,
    )


def list_candidates(
    conn: sqlite3.Connection, workspace_id: int, *, min_size: int = 1
) -> list[sqlite3.Row]:
    """Rows whose size is shared with at least one other real file, with cached hashes."""
    return list(
        conn.execute(
            "SELECT f.id, f.rel_path, f.size, f.mtime_ns, f.quick_hash, f.sha256 "
            "FROM file_entry f "
            "JOIN ("
            "  SELECT size FROM file_entry"
            "  WHERE workspace_id = ? AND is_placeholder = 0 AND size >= ?"
            "  GROUP BY size HAVING COUNT(*) > 1"
            ") dup ON dup.size = f.size "
            "WHERE f.workspace_id = ? AND f.is_placeholder = 0 "
            "ORDER BY f.size, f.rel_path COLLATE NOCASE",
            (workspace_id, min_size, workspace_id),
        )
    )


def list_entries(
    conn: sqlite3.Connection, workspace_id: int, limit: int | None = 50_000
) -> list[sqlite3.Row]:
    sql = (
        "SELECT id, rel_path, name, ext, size, mtime_ns, is_placeholder "
        "FROM file_entry WHERE workspace_id = ?"
    )
    if limit is not None:
        sql += f" LIMIT {int(limit)}"
    return list(conn.execute(sql, (workspace_id,)))


def count_files(conn: sqlite3.Connection, workspace_id: int) -> int:
    row = conn.execute(
        "SELECT COUNT(*) FROM file_entry WHERE workspace_id = ?", (workspace_id,)
    ).fetchone()
    return int(row[0])


def stats(conn: sqlite3.Connection, workspace_id: int) -> dict[str, int]:
    row = conn.execute(
        "SELECT COUNT(*) AS total, COALESCE(SUM(size), 0) AS total_size, "
        "COALESCE(SUM(is_placeholder), 0) AS placeholders "
        "FROM file_entry WHERE workspace_id = ?",
        (workspace_id,),
    ).fetchone()
    return {
        "total": int(row["total"]),
        "total_size": int(row["total_size"]),
        "placeholders": int(row["placeholders"]),
    }
