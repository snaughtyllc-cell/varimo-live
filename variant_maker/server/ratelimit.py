"""In-process sliding-window limiter for the unauthenticated licence routes.

The licence store is a single JSON file, so one process owns it; a per-process
window matches that deployment. Behind several workers each gets its own
budget, which is a wider limit rather than a wrong one.
"""
from __future__ import annotations

import time
from collections import deque
from typing import Callable

PRUNE_EVERY = 128


class SlidingWindow:
    """Count hits in the last ``window_s``; report how long an excess must wait."""

    def __init__(self, limit: int, window_s: float,
                 clock: Callable[[], float] = time.monotonic) -> None:
        if limit < 1 or window_s <= 0:
            raise ValueError("limit and window must be positive")
        self.limit = limit
        self.window_s = window_s
        self.clock = clock
        self._hits: dict[str, deque[float]] = {}
        self._new_since_prune = 0

    def hit(self, name: str) -> float | None:
        """Record one attempt. ``None`` when allowed, else seconds until a slot frees."""
        now = self.clock()
        q = self._hits.get(name)
        if q is None:
            q = self._hits[name] = deque()
            self._note_new(now)
        while q and now - q[0] >= self.window_s:
            q.popleft()
        if len(q) >= self.limit:
            return max(q[0] + self.window_s - now, 0.0)
        q.append(now)
        return None

    def _note_new(self, now: float) -> None:
        """Sweep occasionally so a scan of unique keys cannot grow the dict forever."""
        self._new_since_prune += 1
        if self._new_since_prune < PRUNE_EVERY:
            return
        self._new_since_prune = 0
        live: dict[str, deque[float]] = {}
        for name, q in self._hits.items():
            while q and now - q[0] >= self.window_s:
                q.popleft()
            if q:
                live[name] = q
        self._hits = live
