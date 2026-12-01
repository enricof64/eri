# SPDX-License-Identifier: AGPL-3.0-only
"""A small stale-while-revalidate cache for the dashboard's home aggregates.

Why it exists: `/v1/stats` and `/v1/today` are slow only when something has to
be recomputed (a table scan, a crawl of the CRM, a CalDAV round trip). A plain
TTL cache makes the unlucky request pay that cost. Here the unlucky request
gets the last value at once and a refresh runs in the background.

Rules, all of them tested:

* fresh (younger than `ttl`)             -> return it;
* stale (older than `ttl`, younger than
  `max_stale`)                           -> return it, refresh in the background;
* missing or older than `max_stale`      -> wait for the producer;
* concurrent callers share ONE producer run (no stampede on a cold start);
* an exception is never cached, and a failed refresh keeps the stale value;
* the cache is per process: with one uvicorn worker (the Dockerfile) that is
  the whole service. With more workers every worker keeps its own copy and an
  `invalidate` only reaches the worker that served the write, so the TTLs are
  the real bound on staleness.

Entries are `(monotonic_time, value)` tuples in `CACHE`, the same shape as
`overview._SUPPORT_CACHE`, which is this very dict.
"""
import asyncio
import time
from typing import Any, Awaitable, Callable, Dict, Set

CACHE: Dict[str, tuple] = {}
_INFLIGHT: Dict[str, "asyncio.Future"] = {}
_BG: Set["asyncio.Task"] = set()      # strong refs: a bare task can be garbage-collected


def _run(key: str, produce: Callable[[], Awaitable[Any]]) -> "asyncio.Future":
    """The single in-flight producer run for `key` (started if none)."""
    fut = _INFLIGHT.get(key)
    if fut is not None:
        return fut

    async def _go():
        try:
            val = await produce()
            # invalidate() drops this run from _INFLIGHT: its value may predate
            # the write that invalidated it, so it is returned but not stored.
            if _INFLIGHT.get(key) is asyncio.current_task():
                CACHE[key] = (time.monotonic(), val)
            return val
        finally:
            if _INFLIGHT.get(key) is asyncio.current_task():
                _INFLIGHT.pop(key, None)

    fut = asyncio.ensure_future(_go())
    _INFLIGHT[key] = fut
    _BG.add(fut)

    def _done(f: "asyncio.Future") -> None:
        _BG.discard(f)
        if not f.cancelled():
            f.exception()          # mark retrieved: a failed refresh nobody awaits stays quiet
    fut.add_done_callback(_done)
    return fut


async def swr(key: str, ttl: float, produce: Callable[[], Awaitable[Any]],
              max_stale: float = 3600.0) -> Any:
    hit = CACHE.get(key)
    if hit:
        age = time.monotonic() - hit[0]
        if age < ttl:
            return hit[1]
        if age < max_stale:
            _run(key, produce)         # background refresh; errors are swallowed
            return hit[1]
    # shield: a caller that gives up (client disconnect) must not cancel the
    # producer the other waiters share.
    return await asyncio.shield(_run(key, produce))


def invalidate(prefix: str) -> None:
    """Forget every entry whose key starts with `prefix`; the next read recomputes."""
    for k in [k for k in CACHE if k.startswith(prefix)]:
        CACHE.pop(k, None)
    for k in [k for k in _INFLIGHT if k.startswith(prefix)]:
        _INFLIGHT.pop(k, None)


def clear() -> None:
    CACHE.clear()
    _INFLIGHT.clear()
