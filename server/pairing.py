from __future__ import annotations

import hmac
import secrets
import threading
import time
from dataclasses import dataclass
from typing import Callable

SESSION_COOKIE = "snapsort_session"

_MIN_TTL = 30
_MAX_TTL = 3600
_SESSION_TTL = 12 * 3600
_MAX_TOKENS = 16
_MAX_SESSIONS = 32


@dataclass(frozen=True)
class PairingCode:
    token: str
    expires_at: float


class PairingTokens:
    """Single-use tokens embedded in the QR link; expiry uses a monotonic clock."""

    def __init__(
        self,
        ttl_seconds: int = 300,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.ttl_seconds = min(_MAX_TTL, max(_MIN_TTL, int(ttl_seconds)))
        self._clock = clock
        self._lock = threading.Lock()
        self._tokens: dict[str, float] = {}

    def issue(self) -> PairingCode:
        token = secrets.token_urlsafe(32)
        expires_at = self._clock() + self.ttl_seconds
        with self._lock:
            self._prune_locked()
            while len(self._tokens) >= _MAX_TOKENS:
                self._tokens.pop(next(iter(self._tokens)))
            self._tokens[token] = expires_at
        return PairingCode(token, expires_at)

    def consume(self, token: str) -> bool:
        if not token:
            return False
        with self._lock:
            self._prune_locked()
            for candidate in list(self._tokens):
                if hmac.compare_digest(candidate, token):
                    del self._tokens[candidate]
                    return True
        return False

    def seconds_left(self, code: PairingCode) -> int:
        return max(0, int(round(code.expires_at - self._clock())))

    def _prune_locked(self) -> None:
        now = self._clock()
        for token, expires_at in list(self._tokens.items()):
            if expires_at <= now:
                del self._tokens[token]


class Sessions:
    """Cookie sessions created only after a valid pairing token is presented."""

    def __init__(self, ttl_seconds: int = _SESSION_TTL) -> None:
        self.ttl_seconds = ttl_seconds
        self._lock = threading.Lock()
        self._sessions: dict[str, float] = {}

    def create(self) -> str:
        session_id = secrets.token_urlsafe(32)
        with self._lock:
            now = time.monotonic()
            self._prune_locked(now)
            while len(self._sessions) >= _MAX_SESSIONS:
                self._sessions.pop(next(iter(self._sessions)))
            self._sessions[session_id] = now + self.ttl_seconds
        return session_id

    def valid(self, session_id: str) -> bool:
        if not session_id:
            return False
        with self._lock:
            self._prune_locked(time.monotonic())
            for candidate, expires_at in self._sessions.items():
                if hmac.compare_digest(candidate, session_id):
                    return expires_at > time.monotonic()
        return False

    def clear(self) -> None:
        with self._lock:
            self._sessions.clear()

    def _prune_locked(self, now: float) -> None:
        for session_id, expires_at in list(self._sessions.items()):
            if expires_at <= now:
                del self._sessions[session_id]
