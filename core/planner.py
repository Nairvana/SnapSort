"""Turn the file index plus rules into an explicit, reviewable move plan."""

from __future__ import annotations

import time
from dataclasses import dataclass, field

from common.errors import RuleValidationError
from common.naming import replace_leaf, split_leaf, with_suffix
from common.winpath import truncate_segment, MAX_SEGMENT_LENGTH
from core.rules import Rule
from data.models import IndexedFile

_MAX_SUFFIX_ATTEMPTS = 500
_LEAF_LIMIT = MAX_SEGMENT_LENGTH


@dataclass(frozen=True)
class PlannedMove:
    file_id: int
    src_rel: str
    dst_rel: str
    rule_name: str
    size: int
    renamed: bool = False


@dataclass(frozen=True)
class SkippedFile:
    src_rel: str
    reason: str


@dataclass
class PlanPreview:
    items: list[PlannedMove] = field(default_factory=list)
    skipped: list[SkippedFile] = field(default_factory=list)
    unmatched: int = 0
    total_files: int = 0
    warnings: list[str] = field(default_factory=list)
    now: float = 0.0

    @property
    def move_count(self) -> int:
        return len(self.items)

    @property
    def rename_count(self) -> int:
        return sum(1 for item in self.items if item.renamed)

    @property
    def affected_bytes(self) -> int:
        return sum(item.size for item in self.items)


def unique_target(candidate: str, taken: set[str]) -> str | None:
    """Return `candidate`, or "name (n).ext" until it stops clashing with `taken`."""
    key = candidate.lower()
    if key not in taken:
        return candidate

    parent, _, leaf = candidate.rpartition("/")
    stem, extension = split_leaf(leaf)
    room = max(4, _LEAF_LIMIT - len(extension) - 8)
    base = truncate_segment(stem, room) + extension

    for attempt in range(1, _MAX_SUFFIX_ATTEMPTS + 1):
        path = replace_leaf(candidate, with_suffix(base, attempt))
        if path.lower() not in taken:
            return path
    return None


def _ancestor_conflict(candidate: str, taken: set[str]) -> str | None:
    """Find an existing file that already occupies a directory position of `candidate`."""
    parts = candidate.split("/")
    for depth in range(1, len(parts)):
        ancestor = "/".join(parts[:depth])
        if ancestor.lower() in taken:
            return ancestor
    return None


def build_preview(
    entries: list[IndexedFile] | tuple[IndexedFile, ...],
    rules: list[Rule],
    *,
    now: float | None = None,
) -> PlanPreview:
    """First enabled rule with the lowest priority number wins; collisions get suffixes."""
    moment = time.time() if now is None else float(now)
    preview = PlanPreview(total_files=len(entries), now=moment)
    active = sorted(
        (rule for rule in rules if rule.enabled),
        key=lambda item: (item.priority, item.id if item.id is not None else 0),
    )
    if not active:
        preview.warnings.append("没有启用中的规则，计划将为空")

    ordered = sorted(entries, key=lambda item: item.rel_path.lower())
    taken = {entry.rel_path.lower() for entry in ordered}

    for entry in ordered:
        if entry.is_placeholder:
            preview.skipped.append(SkippedFile(entry.rel_path, "云端占位符，未下载到本地"))
            continue

        matched = next((rule for rule in active if rule.matches(entry, now=moment)), None)
        if matched is None:
            preview.unmatched += 1
            continue

        try:
            target = matched.target_for(entry, now=moment)
        except RuleValidationError as exc:
            preview.warnings.append(f"规则「{matched.name}」：{exc}")
            preview.skipped.append(SkippedFile(entry.rel_path, f"规则模板无效：{exc}"))
            continue

        if target.lower() == entry.rel_path.lower():
            preview.skipped.append(SkippedFile(entry.rel_path, "已经在目标位置"))
            continue

        blocked = _ancestor_conflict(target, taken)
        if blocked is not None:
            preview.skipped.append(
                SkippedFile(entry.rel_path, f"目标层级与现有文件「{blocked}」冲突")
            )
            continue

        resolved = unique_target(target, taken)
        if resolved is None:
            preview.skipped.append(SkippedFile(entry.rel_path, "无法生成不重复的目标文件名"))
            continue

        taken.add(resolved.lower())
        preview.items.append(
            PlannedMove(
                file_id=entry.file_id,
                src_rel=entry.rel_path,
                dst_rel=resolved,
                rule_name=matched.name,
                size=entry.size,
                renamed=resolved.lower() != target.lower(),
            )
        )

    return preview
