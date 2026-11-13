from __future__ import annotations

from pathlib import Path

DEFAULT_TEXT_EXTENSIONS = frozenset(
    {
        ".py",
        ".md",
        ".txt",
        ".json",
        ".csv",
        ".yaml",
        ".yml",
        ".toml",
        ".ini",
        ".js",
        ".ts",
        ".html",
        ".css",
        ".sql",
        ".sh",
        ".bat",
        ".ps1",
    }
)


def _normalize_extension(extension: str) -> str:
    value = extension.strip().lower()
    if not value:
        raise ValueError("empty extension")
    if not value.startswith("."):
        value = "." + value
    return value


class Whitelist:
    """Text-only extension policy for the snapshot repository."""

    def __init__(self, extensions: frozenset[str] | set[str] | list[str] | tuple[str, ...] | None = None) -> None:
        source = DEFAULT_TEXT_EXTENSIONS if extensions is None else extensions
        self.extensions = frozenset(_normalize_extension(item) for item in source)

    def allows_name(self, name: str | Path) -> bool:
        return Path(name).suffix.lower() in self.extensions

    def allows_path(self, path: str | Path) -> bool:
        return self.allows_name(path)

    def as_list(self) -> list[str]:
        return sorted(self.extensions)
