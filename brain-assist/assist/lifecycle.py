# SPDX-License-Identifier: MPL-2.0
"""Process lifecycle: what a deploy may cut, and how many times it did (SPEC §217).

One uvicorn process, `--workers 1` (the session state is in its memory). This
module is the single place that knows:

- **draining**: set the instant the process receives SIGTERM (`serve.py`), long
  before uvicorn runs the lifespan shutdown. Streams and sockets read it.
- **active work**: `active()` counts the turns a restart would cut (running,
  detached, phone-suspended, API streams). The idle-aware deploy script
  (`scripts/deploy-when-idle.sh`) polls it through `/health`.
- **restart counters**, persisted in a small JSON file in the data volume so
  they survive the very restarts they count: `restarts`, `unclean_restarts`
  (the previous process never reached the end of its shutdown: a SIGKILL, an
  OOM, a host reset), `interrupted_turns`, `suspended_at_shutdown` and
  `action_result_without_pending` (a phone answer that found no suspended turn;
  the gate of docs/design/2026-11-15-resilient-session-state.md for persisting
  suspended turns).
- **event-loop lag**: a worker that measures how late `asyncio.sleep` wakes,
  and warns (one JSON line, throttled) when the loop stayed blocked longer than
  `LOOP_LAG_WARN_MS` (default 50), naming the route templates in flight.

Nothing here stores conversation content: counters and timestamps only.
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import tempfile
import threading
import time
from collections import deque
from typing import Any, Deque, Dict, Iterator, Optional

log = logging.getLogger("brain-assist.lifecycle")

# Seconds of the container's stop grace the shutdown never spends: stopping the
# workers, closing the HTTP client, the interpreter exit.
GRACE_MARGIN_S = 8.0
LAG_INTERVAL_S = 0.5
LAG_WINDOW = 120                      # samples kept: a minute at LAG_INTERVAL_S

_COUNTERS = ("restarts", "unclean_restarts", "interrupted_turns",
             "suspended_at_shutdown", "action_result_without_pending",
             # SPEC §219 (ASSIST_SUSPENDED_TURNS): suspensions written, resumed after a
             # restart by the phone's late answer, and expired (their conversation got the note)
             "suspended_saved", "suspended_resumed", "suspended_expired")

_lock = threading.Lock()
_data: Dict[str, Any] = {}
_drain_mono: Optional[float] = None   # time.monotonic() at the first SIGTERM
_api_turns = 0                        # OpenAI-compatible requests running a turn
_streams: Dict[str, int] = {}         # long-lived streams by kind (ERI Code events)
_lag: Deque[float] = deque(maxlen=LAG_WINDOW)
_lag_max_ms = 0.0
_lag_task: Optional["asyncio.Task[None]"] = None
LAG_WARN_EVERY_S = 10.0               # at most one blocked-loop warning per this many seconds
_lag_warn_at: Optional[float] = None  # time.monotonic() of the last warning
_lag_warn_skipped = 0                 # samples over the threshold not logged since then


# ── configuration (all in seconds, all optional) ───────────────────────────
def _env_float(name: str, default: float) -> float:
    try:
        return max(0.0, float(os.getenv(name, str(default))))
    except ValueError:
        return default


def graceful_s() -> float:
    """`SHUTDOWN_GRACEFUL_S` (default 15): how long uvicorn lets open HTTP
    streams run after SIGTERM before it cancels them and runs the lifespan
    shutdown (`--timeout-graceful-shutdown`)."""
    return _env_float("SHUTDOWN_GRACEFUL_S", 15.0)


def stop_grace_s() -> float:
    """`STOP_GRACE_S` (default 45): the container's `stop_grace_period`, which
    this process cannot read. Everything below must fit inside it."""
    return _env_float("STOP_GRACE_S", 45.0)


# ── draining ────────────────────────────────────────────────────────────────
def mark_draining() -> None:
    """SIGTERM arrived. Safe from a signal handler: one assignment, no logging."""
    global _drain_mono
    if _drain_mono is None:
        _drain_mono = time.monotonic()


def draining() -> bool:
    return _drain_mono is not None


def since_drain() -> float:
    return 0.0 if _drain_mono is None else time.monotonic() - _drain_mono


def stream_deadline_passed() -> bool:
    """True a few seconds before uvicorn cancels the open streams: the moment
    a stream that is still working must say goodbye itself."""
    return draining() and since_drain() >= max(1.0, graceful_s() - 3.0)


def remaining() -> float:
    """Seconds of the container's stop grace still usable by the shutdown: the
    grace, minus the cleanup margin, minus what has passed since SIGTERM (a
    launcher that never saw SIGTERM is assumed to have spent uvicorn's whole
    timeout). EVERY wait of the shutdown is capped by this, not just the turn
    drain: past the grace Docker's SIGKILL skips the cleanup."""
    spent = since_drain() if draining() else graceful_s()
    return max(0.0, stop_grace_s() - GRACE_MARGIN_S - spent)


def drain_budget() -> float:
    """Seconds `turns.drain` may wait: `TURN_DRAIN_S`, never more than
    `remaining()` (so a host that still sets TURN_DRAIN_S=30 cannot run the
    process into SIGKILL)."""
    from . import turns
    wanted = turns.drain_seconds()
    left = remaining()
    if wanted > left:
        log.warning("shutdown: TURN_DRAIN_S=%.0f does not fit the %.0f s stop grace "
                    "(%.0f s left after SIGTERM and the margin): waiting %.0f s",
                    wanted, stop_grace_s(), left, left)
        return left
    return wanted


# ── active work ─────────────────────────────────────────────────────────────
@contextlib.contextmanager
def api_turn() -> Iterator[None]:
    """An OpenAI-compatible request is running a turn (stream or not)."""
    global _api_turns
    _api_turns += 1
    try:
        yield
    finally:
        _api_turns -= 1


@contextlib.contextmanager
def stream(kind: str) -> Iterator[None]:
    """A long-lived viewer stream (ERI Code events): reported, never counted as
    a turn, or an open screen would stop the idle-aware deploy forever."""
    _streams[kind] = _streams.get(kind, 0) + 1
    try:
        yield
    finally:
        _streams[kind] = max(0, _streams.get(kind, 1) - 1)


def active() -> Dict[str, Any]:
    """What a restart would cut right now, from the live registries. Integers
    only: `/health` is unauthenticated."""
    from . import turns
    seen: set = set()
    running = suspended = detached = 0
    runs = list(turns._RUNS.values())
    for c in list(turns._CONNS):
        r = getattr(c, "run", None)
        t = getattr(c, "turn_task", None)
        if r is not None and (r.pending is not None or (t is not None and not t.done())):
            runs.append(r)
    for r in runs:
        if id(r) in seen or r.finished:
            continue
        seen.add(id(r))
        if r.pending is not None:
            suspended += 1
        else:
            running += 1
        if r.conn is None:
            detached += 1
    return {"active_turns": running + suspended + _api_turns, "running": running,
            "suspended": suspended, "detached": detached, "api": _api_turns,
            "open_streams": sum(_streams.values()), "draining": draining()}


_report: Dict[str, Any] = {}


def report_drain_start() -> Dict[str, Any]:
    """Once per process, on the loop, as soon as the shutdown starts: what was
    in flight (voice sockets are still open here, closed a moment later by
    uvicorn) and the one-line log. Counts the suspended turns that will never
    be answered. Idempotent."""
    if _report:
        return _report
    a = active()
    _report.update({k: a[k] for k in ("active_turns", "running", "suspended", "detached",
                                      "api", "open_streams")})
    log.warning("shutdown: SIGTERM with %s", _report)
    if a["suspended"]:
        bump("suspended_at_shutdown", a["suspended"])
    return _report


def drain_report() -> Dict[str, Any]:
    return dict(_report)


# ── persisted counters ──────────────────────────────────────────────────────
def _path() -> str:
    from . import datadir
    return os.getenv("LIFECYCLE_STORE") or os.path.join(datadir.data_dir(), "lifecycle.json")


def _save() -> None:
    """temp + rename; never raises (a read-only volume only costs the counters)."""
    path = _path()
    try:
        d = os.path.dirname(path) or "."
        fd, tmp = tempfile.mkstemp(prefix=".lifecycle-", dir=d)
        try:
            with os.fdopen(fd, "w") as f:
                json.dump(_data, f)
            os.replace(tmp, path)
        except BaseException:
            with contextlib.suppress(OSError):
                os.unlink(tmp)
            raise
    except Exception:  # noqa: BLE001
        log.warning("lifecycle: counters not written to %s", path, exc_info=True)


def startup() -> None:
    """At the top of the lifespan: read the counters, tell a clean previous
    shutdown from a killed one, count this start."""
    global _data
    prev: Dict[str, Any] = {}
    try:
        with open(_path()) as f:
            loaded = json.load(f)
        prev = loaded if isinstance(loaded, dict) else {}
    except (OSError, ValueError):
        prev = {}
    with _lock:
        _data = {k: int(prev.get(k) or 0) for k in _COUNTERS}
        _data["restarts"] += 1
        killed = bool(prev.get("running")) and not prev.get("clean")
        if killed:
            _data["unclean_restarts"] += 1
        _data.update(running=True, clean=False, started_at=int(time.time()),
                     previous_clean=(not killed) if prev else None)
        _save()
    if killed:
        log.warning("lifecycle: the previous process never finished its shutdown (killed?)")


def bump(name: str, n: int = 1) -> None:
    if name not in _COUNTERS:
        raise ValueError(name)
    with _lock:
        _data[name] = int(_data.get(name) or 0) + n
        _save()


def mark_clean(summary: Optional[Dict[str, Any]] = None) -> None:
    """The last line of the lifespan shutdown: the next start reads `clean`."""
    with _lock:
        _data.update(running=False, clean=True, stopped_at=int(time.time()))
        if summary:
            _data["last_shutdown"] = summary
        _save()


def counters() -> Dict[str, Any]:
    with _lock:
        return {k: int(_data.get(k) or 0) for k in _COUNTERS}


# ── event-loop lag ──────────────────────────────────────────────────────────
def lag_sample(ms: float) -> None:
    global _lag_max_ms
    _lag.append(ms)
    _lag_max_ms = max(_lag_max_ms, ms)


def lag_warn_ms() -> float:
    """`LOOP_LAG_WARN_MS` (default 50; 0 = never warn)."""
    return _env_float("LOOP_LAG_WARN_MS", 50.0)


def lag_warn(ms: float) -> bool:
    """A sample over `LOOP_LAG_WARN_MS`: one warning line with the routes in
    flight (templates only, from `access_log`), at most one per
    `LAG_WARN_EVERY_S`; the samples in between are counted in `skipped`.
    Returns True when it logged. Never raises."""
    global _lag_warn_at, _lag_warn_skipped
    limit = lag_warn_ms()
    if limit <= 0 or ms < limit:
        return False
    now = time.monotonic()
    if _lag_warn_at is not None and now - _lag_warn_at < LAG_WARN_EVERY_S:
        _lag_warn_skipped += 1
        return False
    try:
        from . import access_log
        line = {"event": "loop_blocked", "lag_ms": round(ms, 1), "threshold_ms": limit,
                "skipped": _lag_warn_skipped, "interval_s": LAG_INTERVAL_S,
                "inflight": access_log.inflight(), "loop_lag": lag_stats()}
        log.warning(json.dumps(line, separators=(",", ":")))
    except Exception:  # noqa: BLE001 — a measurement must never stop the sampler
        return False
    _lag_warn_at, _lag_warn_skipped = now, 0
    return True


def lag_stats() -> Dict[str, Any]:
    s = sorted(_lag)
    if not s:
        return {"samples": 0}
    p99 = s[min(len(s) - 1, int(len(s) * 0.99))]
    return {"samples": len(s), "last_ms": round(_lag[-1], 1), "p99_ms": round(p99, 1),
            "max_ms": round(s[-1], 1), "max_since_start_ms": round(_lag_max_ms, 1)}


async def _lag_loop() -> None:
    from . import workers
    while True:
        t0 = time.perf_counter()
        await asyncio.sleep(LAG_INTERVAL_S)
        ms = max(0.0, (time.perf_counter() - t0 - LAG_INTERVAL_S) * 1000)
        lag_sample(ms)
        lag_warn(ms)
        workers.beat("loop_lag")


def start_lag_monitor() -> None:
    """`LOOP_LAG_WORKER=0` turns it off (tests)."""
    global _lag_task
    if os.getenv("LOOP_LAG_WORKER", "1") in ("0", "false", "no"):
        return
    if _lag_task is not None and not _lag_task.done():
        return
    from . import workers
    try:
        _lag_task = workers.supervise("loop_lag", _lag_loop, stale_after=30, critical=False)
    except RuntimeError:
        return


async def stop_lag_monitor() -> None:
    global _lag_task
    if _lag_task is not None:
        _lag_task.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await _lag_task
        _lag_task = None


def snapshot() -> Dict[str, Any]:
    """The `lifecycle` block of `/health/deep`."""
    return {**active(), "counters": counters(), "loop_lag": lag_stats(),
            "graceful_s": graceful_s(), "stop_grace_s": stop_grace_s()}


def reset() -> None:
    """Tests only."""
    global _drain_mono, _api_turns, _lag_max_ms, _data, _lag_warn_at, _lag_warn_skipped
    _drain_mono, _api_turns, _lag_max_ms, _data = None, 0, 0.0, {}
    _lag_warn_at, _lag_warn_skipped = None, 0
    _streams.clear()
    _lag.clear()
    _report.clear()
