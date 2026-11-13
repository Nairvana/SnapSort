from __future__ import annotations

import os
import re
from pathlib import Path, PurePosixPath

from common.errors import PathValidationError

WINDOWS = os.name == "nt"

ATTR_REPARSE_POINT = 0x00000400
ATTR_OFFLINE = 0x00001000
ATTR_RECALL_ON_OPEN = 0x00040000
ATTR_RECALL_ON_DATA_ACCESS = 0x00400000

_DRIVE_RE = re.compile(r"^[A-Za-z]:")

_INVALID_SEGMENT_RE = re.compile(r'[<>:"|?*\x00-\x1f]')
_RESERVED_NAMES = frozenset(
    {"con", "prn", "aux", "nul"}
    | {f"com{index}" for index in range(1, 10)}
    | {f"lpt{index}" for index in range(1, 10)}
)
MAX_SEGMENT_LENGTH = 120


def sanitize_segment(raw: object, *, fallback: str = "其他") -> str:
    """Turn any template/dirname input into one Windows-safe path segment."""
    text = _INVALID_SEGMENT_RE.sub("_", str(raw if raw is not None else ""))
    text = text.strip().rstrip(".")
    if not text:
        text = fallback
    if text.split(".", 1)[0].lower() in _RESERVED_NAMES:
        text = "_" + text
    return truncate_segment(text, MAX_SEGMENT_LENGTH)


def truncate_segment(text: str, limit: int) -> str:
    """Shorten a segment to `limit` characters while keeping its extension readable."""
    if len(text) <= limit:
        return text
    stem, dot, extension = text.rpartition(".")
    if dot and 0 < len(extension) <= 12:
        keep = max(1, limit - len(extension) - 1)
        return stem[:keep] + dot + extension
    return text[:limit]


def extended_path(path: str | os.PathLike[str]) -> str:
    r"""Return a \\?\ prefixed absolute path so Windows bypasses MAX_PATH."""
    raw = os.fspath(path)
    if not WINDOWS or raw.startswith("\\\\?\\"):
        return raw
    absolute = os.path.abspath(raw)
    if absolute.startswith("\\\\"):
        return "\\\\?\\UNC\\" + absolute[2:]
    return "\\\\?\\" + absolute


def is_reparse_point(st: os.stat_result) -> bool:
    return bool(getattr(st, "st_file_attributes", 0) & ATTR_REPARSE_POINT)


def is_cloud_placeholder(st: os.stat_result) -> bool:
    attrs = getattr(st, "st_file_attributes", 0)
    return bool(attrs & (ATTR_OFFLINE | ATTR_RECALL_ON_OPEN | ATTR_RECALL_ON_DATA_ACCESS))


def safe_relative_path(raw: str | os.PathLike[str]) -> PurePosixPath:
    """Normalize a user- or git-supplied relative path and reject anything that escapes its root."""
    text = os.fspath(raw).strip()
    if not text:
        raise PathValidationError("path is empty")
    if "\x00" in text:
        raise PathValidationError("path contains a NUL character")

    normalized = text.replace("\\", "/")
    if normalized.startswith("/"):
        raise PathValidationError(f"absolute path is not allowed: {raw}")
    if _DRIVE_RE.match(normalized):
        raise PathValidationError(f"drive-qualified path is not allowed: {raw}")

    parts: list[str] = []
    for part in normalized.split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            raise PathValidationError(f"parent traversal is not allowed: {raw}")
        parts.append(part)

    if not parts:
        raise PathValidationError(f"path has no file component: {raw}")
    return PurePosixPath(*parts)


def resolve_within(root: str | os.PathLike[str], rel: str | os.PathLike[str] | PurePosixPath) -> Path:
    rel_path = rel if isinstance(rel, PurePosixPath) else safe_relative_path(rel)
    root_resolved = Path(root).resolve()
    candidate = root_resolved.joinpath(*rel_path.parts).resolve()
    if candidate == root_resolved or root_resolved not in candidate.parents:
        raise PathValidationError(f"path escapes root: {rel}")
    return candidate
