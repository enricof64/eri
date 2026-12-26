# SPDX-License-Identifier: MPL-2.0
"""Per-session token buckets for the LLM egress route: calls per minute and (estimated) tokens per minute.

A script in a sandbox can call the model endpoint directly, without the agent's own counters. Each session gets two
buckets (one counts calls, one counts estimated prompt + requested completion tokens); a request that does not fit
is answered 429 with `Retry-After`. 0 turns a bucket off. The clock is injectable for tests.
"""
from __future__ import annotations

import time
from typing import Callable, Dict, Tuple


class Bucket:
    def __init__(self, per_minute: float, clock: Callable[[], float] = time.monotonic):
        self.capacity = float(per_minute)
        self.rate = self.capacity / 60.0
        self.clock = clock
        self.level = self.capacity
        self.at = clock()

    def wait(self, n: float) -> float:
        """Seconds until `n` fits (0.0 = now). Nothing is taken. A request larger than the whole bucket is clamped
        to the capacity, so it can pass once the bucket is full."""
        now = self.clock()
        self.level = min(self.capacity, self.level + (now - self.at) * self.rate)
        self.at = now
        n = min(float(n), self.capacity)
        return 0.0 if self.level >= n else (n - self.level) / self.rate

    def take(self, n: float) -> None:
        self.level = max(0.0, self.level - min(float(n), self.capacity))


class SessionLimits:
    MAX_SESSIONS = 2000

    def __init__(self, calls_per_min: float, tokens_per_min: float, clock: Callable[[], float] = time.monotonic):
        self.calls, self.tokens, self.clock = calls_per_min, tokens_per_min, clock
        self.sessions: Dict[str, Tuple[Bucket, Bucket]] = {}

    def _get(self, sid: str) -> Tuple[Bucket, Bucket]:
        b = self.sessions.get(sid)
        if b is None:
            if len(self.sessions) >= self.MAX_SESSIONS:             # bounded: drop the oldest
                self.sessions.pop(next(iter(self.sessions)))
            b = self.sessions[sid] = (Bucket(self.calls, self.clock), Bucket(self.tokens, self.clock))
        return b

    def check(self, sid: str, est_tokens: float) -> Tuple[float, str]:
        """(0, "") when the request may go; else (seconds to wait, "calls"|"tokens")."""
        if self.calls <= 0 and self.tokens <= 0:
            return 0.0, ""
        calls, toks = self._get(sid)
        for b, n, name in ((toks, est_tokens, "tokens"), (calls, 1, "calls")):
            if b.capacity > 0:
                w = b.wait(n)
                if w:
                    return w, name
        for b, n in ((toks, est_tokens), (calls, 1)):
            if b.capacity > 0:
                b.take(n)
        return 0.0, ""
