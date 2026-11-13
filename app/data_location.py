from __future__ import annotations

import logging
import os
import shutil
import sqlite3
import tempfile
from datetime import datetime
from pathlib import Path

from common import paths

log = logging.getLogger(__name__)

_SNAPSORT_ENTRIES = (
    paths.DB_FILENAME,
    paths.DB_FILENAME + "-wal",
    paths.DB_FILENAME + "-shm",
    "snapshots",
    "logs",
)


class DataLocationError(Exception):
    """Raised when the requested data directory cannot be used or populated."""


def same_path(left: str | Path, right: str | Path) -> bool:
    def resolved(value: str | Path) -> str:
        return os.path.normcase(os.path.abspath(Path(value).expanduser()))

    return resolved(left) == resolved(right)


def target_problem(
    target: str | Path, current: str | Path, *, allow_existing: bool = False
) -> str | None:
    """Return a human readable reason the target cannot receive the data."""
    destination = Path(target).expanduser()
    if same_path(destination, current):
        return "所选位置与当前数据目录相同。"
    if destination.exists() and not destination.is_dir():
        return "所选路径不是文件夹。"
    try:
        destination.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=destination, prefix=".snapsort-", delete=True):
            pass
    except OSError as exc:
        return f"无法写入该位置：{exc}"
    if not allow_existing:
        for name in (*_SNAPSORT_ENTRIES, paths.LOCATION_FILENAME):
            if (destination / name).exists():
                return f"目标文件夹已经包含 SnapSort 数据（{name}），请选择一个空文件夹。"
    return None


def migrate(
    current: str | Path,
    target: str | Path,
    *,
    backup_existing: bool = False,
    persist: bool = True,
) -> Path:
    """Copy the database, snapshots and logs into a new location.

    The source stays untouched. With ``backup_existing`` any SnapSort data already
    present in the destination is moved aside first; otherwise the caller is
    expected to have checked the destination with :func:`target_problem`.
    """
    source = Path(current).expanduser()
    destination = Path(target).expanduser()
    destination.mkdir(parents=True, exist_ok=True)

    if backup_existing:
        _move_aside(destination)

    created: list[Path] = []
    try:
        source_db = source / paths.DB_FILENAME
        if source_db.is_file():
            database_copy = destination / paths.DB_FILENAME
            _copy_database(source_db, database_copy)
            created.append(database_copy)
            for suffix in ("-wal", "-shm"):
                leftover = destination / (paths.DB_FILENAME + suffix)
                leftover.unlink(missing_ok=True)

        for name in ("snapshots", "logs"):
            source_dir = source / name
            if not source_dir.is_dir():
                continue
            destination_dir = destination / name
            try:
                shutil.copytree(
                    source_dir, destination_dir, dirs_exist_ok=backup_existing
                )
            except OSError as exc:
                if name == "logs":
                    log.warning("复制日志目录失败，已跳过: %s", exc)
                    continue
                raise
            created.append(destination_dir)
    except Exception as exc:
        for path in created:
            if path.is_dir():
                shutil.rmtree(path, ignore_errors=True)
            elif path.exists():
                path.unlink(missing_ok=True)
        raise DataLocationError(f"复制数据失败：{exc}") from exc

    if persist:
        if same_path(destination, paths.default_app_data_dir()):
            paths.set_custom_data_dir(None)
        else:
            paths.set_custom_data_dir(destination)
    log.info("数据目录已迁移: %s -> %s", source, destination)
    return destination


def _copy_database(source: Path, destination: Path) -> None:
    """Use SQLite's backup API so a live WAL database is copied consistently."""
    source_conn = sqlite3.connect(str(source))
    try:
        destination_conn = sqlite3.connect(str(destination))
        try:
            source_conn.backup(destination_conn)
        finally:
            destination_conn.close()
    finally:
        source_conn.close()


def _move_aside(destination: Path) -> None:
    existing = [destination / name for name in _SNAPSORT_ENTRIES if (destination / name).exists()]
    if not existing:
        return
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup = destination / f"backup-{stamp}"
    backup.mkdir(parents=True, exist_ok=True)
    for path in existing:
        shutil.move(str(path), str(backup / path.name))
    log.info("目标位置的旧数据已备份到: %s", backup)
