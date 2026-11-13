from __future__ import annotations

import fnmatch
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterator

from common.winpath import extended_path, is_cloud_placeholder, is_reparse_point
from data.models import FileRecord

DEFAULT_EXCLUDED_DIR_NAMES = frozenset(
    {
        ".git",
        ".hg",
        ".svn",
        "node_modules",
        ".venv",
        "venv",
        "__pycache__",
        ".idea",
        ".vs",
        "$recycle.bin",
        "system volume information",
    }
)

_CANCEL_CHECK_EVERY = 256


@dataclass(frozen=True)
class ScanRules:
    excluded_dir_names: frozenset[str] = DEFAULT_EXCLUDED_DIR_NAMES
    excluded_file_patterns: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "excluded_dir_names",
            frozenset(name.lower() for name in self.excluded_dir_names),
        )
        object.__setattr__(
            self,
            "excluded_file_patterns",
            tuple(pattern.lower() for pattern in self.excluded_file_patterns),
        )

    @classmethod
    def from_settings(
        cls,
        dir_names: list[str] | tuple[str, ...] | None,
        file_patterns: list[str] | tuple[str, ...] | None,
    ) -> "ScanRules":
        dirs = DEFAULT_EXCLUDED_DIR_NAMES if dir_names is None else dir_names
        patterns: tuple[str, ...] = () if file_patterns is None else tuple(file_patterns)
        return cls(frozenset(dirs), patterns)

    def excludes_dir(self, name: str) -> bool:
        return name.lower() in self.excluded_dir_names

    def excludes_file(self, name: str) -> bool:
        if not self.excluded_file_patterns:
            return False
        lowered = name.lower()
        return any(fnmatch.fnmatch(lowered, pattern) for pattern in self.excluded_file_patterns)


@dataclass
class ScanStats:
    files: int = 0
    directories: int = 0
    excluded_dirs: int = 0
    excluded_files: int = 0
    skipped_links: int = 0
    errors: int = 0
    warnings: list[str] = field(default_factory=list)
    max_warnings: int = 200

    def add_error(self, location: str, exc: OSError) -> None:
        self.errors += 1
        if len(self.warnings) < self.max_warnings:
            self.warnings.append(f"{location}: {exc}")


def iter_files(
    root: str | Path,
    rules: ScanRules | None = None,
    stats: ScanStats | None = None,
    should_cancel: Callable[[], bool] | None = None,
) -> Iterator[FileRecord]:
    """Walk a directory tree without following reparse points.

    Yields every regular file that survives the exclusion rules; permission and IO
    failures are counted instead of aborting the walk.
    """
    effective_rules = rules or ScanRules()
    collector = stats if stats is not None else ScanStats()
    cancel = should_cancel or (lambda: False)

    stack: list[tuple[str, str]] = [(extended_path(root), "")]
    while stack:
        if cancel():
            return
        dir_path, prefix = stack.pop()
        collector.directories += 1
        try:
            with os.scandir(dir_path) as entries:
                for entry in entries:
                    name = entry.name
                    rel_path = f"{prefix}/{name}" if prefix else name
                    try:
                        st = entry.stat(follow_symlinks=False)
                    except OSError as exc:
                        collector.add_error(rel_path, exc)
                        continue

                    if is_reparse_point(st):
                        collector.skipped_links += 1
                        continue

                    try:
                        is_directory = entry.is_dir(follow_symlinks=False)
                        is_file = entry.is_file(follow_symlinks=False)
                    except OSError as exc:
                        collector.add_error(rel_path, exc)
                        continue

                    if is_directory:
                        if effective_rules.excludes_dir(name):
                            collector.excluded_dirs += 1
                            continue
                        stack.append((os.path.join(dir_path, name), rel_path))
                        continue

                    if not is_file:
                        continue
                    if effective_rules.excludes_file(name):
                        collector.excluded_files += 1
                        continue

                    collector.files += 1
                    yield FileRecord(
                        rel_path=rel_path,
                        name=name,
                        ext=os.path.splitext(name)[1].lower(),
                        size=st.st_size,
                        mtime_ns=st.st_mtime_ns,
                        is_placeholder=is_cloud_placeholder(st),
                        device=st.st_dev,
                        inode=st.st_ino,
                    )
                    if collector.files % _CANCEL_CHECK_EVERY == 0 and cancel():
                        return
        except OSError as exc:
            collector.add_error(prefix or str(root), exc)
