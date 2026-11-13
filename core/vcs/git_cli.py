from __future__ import annotations

import os
import re
import shutil
import subprocess
import threading
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Iterable, Sequence

from common.errors import GitCommandError, GitUnavailable
from common.winpath import safe_relative_path

MIN_GIT_VERSION = (2, 23)
_CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0
_DEFAULT_TIMEOUT = 30.0
_COMMAND_CHAR_BUDGET = 12_000

_REPO_LOCKS: dict[str, threading.RLock] = {}
_REPO_LOCKS_GUARD = threading.Lock()


def _repo_lock(key: str) -> threading.RLock:
    with _REPO_LOCKS_GUARD:
        lock = _REPO_LOCKS.get(key)
        if lock is None:
            lock = threading.RLock()
            _REPO_LOCKS[key] = lock
        return lock


def _as_text(value: str | bytes | None) -> str:
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", "replace")
    return value


@dataclass(frozen=True)
class GitProbe:
    available: bool
    executable: str
    raw_version: str = ""
    version: tuple[int, int] | None = None
    error: str | None = None

    @property
    def supports_restore(self) -> bool:
        return self.version is not None and self.version >= MIN_GIT_VERSION


def probe_git(executable: str = "git", timeout: float = 5.0) -> GitProbe:
    requested = executable or "git"
    resolved = shutil.which(requested)
    if not resolved:
        return GitProbe(False, requested, error=f"git executable not found: {requested}")

    try:
        proc = subprocess.run(
            [resolved, "--version"],
            capture_output=True,
            timeout=timeout,
            creationflags=_CREATE_NO_WINDOW,
        )
    except subprocess.TimeoutExpired:
        return GitProbe(False, resolved, error="git --version timed out")
    except OSError as exc:
        return GitProbe(False, resolved, error=str(exc))

    text = (proc.stdout or b"").decode("utf-8", "replace").strip()
    if proc.returncode != 0:
        error = (proc.stderr or b"").decode("utf-8", "replace").strip()
        return GitProbe(False, resolved, raw_version=text, error=error or "git --version failed")

    match = re.search(r"git version (\d+)\.(\d+)", text)
    version = (int(match.group(1)), int(match.group(2))) if match else None
    return GitProbe(True, resolved, raw_version=text, version=version)


@dataclass(frozen=True)
class GitResult:
    args: tuple[str, ...]
    returncode: int
    stdout: str
    stderr: str
    timed_out: bool = False

    @property
    def ok(self) -> bool:
        return self.returncode == 0 and not self.timed_out

    def error_text(self) -> str:
        text = (self.stderr or self.stdout).strip()
        return text or f"git exited with code {self.returncode}"

    def check(self, action: str) -> "GitResult":
        if not self.ok:
            raise GitCommandError(f"{action} failed: {self.error_text()}", self)
        return self


@dataclass(frozen=True)
class FileChange:
    change_type: str
    rel_path: str
    old_rel_path: str | None = None


@dataclass(frozen=True)
class CommitInfo:
    commit_hash: str
    committed_at: int
    subject: str


def _to_rel_path(path: str | Path) -> str:
    return safe_relative_path(path).as_posix()


def _chunk_paths(paths: Sequence[str], budget: int = _COMMAND_CHAR_BUDGET) -> list[list[str]]:
    chunks: list[list[str]] = []
    current: list[str] = []
    size = 0
    for path in paths:
        cost = len(path) + 3
        if current and size + cost > budget:
            chunks.append(current)
            current = []
            size = 0
        current.append(path)
        size += cost
    if current:
        chunks.append(current)
    return chunks


class GitRepo:
    """The only place in the codebase that spawns git."""

    def __init__(
        self,
        git_dir: str | Path,
        work_tree: str | Path,
        *,
        executable: str = "git",
        timeout: float = _DEFAULT_TIMEOUT,
    ) -> None:
        self.git_dir = Path(git_dir).resolve()
        self.work_tree = Path(work_tree).resolve()
        self.executable = executable or "git"
        self.timeout = timeout
        self._lock = _repo_lock(os.path.normcase(str(self.git_dir)))

    @classmethod
    def init(
        cls,
        git_dir: str | Path,
        work_tree: str | Path,
        *,
        executable: str = "git",
        user_name: str = "SnapSort",
        user_email: str = "snapsort@localhost",
        timeout: float = _DEFAULT_TIMEOUT,
    ) -> "GitRepo":
        work_tree_path = Path(work_tree).resolve()
        if not work_tree_path.is_dir():
            raise ValueError(f"work tree is not a directory: {work_tree_path}")

        repo = cls(git_dir, work_tree_path, executable=executable, timeout=timeout)
        if not repo.is_initialized():
            repo.git_dir.parent.mkdir(parents=True, exist_ok=True)
            repo._run_raw("init", "--bare", "--quiet", str(repo.git_dir)).check("git init")

        hooks_dir = repo.git_dir / "hooks-disabled"
        hooks_dir.mkdir(parents=True, exist_ok=True)

        settings = [
            ("core.bare", "false"),
            ("core.worktree", str(repo.work_tree)),
            ("core.autocrlf", "false"),
            ("core.safecrlf", "false"),
            ("core.quotepath", "false"),
            ("core.longpaths", "true"),
            ("core.filemode", "false"),
            ("commit.gpgsign", "false"),
            ("core.hooksPath", str(hooks_dir)),
            ("user.name", user_name),
            ("user.email", user_email),
        ]
        for key, value in settings:
            repo.run("config", key, value).check(f"git config {key}")

        repo.run("symbolic-ref", "HEAD", "refs/heads/main").check("git symbolic-ref")
        return repo

    def is_initialized(self) -> bool:
        return (self.git_dir / "HEAD").is_file() and (self.git_dir / "objects").is_dir()

    def _base_env(self) -> dict[str, str]:
        env = os.environ.copy()
        env["GIT_TERMINAL_PROMPT"] = "0"
        env["GIT_PAGER"] = "cat"
        env["GIT_OPTIONAL_LOCKS"] = "0"
        env["LC_ALL"] = "C"
        env["LANG"] = "C"
        return env

    def _execute(
        self,
        cmd: Sequence[str],
        args: Sequence[str],
        *,
        timeout: float | None,
        input_text: str | None,
    ) -> GitResult:
        effective_timeout = timeout if timeout is not None else self.timeout
        with self._lock:
            try:
                proc = subprocess.run(
                    list(cmd),
                    cwd=str(self.work_tree),
                    input=input_text,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=effective_timeout,
                    env=self._base_env(),
                    creationflags=_CREATE_NO_WINDOW,
                )
            except subprocess.TimeoutExpired as exc:
                return GitResult(
                    tuple(args),
                    -1,
                    _as_text(exc.stdout),
                    f"git timed out after {effective_timeout:g}s",
                    timed_out=True,
                )
            except FileNotFoundError as exc:
                raise GitUnavailable(f"git executable not found: {self.executable}") from exc
            except OSError as exc:
                raise GitUnavailable(f"failed to start git: {exc}") from exc

        return GitResult(
            tuple(args),
            proc.returncode,
            proc.stdout or "",
            proc.stderr or "",
        )

    def _run_raw(self, *args: str, timeout: float | None = None) -> GitResult:
        cmd = [self.executable, *[str(arg) for arg in args]]
        return self._execute(cmd, args, timeout=timeout, input_text=None)

    def run(self, *args: str, timeout: float | None = None, input_text: str | None = None) -> GitResult:
        cmd = [
            self.executable,
            f"--git-dir={self.git_dir}",
            f"--work-tree={self.work_tree}",
            "-c",
            "core.quotepath=false",
            "-c",
            "core.longpaths=true",
            *[str(arg) for arg in args],
        ]
        return self._execute(cmd, args, timeout=timeout, input_text=input_text)

    def stage(self, add: Iterable[str], delete: Iterable[str] = ()) -> list[GitResult]:
        add_paths = list(dict.fromkeys(_to_rel_path(path) for path in add))
        delete_paths = list(dict.fromkeys(_to_rel_path(path) for path in delete))
        results: list[GitResult] = []
        for chunk in _chunk_paths(add_paths):
            results.append(self.run("add", "-f", "--", *chunk))
        for chunk in _chunk_paths(delete_paths):
            results.append(self.run("add", "-A", "--", *chunk))
        return results

    def tracked_paths(self) -> list[str]:
        result = self.run("ls-files", "-z").check("git ls-files")
        return [path for path in result.stdout.split("\0") if path]

    def staged_paths(self) -> list[str]:
        result = self.run("diff", "--cached", "--name-only", "-z")
        if not result.ok:
            if not self.head_exists():
                return self.tracked_paths()
            result.check("git diff --cached")
        return [path for path in result.stdout.split("\0") if path]

    def head_exists(self) -> bool:
        return self.run("rev-parse", "--verify", "--quiet", "HEAD").ok

    def head(self) -> str:
        return self.run("rev-parse", "HEAD").check("git rev-parse HEAD").stdout.strip()

    def commit(self, subject: str) -> GitResult:
        return self.run("commit", "--quiet", "-m", subject)

    def commit_info(self, commit: str) -> CommitInfo:
        result = self.run("show", "-s", "--format=%H%x1f%ct%x1f%s", commit).check(
            "git show"
        )
        line = result.stdout.strip().splitlines()[0] if result.stdout.strip() else ""
        parts = line.split("\x1f", 2)
        if len(parts) < 3:
            raise GitCommandError(f"cannot parse commit info: {line!r}", result)
        return CommitInfo(parts[0], int(parts[1]), parts[2])

    def history(self, limit: int = 100) -> list[CommitInfo]:
        if not self.head_exists():
            return []
        result = self.run(
            "log",
            f"--max-count={max(1, limit)}",
            "--pretty=format:%H%x1f%ct%x1f%s",
        ).check("git log")
        commits: list[CommitInfo] = []
        for line in result.stdout.splitlines():
            parts = line.split("\x1f", 2)
            if len(parts) == 3:
                commits.append(CommitInfo(parts[0], int(parts[1]), parts[2]))
        return commits

    def changed_files(self, commit: str) -> list[FileChange]:
        result = self.run(
            "show", "--name-status", "--format=", "-M", commit
        ).check("git show --name-status")
        changes: list[FileChange] = []
        for line in result.stdout.splitlines():
            if not line.strip():
                continue
            parts = line.split("\t")
            change_type = parts[0][:1]
            if change_type in ("R", "C") and len(parts) >= 3:
                changes.append(FileChange(change_type, parts[2], parts[1]))
            elif len(parts) >= 2:
                changes.append(FileChange(change_type, parts[1]))
        return changes

    def path_in_commit(self, commit: str, rel_path: str | Path) -> bool:
        rel = _to_rel_path(rel_path)
        return self.run("cat-file", "-e", f"{commit}:{rel}").ok

    def differs_from_commit(self, commit: str, rel_path: str | Path) -> bool:
        rel = _to_rel_path(rel_path)
        result = self.run("diff", "--quiet", commit, "--", rel)
        if result.returncode == 0:
            return False
        if result.returncode == 1:
            return True
        raise GitCommandError(f"cannot compare working tree with {commit}: {result.error_text()}", result)

    def restore_file(self, commit: str, rel_path: str | Path) -> GitResult:
        rel = _to_rel_path(rel_path)
        target = self.work_tree.joinpath(*PurePosixPath(rel).parts)
        target.parent.mkdir(parents=True, exist_ok=True)
        result = self.run("restore", "--source", commit, "--worktree", "--", rel)
        if not result.ok and "is not a git command" in result.error_text():
            return self.run("checkout", commit, "--", rel)
        return result
