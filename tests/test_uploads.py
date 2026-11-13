from __future__ import annotations

import hashlib
import io
from pathlib import Path

import pytest

from server.uploads import (
    SavedFile,
    UploadRejected,
    UploadTooLarge,
    safe_filename,
    save_stream,
    save_upload,
)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("photo.jpg", "photo.jpg"),
        ("../../etc/passwd", "passwd"),
        (r"C:\Users\me\Desktop\a.txt", "a.txt"),
        ("报告 2026.pdf", "报告 2026.pdf"),
        ("a?c*.txt", "a_c_.txt"),
        ("name.  ", "name"),
        ("CON", "_CON"),
        ("con.txt", "_con.txt"),
        ("备注." , "备注"),
    ],
)
def test_safe_filename_keeps_only_a_legal_basename(raw: str, expected: str) -> None:
    assert safe_filename(raw) == expected


@pytest.mark.parametrize("raw", ["", "   ", ".", "..", None, "/", "\\"])
def test_safe_filename_rejects_empty_names(raw: str | None) -> None:
    with pytest.raises(UploadRejected):
        safe_filename(raw)


def test_safe_filename_truncates_long_names() -> None:
    name = safe_filename("长" * 400 + ".txt")
    assert len(name) <= 120
    assert name.endswith(".txt")


def test_save_upload_hashes_and_stores(tmp_path: Path) -> None:
    payload = b"hello transfer" * 100
    saved = save_upload(
        io.BytesIO(payload),
        filename="手机照片.jpg",
        directory=tmp_path,
        max_bytes=1024 * 1024,
    )
    assert isinstance(saved, SavedFile)
    assert saved.name == "手机照片.jpg"
    assert saved.size == len(payload)
    assert saved.sha256 == hashlib.sha256(payload).hexdigest()
    assert saved.path.read_bytes() == payload
    assert [path.name for path in tmp_path.iterdir()] == ["手机照片.jpg"]


def test_same_name_gets_a_numbered_suffix(tmp_path: Path) -> None:
    first = save_upload(
        io.BytesIO(b"a"), filename="note.txt", directory=tmp_path, max_bytes=1024
    )
    second = save_upload(
        io.BytesIO(b"b"), filename="note.txt", directory=tmp_path, max_bytes=1024
    )
    third = save_upload(
        io.BytesIO(b"c"), filename="note.txt", directory=tmp_path, max_bytes=1024
    )
    assert first.name == "note.txt"
    assert second.name == "note (1).txt"
    assert third.name == "note (2).txt"
    assert third.path.read_bytes() == b"c"


def test_oversized_upload_leaves_nothing_behind(tmp_path: Path) -> None:
    with pytest.raises(UploadTooLarge):
        save_upload(
            io.BytesIO(b"x" * 5000),
            filename="big.bin",
            directory=tmp_path,
            max_bytes=1024,
        )
    assert list(tmp_path.iterdir()) == []


def test_stream_failure_cleans_up_partial_files(tmp_path: Path) -> None:
    def broken(_: int) -> bytes:
        raise OSError("network dropped")

    with pytest.raises(OSError):
        save_stream(broken, filename="x.bin", directory=tmp_path, max_bytes=1024)
    assert list(tmp_path.iterdir()) == []


def test_zero_byte_file_is_allowed(tmp_path: Path) -> None:
    saved = save_upload(
        io.BytesIO(b""), filename="空.txt", directory=tmp_path, max_bytes=1024
    )
    assert saved.size == 0
    assert saved.path.stat().st_size == 0


def test_receive_directory_is_created(tmp_path: Path) -> None:
    target = tmp_path / "深层" / "上传"
    save_upload(io.BytesIO(b"x"), filename="a.txt", directory=target, max_bytes=1024)
    assert (target / "a.txt").read_bytes() == b"x"
