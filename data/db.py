from __future__ import annotations

import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from common.errors import DatabaseError

SCHEMA_DIR = Path(__file__).resolve().parent / "schema"


def _discover_migrations() -> list[tuple[int, Path]]:
    migrations: dict[int, Path] = {}
    for path in sorted(SCHEMA_DIR.glob("[0-9][0-9][0-9]_*.sql")):
        try:
            version = int(path.name[:3])
        except ValueError as exc:
            raise DatabaseError(f"invalid migration filename: {path.name}") from exc
        if version in migrations:
            raise DatabaseError(f"duplicate migration version {version}: {path.name}")
        migrations[version] = path
    return sorted(migrations.items())


def get_schema_version(conn: sqlite3.Connection) -> int:
    try:
        row = conn.execute(
            "SELECT COALESCE(MAX(version), 0) AS version FROM schema_version"
        ).fetchone()
    except sqlite3.OperationalError:
        return 0
    return int(row["version"]) if row else 0


def migrate(conn: sqlite3.Connection) -> int:
    conn.execute(
        "CREATE TABLE IF NOT EXISTS schema_version ("
        "version INTEGER PRIMARY KEY, "
        "applied_at INTEGER NOT NULL)"
    )
    current = get_schema_version(conn)
    for version, path in _discover_migrations():
        if version <= current:
            continue
        sql = path.read_text(encoding="utf-8")
        try:
            conn.executescript(sql)
        except sqlite3.Error as exc:
            raise DatabaseError(f"migration {path.name} failed: {exc}") from exc
        conn.execute(
            "INSERT OR IGNORE INTO schema_version(version, applied_at) VALUES(?, ?)",
            (version, int(time.time())),
        )
        current = version
    return current


class Database:
    """Opens a fresh connection per thread; never share a connection across threads."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)

    def connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.path, timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 10000")
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA synchronous = NORMAL")
        return conn

    @contextmanager
    def session(self) -> Iterator[sqlite3.Connection]:
        conn = self.connect()
        try:
            yield conn
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()

    def initialize(self) -> int:
        with self.session() as conn:
            return migrate(conn)

    def schema_version(self) -> int:
        conn = self.connect()
        try:
            return get_schema_version(conn)
        finally:
            conn.close()
