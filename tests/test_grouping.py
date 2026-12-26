from __future__ import annotations

import pytest

from core.grouping import (
    build_group_preview,
    folder_name_for_prefix,
    manual_group,
    suggest_groups,
)
from data.models import IndexedFile

NS = 1_000_000_000
MTIME = 1_700_000_000 * NS


def make(
    file_id: int,
    rel: str,
    size: int = 10,
    is_placeholder: bool = False,
) -> IndexedFile:
    name = rel.rsplit("/", 1)[-1]
    return IndexedFile(
        file_id=file_id,
        rel_path=rel,
        name=name,
        ext="." + name.rsplit(".", 1)[-1] if "." in name else "",
        size=size,
        mtime_ns=MTIME,
        is_placeholder=is_placeholder,
    )


def test_manual_group_stays_in_one_directory() -> None:
    entries = [
        make(1, "IMG_001.jpg"),
        make(2, "IMG_002.jpg"),
        make(3, "IMG_003_raw.jpg"),
        make(4, "notes.txt"),
        make(5, "sub/IMG_004.jpg"),
        make(6, "IMG_005.jpg", is_placeholder=True),
    ]
    group = manual_group(entries, "", "img_")

    assert group is not None
    assert group.prefix == "img_"
    assert group.folder_name == "img_"
    assert [entry.file_id for entry in group.files] == [1, 2, 3]
    assert group.target_dir == "img_"


def test_manual_group_reports_existing_folder() -> None:
    entries = [make(1, "Alpha_one.txt"), make(2, "Alpha_two.txt"), make(3, "Alpha/old.txt")]
    group = manual_group(entries, "", "Alpha")
    assert group is not None
    assert group.existing_folder is True


def test_manual_group_rejects_empty_prefix_and_traversal() -> None:
    with pytest.raises(ValueError):
        manual_group([make(1, "a.txt")], "", "   ")
    with pytest.raises(ValueError):
        manual_group([make(1, "a.txt")], "", "../a")
    with pytest.raises(ValueError):
        manual_group([make(1, "a.txt")], "../outside", "a")


def test_folder_name_is_windows_safe() -> None:
    assert folder_name_for_prefix(" IMG_ ") == "IMG_"
    assert folder_name_for_prefix("???") == "___"
    assert folder_name_for_prefix("...") == "分组"


def test_auto_suggestions_merge_versions_and_skip_overlap() -> None:
    entries = [
        make(1, "Alpha_v1_design.psd"),
        make(2, "Alpha_v1_preview.png"),
        make(3, "Alpha_v2_final.psd"),
        make(4, "Alpha_notes.txt"),
        make(5, "Beta_report.docx"),
        make(6, "Beta_report_draft.docx"),
        make(7, "IMG_001.jpg"),
        make(8, "IMG_002.jpg"),
        make(9, "random.txt"),
        make(10, "2024-01-01.txt"),
        make(11, "2024-01-02.txt"),
    ]
    groups = suggest_groups(entries, min_files=2)

    assert [(group.prefix, group.count) for group in groups] == [
        ("Alpha", 4),
        ("Beta_report", 2),
    ]
    used = [entry.file_id for group in groups for entry in group.files]
    assert len(used) == len(set(used))


def test_auto_suggestions_respect_minimum_count() -> None:
    entries = [
        make(1, "Alpha_one.txt"),
        make(2, "Alpha_two.txt"),
        make(3, "Beta_one.txt"),
        make(4, "Beta_two.txt"),
    ]
    assert [group.prefix for group in suggest_groups(entries, min_files=3)] == []
    assert [(group.prefix, group.count) for group in suggest_groups(entries, min_files=2)] == [
        ("Alpha", 2),
        ("Beta", 2),
    ]


def test_auto_suggestions_scope_and_recursion() -> None:
    entries = [
        make(1, "Alpha_one.txt"),
        make(2, "Alpha_two.txt"),
        make(3, "sub/Alpha_three.txt"),
        make(4, "sub/Alpha_four.txt"),
    ]
    root_only = suggest_groups(entries, min_files=2)
    recursive = suggest_groups(entries, recursive=True, min_files=2)
    scoped = suggest_groups(entries, directory="sub", min_files=2)

    assert [group.directory for group in root_only] == [""]
    assert [(group.directory, group.count) for group in recursive] == [
        ("", 2),
        ("sub", 2),
    ]
    assert [(group.directory, group.count) for group in scoped] == [("sub", 2)]


def test_auto_suggestions_skip_generic_prefixes_and_placeholders() -> None:
    entries = [
        make(1, "IMG_001.jpg"),
        make(2, "IMG_002.jpg"),
        make(3, "Screenshot_1.png"),
        make(4, "Screenshot_2.png"),
        make(5, "notes_1.txt", is_placeholder=True),
        make(6, "notes_2.txt", is_placeholder=True),
    ]
    assert suggest_groups(entries, min_files=2) == []


def test_auto_suggestion_limit() -> None:
    entries = []
    for index in range(12):
        entries.append(make(index * 2 + 1, f"Group{index}_one.txt"))
        entries.append(make(index * 2 + 2, f"Group{index}_two.txt"))
    groups = suggest_groups(entries, min_files=2, max_suggestions=5)
    assert len(groups) == 5


def test_preview_moves_into_prefix_folder() -> None:
    entries = [
        make(1, "Alpha_one.txt"),
        make(2, "Alpha_two.txt"),
        make(3, "Alpha/old.txt"),
        make(4, "other.txt"),
    ]
    group = manual_group(entries, "", "Alpha")
    preview = build_group_preview([group], entries)

    assert preview.total_files == 4
    assert [item.dst_rel for item in preview.items] == [
        "Alpha/Alpha_one.txt",
        "Alpha/Alpha_two.txt",
    ]
    assert [item.rule_name for item in preview.items] == ["手动前缀分组", "手动前缀分组"]
    assert preview.skipped == []


def test_preview_avoids_existing_files_and_folder_names() -> None:
    entries = [
        make(1, "Alpha.txt"),
        make(2, "Alpha_one.txt"),
        make(3, "Alpha"),
        make(4, "Alpha_one.txt/child.txt"),
    ]
    group = manual_group(entries, "", "Alpha")
    preview = build_group_preview([group], entries)

    assert [item.dst_rel for item in preview.items] == [
        "Alpha (2)/Alpha",
        "Alpha (2)/Alpha.txt",
        "Alpha (2)/Alpha_one.txt",
    ]


def test_preview_suffixes_file_inside_existing_folder() -> None:
    entries = [
        make(1, "Alpha_one.txt"),
        make(2, "Alpha/Alpha_one.txt"),
    ]
    group = manual_group(entries, "", "Alpha")
    preview = build_group_preview([group], entries)

    assert [item.dst_rel for item in preview.items] == ["Alpha/Alpha_one (1).txt"]
    assert preview.rename_count == 1
    assert preview.items[0].renamed is True


def test_preview_keeps_placeholders_out_of_groups() -> None:
    entries = [
        make(1, "Alpha_one.txt"),
        make(2, "Alpha_two.txt", is_placeholder=True),
    ]
    group = manual_group(entries, "", "Alpha")
    preview = build_group_preview([group], entries)

    assert [item.src_rel for item in preview.items] == ["Alpha_one.txt"]
    assert preview.skipped == []