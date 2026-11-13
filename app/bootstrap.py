from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from pathlib import Path

from app.settings import DEFAULT_SETTINGS
from common import paths
from common.logging_setup import setup_logging
from core.vcs.git_cli import GitProbe, probe_git
from data.db import Database
from data.repositories import settings as settings_repo

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class StartupReport:
    data_dir: Path
    database_path: Path
    log_file: Path
    schema_version: int
    git: GitProbe

    @property
    def git_degraded(self) -> bool:
        return not self.git.available


def bootstrap(*, log_level: str | None = None) -> tuple[Database, StartupReport]:
    paths.activate()
    paths.ensure_app_dirs()
    initial_level = log_level or "INFO"
    setup_logging(initial_level, paths.log_file())

    database = Database(paths.db_path())
    schema_version = database.initialize()

    with database.session() as conn:
        settings_repo.ensure_defaults(conn, DEFAULT_SETTINGS)
        level = log_level or settings_repo.get(conn, "log.level", "INFO")
        executable = settings_repo.get(conn, "git.executable", "git") or "git"
        probe = probe_git(str(executable))
        settings_repo.set(conn, "git.available", probe.available)
        settings_repo.set(conn, "git.version", probe.raw_version or None)
        settings_repo.set(conn, "git.resolved_path", probe.executable if probe.available else None)
        settings_repo.set(conn, "git.checked_at", int(time.time()))

    if str(level).upper() != initial_level.upper():
        setup_logging(level, paths.log_file())

    report = StartupReport(
        data_dir=paths.app_data_dir(),
        database_path=paths.db_path(),
        log_file=paths.log_file(),
        schema_version=schema_version,
        git=probe,
    )

    log.info(
        "启动自检完成: db=%s schema=v%s git=%s",
        report.database_path,
        report.schema_version,
        probe.raw_version or "unavailable",
    )
    if not probe.available:
        log.warning("Git 不可用，快照功能降级: %s", probe.error)
    elif not probe.supports_restore:
        log.warning("Git 版本低于 %s，单文件回滚不可用", ".".join(map(str, (2, 23))))

    return database, report
