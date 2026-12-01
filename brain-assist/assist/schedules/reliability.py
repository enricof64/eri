# SPDX-License-Identifier: AGPL-3.0-only
"""Reliability of unattended runs (SPEC §424): overlap, catch-up, backoff with jitter, one notice per
failure streak, protection of the local model, a visible per-person daily cap.

Every function is inert while its flag is off (`runner` then behaves exactly as before). Flags are read at call
time (tests monkeypatch the environment): `AGENT_CHECKS_ENABLED` (overlap, background wait, daily warning),
`AGENT_SCHEDULE_CATCHUP`, `AGENT_SCHEDULE_BACKOFF`.
"""
from __future__ import annotations

import asyncio
import logging
import os
import random
import time
from typing import Any, Dict, Optional, Set, Tuple

from . import store

log = logging.getLogger("brain-assist.schedules")

BACKOFF_FIRST_S = 15 * 60
BACKOFF_MAX_S = 4 * 3600
JITTER = 0.2
MERGE_COUNT_CAP = 500


def _flag(name: str) -> bool:
    return os.getenv(name, "").strip().lower() in ("1", "true", "yes", "on")


def _num(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, default))
    except ValueError:
        return default


def catchup_enabled() -> bool:
    return _flag("AGENT_SCHEDULE_CATCHUP")


def backoff_enabled() -> bool:
    return _flag("AGENT_SCHEDULE_BACKOFF")


def guards_enabled() -> bool:
    """Overlap, background-lane wait and the daily warning ride on the checks flag."""
    return _flag("AGENT_CHECKS_ENABLED")


# ── overlap ─────────────────────────────────────────────────────────────────

def overlaps(sch: Dict[str, Any]) -> bool:
    """A run of this schedule is still queued or running: the new slot is skipped (no stacking)."""
    return guards_enabled() and store.open_runs(sch["id"]) > 0


# ── catch-up ────────────────────────────────────────────────────────────────

def catchup_window_s() -> float:
    return _num("AGENT_SCHEDULE_CATCHUP_MAX_H", 24) * 3600


def merges(late: float, grace: float) -> bool:
    """A slot later than the grace period still runs (once) when it is inside the catch-up window."""
    return catchup_enabled() and grace < late <= catchup_window_s()


def missed_slots(next_run: float, now: float, cron_next) -> int:
    """How many slots fall in [next_run, now] (they run as ONE run)."""
    n, t = 1, float(next_run)
    while n < MERGE_COUNT_CAP:
        t2 = cron_next(t)
        if t2 is None or t2 > now:
            break
        n, t = n + 1, t2
    return n


# ── backoff ─────────────────────────────────────────────────────────────────

def delay_s(failures: int, rng: Optional[random.Random] = None) -> float:
    """15 min after the first failure, doubling to 4 h, ±20% jitter."""
    base = min(BACKOFF_MAX_S, BACKOFF_FIRST_S * (2 ** max(0, failures - 1)))
    r = (rng or random).uniform(-JITTER, JITTER)
    return base * (1 + r)


def blocked_until(sch: Dict[str, Any], now: float) -> Optional[float]:
    if not backoff_enabled():
        return None
    until = sch.get("backoff_until")
    return float(until) if until and float(until) > now else None


def on_result(sch: Dict[str, Any], status: str, now: float, rng: Optional[random.Random] = None) -> bool:
    """Record a finished run. Returns whether the person is told about it: always true unless the backoff flag is
    on and this failure is not the first of its streak (one notice per streak). A success resets the streak."""
    if not backoff_enabled() or status == "skipped":
        return True
    if status == "ok":
        if sch.get("failures") or sch.get("backoff_until"):
            store.update(sch["id"], {"failures": 0, "backoff_until": None}, touch=False)
        return True
    cur = store.get(sch["id"]) or sch
    n = int(cur.get("failures") or 0) + 1
    wait = delay_s(n, rng)
    fields: Dict[str, Any] = {"failures": n, "backoff_until": now + wait}
    nxt = cur.get("next_run")
    if cur.get("enabled") and (nxt is None or float(nxt) > now + wait):
        fields["next_run"] = now + wait                  # the retry comes sooner than the next slot
    store.update(sch["id"], fields, touch=False)
    return n == 1


# ── the local model ─────────────────────────────────────────────────────────

async def wait_idle(max_wait: Optional[float] = None, poll: float = 2.0) -> float:
    """Unattended runs do not start while a person is waiting on the model (bounded: after the limit they go on,
    the background lane still yields to interactive calls). Returns the seconds waited."""
    if not guards_enabled():
        return 0.0
    from .. import llm
    limit = _num("AGENT_BG_WAIT_S", 120) if max_wait is None else max_wait
    t0 = time.monotonic()
    while llm.interactive_busy() and time.monotonic() - t0 < limit:
        await asyncio.sleep(poll)
    return time.monotonic() - t0


# ── daily cap: a visible warning, never a throttle ──────────────────────────

_WARNED: Dict[str, str] = {}


def daily_cap() -> int:
    return int(_num("AGENT_UNATTENDED_RUNS_PER_DAY", 24))


def over_cap(owner: str, now: float) -> Tuple[bool, int]:
    n = store.runs_since(owner, now - 86400)
    return n > daily_cap(), n


def should_warn(owner: str, now: float) -> Tuple[bool, int]:
    """True once per owner and calendar day while the cap is exceeded."""
    if not guards_enabled():
        return False, 0
    over, n = over_cap(owner, now)
    day = time.strftime("%Y-%m-%d", time.gmtime(now))
    if not over or _WARNED.get(owner) == day:
        return False, n
    _WARNED[owner] = day
    return True, n


def reset_warnings() -> None:
    """Tests only."""
    _WARNED.clear()
