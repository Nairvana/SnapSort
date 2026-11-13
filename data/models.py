"""Row-shaped domain records shared by core and the repositories."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class FileRecord:
    rel_path: str
    name: str
    ext: str
    size: int
    mtime_ns: int
    is_placeholder: bool
    device: int | None
    inode: int | None


@dataclass(frozen=True)
class IndexedFile:
    """A row of file_entry as seen by the rules engine and the planner."""

    file_id: int
    rel_path: str
    name: str
    ext: str
    size: int
    mtime_ns: int
    is_placeholder: bool = False

    @classmethod
    def from_row(cls, row) -> "IndexedFile":
        return cls(
            file_id=int(row["id"]),
            rel_path=str(row["rel_path"]),
            name=str(row["name"]),
            ext=str(row["ext"] or ""),
            size=int(row["size"] or 0),
            mtime_ns=int(row["mtime_ns"] or 0),
            is_placeholder=bool(row["is_placeholder"]),
        )


@dataclass(frozen=True)
class CandidateFile:
    """A row of file_entry that is worth hashing for duplicate detection."""

    file_id: int
    rel_path: str
    size: int
    mtime_ns: int
    quick_hash: str | None = None
    sha256: str | None = None

    @classmethod
    def from_row(cls, row) -> "CandidateFile":
        quick = row["quick_hash"]
        sha = row["sha256"]
        return cls(
            file_id=int(row["id"]),
            rel_path=str(row["rel_path"]),
            size=int(row["size"] or 0),
            mtime_ns=int(row["mtime_ns"] or 0),
            quick_hash=None if quick is None else str(quick),
            sha256=None if sha is None else str(sha),
        )
