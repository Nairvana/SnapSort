"""Prefix-based grouping that stays independent from the classification rules."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Sequence

from common.errors import PathValidationError
from common.winpath import safe_relative_path, sanitize_segment
from core.planner import PlanPreview, PlannedMove, SkippedFile, unique_target
from data.models import IndexedFile

_DELIMITER_RE = re.compile(r"[ \u3000_.\-]+")
_NUMERIC_PREFIX_RE = re.compile(r"\d+(?:[ _\-.\u3000]\d+)*")
_VERSION_PREFIX_RE = re.compile(r"v\d+(?:\.\d+)*", re.IGNORECASE)
_GENERIC_PREFIXES = frozenset(
    {
        "img",
        "dsc",
        "dscn",
        "pic",
        "photo",
        "image",
        "screenshot",
        "screen",
        "snipaste",
        "微信截图",
        "微信图片",
        "截图",
        "照片",
        "图片",
        "新建",
        "未命名",
        "untitled",
        "copy",
        "副本",
        "备份",
        "backup",
        "final",
        "draft",
        "old",
        "new",
        "temp",
        "tmp",
        "document",
        "doc",
        "file",
        "文件",
        "下载",
    }
)


@dataclass(frozen=True)
class GroupSuggestion:
    directory: str
    prefix: str
    folder_name: str
    files: tuple[IndexedFile, ...]
    source: str = "manual"
    existing_folder: bool = False

    @property
    def count(self) -> int:
        return len(self.files)

    @property
    def target_dir(self) -> str:
        return _join(self.directory, self.folder_name)

    @property
    def sample_names(self) -> str:
        names = [entry.name for entry in self.files[:3]]
        suffix = " …" if self.count > 3 else ""
        return "、".join(names) + suffix

    @property
    def label(self) -> str:
        return "手动前缀分组" if self.source == "manual" else "自动前缀分组"


def normalize_directory(raw: object) -> str:
    text = str(raw or "").strip().replace("\\", "/")
    if not text:
        return ""
    parts = [part for part in text.split("/") if part not in ("", ".")]
    if not parts:
        return ""
    try:
        return safe_relative_path("/".join(parts)).as_posix()
    except PathValidationError as exc:
        raise ValueError(f"目录不合法：{exc}") from exc


def normalize_prefix(raw: object) -> str:
    prefix = str(raw or "").strip()
    if not prefix:
        raise ValueError("前缀不能为空")
    if "/" in prefix or "\\" in prefix:
        raise ValueError("前缀不能包含路径分隔符")
    return prefix


def folder_name_for_prefix(prefix: str) -> str:
    text = prefix.strip().rstrip(" .")
    return sanitize_segment(text or prefix, fallback="分组")


def _parent(rel_path: str) -> str:
    return rel_path.replace("\\", "/").rpartition("/")[0]


def _join(parent: str, leaf: str) -> str:
    return f"{parent}/{leaf}" if parent else leaf


def _directory_set(entries: Sequence[IndexedFile]) -> set[str]:
    directories: set[str] = set()
    for entry in entries:
        parts = entry.rel_path.replace("\\", "/").split("/")[:-1]
        for depth in range(1, len(parts) + 1):
            directories.add("/".join(parts[:depth]).casefold())
    return directories


def _in_scope(parent: str, scope: str, recursive: bool) -> bool:
    if not scope:
        return recursive or not parent
    if parent == scope:
        return True
    return recursive and parent.startswith(scope + "/")


def _candidate_prefixes(stem: str) -> list[str]:
    text = stem.strip()
    if not text:
        return []
    prefixes: list[str] = []
    seen: set[str] = set()
    for match in _DELIMITER_RE.finditer(text):
        prefix = text[: match.start()].strip()
        key = prefix.casefold()
        if prefix and key not in seen:
            seen.add(key)
            prefixes.append(prefix)
    key = text.casefold()
    if key not in seen:
        prefixes.append(text)
    return prefixes


def _is_generic_prefix(prefix: str) -> bool:
    text = prefix.strip()
    key = text.casefold()
    if len(text) < 2:
        return True
    if key in _GENERIC_PREFIXES:
        return True
    if _NUMERIC_PREFIX_RE.fullmatch(text):
        return True
    if _VERSION_PREFIX_RE.fullmatch(text):
        return True
    return False


def manual_group(
    entries: Sequence[IndexedFile],
    directory: str,
    prefix: str,
) -> GroupSuggestion | None:
    scope = normalize_directory(directory)
    needle = normalize_prefix(prefix)
    lowered = needle.casefold()
    matches = tuple(
        sorted(
            (
                entry
                for entry in entries
                if not entry.is_placeholder
                and _parent(entry.rel_path) == scope
                and entry.name.casefold().startswith(lowered)
            ),
            key=lambda entry: entry.name.casefold(),
        )
    )
    if not matches:
        return None
    folder = folder_name_for_prefix(needle)
    return GroupSuggestion(
        directory=scope,
        prefix=needle,
        folder_name=folder,
        files=matches,
        source="manual",
        existing_folder=_join(scope, folder).casefold() in _directory_set(entries),
    )


def suggest_groups(
    entries: Sequence[IndexedFile],
    *,
    directory: str = "",
    recursive: bool = False,
    min_files: int = 3,
    max_suggestions: int = 200,
) -> list[GroupSuggestion]:
    scope = normalize_directory(directory)
    minimum = max(2, int(min_files))
    limit = max(1, int(max_suggestions))
    directories = _directory_set(entries)

    by_parent: dict[str, list[IndexedFile]] = {}
    for entry in entries:
        if entry.is_placeholder:
            continue
        parent = _parent(entry.rel_path)
        if not _in_scope(parent, scope, recursive):
            continue
        by_parent.setdefault(parent, []).append(entry)

    suggestions: list[GroupSuggestion] = []

    for parent in sorted(by_parent):
        candidates: dict[str, list[IndexedFile]] = {}
        display: dict[str, str] = {}
        for entry in by_parent[parent]:
            stem = entry.name.rsplit(".", 1)[0] if "." in entry.name else entry.name
            for prefix in _candidate_prefixes(stem):
                if _is_generic_prefix(prefix):
                    continue
                key = prefix.casefold()
                display.setdefault(key, prefix)
                candidates.setdefault(key, []).append(entry)

        ranked = sorted(
            (
                (display[key], files)
                for key, files in candidates.items()
                if len(files) >= minimum
            ),
            key=lambda item: (-len(item[1]), -len(item[0]), item[0].casefold()),
        )

        assigned: set[int] = set()
        for prefix, files in ranked:
            available = [entry for entry in files if entry.file_id not in assigned]
            if len(available) < minimum:
                continue
            available.sort(key=lambda entry: entry.name.casefold())
            folder = folder_name_for_prefix(prefix)
            suggestions.append(
                GroupSuggestion(
                    directory=parent,
                    prefix=prefix,
                    folder_name=folder,
                    files=tuple(available),
                    source="auto",
                    existing_folder=_join(parent, folder).casefold() in directories,
                )
            )
            assigned.update(entry.file_id for entry in available)
            if len(suggestions) >= limit:
                break
        if len(suggestions) >= limit:
            break

    suggestions.sort(
        key=lambda group: (
            group.directory.casefold(),
            -group.count,
            group.prefix.casefold(),
        )
    )
    return suggestions


def _safe_folder_name(
    directory: str,
    desired: str,
    used: set[str],
    files: set[str],
) -> str | None:
    base = sanitize_segment(desired, fallback="分组").rstrip(" .")
    if not base:
        base = "分组"
    for attempt in range(0, 500):
        candidate = base if attempt == 0 else f"{base} ({attempt + 1})"
        key = _join(directory, candidate).casefold()
        if key not in used and key not in files:
            return candidate
    return None


def build_group_preview(
    groups: Sequence[GroupSuggestion],
    entries: Sequence[IndexedFile],
    *,
    rule_name: str | None = None,
) -> PlanPreview:
    preview = PlanPreview(total_files=len(entries))
    ordered = sorted(entries, key=lambda entry: entry.rel_path.lower())
    taken = {entry.rel_path.lower() for entry in ordered}
    used_folders: set[str] = set()

    for group in groups:
        folder = _safe_folder_name(group.directory, group.folder_name, used_folders, taken)
        if folder is None:
            preview.warnings.append(f"无法为前缀「{group.prefix}」生成不重复的文件夹名")
            for entry in group.files:
                preview.skipped.append(SkippedFile(entry.rel_path, "无法生成不重复的目标文件夹"))
            continue
        used_folders.add(_join(group.directory, folder).casefold())
        target_dir = _join(group.directory, folder)

        for entry in sorted(group.files, key=lambda item: item.name.casefold()):
            if entry.is_placeholder:
                preview.skipped.append(
                    SkippedFile(entry.rel_path, "云端占位符，未下载到本地")
                )
                continue
            target = _join(target_dir, entry.name)
            if target.casefold() == entry.rel_path.casefold():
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
                preview.skipped.append(
                    SkippedFile(entry.rel_path, "无法生成不重复的目标文件名")
                )
                continue

            taken.add(resolved.lower())
            preview.items.append(
                PlannedMove(
                    file_id=entry.file_id,
                    src_rel=entry.rel_path,
                    dst_rel=resolved,
                    rule_name=rule_name or group.label,
                    size=entry.size,
                    renamed=resolved.lower() != target.lower(),
                )
            )

    return preview


def _ancestor_conflict(candidate: str, taken: set[str]) -> str | None:
    parts = candidate.split("/")
    for depth in range(1, len(parts)):
        ancestor = "/".join(parts[:depth])
        if ancestor.lower() in taken:
            return ancestor
    return None