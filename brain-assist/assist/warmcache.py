# SPDX-License-Identifier: AGPL-3.0-only
"""Warm read cache for the calendar prefetch of voice turns (SPEC §224).

``calendar_list`` (0.6-0.7 s) and ``agenda_brief`` (2.2 s) are prefetched on
the critical path of the first LLM call. When the voice socket opens, the same
calls are started in the background (``warm``) and the prefetch of the first
turn reuses them (``exec_cached``).

* Warmed only for a personal-scope principal (no work space): design §3.9
  says «owner scope». A work-space turn is simply not warmed.
* Whole tool results are cached, produced by the SAME ``_exec_tool`` the
  prefetch runs (space, timeouts, untrusted wrapping unchanged), and only when
  they succeeded.
* Key: person, user scope, space id, tool, canonical args (+ today's date).
  Never shared between people or spaces.
* TTL after completion (``VOICE_WARM_TTL_S``, default 45 s); an in-flight warm
  is awaited for at most ``AWAIT_S`` and then the real call is made.
* ``invalidate()`` (any calendar or task write) forgets everything: the
  calendar is shared inside a family.
* A failure of the calendar service is never cached: the caller runs the call
  exactly as before.

``VOICE_WARM_CALENDAR=1`` turns it on (default off).
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from datetime import date, datetime
from typing import Any, Awaitable, Callable, Dict, Optional, Tuple

log = logging.getLogger("brain-assist.warmcache")

TOOLS = ("calendar_list", "agenda_brief")
MAX_ENTRIES = 64
AWAIT_S = 3.0
STATS: Dict[str, int] = {"hits": 0, "inflight_hits": 0, "misses": 0, "warms": 0, "invalidations": 0}

# key -> [task, expires_at (monotonic) or None while in flight]
_CACHE: Dict[Tuple[str, ...], list] = {}
_clock: Callable[[], float] = time.monotonic


def enabled() -> bool:
    return os.getenv("VOICE_WARM_CALENDAR", "0").strip().lower() in ("1", "true", "yes", "on")


def ttl_s() -> float:
    try:
        return max(1.0, float(os.getenv("VOICE_WARM_TTL_S", "45")))
    except ValueError:
        return 45.0


def _today() -> date:
    """Today in the home timezone: the same day the router uses for its prefetch."""
    from zoneinfo import ZoneInfo

    from .config import settings
    return datetime.now(ZoneInfo(settings().timezone)).date()


def _key(p: Any, name: str, args: Dict[str, Any]) -> Tuple[str, ...]:
    from . import spaces
    return (str(getattr(p, "user_id", "")), str(spaces.person(p)), str(spaces.space_id(p) or ""),
            name, json.dumps(args or {}, sort_keys=True, default=str), _today().isoformat())


def invalidate() -> None:
    """A calendar or task write: forget everything (in-flight included)."""
    if _CACHE:
        STATS["invalidations"] += 1
    _CACHE.clear()


def reset() -> None:
    """Tests only."""
    _CACHE.clear()
    for k in STATS:
        STATS[k] = 0


def _prune() -> None:
    now = _clock()
    for k in [k for k, (_t, exp) in _CACHE.items() if exp is not None and exp <= now]:
        _CACHE.pop(k, None)
    while len(_CACHE) >= MAX_ENTRIES:
        _CACHE.pop(next(iter(_CACHE)), None)


def _fresh(key: Tuple[str, ...]) -> Optional[list]:
    ent = _CACHE.get(key)
    if ent is None:
        return None
    if ent[1] is not None and ent[1] <= _clock():
        _CACHE.pop(key, None)
        return None
    return ent


def _start(key: Tuple[str, ...], runner: Awaitable) -> "asyncio.Task":
    _prune()
    task = asyncio.ensure_future(runner)
    ent = [task, None]
    _CACHE[key] = ent

    def done(t: "asyncio.Task") -> None:
        ok = False
        try:
            if not t.cancelled() and t.exception() is None:
                res = t.result()
                ok = bool(res[3]) and not (res[5] or {}).get("err")
        except Exception:  # noqa: BLE001
            ok = False
        if _CACHE.get(key) is ent:
            if ok:
                ent[1] = _clock() + ttl_s()
            else:
                _CACHE.pop(key, None)       # failures are never cached
    task.add_done_callback(done)
    return task


def _retag(res: tuple, call: dict, ms: int) -> tuple:
    _cid, name, out, ok, _ms, entry = res
    return (call.get("id") or "", name, out, ok, ms, {**entry, "warm": True})


async def exec_cached(ctx: Any, call: dict, runner: Callable[[Any, dict], Awaitable[tuple]]) -> tuple:
    """``runner(ctx, call)`` (the orchestrator's ``_exec_tool``), through the
    cache for the calendar tools. Identical to ``runner`` when the cache is
    off, the tool is not cached, or anything about the cache fails."""
    fn = call.get("function") or {}
    name = fn.get("name", "")
    if not enabled() or name not in TOOLS:
        return await runner(ctx, call)
    try:
        args = json.loads(fn.get("arguments") or "{}")
        key = _key(ctx.principal, name, args if isinstance(args, dict) else {})
    except Exception:  # noqa: BLE001
        return await runner(ctx, call)
    t0 = time.perf_counter()
    ent = _fresh(key)
    if ent is not None:
        inflight = ent[1] is None
        try:
            res = await asyncio.wait_for(asyncio.shield(ent[0]), AWAIT_S)
            if res[3] and not (res[5] or {}).get("err"):
                STATS["inflight_hits" if inflight else "hits"] += 1
                return _retag(res, call, round((time.perf_counter() - t0) * 1000))
        except asyncio.CancelledError:
            if not ent[0].cancelled():
                raise
        except Exception:  # noqa: BLE001 — the warm failed or took too long: do the real call
            pass
    STATS["misses"] += 1
    return await runner(ctx, call)


def warm(p: Any, sess: Any, runner_factory: Callable[[], Callable[[Any, dict], Awaitable[tuple]]]) -> int:
    """Start the default calendar reads for this person in the background
    (idempotent: a fresh or in-flight entry is left alone). Returns how many
    were started. Never raises."""
    if not enabled() or getattr(p, "space", None) is not None:
        return 0                    # personal scope only (design §3.9): not a work space
    started = 0
    try:
        from . import router
        from .tools import REGISTRY, ToolContext
        runner = runner_factory()
        calls = [("agenda_brief", {})]
        calls += [(n, a) for n, a in router._prefetch("agenda", ["calendar"], _today()) if n == "calendar_list"]
        for i, (name, args) in enumerate(calls):
            if name not in REGISTRY:
                continue
            key = _key(p, name, args)
            if _fresh(key) is not None:
                continue
            call = {"id": f"warm{i}", "function": {"name": name, "arguments": json.dumps(args)}}
            ctx = ToolContext(principal=p, session=sess, turn_id="")
            _start(key, runner(ctx, call))
            STATS["warms"] += 1
            started += 1
    except Exception:  # noqa: BLE001
        log.exception("calendar warm-up not started")
    return started
