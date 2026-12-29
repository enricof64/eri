# SPDX-License-Identifier: MPL-2.0
"""The human gate (SPEC §854.11): a gated member pauses the run after its output until a person approves or rejects.

Each gate is keyed by (run, member) and carries the moment it opened (`since`): an answer must name both, so a fan-out with two
gated members never shares one wait, and a late or replayed answer to an earlier gate cannot decide a later one.
The wait is in memory (a restart fails the run, never resumes it by itself); there is NO automatic approval: when the time is up
the run fails with `crews.gate_timeout`. The person is told through the usual push (`notify`)."""
from __future__ import annotations

import asyncio
import os
import time
from typing import Any, Dict, List, Optional, Tuple

from ..errors import ApiError

_WAIT: Dict[Tuple[str, str], "asyncio.Future[Dict[str, str]]"] = {}
_INFO: Dict[Tuple[str, str], Dict[str, Any]] = {}
COMMENT_CHARS = 2000


def timeout_s() -> float:
    try:
        return max(5.0, min(86400.0, float(os.getenv("CREWS_GATE_TIMEOUT_S", "900"))))
    except ValueError:
        return 900.0


def pending(tid: str) -> List[Dict[str, Any]]:
    """The gates open on run `tid` (each `{slot, output, since, …}`)."""
    return [dict(v) for (t, _s), v in _INFO.items() if t == tid]


def open_all() -> List[Tuple[str, Dict[str, Any]]]:
    """Every open gate as `(run id, info)`: «Needs you» reads it and keeps only the runs the caller may see."""
    return [(t, dict(v)) for (t, _s), v in _INFO.items()]


async def wait(tid: str, slot: str, info: Dict[str, Any], timeout: Optional[float] = None) -> Dict[str, str]:
    key = (tid, slot)
    fut: "asyncio.Future[Dict[str, str]]" = asyncio.get_running_loop().create_future()
    _WAIT[key] = fut
    _INFO[key] = {**info, "slot": slot}
    try:
        return await asyncio.wait_for(fut, timeout=timeout or timeout_s())
    except asyncio.TimeoutError:
        raise ApiError(409, "crews.gate_timeout", "nobody answered the human gate in time; the run stopped (nothing was approved)")
    finally:
        _WAIT.pop(key, None)
        _INFO.pop(key, None)


def decide(tid: str, slot: str, since: Any, decision: str, comment: str = "") -> str:
    """`ok`, `closed` (no such open gate) or `stale` (a gate of that member is open but it is not the one the answer names)."""
    key = (tid, slot)
    fut, info = _WAIT.get(key), _INFO.get(key)
    if decision not in ("approve", "reject") or fut is None or fut.done() or info is None:
        return "closed"
    try:
        same = abs(float(info.get("since") or 0) - float(since)) < 1e-6
    except (TypeError, ValueError):
        same = False
    if not same:
        return "stale"
    fut.set_result({"decision": decision, "comment": " ".join(str(comment or "").split())[:COMMENT_CHARS]})
    return "ok"
