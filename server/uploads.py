from __future__ import annotations

import hashlib
import logging
import os
import secrets
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO, Callable

from common.winpath import extended_path, sanitize_segment

log = logging.getLogger(__name__)

CHUNK_SIZE = 1 << 20
_MAX_ATTEMPTS = 1000


class UploadRejected(Exception):
    """The upload cannot be stored as requested (bad name, no free name)."""


class UploadTooLarge(UploadRejected):
    """The streamed upload exceeded the configured per-file limit."""


@dataclass(frozen=True)
class SavedFile:
    name: str
    path: Path
    size: int
    sha256: str


def safe_filename(raw: str | None) -> str:
    """Keep only the last path component and make it a legal Windows file name."""
    base = Path(str(raw or "").replace("\\", "/")).name.strip()
    if not base or base in (".", ".."):
        raise UploadRejected("文件名无效")
    cleaned = sanitize_segment(base, fallback="")
    if not cleaned:
        raise UploadRejected("文件名无效")
    return cleaned


def _split_name(name: str) -> tuple[str, str]:
    stem, dot, extension = name.rpartition(".")
    if not dot or not stem:
        return name, ""
    return stem, dot + extension


def _reserve_target(directory: Path, name: str) -> Path:
    """Atomically claim a free name so two concurrent uploads never overwrite each other."""
    stem, extension = _split_name(name)
    for index in range(_MAX_ATTEMPTS):
        candidate = directory / (name if index == 0 else f"{stem} ({index}){extension}")
        try:
            handle = os.open(
                extended_path(candidate), os.O_CREAT | os.O_EXCL | os.O_WRONLY
            )
        except FileExistsError:
            continue
        except OSError as exc:
            raise UploadRejected(f"无法创建文件：{exc.strerror or exc}") from exc
        os.close(handle)
        return candidate
    raise UploadRejected("同名文件过多，无法保存")


def _discard(path: Path) -> None:
    try:
        os.unlink(extended_path(path))
    except FileNotFoundError:
        pass
    except OSError as exc:
        log.warning("清理未完成的上传失败(%s): %s", path.name, exc)


def save_stream(
    read: Callable[[int], bytes],
    *,
    filename: str | None,
    directory: str | Path,
    max_bytes: int,
) -> SavedFile:
    """Stream one upload into `directory`, hashing on the fly; nothing partial is left behind."""
    name = safe_filename(filename)
    target_dir = Path(directory)
    target_dir.mkdir(parents=True, exist_ok=True)

    partial = target_dir / f".{secrets.token_hex(8)}.part"
    digest = hashlib.sha256()
    size = 0
    reserved: Path | None = None
    try:
        with open(extended_path(partial), "wb") as sink:
            while True:
                chunk = read(CHUNK_SIZE)
                if not chunk:
                    break
                size += len(chunk)
                if size > max_bytes:
                    raise UploadTooLarge(
                        f"文件超过 {max_bytes // (1024 * 1024)} MB 上限"
                    )
                digest.update(chunk)
                sink.write(chunk)
        reserved = _reserve_target(target_dir, name)
        os.replace(extended_path(partial), extended_path(reserved))
        return SavedFile(reserved.name, reserved, size, digest.hexdigest())
    except BaseException:
        if reserved is not None:
            _discard(reserved)
        _discard(partial)
        raise


def save_upload(
    file: BinaryIO,
    *,
    filename: str | None,
    directory: str | Path,
    max_bytes: int,
) -> SavedFile:
    return save_stream(
        file.read, filename=filename, directory=directory, max_bytes=max_bytes
    )
