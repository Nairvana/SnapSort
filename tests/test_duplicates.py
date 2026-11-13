from __future__ import annotations

import hashlib
import os
import threading
from itertools import count

import pytest

from core.duplicates import (
    KEEP_POLICIES,
    DuplicateReport,
    absolute_path,
    detect,
    entries_to_remove,
)
from core.hasher import HashCancelled, quick_hash, sha256_file
from data.models import CandidateFile
from common.errors import SnapSortError

_ids = count(1)


def make_file(root, rel_path: str, content: bytes, *, mtime: int | None = None) -> CandidateFile:
    path = absolute_path(root, rel_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    if mtime is not None:
        os.utime(path, ns=(mtime, mtime))
    info = path.stat()
    return CandidateFile(
        file_id=next(_ids),
        rel_path=rel_path,
        size=info.st_size,
        mtime_ns=info.st_mtime_ns,
    )


@pytest.fixture
def root(tmp_path):
    base = tmp_path / "ws"
    base.mkdir()
    return base


# --------------------------------------------------------------------------- hasher


def test_quick_hash_is_stable_for_identical_content(root) -> None:
    first = make_file(root, "a.bin", b"snapsort" * 10)
    second = make_file(root, "b.bin", b"snapsort" * 10)
    assert quick_hash(absolute_path(root, first.rel_path)) == quick_hash(
        absolute_path(root, second.rel_path)
    )


def test_quick_hash_reads_the_tail_for_big_files(root) -> None:
    block = b"x" * (64 * 1024)
    head = make_file(root, "head.bin", block + b"y" * (200 * 1024 - len(block)))
    tail_diff = make_file(root, "tail.bin", block + b"z" * (200 * 1024 - len(block)))
    assert quick_hash(absolute_path(root, head.rel_path)) != quick_hash(
        absolute_path(root, tail_diff.rel_path)
    )


def test_quick_hash_covers_the_middle_band(root) -> None:
    size = 100 * 1024
    left = make_file(root, "left.bin", b"a" * size)
    right = make_file(root, "right.bin", b"a" * 70 * 1024 + b"b" * (size - 70 * 1024))
    assert quick_hash(absolute_path(root, left.rel_path)) != quick_hash(
        absolute_path(root, right.rel_path)
    )


def test_sha256_file_matches_hashlib(root) -> None:
    payload = os.urandom(3 * 1024 * 1024 + 17)
    entry = make_file(root, "rand.bin", payload)
    digest = sha256_file(absolute_path(root, entry.rel_path))
    assert digest == hashlib.sha256(payload).hexdigest()


def test_sha256_file_reports_progress(root) -> None:
    entry = make_file(root, "prog.bin", b"a" * (2 * 1024 * 1024))
    seen: list[tuple[int, int]] = []
    sha256_file(
        absolute_path(root, entry.rel_path),
        on_progress=lambda name, done, total: seen.append((done, total)),
    )
    assert seen[-1] == (entry.size, entry.size)


def test_sha256_file_raises_when_cancelled(root) -> None:
    entry = make_file(root, "cancel.bin", b"a" * (3 * 1024 * 1024))
    event = threading.Event()
    event.set()
    with pytest.raises(HashCancelled):
        sha256_file(absolute_path(root, entry.rel_path), cancel_event=event)


# -------------------------------------------------------------------------- detect


def test_identical_files_form_one_group(root) -> None:
    payload = b"same content here"
    entries = [make_file(root, f"d{i}/copy.txt", payload) for i in range(3)]
    report = detect(root, entries)
    assert len(report.groups) == 1
    group = report.groups[0]
    assert len(group.entries) == 3
    assert group.sha256 == hashlib.sha256(payload).hexdigest()
    assert group.reclaimable == group.size * 2
    assert report.reclaimable_bytes == group.reclaimable


def test_same_size_different_content_is_not_a_group(root) -> None:
    left = make_file(root, "left.txt", b"a" * 500)
    right = make_file(root, "right.txt", b"b" * 500)
    report = detect(root, [left, right])
    assert report.groups == ()
    assert report.reclaimable_bytes == 0


def test_zero_byte_files_are_ignored(root) -> None:
    empty = [make_file(root, f"e{i}.txt", b"") for i in range(3)]
    assert detect(root, empty).groups == ()


def test_only_one_entry_per_group_is_marked_keep(root) -> None:
    payload = b"dup"
    entries = [make_file(root, f"f{i}.bin", payload) for i in range(4)]
    report = detect(root, entries)
    kept = [entry for entry in report.groups[0].entries if entry.keep]
    assert len(kept) == 1
    assert len(entries_to_remove(report)) == 3


def test_keep_policy_earliest_prefers_the_oldest_mtime(root) -> None:
    payload = b"oldest wins"
    old = make_file(root, "deep/dir/old.txt", payload, mtime=1_000_000_000)
    new = make_file(root, "new.txt", payload, mtime=9_000_000_000)
    report = detect(root, [old, new], keep_policy="earliest")
    assert report.groups[0].entries[0].file_id == old.file_id

    shallow = detect(root, [old, new], keep_policy="shallowest")
    assert shallow.groups[0].entries[0].file_id == new.file_id


def test_unknown_keep_policy_is_rejected(root) -> None:
    entries = [make_file(root, "u.txt", b"u")]
    with pytest.raises(SnapSortError):
        detect(root, entries, keep_policy="random")


def test_cached_hashes_skip_rehashing(root) -> None:
    payload = b"already measured"
    digest = hashlib.sha256(payload).hexdigest()
    entries = [make_file(root, f"c{i}.bin", payload) for i in range(3)]
    cached = [
        CandidateFile(
            file_id=entry.file_id,
            rel_path=entry.rel_path,
            size=entry.size,
            mtime_ns=entry.mtime_ns,
            quick_hash=quick_hash(absolute_path(root, entry.rel_path), entry.size),
            sha256=digest,
        )
        for entry in entries
    ]
    report = detect(root, cached)
    assert report.hashed == 0
    assert report.updates == ()
    assert len(report.groups) == 1


def test_updates_can_be_replayed_as_cache(root) -> None:
    payload = b"reusable"
    entries = [make_file(root, f"r{i}.bin", payload) for i in range(3)]
    first = detect(root, entries)
    assert first.hashed > 0

    quick = {update.file_id: update.quick_hash for update in first.updates}
    sha = {update.file_id: update.sha256 for update in first.updates}
    replayed = [
        CandidateFile(
            file_id=entry.file_id,
            rel_path=entry.rel_path,
            size=entry.size,
            mtime_ns=entry.mtime_ns,
            quick_hash=quick.get(entry.file_id),
            sha256=sha.get(entry.file_id),
        )
        for entry in entries
    ]
    second = detect(root, replayed)
    assert second.hashed == 0
    assert second.reclaimable_bytes == first.reclaimable_bytes


def test_unreadable_file_warns_instead_of_grouping(root) -> None:
    payload = b"present"
    keep = make_file(root, "keep.txt", payload)
    ghost = make_file(root, "gone.txt", payload)
    absolute_path(root, ghost.rel_path).unlink()

    report = detect(root, [keep, ghost])
    assert report.groups == ()
    assert any("gone.txt" in warning for warning in report.warnings)


def test_cancelled_run_is_flagged(root) -> None:
    entries = [make_file(root, f"x{i}.bin", b"payload" * 40) for i in range(6)]
    seen = count(0)

    def should_cancel() -> bool:
        return next(seen) > 3

    report = detect(root, entries, should_cancel=should_cancel)
    assert report.cancelled is True
    assert report.hashed < len(entries) * 2


def test_groups_are_ordered_by_reclaimable_space(root) -> None:
    small = [make_file(root, f"s{i}.bin", b"a" * 100) for i in range(2)]
    big = [make_file(root, f"b{i}.bin", b"z" * 900) for i in range(2)]
    report = detect(root, small + big)
    assert [group.size for group in report.groups] == [900, 100]
    assert report.duplicate_files == 4
    assert report.candidates == 4


def test_progress_callback_reports_both_phases(root) -> None:
    entries = [make_file(root, f"p{i}.bin", b"watch me") for i in range(3)]
    phases: list[str] = []
    detect(root, entries, on_progress=lambda progress: phases.append(progress.phase))
    assert "quick" in phases
    assert "sha256" in phases


def test_keep_policy_labels_are_human_readable() -> None:
    assert set(KEEP_POLICIES) == {"earliest", "shallowest"}


def test_report_properties_on_empty_result(root) -> None:
    report: DuplicateReport = detect(root, [])
    assert report.groups == ()
    assert report.duplicate_files == 0
    assert report.redundant_files == 0
    assert report.reclaimable_bytes == 0
    assert report.cancelled is False
