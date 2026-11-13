"""File-name level helpers shared by the rules engine, planner, and executor."""

from __future__ import annotations


def split_leaf(leaf: str) -> tuple[str, str]:
    """Split a file name into stem and extension, keeping leading dots in the stem."""
    if "." in leaf and not leaf.startswith(".") and not leaf.endswith("."):
        stem, extension = leaf.rsplit(".", 1)
        return stem, f".{extension}"
    return leaf, ""


def with_suffix(leaf: str, attempt: int) -> str:
    """Build the nth collision candidate for a file name: ``report (2).txt``."""
    stem, extension = split_leaf(leaf)
    return f"{stem} ({attempt}){extension}"


def replace_leaf(rel_path: str, leaf: str) -> str:
    parent, _, _ = rel_path.rpartition("/")
    return f"{parent}/{leaf}" if parent else leaf
