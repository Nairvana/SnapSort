from __future__ import annotations

import pytest

from core.scanner import ScanRules, ScanStats, iter_files


@pytest.fixture
def tree(tmp_path):
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "readme.md").write_text("a", encoding="utf-8")
    sub = docs / "sub"
    sub.mkdir()
    (sub / "note.txt").write_text("bb", encoding="utf-8")
    (tmp_path / "photo.png").write_bytes(b"12345")
    (tmp_path / "junk.tmp").write_text("t", encoding="utf-8")

    git_dir = tmp_path / ".git"
    git_dir.mkdir()
    (git_dir / "config").write_text("x", encoding="utf-8")
    modules = tmp_path / "node_modules"
    modules.mkdir()
    (modules / "index.js").write_text("x", encoding="utf-8")
    return tmp_path


def test_collects_relative_paths_with_forward_slashes(tree) -> None:
    paths = sorted(record.rel_path for record in iter_files(tree))
    assert paths == [
        "docs/readme.md",
        "docs/sub/note.txt",
        "junk.tmp",
        "photo.png",
    ]


def test_default_rules_skip_git_and_node_modules(tree) -> None:
    paths = {record.rel_path for record in iter_files(tree)}
    assert "node_modules/index.js" not in paths


def test_record_fields(tree) -> None:
    records = {record.rel_path: record for record in iter_files(tree)}
    photo = records["photo.png"]
    assert photo.name == "photo.png"
    assert photo.ext == ".png"
    assert photo.size == 5
    assert photo.mtime_ns > 0
    assert photo.is_placeholder is False

    note = records["docs/sub/note.txt"]
    assert note.ext == ".txt"


def test_custom_excluded_dirs(tree) -> None:
    rules = ScanRules(excluded_dir_names=frozenset({"docs"}))
    paths = {record.rel_path for record in iter_files(tree, rules)}
    assert not any(path.startswith("docs/") for path in paths)


def test_file_patterns(tree) -> None:
    rules = ScanRules(excluded_file_patterns=("*.tmp",))
    paths = {record.rel_path for record in iter_files(tree, rules)}
    assert "junk.tmp" not in paths
    assert "photo.png" in paths


def test_stats_counts(tree) -> None:
    stats = ScanStats()
    list(iter_files(tree, stats=stats))
    assert stats.files == 4
    assert stats.excluded_dirs >= 2
    assert stats.errors == 0


def test_missing_root_is_counted_as_error_not_exception(tmp_path) -> None:
    stats = ScanStats()
    records = list(iter_files(tmp_path / "does-not-exist", stats=stats))
    assert records == []
    assert stats.errors == 1
    assert stats.warnings


def test_cancel_before_start_yields_nothing(tmp_path) -> None:
    for index in range(10):
        (tmp_path / f"file{index}.txt").write_text("x", encoding="utf-8")
    assert list(iter_files(tmp_path, should_cancel=lambda: True)) == []


def test_cancel_during_walk(tmp_path) -> None:
    for group in range(5):
        current = tmp_path / f"group{group}"
        current.mkdir()
        for index in range(300):
            (current / f"file{index}.txt").write_text("x", encoding="utf-8")

    seen: list[object] = []

    def cancel() -> bool:
        return len(seen) >= 700

    for record in iter_files(tmp_path, should_cancel=cancel):
        seen.append(record)

    assert 700 <= len(seen) <= 1000
