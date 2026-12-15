"""The rate limiter on its own: windows, reset, buckets, memory sweep."""

from __future__ import annotations

from app.api import limits
from app.api.limits import RateLimiter


def test_window_allows_limit_then_blocks_until_reset(monkeypatch):
    now = [0.0]
    monkeypatch.setattr(limits.time, "monotonic", lambda: now[0])
    rl = RateLimiter()
    assert [rl.hit("ai", "1.2.3.4", 2) for _ in range(2)] == [None, None]
    now[0] = 15.0
    assert rl.hit("ai", "1.2.3.4", 2) == 45.0  # seconds until the window resets
    assert rl.hit("free", "1.2.3.4", 2) is None  # separate bucket
    assert rl.hit("ai", "5.6.7.8", 2) is None  # separate client
    now[0] = 60.0
    assert rl.hit("ai", "1.2.3.4", 2) is None


def test_sweep_drops_only_stale_windows(monkeypatch):
    now = [0.0]
    monkeypatch.setattr(limits.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(limits, "_MAX_TRACKED", 2)
    rl = RateLimiter()
    rl.hit("ai", "old-1", 5)
    rl.hit("ai", "old-2", 5)
    now[0] = 61.0
    rl.hit("ai", "new", 5)
    rl.hit("ai", "newer", 5)  # over the cap: sweep removes the two stale windows
    assert set(rl._windows) == {("ai", "new"), ("ai", "newer")}
