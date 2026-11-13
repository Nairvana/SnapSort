from __future__ import annotations

import os
from pathlib import PurePosixPath

import pytest

from common import paths
from common.errors import PathValidationError
from common.winpath import (
    ATTR_OFFLINE,
    ATTR_RECALL_ON_DATA_ACCESS,
    ATTR_REPARSE_POINT,
    extended_path,
    is_cloud_placeholder,
    is_reparse_point,
    resolve_within,
    safe_relative_path,
)


class _FakeStat:
    def __init__(self, attributes: int) -> None:
        self.st_file_attributes = attributes


def test_reparse_point_flag() -> None:
    assert is_reparse_point(_FakeStat(ATTR_REPARSE_POINT)) is True
    assert is_reparse_point(_FakeStat(ATTR_OFFLINE)) is False
    assert is_reparse_point(_FakeStat(0)) is False


def test_cloud_placeholder_flag() -> None:
    assert is_cloud_placeholder(_FakeStat(ATTR_RECALL_ON_DATA_ACCESS)) is True
    assert is_cloud_placeholder(_FakeStat(ATTR_OFFLINE)) is True
    assert is_cloud_placeholder(_FakeStat(ATTR_REPARSE_POINT)) is False
    assert is_cloud_placeholder(_FakeStat(0)) is False


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("a.txt", "a.txt"),
        ("a/b.txt", "a/b.txt"),
        ("a\\b\\c.txt", "a/b/c.txt"),
        ("a//b/./c.txt", "a/b/c.txt"),
        ("  sub/dir/file.md  ", "sub/dir/file.md"),
    ],
)
def test_safe_relative_path_accepts(raw: str, expected: str) -> None:
    assert safe_relative_path(raw) == PurePosixPath(expected)


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "   ",
        "/etc/passwd",
        "\\\\server\\share\\file.txt",
        "C:\\temp\\file.txt",
        "C:/temp/file.txt",
        "../outside.txt",
        "a/../../b.txt",
        "..",
        "a/..",
        "bad\x00name.txt",
    ],
)
def test_safe_relative_path_rejects(raw: str) -> None:
    with pytest.raises(PathValidationError):
        safe_relative_path(raw)


def test_resolve_within(tmp_path) -> None:
    resolved = resolve_within(tmp_path, "sub/file.txt")
    assert resolved == (tmp_path / "sub" / "file.txt").resolve()


def test_resolve_within_rejects_escape(tmp_path) -> None:
    with pytest.raises(PathValidationError):
        resolve_within(tmp_path, "../outside.txt")


def test_extended_path(tmp_path) -> None:
    result = extended_path(tmp_path / "file.txt")
    if os.name == "nt":
        assert result.startswith("\\\\?\\")
    else:
        assert result == str(tmp_path / "file.txt")


def test_app_data_dir_override(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("SNAPSORT_DATA_DIR", str(tmp_path))
    assert paths.app_data_dir() == tmp_path
    assert paths.db_path() == tmp_path / "snapsort.db"
    assert paths.snapshot_repo_dir(7) == tmp_path / "snapshots" / "7"


def test_env_override_beats_cached_location(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("SNAPSORT_DATA_DIR", str(tmp_path / "env"))
    monkeypatch.setattr(paths, "_active_data_dir", tmp_path / "cached")
    assert paths.app_data_dir() == tmp_path / "env"


def test_custom_data_dir_roundtrip(tmp_path, monkeypatch) -> None:
    monkeypatch.delenv("SNAPSORT_DATA_DIR", raising=False)
    appdata = tmp_path / "appdata"
    config = appdata / paths.LOCATION_FILENAME
    target = tmp_path / "other-disk" / "SnapSortData"
    monkeypatch.setattr(paths, "_active_data_dir", None)
    monkeypatch.setattr(paths, "location_config_file", lambda: config)
    monkeypatch.setattr(paths, "default_app_data_dir", lambda: appdata)

    assert paths.custom_data_dir() is None
    assert paths.app_data_dir() == appdata

    paths.set_custom_data_dir(target)
    assert config.is_file()
    assert paths.custom_data_dir() == target
    assert paths.app_data_dir() == target
    assert paths.db_path() == target / "snapsort.db"
    assert paths.using_custom_location() is True

    assert paths.activate() == target
    assert paths.app_data_dir() == target

    paths.set_custom_data_dir(None)
    assert paths.custom_data_dir() is None
    monkeypatch.setattr(paths, "_active_data_dir", None)
    assert paths.app_data_dir() == appdata
    assert paths.using_custom_location() is False


def test_broken_location_config_falls_back(tmp_path, monkeypatch) -> None:
    monkeypatch.delenv("SNAPSORT_DATA_DIR", raising=False)
    appdata = tmp_path / "appdata"
    appdata.mkdir()
    (appdata / paths.LOCATION_FILENAME).write_text("{not json", encoding="utf-8")
    monkeypatch.setattr(paths, "_active_data_dir", None)
    monkeypatch.setattr(paths, "location_config_file", lambda: appdata / paths.LOCATION_FILENAME)
    monkeypatch.setattr(paths, "default_app_data_dir", lambda: appdata)

    assert paths.custom_data_dir() is None
    assert paths.app_data_dir() == appdata
