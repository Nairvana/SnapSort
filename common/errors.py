from __future__ import annotations


class SnapSortError(Exception):
    """Base class for all expected SnapSort failures."""


class PathValidationError(SnapSortError):
    """A path is empty, absolute, contains '..', or escapes the allowed root."""


class GitUnavailable(SnapSortError):
    """The git executable could not be found or started."""


class GitCommandError(SnapSortError):
    def __init__(self, message: str, result: object | None = None) -> None:
        super().__init__(message)
        self.result = result


class DatabaseError(SnapSortError):
    """Database schema or connection problem."""


class RuleValidationError(SnapSortError):
    """A rule condition or target template cannot be parsed or rendered."""
