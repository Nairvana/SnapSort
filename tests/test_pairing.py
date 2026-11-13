from __future__ import annotations

import pytest

from server.pairing import SESSION_COOKIE, PairingTokens, Sessions


class FakeClock:
    def __init__(self, start: float = 1000.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now


def test_token_is_single_use() -> None:
    tokens = PairingTokens(ttl_seconds=120, clock=FakeClock())
    code = tokens.issue()
    assert tokens.consume(code.token)
    assert not tokens.consume(code.token)


def test_token_expires_after_ttl() -> None:
    clock = FakeClock()
    tokens = PairingTokens(ttl_seconds=60, clock=clock)
    code = tokens.issue()
    clock.now += 59
    assert tokens.seconds_left(code) == 1
    clock.now += 2
    assert not tokens.consume(code.token)


def test_token_ttl_is_clamped() -> None:
    assert PairingTokens(ttl_seconds=1).ttl_seconds == 30
    assert PairingTokens(ttl_seconds=10**6).ttl_seconds == 3600


def test_tokens_are_unique_and_bounded() -> None:
    tokens = PairingTokens(ttl_seconds=300)
    issued = [tokens.issue().token for _ in range(40)]
    assert len(set(issued)) == 40
    assert tokens.consume(issued[0]) is False  # oldest codes are evicted
    assert tokens.consume(issued[-1]) is True


def test_wrong_token_is_rejected() -> None:
    tokens = PairingTokens(ttl_seconds=60)
    tokens.issue()
    assert not tokens.consume("")
    assert not tokens.consume("not-a-real-token")


def test_session_lifecycle() -> None:
    sessions = Sessions(ttl_seconds=10)
    session_id = sessions.create()
    assert SESSION_COOKIE == "snapsort_session"
    assert sessions.valid(session_id)
    assert not sessions.valid("")
    sessions.clear()
    assert not sessions.valid(session_id)


def test_sessions_expire_and_stay_bounded(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = FakeClock()
    monkeypatch.setattr("server.pairing.time.monotonic", clock)
    sessions = Sessions(ttl_seconds=5)
    first = sessions.create()
    clock.now += 6
    assert not sessions.valid(first)

    created = [sessions.create() for _ in range(40)]
    assert len(set(created)) == 40
    assert sessions.valid(created[-1])
