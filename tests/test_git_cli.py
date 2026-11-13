from __future__ import annotations

import pytest

from core.vcs.git_cli import GitRepo, probe_git
from core.vcs.rollback import RollbackStatus, rollback_file
from core.vcs.snapshot import SnapshotManager


@pytest.fixture
def work_tree(tmp_path):
    path = tmp_path / "work"
    path.mkdir()
    return path


@pytest.fixture
def repo(tmp_path, work_tree, require_git):
    return GitRepo.init(tmp_path / "repos" / "1", work_tree)


def take_snapshot(repo, message="test") -> object:
    return SnapshotManager(repo).snapshot("manual", message)


def test_probe_missing_executable() -> None:
    result = probe_git("snapsort-no-such-git-executable")
    assert not result.available
    assert result.error


def test_probe_real_git(require_git) -> None:
    assert require_git.available
    assert require_git.version is not None
    assert require_git.raw_version.startswith("git version")


def test_repository_is_separate_from_work_tree(repo, work_tree) -> None:
    assert (repo.git_dir / "HEAD").is_file()
    assert not (work_tree / ".git").exists()
    assert repo.run("rev-parse", "--is-inside-work-tree").stdout.strip() == "true"


def test_init_is_idempotent(repo) -> None:
    again = GitRepo.init(repo.git_dir, repo.work_tree)
    assert again.run("config", "--get", "core.autocrlf").stdout.strip() == "false"


@pytest.mark.parametrize(
    ("key", "expected"),
    [
        ("core.autocrlf", "false"),
        ("core.safecrlf", "false"),
        ("core.quotepath", "false"),
        ("core.longpaths", "true"),
        ("commit.gpgsign", "false"),
        ("user.name", "SnapSort"),
    ],
)
def test_repository_config(repo, key: str, expected: str) -> None:
    result = repo.run("config", "--get", key)
    assert result.ok
    assert result.stdout.strip() == expected


def test_first_snapshot_tracks_text_files_only(repo, work_tree) -> None:
    (work_tree / "notes.txt").write_text("hello", encoding="utf-8")
    sub = work_tree / "sub"
    sub.mkdir()
    (sub / "脚本.py").write_text("print(1)", encoding="utf-8")
    (work_tree / "photo.png").write_bytes(b"\x89PNG\r\n\x1a\n0000")

    result = take_snapshot(repo)

    assert result.committed
    assert result.commit_hash
    assert result.file_count == 2
    assert set(repo.tracked_paths()) == {"notes.txt", "sub/脚本.py"}
    assert {change.change_type for change in result.changes} == {"A"}
    history = repo.history()
    assert len(history) == 1
    assert "[manual]" in history[0].subject


def test_second_snapshot_records_modification(repo, work_tree) -> None:
    target = work_tree / "a.txt"
    target.write_text("one", encoding="utf-8")
    first = take_snapshot(repo)

    target.write_text("two", encoding="utf-8")
    second = take_snapshot(repo)

    assert second.committed
    assert second.commit_hash != first.commit_hash
    assert [(change.change_type, change.rel_path) for change in second.changes] == [
        ("M", "a.txt")
    ]


def test_empty_snapshot_is_skipped(repo, work_tree) -> None:
    (work_tree / "a.txt").write_text("a", encoding="utf-8")
    assert take_snapshot(repo).committed

    second = take_snapshot(repo)
    assert not second.committed
    assert second.commit_hash is None


def test_deleted_file_is_staged(repo, work_tree) -> None:
    target = work_tree / "delete-me.txt"
    target.write_text("bye", encoding="utf-8")
    take_snapshot(repo)

    target.unlink()
    second = take_snapshot(repo)

    assert second.committed
    assert ("D", "delete-me.txt") in {
        (change.change_type, change.rel_path) for change in second.changes
    }
    assert "delete-me.txt" not in repo.tracked_paths()


def test_moved_file_updates_tracking(repo, work_tree) -> None:
    old = work_tree / "old.txt"
    old.write_text("same content", encoding="utf-8")
    take_snapshot(repo)

    old.rename(work_tree / "new.txt")
    second = take_snapshot(repo)

    assert second.committed
    tracked = set(repo.tracked_paths())
    assert "new.txt" in tracked
    assert "old.txt" not in tracked
    assert any(change.rel_path == "new.txt" for change in second.changes)


def test_gitignore_does_not_hide_whitelisted_files(repo, work_tree) -> None:
    (work_tree / ".gitignore").write_text("*.json\n", encoding="utf-8")
    (work_tree / "data.json").write_text("{}", encoding="utf-8")

    result = take_snapshot(repo)

    assert result.committed
    assert "data.json" in repo.tracked_paths()


def test_restore_preserves_crlf_bytes(repo, work_tree) -> None:
    target = work_tree / "crlf.txt"
    original = b"line1\r\nline2\r\n"
    target.write_bytes(original)
    first = take_snapshot(repo)

    target.write_bytes(b"line1\nline2\n")
    result = rollback_file(repo, first.commit_hash, "crlf.txt")

    assert result.status == RollbackStatus.RESTORED
    assert target.read_bytes() == original


def test_restore_recreates_deleted_nested_file(repo, work_tree) -> None:
    target = work_tree / "nested" / "dir" / "file.txt"
    target.parent.mkdir(parents=True)
    target.write_text("v1", encoding="utf-8")
    first = take_snapshot(repo)

    target.unlink()
    target.parent.rmdir()
    (work_tree / "nested").rmdir()

    result = rollback_file(repo, first.commit_hash, "nested/dir/file.txt")

    assert result.status == RollbackStatus.RESTORED
    assert target.read_text(encoding="utf-8") == "v1"


def test_rollback_reports_unchanged(repo, work_tree) -> None:
    (work_tree / "a.txt").write_text("stable", encoding="utf-8")
    first = take_snapshot(repo)

    result = rollback_file(repo, first.commit_hash, "a.txt")

    assert result.status == RollbackStatus.UNCHANGED


def test_rollback_reports_missing_file_in_snapshot(repo, work_tree) -> None:
    (work_tree / "a.txt").write_text("stable", encoding="utf-8")
    first = take_snapshot(repo)

    result = rollback_file(repo, first.commit_hash, "missing.txt")

    assert result.status == RollbackStatus.NOT_IN_SNAPSHOT


def test_rollback_rejects_path_escape(repo, work_tree) -> None:
    (work_tree / "a.txt").write_text("stable", encoding="utf-8")
    first = take_snapshot(repo)

    result = rollback_file(repo, first.commit_hash, "../outside.txt")

    assert result.status == RollbackStatus.FAILED


def test_restore_to_historical_version(repo, work_tree) -> None:
    target = work_tree / "history.txt"
    target.write_text("v1", encoding="utf-8")
    first = take_snapshot(repo)
    target.write_text("v2", encoding="utf-8")
    second = take_snapshot(repo)
    target.write_text("v3", encoding="utf-8")

    assert rollback_file(repo, second.commit_hash, "history.txt").status == RollbackStatus.RESTORED
    assert target.read_text(encoding="utf-8") == "v2"

    assert rollback_file(repo, first.commit_hash, "history.txt").status == RollbackStatus.RESTORED
    assert target.read_text(encoding="utf-8") == "v1"
