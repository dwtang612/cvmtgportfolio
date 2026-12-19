"""Per-client rate limits and the HTTPS rule (launch checklist, "Limits that protect our server").

Counters live in memory, which is correct while the backend is a single instance. Before
running more than one, move them to a shared store (e.g. Redis), or each instance will allow
the full limit on its own.
"""

from __future__ import annotations

import math
import threading
import time
from typing import Literal

from fastapi import HTTPException, Request

from app.config import get_settings

Bucket = Literal["ai", "free"]
WINDOW_SECONDS = 60.0
_MAX_TRACKED = 50_000  # distinct (bucket, client) pairs before old windows are swept


class RateLimiter:
    """Fixed one-minute windows per (bucket, client IP)."""

    def __init__(self) -> None:
        self._windows: dict[tuple[str, str], tuple[float, int]] = {}
        self._lock = threading.Lock()

    def hit(self, bucket: Bucket, client: str, limit: int) -> float | None:
        """Count one request. Returns None if allowed, else seconds until the window resets."""
        now = time.monotonic()
        key = (bucket, client)
        with self._lock:
            if len(self._windows) > _MAX_TRACKED:
                self._sweep(now)
            start, count = self._windows.get(key, (now, 0))
            if now - start >= WINDOW_SECONDS:
                start, count = now, 0
            if count >= limit:
                return WINDOW_SECONDS - (now - start)
            self._windows[key] = (start, count + 1)
            return None

    def _sweep(self, now: float) -> None:
        stale = [k for k, (start, _) in self._windows.items() if now - start >= WINDOW_SECONDS]
        for k in stale:
            del self._windows[k]

    def reset(self) -> None:
        with self._lock:
            self._windows.clear()


limiter = RateLimiter()


def client_ip(request: Request) -> str:
    """The real client IP: the hosting proxy's trusted header if configured, else the peer.

    Never a header the client controls by default (X-Forwarded-For is trivially spoofed).
    A list header such as X-Forwarded-For (Cloud Run) is read from the right: each proxy
    appends the address it saw, so the last entry is the one our proxy added and anything
    before it came from the client. A single-value header (fly-client-ip) reads the same.
    """
    header = get_settings().trusted_client_ip_header
    if header and (value := request.headers.get(header)):
        return value.split(",")[-1].strip() or "unknown"
    return request.client.host if request.client else "unknown"


def _limit(request: Request, bucket: Bucket) -> None:
    settings = get_settings()
    limit = (
        settings.ai_rate_limit_per_minute if bucket == "ai" else settings.free_rate_limit_per_minute
    )
    wait = limiter.hit(bucket, client_ip(request), limit)
    if wait is not None:
        raise HTTPException(
            429,
            "Too many requests. Wait a minute and try again.",
            headers={"Retry-After": str(max(1, math.ceil(wait)))},
        )


def free_rate_limit(request: Request) -> None:
    """Dependency for routes that need no key (search, validation, browsing)."""
    _limit(request, "free")


def ai_rate_limit(request: Request) -> None:
    """Dependency for routes that call Claude on the user's key."""
    _limit(request, "ai")


def require_https(request: Request) -> None:
    """Refuse plain HTTP when REQUIRE_HTTPS is on, before reading a key or sign-in token.

    Behind a TLS-terminating proxy, run uvicorn with --proxy-headers (and the host's
    --forwarded-allow-ips) so `request.url.scheme` reflects the original scheme.
    """
    if get_settings().require_https and request.url.scheme != "https":
        raise HTTPException(400, "This request must use HTTPS.")
