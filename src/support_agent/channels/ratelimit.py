"""A small in-memory sliding-window limiter, one instance per app (state is never global).

Memory is bounded: past `max_keys` keys, stale keys are dropped first, then the oldest-seen keys,
down to 90 % of the cap (so the clean-up runs rarely, not on every request). A flood of fresh
keys (for example one request each from a big IPv6 range) can therefore never exhaust memory;
the worst case is that an evicted key gets a fresh window.
"""

import ipaddress
import math
import threading
import time
from collections import deque
from collections.abc import Callable, Sequence

WINDOW_SECONDS = 60.0
MAX_KEYS = 50_000
IPV6_PREFIX = 64


def client_key(host: str | None) -> str:
    """The limiter key for a client address: IPv4 as is, IPv6 as its /64 network.

    One IPv6 subscriber line is usually given a whole /64, so keying on the full address would
    let one client rotate through 2^64 addresses to reset every limit and lockout.
    """
    if not host:
        return "unknown"
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return host
    if isinstance(address, ipaddress.IPv6Address):
        if address.ipv4_mapped is not None:
            return str(address.ipv4_mapped)
        return str(ipaddress.IPv6Network(f"{address}/{IPV6_PREFIX}", strict=False))
    return str(address)


class SlidingWindowLimiter:
    """Allows `limit` hits per key per window. A request counts against every key it names."""

    def __init__(
        self,
        limit: int,
        window: float = WINDOW_SECONDS,
        clock: Callable[[], float] | None = None,
        max_keys: int = MAX_KEYS,
    ) -> None:
        self._limit = limit
        self._window = window
        # Looked up on every call (not bound at import), so tests can move `time.monotonic`.
        self._clock = clock or (lambda: time.monotonic())
        self._max_keys = max_keys
        self._hits: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def __len__(self) -> int:
        """Number of keys currently tracked."""
        return len(self._hits)

    def retry_after(self, keys: Sequence[str]) -> int:
        """Seconds to wait before any of `keys` may hit again (0 = allowed); records nothing."""
        now = self._clock()
        with self._lock:
            return self._wait(keys, now)

    def hit(self, keys: Sequence[str]) -> int:
        """Record a request: 0 if allowed, else seconds to wait (blocked hits are not counted)."""
        now = self._clock()
        with self._lock:
            wait = self._wait(keys, now)
            if wait > 0:
                return wait
            if len(self._hits) + len(keys) > self._max_keys:
                self._shrink(now)
            for key in keys:
                self._hits.setdefault(key, deque()).append(now)
            return 0

    def _wait(self, keys: Sequence[str], now: float) -> int:
        wait = 0.0
        for key in keys:
            hits = self._hits.get(key)
            if hits is None:
                continue
            while hits and now - hits[0] >= self._window:
                hits.popleft()
            if len(hits) >= self._limit:
                wait = max(wait, self._window - (now - hits[0]))
        return max(1, math.ceil(wait)) if wait > 0 else 0

    def _shrink(self, now: float) -> None:
        for key in [k for k, h in self._hits.items() if not h or now - h[-1] >= self._window]:
            del self._hits[key]
        target = int(self._max_keys * 0.9)
        while len(self._hits) > target:
            del self._hits[next(iter(self._hits))]  # dicts keep insertion order: oldest first
