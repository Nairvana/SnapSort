"""Content fingerprints: a cheap quick hash first, SHA-256 only for real candidates."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
from typing import Callable

from common.winpath import extended_path

CHUNK_SIZE = 1 << 20
QUICK_WINDOW = 64 * 1024

ProgressCallback = Callable[[str, int, int], None]


class HashCancelled(Exception):
    """Raised internally when the caller's cancel event fires mid-hash."""


def _open_read(path: Path):
    return open(extended_path(path), "rb")


def quick_hash(path: str | os.PathLike[str], size: int | None = None) -> str:
    """Digest the head and tail of a file plus its length: enough to separate almost
    everything, cheap enough to run over a whole index."""
    target = Path(os.fspath(path))
    digest = hashlib.blake2b(digest_size=16)
    with _open_read(target) as handle:
        length = target.stat().st_size if size is None else size
        digest.update(length.to_bytes(8, "little"))
        digest.update(handle.read(QUICK_WINDOW))
        if length > QUICK_WINDOW * 2:
            handle.seek(-QUICK_WINDOW, os.SEEK_END)
            digest.update(handle.read(QUICK_WINDOW))
        elif length > QUICK_WINDOW:
            handle.seek(QUICK_WINDOW)
            digest.update(handle.read())
    return digest.hexdigest()


def sha256_file(
    path: str | os.PathLike[str],
    *,
    cancel_event: object | None = None,
    on_progress: ProgressCallback | None = None,
    total: int | None = None,
) -> str:
    target = Path(os.fspath(path))
    digest = hashlib.sha256()
    length = target.stat().st_size if total is None else total
    done = 0
    with _open_read(target) as handle:
        while True:
            if cancel_event is not None and getattr(cancel_event, "is_set", lambda: False)():
                raise HashCancelled(str(target))
            block = handle.read(CHUNK_SIZE)
            if not block:
                break
            digest.update(block)
            done += len(block)
            if on_progress is not None:
                on_progress(target.name, done, length)
    return digest.hexdigest()
