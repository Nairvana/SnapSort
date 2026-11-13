"""Rule model: how a file is matched and where a matched file should end up."""

from __future__ import annotations

import fnmatch
import json
import re
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol

from common.errors import RuleValidationError
from common.naming import split_leaf
from common.winpath import sanitize_segment

_TOKEN_RE = re.compile(r"\{([a-zA-Z_][a-zA-Z0-9_]*)\}")

IMAGE = "图片"
DOCUMENT = "文档"
SPREADSHEET = "表格"
PRESENTATION = "演示文稿"
PDF = "PDF"
ARCHIVE = "压缩包"
VIDEO = "视频"
AUDIO = "音频"
CODE = "代码"
OTHER = "其他"

CATEGORY_EXTENSIONS: dict[str, tuple[str, ...]] = {
    IMAGE: (".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp", ".heic", ".svg", ".ico", ".tif", ".tiff"),
    DOCUMENT: (".doc", ".docx", ".wps", ".rtf", ".odt", ".txt", ".md", ".markdown"),
    SPREADSHEET: (".xls", ".xlsx", ".et", ".csv", ".ods"),
    PRESENTATION: (".ppt", ".pptx", ".dps", ".odp"),
    PDF: (".pdf",),
    ARCHIVE: (".zip", ".rar", ".7z", ".tar", ".gz", ".bz2", ".xz", ".iso"),
    VIDEO: (".mp4", ".mkv", ".avi", ".mov", ".wmv", ".flv", ".webm", ".m4v", ".mpg", ".mpeg"),
    AUDIO: (".mp3", ".wav", ".flac", ".aac", ".m4a", ".ogg", ".wma", ".opus"),
    CODE: (".py", ".js", ".ts", ".java", ".c", ".cpp", ".h", ".cs", ".go", ".rs", ".html", ".css",
           ".json", ".xml", ".yaml", ".yml", ".sql", ".sh", ".ps1", ".ipynb"),
}

EXT_CATEGORY: dict[str, str] = {
    extension: category
    for category, extensions in CATEGORY_EXTENSIONS.items()
    for extension in extensions
}

KNOWN_TOKENS = frozenset(
    {"category", "ext", "extdot", "name", "stem", "yyyy", "yy", "mm", "dd", "date"}
)


def normalize_extension(raw: str | None) -> str:
    """Normalize user input such as ``JPG`` or ``.jpg`` to ``.jpg``."""
    text = str(raw or "").strip().lower()
    if not text:
        return ""
    if not text.startswith("."):
        text = "." + text
    return text if len(text) > 1 else ""


def category_for(ext: str) -> str:
    return EXT_CATEGORY.get(ext, OTHER)


class FileLike(Protocol):
    file_id: int
    rel_path: str
    name: str
    ext: str
    size: int
    mtime_ns: int


@dataclass(frozen=True)
class RuleMatch:
    """Every condition that is set must hold for a file to match."""

    exts: tuple[str, ...] = ()
    name_glob: str = ""
    path_glob: str = ""
    in_dirs: tuple[str, ...] = ()
    not_in_dirs: tuple[str, ...] = ()
    top_level_only: bool = False
    min_size: int | None = None
    max_size: int | None = None
    older_than_days: int | None = None

    def to_json(self) -> str:
        return json.dumps(match_to_dict(self), ensure_ascii=False, sort_keys=True)

    def describe(self) -> str:
        parts: list[str] = []
        if self.exts:
            parts.append("扩展名 " + "/".join(self.exts))
        if self.name_glob:
            parts.append(f"文件名匹配 {self.name_glob}")
        if self.path_glob:
            parts.append(f"路径匹配 {self.path_glob}")
        if self.in_dirs:
            parts.append("位于 " + "、".join(self.in_dirs))
        if self.not_in_dirs:
            parts.append("不在 " + "、".join(self.not_in_dirs) + " 内")
        if self.top_level_only:
            parts.append("仅根目录")
        if self.min_size is not None:
            parts.append(f"不小于 {self.min_size // 1024} KB")
        if self.max_size is not None:
            parts.append(f"不大于 {max(0, self.max_size // 1024)} KB")
        if self.older_than_days is not None:
            parts.append(f"修改早于 {self.older_than_days} 天前")
        return "；".join(parts) if parts else "所有文件"


@dataclass(frozen=True)
class Rule:
    id: int | None
    name: str
    priority: int
    enabled: bool
    match: RuleMatch
    target_template: str

    def matches(self, entry: FileLike, *, now: float | None = None) -> bool:
        condition = self.match
        path = entry.rel_path.replace("\\", "/").lower()
        name = entry.name.lower()
        ext = entry.ext.lower()

        if condition.exts and ext not in condition.exts:
            return False
        if condition.name_glob and not fnmatch.fnmatch(name, condition.name_glob.lower()):
            return False
        if condition.path_glob and not fnmatch.fnmatch(path, condition.path_glob.lower()):
            return False
        if condition.top_level_only and "/" in path:
            return False
        if condition.in_dirs and not any(
            path.startswith(_dir_prefix(directory)) for directory in condition.in_dirs
        ):
            return False
        if any(path.startswith(_dir_prefix(directory)) for directory in condition.not_in_dirs):
            return False
        if condition.min_size is not None and entry.size < condition.min_size:
            return False
        if condition.max_size is not None and entry.size > condition.max_size:
            return False
        if condition.older_than_days is not None:
            cutoff = (now if now is not None else time.time()) - condition.older_than_days * 86400
            if entry.mtime_ns / 1_000_000_000 >= cutoff:
                return False
        return True

    def target_for(self, entry: FileLike) -> str:
        return render_target(self.target_template, entry)


def _dir_prefix(directory: str) -> str:
    text = str(directory or "").strip().replace("\\", "/").strip("/")
    return (text.lower() + "/") if text else ""


_MATCH_BOOL_KEYS = ("top_level_only",)
_MATCH_INT_KEYS = ("min_size", "max_size", "older_than_days")
_MATCH_LIST_KEYS = ("exts", "in_dirs", "not_in_dirs")
_MATCH_STR_KEYS = ("name_glob", "path_glob")
_ALLOWED_MATCH_KEYS = frozenset(
    _MATCH_BOOL_KEYS + _MATCH_INT_KEYS + _MATCH_LIST_KEYS + _MATCH_STR_KEYS
)


def match_to_dict(match: RuleMatch) -> dict[str, Any]:
    payload: dict[str, Any] = {}
    for key in _MATCH_LIST_KEYS:
        values = list(getattr(match, key))
        if values:
            payload[key] = values
    for key in _MATCH_STR_KEYS:
        value = getattr(match, key)
        if value:
            payload[key] = value
    for key in _MATCH_INT_KEYS:
        value = getattr(match, key)
        if value is not None:
            payload[key] = value
    for key in _MATCH_BOOL_KEYS:
        if getattr(match, key):
            payload[key] = True
    return payload


def match_from_dict(payload: dict[str, Any] | None) -> RuleMatch:
    data = payload or {}
    unknown = set(data) - _ALLOWED_MATCH_KEYS
    if unknown:
        raise RuleValidationError(f"未知的匹配条件: {', '.join(sorted(unknown))}")

    values: dict[str, Any] = {}
    for key in _MATCH_LIST_KEYS:
        raw = data.get(key) or []
        if isinstance(raw, str):
            raw = [part for part in re.split(r"[,;\n]", raw) if part.strip()]
        if not isinstance(raw, (list, tuple)):
            raise RuleValidationError(f"条件 {key} 需要列表")
        if key == "exts":
            values[key] = tuple(
                item for item in (normalize_extension(part) for part in raw) if item
            )
        else:
            values[key] = tuple(
                sanitize_segment(part, fallback="_") for part in raw if str(part).strip()
            )
    for key in _MATCH_STR_KEYS:
        values[key] = str(data.get(key) or "").strip()
    for key in _MATCH_INT_KEYS:
        raw = data.get(key)
        values[key] = None if raw in (None, "") else int(raw)
    for key in _MATCH_BOOL_KEYS:
        values[key] = bool(data.get(key))
    return RuleMatch(**values)


def match_from_json(text: str | None) -> RuleMatch:
    if not text:
        return RuleMatch()
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        raise RuleValidationError(f"匹配条件不是合法 JSON: {exc}") from exc
    if not isinstance(payload, dict):
        raise RuleValidationError("匹配条件需要是 JSON 对象")
    return match_from_dict(payload)


def rule_from_row(row: Any) -> Rule:
    return Rule(
        id=int(row["id"]),
        name=str(row["name"]),
        priority=int(row["priority"]),
        enabled=bool(row["enabled"]),
        match=match_from_json(row["match_json"]),
        target_template=str(row["target_template"]),
    )


def render_target(template: str, entry: FileLike) -> str:
    """Expand {tokens} into a workspace-relative posix path.

    Unknown tokens are rejected so a typo in a rule cannot silently produce a folder
    named after the mistake.
    """
    if not str(template or "").strip():
        raise RuleValidationError("目标模板不能为空")

    tokens = {name.lower() for name in _TOKEN_RE.findall(template)}
    unknown = tokens - KNOWN_TOKENS
    if unknown:
        raise RuleValidationError(f"不支持的占位符: {', '.join(sorted(unknown))}")

    stamp = datetime.fromtimestamp(entry.mtime_ns / 1_000_000_000)
    stem, name_extension = split_leaf(entry.name)

    replacements = {
        "category": category_for(entry.ext.lower()),
        "ext": entry.ext.lower().lstrip("."),
        "extdot": name_extension,
        "name": entry.name,
        "stem": stem,
        "yyyy": f"{stamp:%Y}",
        "yy": f"{stamp:%y}",
        "mm": f"{stamp:%m}",
        "dd": f"{stamp:%d}",
        "date": f"{stamp:%Y%m%d}",
    }

    expanded = _TOKEN_RE.sub(
        lambda match: str(replacements[match.group(1).lower()]), template
    )

    parts = [
        sanitize_segment(part, fallback=OTHER)
        for part in expanded.replace("\\", "/").split("/")
    ]
    parts = [part for part in parts if part not in (".", "")]
    if not parts:
        raise RuleValidationError(f"模板 {template!r} 渲染后为空路径")
    return "/".join(parts)


DEFAULT_RULE_TEMPLATES: tuple[tuple[str, int, dict[str, Any], str], ...] = (
    ("按类别归档图片", 10, {"exts": list(CATEGORY_EXTENSIONS[IMAGE])}, "{category}/{yyyy}-{mm}/{name}"),
    ("按类别归档文档", 20, {"exts": list(CATEGORY_EXTENSIONS[DOCUMENT])}, "{category}/{yyyy}/{name}"),
    ("按类别归档表格与演示", 30, {"exts": list(CATEGORY_EXTENSIONS[SPREADSHEET] + CATEGORY_EXTENSIONS[PRESENTATION])}, "{category}/{yyyy}/{name}"),
    ("归档 PDF", 35, {"exts": list(CATEGORY_EXTENSIONS[PDF])}, "{category}/{yyyy}/{name}"),
    ("归档音视频", 40, {"exts": list(CATEGORY_EXTENSIONS[VIDEO] + CATEGORY_EXTENSIONS[AUDIO])}, "{category}/{name}"),
    ("归档压缩包", 50, {"exts": list(CATEGORY_EXTENSIONS[ARCHIVE])}, "{category}/{yyyy}/{name}"),
    ("归档代码与配置", 60, {"exts": list(CATEGORY_EXTENSIONS[CODE])}, "{category}/{ext}/{name}"),
    ("其余文件", 900, {}, "{category}/{yyyy}/{name}"),
)


def default_rules() -> list[Rule]:
    """Ready-made starter rules; the catch-all runs last because priority 900."""
    return [
        Rule(
            id=None,
            name=name,
            priority=priority,
            enabled=True,
            match=match_from_dict(payload),
            target_template=template,
        )
        for name, priority, payload, template in DEFAULT_RULE_TEMPLATES
    ]


__all__ = [
    "FileLike",
    "Rule",
    "RuleMatch",
    "category_for",
    "default_rules",
    "match_from_dict",
    "match_from_json",
    "match_to_dict",
    "normalize_extension",
    "render_target",
    "rule_from_row",
]
