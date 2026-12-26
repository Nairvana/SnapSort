"""Rule model: how a file is matched and where a matched file should end up."""

from __future__ import annotations

import fnmatch
import json
import re
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol

from common.errors import RuleValidationError
from common.naming import split_leaf
from common.winpath import sanitize_segment

_TOKEN_RE = re.compile(r"\{([^\W\d]\w*)\}", re.UNICODE)
_TOKEN_VALID_RE = re.compile(r"[^\W\d]\w*\Z", re.UNICODE)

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


TIME_DIMENSION_KEY = "时间"
TYPE_DIMENSION_KEY = "类型"
PARENT_DIMENSION_KEY = "父目录"

CALENDAR_GRAINS = ("year", "quarter", "month")
RELATIVE_BUCKETS = ("最近7天", "最近30天", "今年", "更早")

DIMENSION_LABELS = {
    "time.calendar": "日历分组",
    "time.relative": "相对分组",
    "type.category": "内置类型",
    "type.mapping": "自定义类型映射",
    "path.parent": "父目录名",
}

DIMENSION_DESCRIPTIONS = {
    "time.calendar": "按修改时间输出年、季度或月份目录",
    "time.relative": "按距今时间输出最近7天、最近30天、今年或更早",
    "type.category": "按扩展名归入图片、文档、视频等内置类别",
    "type.mapping": "用自定义标签映射扩展名",
    "path.parent": "使用文件当前所在目录的名称",
}

_GRAIN_LABELS = {"year": "年", "quarter": "季度", "month": "月"}


def normalize_type_mapping(params: dict[str, Any]) -> tuple[tuple[tuple[str, tuple[str, ...]], ...], str]:
    raw = params.get("mapping")
    if not isinstance(raw, (list, tuple)) or not raw:
        raise RuleValidationError("自定义类型映射不能为空")
    rows: list[tuple[str, tuple[str, ...]]] = []
    labels: set[str] = set()
    for item in raw:
        if not isinstance(item, dict):
            raise RuleValidationError("类型映射的每一项需要包含标签和扩展名")
        label = str(item.get("label") or "").strip()
        if not label:
            raise RuleValidationError("类型映射的标签不能为空")
        if label in labels:
            raise RuleValidationError(f"类型映射标签重复: {label}")
        labels.add(label)
        raw_exts = item.get("exts") or []
        if isinstance(raw_exts, str):
            raw_exts = re.split(r"[,，、;\n]", raw_exts)
        if not isinstance(raw_exts, (list, tuple)):
            raise RuleValidationError(f"类型映射「{label}」的扩展名需要是列表")
        exts = tuple(
            extension
            for extension in (normalize_extension(part) for part in raw_exts)
            if extension
        )
        if not exts:
            raise RuleValidationError(f"类型映射「{label}」没有有效扩展名")
        rows.append((label, exts))
    fallback = str(params.get("fallback") or "其他").strip() or "其他"
    return tuple(rows), fallback


@dataclass(frozen=True)
class Dimension:
    """A named value computed from one file and referenced as ``{key}``."""

    key: str
    fn: str
    params: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        params = dict(self.params or {})
        if self.fn == "time.calendar":
            params.setdefault("grain", "year")
        elif self.fn == "type.mapping":
            unknown = set(params) - {"mapping", "fallback"}
            if unknown:
                raise RuleValidationError(
                    f"类型映射包含未知参数: {', '.join(sorted(unknown))}"
                )
            rows, fallback = normalize_type_mapping(params)
            params = {"mapping": rows, "fallback": fallback}
        elif self.fn == "path.parent":
            params.setdefault("fallback", "根目录")
        object.__setattr__(self, "params", params)
        validate_dimension(self)

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "Dimension":
        if not isinstance(payload, dict):
            raise RuleValidationError("分类维度需要是 JSON 对象")
        unknown = set(payload) - {"key", "fn", "params"}
        if unknown:
            raise RuleValidationError(f"未知的分类维度字段: {', '.join(sorted(unknown))}")
        params = payload.get("params") or {}
        if not isinstance(params, dict):
            raise RuleValidationError("分类维度参数需要是 JSON 对象")
        return cls(
            key=str(payload.get("key") or "").strip(),
            fn=str(payload.get("fn") or "").strip(),
            params=params,
        )

    def to_dict(self) -> dict[str, Any]:
        if self.fn == "type.mapping":
            mapping, fallback = self.params["mapping"], self.params["fallback"]
            params = {
                "mapping": [
                    {"label": label, "exts": list(exts)} for label, exts in mapping
                ],
                "fallback": fallback,
            }
        else:
            params = dict(self.params)
        return {"key": self.key, "fn": self.fn, "params": params}

    def describe(self) -> str:
        label = DIMENSION_LABELS.get(self.fn, self.fn)
        if self.fn == "time.calendar":
            label += f"（{_GRAIN_LABELS.get(self.params['grain'], self.params['grain'])}）"
        elif self.fn == "type.mapping":
            label += f"（{len(self.params['mapping'])} 组）"
        return f"{self.key}：{label}"


def validate_dimension(dimension: Dimension) -> None:
    if not dimension.key or not _TOKEN_VALID_RE.fullmatch(dimension.key):
        raise RuleValidationError(f"分类维度名称不合法: {dimension.key!r}")
    if dimension.key.lower() in KNOWN_TOKENS:
        raise RuleValidationError(f"分类维度名称与内置占位符冲突: {dimension.key}")
    if dimension.fn not in DIMENSION_LABELS:
        raise RuleValidationError(f"未知的分类维度函数: {dimension.fn}")
    params = dimension.params
    if dimension.fn == "time.calendar":
        unknown = set(params) - {"grain"}
        if unknown:
            raise RuleValidationError(f"时间分组包含未知参数: {', '.join(sorted(unknown))}")
        if params.get("grain") not in CALENDAR_GRAINS:
            raise RuleValidationError(f"未知的时间分组粒度: {params.get('grain')}")
    elif dimension.fn in ("time.relative", "type.category"):
        if params:
            raise RuleValidationError(f"{DIMENSION_LABELS[dimension.fn]}不接受参数")
    elif dimension.fn == "type.mapping":
        unknown = set(params) - {"mapping", "fallback"}
        if unknown:
            raise RuleValidationError(f"类型映射包含未知参数: {', '.join(sorted(unknown))}")
        if not params.get("fallback"):
            raise RuleValidationError("类型映射的默认标签不能为空")
    elif dimension.fn == "path.parent":
        unknown = set(params) - {"fallback"}
        if unknown:
            raise RuleValidationError(f"父目录维度包含未知参数: {', '.join(sorted(unknown))}")
        if not str(params.get("fallback") or "").strip():
            raise RuleValidationError("父目录维度的根目录标签不能为空")


def validate_dimensions(dimensions: tuple[Dimension, ...]) -> None:
    seen: set[str] = set()
    for dimension in dimensions:
        if dimension.key in seen:
            raise RuleValidationError(f"分类维度名称重复: {dimension.key}")
        seen.add(dimension.key)
        validate_dimension(dimension)


def _calendar_value(mtime_seconds: float, grain: str) -> str:
    stamp = datetime.fromtimestamp(mtime_seconds)
    if grain == "quarter":
        return f"{stamp.year:04d}/Q{(stamp.month - 1) // 3 + 1}"
    if grain == "month":
        return f"{stamp.year:04d}/{stamp.month:02d}"
    return f"{stamp.year:04d}"


def _relative_value(mtime_seconds: float, now: float) -> str:
    age = now - mtime_seconds
    if age < 7 * 86400:
        return "最近7天"
    if age < 30 * 86400:
        return "最近30天"
    year_start = datetime.fromtimestamp(now).replace(
        month=1, day=1, hour=0, minute=0, second=0, microsecond=0
    ).timestamp()
    if mtime_seconds >= year_start:
        return "今年"
    return "更早"


def _single_segment(value: object, *, fallback: str) -> str:
    text = str(value).replace("\\", "/").replace("/", "_")
    return sanitize_segment(text, fallback=fallback)


def _mapping_value(entry: FileLike, dimension: Dimension) -> str:
    mapping, fallback = dimension.params["mapping"], dimension.params["fallback"]
    ext = entry.ext.lower()
    for label, exts in mapping:
        if ext in exts:
            return _single_segment(label, fallback=OTHER)
    return _single_segment(fallback, fallback=OTHER)


def _parent_value(entry: FileLike, dimension: Dimension) -> str:
    path = entry.rel_path.replace("\\", "/").strip("/")
    parent = path.rsplit("/", 1)[0] if "/" in path else ""
    name = parent.rsplit("/", 1)[-1] if parent else ""
    return _single_segment(name or dimension.params["fallback"], fallback="根目录")


def compute_dimensions(
    entry: FileLike,
    dimensions: tuple[Dimension, ...],
    *,
    now: float | None = None,
) -> dict[str, str]:
    moment = time.time() if now is None else float(now)
    mtime = entry.mtime_ns / 1_000_000_000
    values: dict[str, str] = {}
    for dimension in dimensions:
        if dimension.fn == "time.calendar":
            value = _calendar_value(mtime, dimension.params["grain"])
        elif dimension.fn == "time.relative":
            value = _relative_value(mtime, moment)
        elif dimension.fn == "type.category":
            value = category_for(entry.ext.lower())
        elif dimension.fn == "type.mapping":
            value = _mapping_value(entry, dimension)
        elif dimension.fn == "path.parent":
            value = _parent_value(entry, dimension)
        else:  # guarded by validate_dimension; keeps failures visible
            raise RuleValidationError(f"未知的分类维度函数: {dimension.fn}")
        values[dimension.key] = value
    return values


@dataclass(frozen=True)
class Rule:
    id: int | None
    name: str
    priority: int
    enabled: bool
    match: RuleMatch
    target_template: str
    dimensions: tuple[Dimension, ...] = ()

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

    def target_for(self, entry: FileLike, *, now: float | None = None) -> str:
        values = compute_dimensions(entry, self.dimensions, now=now) if self.dimensions else None
        return render_target(self.target_template, entry, values=values)

    def describe(self) -> str:
        parts: list[str] = []
        if self.dimensions:
            parts.append("分类 " + "；".join(item.describe() for item in self.dimensions))
        scope = self.match.describe()
        if scope != "所有文件":
            parts.append("范围 " + scope)
        return "；".join(parts) if parts else "所有文件"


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


def validate_template(template: str, extra_keys: tuple[str, ...] | set[str] = ()) -> None:
    if not str(template or "").strip():
        raise RuleValidationError("目标模板不能为空")
    allowed = set(extra_keys)
    unknown = {
        token
        for token in _TOKEN_RE.findall(template)
        if token.lower() not in KNOWN_TOKENS and token not in allowed
    }
    if unknown:
        raise RuleValidationError(f"不支持的占位符: {', '.join(sorted(unknown))}")


def rule_from_row(row: Any) -> Rule:
    payload = _json_payload(row["match_json"])
    dimensions: tuple[Dimension, ...] = ()
    if "version" in payload:
        if payload.get("version") != 2:
            raise RuleValidationError(f"不支持的规则版本: {payload.get('version')}")
        unknown = set(payload) - {"version", "scope", "dimensions"}
        if unknown:
            raise RuleValidationError(f"未知的规则字段: {', '.join(sorted(unknown))}")
        scope = match_from_dict(payload.get("scope"))
        raw_dimensions = payload.get("dimensions") or []
        if not isinstance(raw_dimensions, list):
            raise RuleValidationError("分类维度需要是列表")
        dimensions = tuple(Dimension.from_dict(item) for item in raw_dimensions)
        validate_dimensions(dimensions)
    else:
        scope = match_from_dict(payload)

    return Rule(
        id=int(row["id"]),
        name=str(row["name"]),
        priority=int(row["priority"]),
        enabled=bool(row["enabled"]),
        match=scope,
        target_template=str(row["target_template"]),
        dimensions=dimensions,
    )


def rule_to_json(rule: Rule) -> str:
    if not rule.dimensions:
        payload: dict[str, Any] = match_to_dict(rule.match)
    else:
        validate_dimensions(rule.dimensions)
        payload = {
            "version": 2,
            "scope": match_to_dict(rule.match),
            "dimensions": [dimension.to_dict() for dimension in rule.dimensions],
        }
    return json.dumps(payload, ensure_ascii=False, sort_keys=True)


def _json_payload(text: str | None) -> dict[str, Any]:
    if not text:
        return {}
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        raise RuleValidationError(f"规则条件不是合法 JSON: {exc}") from exc
    if not isinstance(payload, dict):
        raise RuleValidationError("规则条件需要是 JSON 对象")
    return payload


def render_target(
    template: str,
    entry: FileLike,
    *,
    values: dict[str, str] | None = None,
) -> str:
    """Expand {tokens} into a workspace-relative posix path.

    Unknown tokens are rejected so a typo in a rule cannot silently produce a folder
    named after the mistake.
    """
    extra = values or {}
    validate_template(template, extra)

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

    def substitute(match: re.Match[str]) -> str:
        token = match.group(1)
        return str(extra[token]) if token in extra else str(replacements[token.lower()])

    expanded = _TOKEN_RE.sub(substitute, template)
    parts = [
        sanitize_segment(part, fallback=OTHER)
        for part in expanded.replace("\\", "/").split("/")
    ]
    parts = [part for part in parts if part not in (".", "..", "")]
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
    "CALENDAR_GRAINS",
    "DIMENSION_DESCRIPTIONS",
    "DIMENSION_LABELS",
    "Dimension",
    "FileLike",
    "PARENT_DIMENSION_KEY",
    "RELATIVE_BUCKETS",
    "Rule",
    "RuleMatch",
    "TIME_DIMENSION_KEY",
    "TYPE_DIMENSION_KEY",
    "category_for",
    "compute_dimensions",
    "default_rules",
    "match_from_dict",
    "match_from_json",
    "match_to_dict",
    "normalize_extension",
    "normalize_type_mapping",
    "render_target",
    "rule_from_row",
    "rule_to_json",
    "validate_dimension",
    "validate_dimensions",
    "validate_template",
]
