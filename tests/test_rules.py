from __future__ import annotations

from datetime import datetime

import pytest

from common.errors import RuleValidationError
from common.winpath import sanitize_segment
from core.rules import (
    TIME_DIMENSION_KEY,
    TYPE_DIMENSION_KEY,
    Dimension,
    Rule,
    RuleMatch,
    category_for,
    compute_dimensions,
    default_rules,
    match_from_dict,
    match_from_json,
    match_to_dict,
    normalize_extension,
    render_target,
    rule_from_row,
    rule_to_json,
    validate_dimensions,
    validate_template,
)
from data.models import IndexedFile

NS = 1_000_000_000
OLD = 1_600_000_000
NOW = datetime(2026, 11, 18, 12, 0, 0).timestamp()


def entry(rel="照片 A.JPG", ext=".jpg", size=1000, mtime=OLD, name=None) -> IndexedFile:
    return IndexedFile(
        file_id=1,
        rel_path=rel,
        name=name if name is not None else rel.rsplit("/", 1)[-1],
        ext=ext,
        size=size,
        mtime_ns=mtime * NS,
    )


def test_normalize_extension() -> None:
    assert normalize_extension(" JPG ") == ".jpg"
    assert normalize_extension(".jpg") == ".jpg"
    assert normalize_extension("tar.gz") == ".tar.gz"
    assert normalize_extension("") == ""
    assert normalize_extension(".") == ""


def test_category_for() -> None:
    assert category_for(".png") == "图片"
    assert category_for(".docx") == "文档"
    assert category_for(".unknown") == "其他"


def test_sanitize_segment_covers_windows_rules() -> None:
    assert sanitize_segment('a<b>:c"|d?e*f') == "a_b__c__d_e_f"
    assert sanitize_segment("con") == "_con"
    assert sanitize_segment("LPT1.txt") == "_LPT1.txt"
    assert sanitize_segment("name.") == "name"
    assert sanitize_segment("   ") == "其他"
    assert sanitize_segment(".gitignore") == ".gitignore"
    long_name = sanitize_segment("x" * 400)
    assert len(long_name) <= 120


@pytest.mark.parametrize(
    "template, expected",
    [
        ("{category}/{name}", "图片/照片 A.JPG"),
        ("{ext}/{stem}{extdot}", "jpg/照片 A.JPG"),
        ("archive/{yyyy}-{mm}/{name}", "archive/2020-09/照片 A.JPG"),
        ("raw/{date}", "raw/20200913"),
    ],
)
def test_render_target(template: str, expected: str) -> None:
    assert render_target(template, entry()) == expected


def test_render_target_rejects_bad_templates() -> None:
    with pytest.raises(RuleValidationError):
        render_target("{unknown}/{name}", entry())
    with pytest.raises(RuleValidationError):
        render_target("   ", entry())


def test_render_target_sanitizes_directories() -> None:
    weird = entry(rel="a/b.txt", ext=".txt", name="b.txt")
    assert render_target("{category}/<>|x/{name}", weird) == "文档/___x/b.txt"


def test_match_round_trip_and_unknown_keys() -> None:
    match = RuleMatch(exts=(".jpg", ".png"), name_glob="img_*", min_size=1024, top_level_only=True)
    payload = match_to_dict(match)
    assert payload == {
        "exts": [".jpg", ".png"],
        "name_glob": "img_*",
        "min_size": 1024,
        "top_level_only": True,
    }
    assert match_from_dict(payload) == match
    assert match_from_json(match.to_json()) == match

    with pytest.raises(RuleValidationError):
        match_from_dict({"colour": "red"})
    with pytest.raises(RuleValidationError):
        match_from_json("not json")


def test_match_accepts_loose_input() -> None:
    match = match_from_dict({"exts": "JPG, .png ,", "in_dirs": ["照片"], "min_size": "2048"})
    assert match.exts == (".jpg", ".png")
    assert match.in_dirs == ("照片",)
    assert match.min_size == 2048
    assert match.max_size is None


def test_rule_conditions() -> None:
    rule = Rule(None, "r", 10, True, RuleMatch(exts=(".jpg",)), "{category}/{name}")
    assert rule.matches(entry())
    assert not rule.matches(entry(ext=".pdf", rel="doc.pdf", name="doc.pdf"))

    rule = Rule(None, "r", 10, True, RuleMatch(name_glob="照片*"), "{category}/{name}")
    assert rule.matches(entry())
    assert not rule.matches(entry(rel="other.txt", name="other.txt"))

    rule = Rule(None, "r", 10, True, RuleMatch(path_glob="downloads/*"), "{name}")
    assert rule.matches(entry(rel="downloads/照片 A.JPG"))
    assert not rule.matches(entry())

    rule = Rule(None, "r", 10, True, RuleMatch(in_dirs=("Inbox",)), "{name}")
    assert rule.matches(entry(rel="Inbox/a.jpg"))
    assert not rule.matches(entry(rel="Other/a.jpg"))

    rule = Rule(None, "r", 10, True, RuleMatch(not_in_dirs=("Inbox",)), "{name}")
    assert not rule.matches(entry(rel="Inbox/a.jpg"))

    rule = Rule(None, "r", 10, True, RuleMatch(top_level_only=True), "{name}")
    assert rule.matches(entry())
    assert not rule.matches(entry(rel="sub/照片 A.JPG"))

    rule = Rule(None, "r", 10, True, RuleMatch(min_size=2000, max_size=5000), "{name}")
    assert not rule.matches(entry(size=1000))
    assert rule.matches(entry(size=3000))
    assert not rule.matches(entry(size=9000))

    rule = Rule(None, "r", 10, True, RuleMatch(older_than_days=30), "{name}")
    now = OLD + 40 * 86400
    assert rule.matches(entry(mtime=OLD), now=now)
    assert not rule.matches(entry(mtime=now - 86400), now=now)


def test_empty_match_accepts_everything() -> None:
    assert Rule(None, "r", 10, True, RuleMatch(), "{name}").matches(entry())


def test_disabled_rule_never_matches_through_preview_ordering() -> None:
    disabled = Rule(None, "off", 1, False, RuleMatch(), "OFF/{name}")
    assert disabled.enabled is False


def test_default_rules_are_serialisable() -> None:
    rules = default_rules()
    assert len(rules) >= 6
    for rule in rules:
        assert match_from_json(rule.match.to_json()) == rule.match
        assert rule.target_template


def test_rule_from_row() -> None:
    row = {
        "id": 7,
        "name": "图片",
        "priority": 10,
        "enabled": 1,
        "match_json": '{"exts": [".jpg"]}',
        "target_template": "{category}/{name}",
    }
    rule = rule_from_row(row)
    assert rule.id == 7
    assert rule.enabled is True
    assert rule.match.exts == (".jpg",)


def _dimension_value(dimension: Dimension, mtime: int) -> str:
    values = compute_dimensions(entry(mtime=mtime), (dimension,), now=NOW)
    return values[dimension.key]


def test_calendar_dimension_outputs_nested_paths() -> None:
    mtime = int(datetime(2026, 9, 13, 12, 0, 0).timestamp())
    assert _dimension_value(
        Dimension("时间", "time.calendar", {"grain": "year"}), mtime
    ) == "2026"
    assert _dimension_value(
        Dimension("时间", "time.calendar", {"grain": "quarter"}), mtime
    ) == "2026/Q3"
    assert _dimension_value(
        Dimension("时间", "time.calendar", {"grain": "month"}), mtime
    ) == "2026/09"

    rule = Rule(
        None,
        "按月",
        10,
        True,
        RuleMatch(),
        "{时间}/{name}",
        (Dimension("时间", "time.calendar", {"grain": "month"}),),
    )
    assert rule.target_for(entry(mtime=mtime)) == "2026/09/照片 A.JPG"


def test_relative_time_buckets_are_exclusive() -> None:
    dimension = Dimension("时间", "time.relative", {})
    assert _dimension_value(dimension, int(NOW - 3 * 86400)) == "最近7天"
    assert _dimension_value(dimension, int(NOW - 7 * 86400)) == "最近30天"
    assert _dimension_value(dimension, int(NOW - 29 * 86400)) == "最近30天"
    assert _dimension_value(dimension, int(NOW - 30 * 86400)) == "今年"
    assert _dimension_value(dimension, int(NOW - 60 * 86400)) == "今年"
    assert _dimension_value(
        dimension, int(datetime(2025, 12, 31, 12, 0, 0).timestamp())
    ) == "更早"
    assert _dimension_value(dimension, int(NOW + 86400)) == "最近7天"


def test_type_mapping_and_parent_dimensions() -> None:
    mapping = Dimension(
        "类型",
        "type.mapping",
        {
            "mapping": [
                {"label": "设计", "exts": ["psd", "AI"]},
                {"label": "设计/素材", "exts": [".sketch"]},
                {"label": "文档", "exts": ["doc"]},
            ],
            "fallback": "其他",
        },
    )
    assert _dimension_value(mapping, OLD) == "其他"
    assert compute_dimensions(
        entry(ext=".psd"), (mapping,), now=NOW
    )["类型"] == "设计"
    assert compute_dimensions(
        entry(ext=".ai"), (mapping,), now=NOW
    )["类型"] == "设计"
    assert compute_dimensions(
        entry(ext=".sketch"), (mapping,), now=NOW
    )["类型"] == "设计_素材"

    parent = Dimension("父目录", "path.parent", {})
    assert compute_dimensions(
        entry(rel="Projects/Alpha/a.txt"), (parent,), now=NOW
    )["父目录"] == "Alpha"
    assert compute_dimensions(entry(rel="a.txt"), (parent,), now=NOW)["父目录"] == "根目录"


def test_dimension_template_and_validation() -> None:
    with pytest.raises(RuleValidationError):
        validate_template("{时间}/{name}", ())
    validate_template("{时间}/{name}", ("时间",))

    with pytest.raises(RuleValidationError):
        Dimension("name", "type.category")
    with pytest.raises(RuleValidationError):
        Dimension("时间", "time.unknown")
    with pytest.raises(RuleValidationError):
        Dimension("时间", "time.calendar", {"grain": "week"})
    with pytest.raises(RuleValidationError):
        validate_dimensions(
            (
                Dimension("时间", "time.calendar", {"grain": "year"}),
                Dimension("时间", "time.relative", {}),
            )
        )


def test_v2_rule_round_trip_and_legacy_payload() -> None:
    dimensions = (
        Dimension("时间", "time.calendar", {"grain": "quarter"}),
        Dimension(
            "类型",
            "type.mapping",
            {
                "mapping": [{"label": "设计", "exts": ["psd", "ai"]}],
                "fallback": "其他",
            },
        ),
        Dimension("父目录", "path.parent", {"fallback": "未分组"}),
    )
    rule = Rule(
        3,
        "分类",
        10,
        True,
        RuleMatch(exts=(".psd",)),
        "{时间}/{类型}/{父目录}/{name}",
        dimensions,
    )
    payload = rule_to_json(rule)
    assert '"version": 2' in payload
    restored = rule_from_row(
        {
            "id": 3,
            "name": rule.name,
            "priority": rule.priority,
            "enabled": 1,
            "match_json": payload,
            "target_template": rule.target_template,
        }
    )
    assert restored == rule

    legacy = Rule(None, "旧规则", 20, True, RuleMatch(exts=(".jpg",)), "{category}/{name}")
    legacy_payload = rule_to_json(legacy)
    assert '"version"' not in legacy_payload
    assert match_from_json(legacy_payload) == legacy.match
