"""Abuse limits: calls per client per hour, and calls at once.

Both are in memory, per Cloud Run instance. The deployment pins one instance count of at most 3,
so the limits are approximate across instances; that is accepted for a demo with a $100 budget.
"""
import time
from collections import deque
from collections.abc import Callable

WINDOW_S = 3600.0
MAX_KEYS = 10_000  # bound memory if someone cycles through many addresses


def client_ip(forwarded_for: str | None, peer: str | None, trusted_hops: int = 1) -> str:
    """The address a call is counted against.

    Cloud Run's front end APPENDS the address it saw to X-Forwarded-For, so the entries before it
    are whatever the client sent and can be forged. The entry `trusted_hops` from the right is the
    one our own infrastructure added, so that is the one we trust (1 = the last entry: direct
    Cloud Run; use 2 behind one extra load balancer). Taking the FIRST entry would let any client
    dodge the limit by sending its own X-Forwarded-For. Without the header we use the peer.
    """
    hops = [h.strip() for h in (forwarded_for or "").split(",") if h.strip()]
    if len(hops) >= trusted_hops >= 1:
        return hops[-trusted_hops]
    return peer or "unknown"


class RateLimiter:
    """Sliding window: at most `per_hour` admitted calls in any `window_s`, per key."""

    def __init__(self, per_hour: int = 3, clock: Callable[[], float] = time.monotonic,
                 window_s: float = WINDOW_S):
        self.per_hour = per_hour
        self.window_s = window_s
        self._clock = clock
        self._hits: dict[str, deque[float]] = {}

    def _prune(self, key: str, now: float) -> deque[float]:
        hits = self._hits.setdefault(key, deque())
        while hits and now - hits[0] >= self.window_s:
            hits.popleft()
        if not hits:
            del self._hits[key]
            return deque()
        return hits

    def allow(self, key: str) -> bool:
        """Admit (and count) a call, or refuse it without counting."""
        now = self._clock()
        hits = self._prune(key, now)
        if len(hits) >= self.per_hour:
            return False
        if key not in self._hits:
            if len(self._hits) >= MAX_KEYS:  # drop the oldest key rather than grow without bound
                self._hits.pop(next(iter(self._hits)))
            self._hits[key] = hits
        hits.append(now)
        return True

    def minutes_until_allowed(self, key: str) -> int:
        """Whole minutes (at least 1) until a refused client may call again; 0 if allowed now."""
        now = self._clock()
        hits = self._prune(key, now)
        if len(hits) < self.per_hour:
            return 0
        return max(1, int((hits[0] + self.window_s - now + 59) // 60))


class GateFull(Exception):
    """Every call slot is taken."""


class ConcurrencyGate:
    """At most `max` calls at once. `async with gate:` raises GateFull when none is free."""

    def __init__(self, max: int = 5):
        self.max = max
        self.active = 0

    def try_enter(self) -> bool:
        if self.active >= self.max:
            return False
        self.active += 1
        return True

    def leave(self) -> None:
        self.active = max(0, self.active - 1)

    async def __aenter__(self) -> "ConcurrencyGate":
        if not self.try_enter():
            raise GateFull
        return self

    async def __aexit__(self, *exc) -> None:
        self.leave()
