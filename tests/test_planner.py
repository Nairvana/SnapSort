from __future__ import annotations

from core.planner import build_preview, unique_target
from core.rules import Dimension, Rule, RuleMatch
from data.models import IndexedFile

NS = 1_000_000_000
MTIME = 1_700_000_000 * NS


def make(
    file_id: int,
    rel: str,
    ext: str | None = None,
    size: int = 10,
    is_placeholder: bool = False,
) -> IndexedFile:
    name = rel.rsplit("/", 1)[-1]
    return IndexedFile(
        file_id=file_id,
        rel_path=rel,
        name=name,
        ext=ext if ext is not None else ("." + name.rsplit(".", 1)[-1] if "." in name else ""),
        size=size,
        mtime_ns=MTIME,
        is_placeholder=is_placeholder,
    )


def rule(name: str, priority: int, template: str, **conditions) -> Rule:
    return Rule(
        id=None,
        name=name,
        priority=priority,
        enabled=conditions.pop("enabled", True),
        match=RuleMatch(**conditions),
        target_template=template,
    )


def test_files_without_rules() -> None:
    preview = build_preview([make(1, "a.jpg")], [])
    assert preview.move_count == 0
    assert preview.unmatched == 1
    assert preview.warnings


def test_first_matching_rule_wins_by_priority() -> None:
    rules = [
        rule("low", 100, "LOW/{name}"),
        rule("high", 1, "HIGH/{name}"),
    ]
    preview = build_preview([make(1, "a.txt", ".txt")], rules)
    assert preview.items[0].dst_rel == "HIGH/a.txt"
    assert preview.items[0].rule_name == "high"


def test_disabled_rules_are_ignored() -> None:
    rules = [
        rule("off", 1, "OFF/{name}", enabled=False),
        rule("on", 5, "ON/{name}"),
    ]
    preview = build_preview([make(1, "a.txt", ".txt")], rules)
    assert preview.items[0].dst_rel == "ON/a.txt"


def test_conditions_are_respected() -> None:
    rules = [rule("jpg only", 1, "图片/{name}", exts=(".jpg",)), rule("rest", 9, "其他/{name}")]
    entries = [make(1, "a.jpg", ".jpg"), make(2, "b.txt", ".txt")]
    preview = build_preview(entries, rules)
    assert {item.dst_rel for item in preview.items} == {"图片/a.jpg", "其他/b.txt"}
    assert preview.total_files == 2


def test_same_target_names_are_suffixed() -> None:
    entries = [make(1, "report.txt", ".txt"), make(2, "sub/report.txt", ".txt")]
    preview = build_preview(entries, [rule("all", 1, "docs/{name}")])
    targets = [item.dst_rel for item in preview.items]
    assert targets == ["docs/report.txt", "docs/report (1).txt"]
    assert preview.rename_count == 1


def test_file_already_in_place_is_skipped() -> None:
    entries = [make(1, "docs/a.txt", ".txt"), make(2, "a.txt", ".txt")]
    preview = build_preview(entries, [rule("all", 1, "docs/{name}")])
    assert [item.src_rel for item in preview.items] == ["a.txt"]
    assert preview.skipped[0].reason == "已经在目标位置"


def test_case_insensitive_no_collision_is_possible() -> None:
    entries = [make(1, "A.TXT", ".txt"), make(2, "b/a.txt", ".txt")]
    preview = build_preview(entries, [rule("all", 1, "out/{name}")])
    assert [item.dst_rel for item in preview.items] == ["out/A.TXT", "out/a (1).txt"]


def test_placeholder_files_are_skipped() -> None:
    entries = [make(1, "a.txt", ".txt", is_placeholder=True)]
    preview = build_preview(entries, [rule("all", 1, "out/{name}")])
    assert preview.move_count == 0
    assert "云端占位符" in preview.skipped[0].reason


def test_target_under_existing_file_is_skipped() -> None:
    entries = [make(1, "a.txt", ".txt"), make(2, "b.pdf", ".pdf")]
    rules = [rule("pdf into file", 1, "a.txt/{name}", exts=(".pdf",))]
    preview = build_preview(entries, rules)
    assert preview.move_count == 0
    conflict = next(item for item in preview.skipped if item.src_rel == "b.pdf")
    assert "冲突" in conflict.reason


def test_invalid_template_is_reported_not_raised() -> None:
    preview = build_preview([make(1, "a.txt", ".txt")], [rule("bad", 1, "{nope}/{name}")])
    assert preview.move_count == 0
    assert any("不支持的占位符" in warning for warning in preview.warnings)


def test_affected_bytes_and_totals() -> None:
    entries = [make(1, "a.txt", ".txt", size=100), make(2, "b.txt", ".txt", size=50)]
    preview = build_preview(entries, [rule("all", 1, "out/{name}")])
    assert preview.affected_bytes == 150
    assert preview.total_files == 2


def test_unique_target_returns_candidate_when_free() -> None:
    assert unique_target("docs/a.txt", {"docs/b.txt"}) == "docs/a.txt"
    assert unique_target("docs/a.txt", {"docs/a.txt"}) == "docs/a (1).txt"
    assert unique_target("a.txt", {"a.txt", "a (1).txt"}) == "a (2).txt"


def test_unique_target_only_splits_the_last_extension() -> None:
    resolved = unique_target("deep/path/archive.tar.gz", {"deep/path/archive.tar.gz"})
    assert resolved == "deep/path/archive.tar (1).gz"
    assert unique_target("deep/path/.env", {"deep/path/.env"}) == "deep/path/.env (1)"


def test_dimension_rule_generates_nested_targets() -> None:
    dimensions = (
        Dimension("时间", "time.calendar", {"grain": "month"}),
        Dimension("类型", "type.category"),
        Dimension("父目录", "path.parent"),
    )
    rules = [
        Rule(
            None,
            "分类",
            1,
            True,
            RuleMatch(),
            "{时间}/{类型}/{父目录}/{name}",
            dimensions,
        )
    ]
    entries = [
        make(1, "Projects/Alpha/photo.jpg", ".jpg"),
        make(2, "Projects/Alpha/notes.txt", ".txt"),
    ]
    preview = build_preview(entries, rules, now=MTIME // NS)
    assert {item.dst_rel for item in preview.items} == {
        "2023/11/图片/Alpha/photo.jpg",
        "2023/11/文档/Alpha/notes.txt",
    }


def test_relative_time_dimension_uses_frozen_preview_time() -> None:
    rules = [
        Rule(
            None,
            "时间",
            1,
            True,
            RuleMatch(),
            "{时间}/{name}",
            (Dimension("时间", "time.relative"),),
        )
    ]
    entries = [make(1, "photo.jpg", ".jpg")]
    moment = MTIME // NS + 10 * 86400
    preview = build_preview(entries, rules, now=moment)
    assert preview.now == moment
    assert preview.items[0].dst_rel == "最近30天/photo.jpg"
