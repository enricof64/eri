# SPDX-License-Identifier: AGPL-3.0-only
"""Background workers: supervision and heartbeats (harness review 2026-10-13, #2).

Every long-running loop of brain-assist (scheduler, timers, approvals,
check-ins, WhatsApp poll, background jobs...) is started with `supervise()`:

- the loop body still catches its own errors per iteration (`try/except`
  around the work, so one bad row does not stop the loop);
- if the coroutine nevertheless returns or raises, the supervisor logs it and
  starts it again with an exponential backoff (1 s .. 5 min), instead of the
  task dying silently as before;
- the loop calls `beat(name)` once per iteration: `/health/deep` reports the
  age of the last heartbeat and fails (503) when a *critical* worker is stale
  or dead.

Cancelling the task (`stop_*` in the lifespan) stops the worker for good and
removes it from the registry.
"""
from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Dict, Optional

log = logging.getLogger("brain-assist.workers")

BACKOFF_MIN_S = 1.0
BACKOFF_MAX_S = 300.0
# A run that lasted this long is considered healthy: the backoff starts over.
HEALTHY_RUN_S = 60.0


@dataclass
class Worker:
    name: str
    stale_after: float
    critical: bool
    started: float
    last_beat: Optional[float] = None
    restarts: int = 0
    last_error: Optional[str] = None
    last_error_at: Optional[float] = None
    task: Optional[asyncio.Task] = None


_REG: Dict[str, Worker] = {}


def beat(name: str) -> None:
    """The worker `name` is alive (one iteration of its loop). Cheap: no I/O."""
    w = _REG.get(name)
    if w is not None:
        w.last_beat = time.time()


def _record(w: Worker, err: str) -> None:
    w.last_error, w.last_error_at = err[:120], time.time()


def supervise(name: str, factory: Callable[[], Awaitable[Any]], *, stale_after: float,
              critical: bool = False) -> asyncio.Task:
    """Run `factory()` forever on the running loop, restarting it with backoff
    when it returns or raises. Raises RuntimeError without a running loop
    (callers already handle that)."""
    loop = asyncio.get_running_loop()
    w = Worker(name, float(stale_after), bool(critical), time.time())

    async def run() -> None:
        delay = BACKOFF_MIN_S
        while True:
            t0 = time.monotonic()
            beat(name)
            try:
                await factory()
                log.error("worker %s: the loop returned, restarting in %.0f s", name, delay)
                _record(w, "returned")
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001 - the whole point: never die silently
                log.exception("worker %s: crashed, restarting in %.0f s", name, delay)
                _record(w, type(e).__name__)
            w.restarts += 1
            if time.monotonic() - t0 >= HEALTHY_RUN_S:
                delay = BACKOFF_MIN_S
            await asyncio.sleep(delay)
            delay = min(delay * 2, BACKOFF_MAX_S)

    task = loop.create_task(run(), name=f"worker:{name}")
    w.task = task
    _REG[name] = w

    def _done(t: asyncio.Task) -> None:
        if t.cancelled():
            if _REG.get(name) is w:
                del _REG[name]           # stopped on purpose (lifespan shutdown)
            return
        exc = t.exception()
        # unreachable in practice (the supervisor catches everything): kept so
        # a bug here is loud, and /health/deep shows the worker as dead
        log.error("worker %s: supervisor ended (%r)", name, exc)
        _record(w, type(exc).__name__ if exc else "ended")

    task.add_done_callback(_done)
    return task


def status(now: Optional[float] = None) -> Dict[str, Dict[str, Any]]:
    """Per worker: alive, heartbeat age, stale, critical, restarts, last error.
    No personal data (names of loops and exception classes only)."""
    now = time.time() if now is None else now
    out: Dict[str, Dict[str, Any]] = {}
    for name, w in sorted(_REG.items()):
        ref = w.last_beat if w.last_beat is not None else w.started
        age = max(0.0, now - ref)
        alive = w.task is not None and not w.task.done()
        out[name] = {"alive": alive, "critical": w.critical,
                     "last_beat_age_s": round(age, 1), "stale_after_s": w.stale_after,
                     "stale": (not alive) or age > w.stale_after, "restarts": w.restarts,
                     "last_error": w.last_error,
                     "last_error_age_s": (round(now - w.last_error_at, 1)
                                          if w.last_error_at else None)}
    return out


def reset() -> None:
    """Tests only: forget every worker (does not cancel tasks)."""
    _REG.clear()
