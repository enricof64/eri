# SPDX-License-Identifier: MPL-2.0
"""Tiered rate limits (SPEC §909).

A *tier* is a named budget (requests per window) that is counted per key: a person, an address. Route code
asks a tier, never invents a number of its own, so the whole table of budgets lives in one place (`TIERS`)
and in one document (SPEC §909).

Tiers shipped:

| tier | key | default | what it protects |
|---|---|---|---|
| `user` | the person (`principal.user_id`) | 600 / min | everything behind a token: a runaway client or a stolen token |
| `expensive` | the person | 30 / min | routes that cost money or a model: call `check("expensive", ...)` from them |
| `voice` | the person | 60 / min | one spoken or typed turn on the assistant's socket, one dictation (STT plus a model turn each) |
| `ip` | the client address | off (0) | opt-in: all HTTP, counted before authentication |

`ASSIST_RATE_<TIER>=N` overrides the budget per minute (`0` turns the tier off). Single process, in memory,
bounded: a restart resets the counters and a flood of distinct keys cannot grow memory (oldest keys go first).

Two traps this module is built around:
- **The per-person tier must sit INSIDE authentication.** Before it, the only key available is the address;
  keyed on an unauthenticated field it would limit nothing, silently. `require_principal` calls `check_user`.
- **A per-address budget behind a reverse proxy is one global bucket**, because every request comes from the
  proxy. That is why `ip` is off by default and uses `clientip.client_ip`, which only believes
  `X-Forwarded-For` from `ASSIST_TRUSTED_PROXIES`. Turn it on only when that variable is set.
"""
from __future__ import annotations

import math
import os
import time
from collections import OrderedDict
from typing import Dict, Optional, Tuple

from .errors import ApiError

WINDOW_S = 60.0
MAX_KEYS = 4096

#: tier -> default budget per window. 0 = off.
TIERS: Dict[str, int] = {"user": 600, "expensive": 30, "voice": 60, "ip": 0}


def budget(tier: str) -> int:
    raw = os.environ.get(f"ASSIST_RATE_{tier.upper()}")
    if raw is not None and raw.strip() != "":
        try:
            return max(0, int(raw))
        except ValueError:
            pass
    return TIERS[tier]


class RateLimited(ApiError):
    """429 with `Retry-After` (seconds, at least 1). The handler in `main` copies `headers` to the response."""

    def __init__(self, tier: str, retry_after: float):
        secs = max(1, int(math.ceil(retry_after)))
        super().__init__(429, "rate.limited", f"too many requests ({tier}): try again in {secs} s")
        self.tier = tier
        self.retry_after = secs
        self.headers = {"Retry-After": str(secs)}


class _Windows:
    """Fixed window per (tier, key); bounded, oldest key evicted first."""

    def __init__(self, max_keys: int = MAX_KEYS):
        self.max_keys = max_keys
        self._d: "OrderedDict[Tuple[str, str], list]" = OrderedDict()

    def hit(self, tier: str, key: str, limit: int, now: float) -> Optional[float]:
        """Count one request. None = allowed; else the seconds until the window ends."""
        k = (tier, key)
        e = self._d.get(k)
        if e is None or e[0] <= now:
            e = [now + WINDOW_S, 0]
            self._d[k] = e
        self._d.move_to_end(k)
        while len(self._d) > self.max_keys:
            self._d.popitem(last=False)
        if e[1] >= limit:
            return e[0] - now          # refused requests are not counted: the wait never grows
        e[1] += 1
        return None

    def clear(self) -> None:
        self._d.clear()


_windows = _Windows()


def check(tier: str, key: str, now: Optional[float] = None) -> None:
    """Count one request of `key` in `tier`; raise `RateLimited` (429) over the budget. No-op when the tier is off."""
    limit = budget(tier)
    key = (key or "").strip()
    if limit <= 0 or not key:
        return
    wait = _windows.hit(tier, key, limit, time.time() if now is None else now)
    if wait is not None:
        raise RateLimited(tier, wait)


def check_user(principal) -> None:
    """The `user` tier, for a request that already passed authentication."""
    check("user", getattr(principal, "user_id", "") or "")


def reset() -> None:
    _windows.clear()


class IpLimit:
    """ASGI middleware for the opt-in `ip` tier (HTTP only; `/health*` is never limited)."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or budget("ip") <= 0 or scope.get("path", "").startswith("/health"):
            return await self.app(scope, receive, send)
        from .clientip import client_ip
        from starlette.requests import Request
        try:
            check("ip", client_ip(Request(scope)))
        except RateLimited as e:
            from starlette.responses import JSONResponse
            from .errors import body
            r = JSONResponse(body(e.code, e.message), status_code=429, headers=e.headers)
            return await r(scope, receive, send)
        await self.app(scope, receive, send)
