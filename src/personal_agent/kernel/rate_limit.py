"""Shared rate-limiting abstraction.

Both the HTTP transport layer (``web/auth.py``, per API key) and the tool gateway
(``tools/gateway.py``, per tool+user) previously carried their own in-memory
sliding-window limiter with different keys and windows. This is the single
implementation behind a ``RateLimiter`` Protocol; each consumer keeps its own
key scheme and limit, but the windowing logic lives in one place. A durable
(e.g. Postgres/Redis) limiter can later implement the same Protocol.
"""

from __future__ import annotations

import time
from collections import defaultdict, deque
from threading import Lock
from typing import Callable, Protocol


class RateLimiter(Protocol):
    """Per-key sliding window with atomic admission and reservation."""

    def allow(self, key: str, *, limit: int, window_seconds: float = 60.0) -> bool:
        """Reserve a hit for ``key`` only if it is within ``limit``."""
        ...

    def retry_after(self, key: str, *, window_seconds: float = 60.0) -> int:
        """Seconds until the oldest hit in ``key``'s window expires (>= 1)."""
        ...


class InMemoryRateLimiter:
    """Process-local sliding window keyed by an opaque string.

    ``limit <= 0`` means "unlimited" (the gateway uses this for tools without a
    configured ``rate_limit_per_minute``).
    """

    def __init__(self, *, clock: Callable[[], float] = time.monotonic) -> None:
        self._windows: dict[str, deque[float]] = defaultdict(deque)
        self._clock = clock
        self._lock = Lock()

    def allow(self, key: str, *, limit: int, window_seconds: float = 60.0) -> bool:
        if limit <= 0:
            return True
        with self._lock:
            now = self._clock()
            window = self._windows[key]
            while window and now - window[0] >= window_seconds:
                window.popleft()
            if len(window) >= limit:
                return False
            window.append(now)
            return True

    def retry_after(self, key: str, *, window_seconds: float = 60.0) -> int:
        with self._lock:
            window = self._windows.get(key)
            if not window:
                return 1
            return max(1, int(window[0] + window_seconds - self._clock()) + 1)


__all__ = ["InMemoryRateLimiter", "RateLimiter"]
