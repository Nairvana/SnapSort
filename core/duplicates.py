"""Three-stage duplicate detection: size, then quick hash, then SHA-256.

Only files that survive the cheap stages are ever read in full, so a workspace with
a few thousand same-sized files still costs one partial read per candidate.
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Callable, Sequence

from common.errors import SnapSortError
from core.hasher import HashCancelled, quick_hash, sha256_file
from data.models import CandidateFile

KEEP_POLICIES = {
    "earliest": "保留最早修改的一份",
    "shallowest": "保留层级最浅的一份",
}
DEFAULT_KEEP_POLICY = "earliest"

PHASE_QUICK = "quick"
PHASE_SHA256 = "sha256"


class UnknownKeepPolicy(SnapSortError):
    """Raised when the UI asks for a keep policy we do not implement."""


@dataclass(frozen=True)
class DuplicateEntry:
    file_id: int
    rel_path: str
    size: int
    mtime_ns: int
    keep: bool


@dataclass(frozen=True)
class DuplicateGroup:
    sha256: str
    size: int
    entries: tuple[DuplicateEntry, ...]

    @property
    def redundant(self) -> int:
        return len(self.entries) - 1

    @property
    def reclaimable(self) -> int:
        return self.size * self.redundant


@dataclass(frozen=True)
class HashUpdate:
    file_id: int
    quick_hash: str | None = None
    sha256: str | None = None


@dataclass(frozen=True)
class DetectProgress:
    phase: str
    done: int
    total: int
    current_path: str


@dataclass(frozen=True)
class DuplicateReport:
    groups: tuple[DuplicateGroup, ...]
    candidates: int
    hashed: int
    updates: tuple[HashUpdate, ...]
    warnings: tuple[str, ...]
    keep_policy: str
    duration_seconds: float
    cancelled: bool

    @property
    def duplicate_files(self) -> int:
        return sum(len(group.entries) for group in self.groups)

    @property
    def redundant_files(self) -> int:
        return sum(group.redundant for group in self.groups)

    @property
    def reclaimable_bytes(self) -> int:
        return sum(group.reclaimable for group in self.groups)


def _depth(rel_path: str) -> int:
    return rel_path.count("/")


def _keep_key(entry: CandidateFile, policy: str) -> tuple[int, ...]:
    path = entry.rel_path.lower()
    if policy == "earliest":
        return (entry.mtime_ns, _depth(path), len(path), path)
    return (_depth(path), entry.mtime_ns, len(path), path)


def _mark_keep(members: Sequence[CandidateFile], policy: str) -> list[DuplicateEntry]:
    ordered = sorted(members, key=lambda item: _keep_key(item, policy))
    winner = ordered[0].file_id
    return [
        DuplicateEntry(
            file_id=item.file_id,
            rel_path=item.rel_path,
            size=item.size,
            mtime_ns=item.mtime_ns,
            keep=item.file_id == winner,
        )
        for item in ordered
    ]


def absolute_path(root: Path, rel_path: str) -> Path:
    return root.joinpath(*rel_path.split("/"))


class _CancelAdapter:
    """Expose a callable as the ``is_set`` interface the hasher expects."""

    __slots__ = ("_should_cancel",)

    def __init__(self, should_cancel: Callable[[], bool]) -> None:
        self._should_cancel = should_cancel

    def is_set(self) -> bool:
        return self._should_cancel()


def _notify(
    callback: Callable[[DetectProgress], None] | None,
    phase: str,
    done: int,
    total: int,
    current_path: str,
) -> None:
    if callback is not None:
        callback(DetectProgress(phase, done, total, current_path))


def detect(
    root: str | os.PathLike[str],
    candidates: Sequence[CandidateFile],
    *,
    keep_policy: str = DEFAULT_KEEP_POLICY,
    on_progress: Callable[[DetectProgress], None] | None = None,
    should_cancel: Callable[[], bool] | None = None,
) -> DuplicateReport:
    """Group ``candidates`` into sets of byte-identical files."""
    if keep_policy not in KEEP_POLICIES:
        raise UnknownKeepPolicy(f"未知的保留策略：{keep_policy}")
    base = Path(os.fspath(root))
    cancel = should_cancel or (lambda: False)

    started = time.monotonic()
    learned: dict[int, HashUpdate] = {}
    warnings: list[str] = []
    hashed = 0
    cancelled = False

    def remember(file_id: int, *, quick: str | None = None, sha: str | None = None) -> None:
        previous = learned.get(file_id)
        learned[file_id] = HashUpdate(
            file_id,
            quick_hash=quick if previous is None else (previous.quick_hash or quick),
            sha256=sha if previous is None else (previous.sha256 or sha),
        )

    by_size: dict[int, list[CandidateFile]] = {}
    for item in candidates:
        if item.size <= 0:
            continue
        by_size.setdefault(item.size, []).append(item)
    size_groups = [group for group in by_size.values() if len(group) > 1]
    size_groups.sort(key=lambda group: group[0].size, reverse=True)

    quick_total = sum(
        1 for group in size_groups for item in group if item.quick_hash is None
    )
    quick_done = 0
    quick_buckets: dict[tuple[int, str], list[CandidateFile]] = {}

    for group in size_groups:
        for item in group:
            if cancel():
                cancelled = True
                break
            digest = item.quick_hash
            if digest is None:
                try:
                    digest = quick_hash(absolute_path(base, item.rel_path), item.size)
                except OSError:
                    warnings.append(f"无法读取 {item.rel_path}")
                    continue
                hashed += 1
                quick_done += 1
                remember(item.file_id, quick=digest)
                _notify(
                    on_progress, PHASE_QUICK, quick_done, quick_total, item.rel_path
                )
            quick_buckets.setdefault((item.size, digest), []).append(
                replace(item, quick_hash=digest)
            )
        if cancelled:
            break

    sha_members = [
        item
        for members in quick_buckets.values()
        if len(members) > 1
        for item in members
        if item.sha256 is None
    ]
    digests: dict[int, str] = {}
    for members in quick_buckets.values():
        for item in members:
            if item.sha256 is not None:
                digests[item.file_id] = item.sha256

    sha_total = len(sha_members)
    sha_done = 0
    for item in sha_members:
        if cancel():
            cancelled = True
            break
        try:
            digest = sha256_file(
                absolute_path(base, item.rel_path),
                total=item.size,
                cancel_event=_CancelAdapter(cancel),
            )
        except HashCancelled:
            cancelled = True
            break
        except OSError:
            warnings.append(f"无法读取 {item.rel_path}")
            continue
        hashed += 1
        sha_done += 1
        digests[item.file_id] = digest
        remember(item.file_id, sha=digest)
        _notify(on_progress, PHASE_SHA256, sha_done, sha_total, item.rel_path)

    groups: list[DuplicateGroup] = []
    for (size, _digest), members in quick_buckets.items():
        if len(members) < 2:
            continue
        by_sha: dict[str, list[CandidateFile]] = {}
        for item in members:
            verified = digests.get(item.file_id)
            if verified is None:
                # Skip files we could not confirm: an unreadable file must never be
                # claimed as a duplicate of something hashed.
                continue
            by_sha.setdefault(verified, []).append(item)
        for verified, twins in by_sha.items():
            if len(twins) < 2:
                continue
            groups.append(
                DuplicateGroup(
                    sha256=verified,
                    size=size,
                    entries=tuple(_mark_keep(twins, keep_policy)),
                )
            )

    groups.sort(
        key=lambda group: (
            -group.reclaimable,
            -group.size,
            group.entries[0].rel_path.lower(),
        )
    )

    return DuplicateReport(
        groups=tuple(groups),
        candidates=sum(len(group) for group in size_groups),
        hashed=hashed,
        updates=tuple(learned.values()),
        warnings=tuple(warnings),
        keep_policy=keep_policy,
        duration_seconds=time.monotonic() - started,
        cancelled=cancelled,
    )


def entries_to_remove(report: DuplicateReport) -> list[DuplicateEntry]:
    """Every non-kept file in the report, in group order."""
    return [
        entry
        for group in report.groups
        for entry in group.entries
        if not entry.keep
    ]
