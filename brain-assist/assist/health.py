# SPDX-License-Identifier: AGPL-3.0-only
"""`GET /health/deep`: is brain-assist actually working (review 2026-10-13, #2).

`/health` stays the fast, static liveness probe of the Docker healthcheck. This
one checks, without authentication and without personal data:

- `workers`: every supervised background loop (`workers.py`) with the age of
  its last heartbeat; a critical one stale or dead fails the check;
- `db`: the SQLite stores answer `SELECT 1` (history, background jobs);
- `data`: the data directory accepts a write (full disk, read-only mount);
- `llm`: the LiteLLM endpoint answers (any HTTP status below 500). Down =
  `degraded` (200) unless `HEALTH_LLM_CRITICAL=1`.

HTTP 200 for `ok`/`degraded`, 503 for `fail`: the shape a blackbox probe or a
Healthchecks pinger needs (docs/brain-assist/SPEC.md, «Salute profonda»).
"""
from __future__ import annotations

import asyncio
import os
import time
from typing import Any, Awaitable, Callable, Dict, List

import httpx

from . import http, lifecycle, workers
from .config import settings

CHECK_TIMEOUT_S = 3.0
LLM_CACHE_S = 20.0
_LLM: Dict[str, Any] = {"at": 0.0, "out": None}


def _flag(name: str) -> bool:
    return os.getenv(name, "0").strip().lower() in ("1", "true", "yes", "on")


async def _timed(fn: Callable[[], Any]) -> Dict[str, Any]:
    """Run a blocking check in a thread with a timeout: a locked database must
    not freeze the event loop that answers the probe."""
    t0 = time.perf_counter()
    try:
        await asyncio.wait_for(asyncio.to_thread(fn), timeout=CHECK_TIMEOUT_S)
        return {"ok": True, "ms": round((time.perf_counter() - t0) * 1000)}
    except asyncio.TimeoutError:
        return {"ok": False, "error": "timeout"}
    except Exception as e:  # noqa: BLE001 - reported, never raised
        return {"ok": False, "error": type(e).__name__}


def _history_select() -> None:
    from .history import service as history
    history.store().execute("SELECT 1")


def _bg_select() -> None:
    from . import bgtasks
    bgtasks._exec("SELECT 1")


def _data_dir() -> str:
    from . import bgtasks
    return os.path.dirname(os.path.abspath(bgtasks._cfg()["store"]))


def _data_write() -> None:
    path = os.path.join(_data_dir(), f".health-{os.getpid()}")
    with open(path, "w") as f:
        f.write(str(time.time()))
    os.remove(path)


async def _llm(now: float) -> Dict[str, Any]:
    if _LLM["out"] is not None and now - _LLM["at"] < LLM_CACHE_S:
        return _LLM["out"]
    s = settings()
    t0 = time.perf_counter()
    hdr = {"Authorization": f"Bearer {s.litellm_key}"} if s.litellm_key else {}
    try:
        r = await http.client().get(f"{s.litellm_base}/models", headers=hdr, timeout=CHECK_TIMEOUT_S)
        out: Dict[str, Any] = {"ok": r.status_code < 500, "status": r.status_code,
                               "ms": round((time.perf_counter() - t0) * 1000)}
    except httpx.HTTPError as e:
        out = {"ok": False, "error": type(e).__name__}
    _LLM.update(at=now, out=out)
    return out


async def deep() -> tuple:
    """(http status, body)."""
    now = time.time()
    checks: Dict[str, Awaitable[Dict[str, Any]]] = {
        "db.history": _timed(_history_select), "db.background": _timed(_bg_select),
        "data": _timed(_data_write), "llm": _llm(now)}
    results = dict(zip(checks, await asyncio.gather(*checks.values())))
    ws = workers.status(now)
    failing: List[str] = [f"worker:{n}" for n, w in ws.items() if w["critical"] and w["stale"]]
    failing += [k for k in ("db.history", "db.background", "data") if not results[k]["ok"]]
    degraded: List[str] = [f"worker:{n}" for n, w in ws.items() if not w["critical"] and w["stale"]]
    if not results["llm"]["ok"]:
        (failing if _flag("HEALTH_LLM_CRITICAL") else degraded).append("llm")
    status = "fail" if failing else ("degraded" if degraded else "ok")
    from . import __version__, voice_metrics, warmcache
    body: Dict[str, Any] = {"status": status, "version": __version__, "failing": failing,
                            "degraded": degraded, "checks": results, "workers": ws,
                            "lifecycle": lifecycle.snapshot(),
                            # SPEC §224: counters only, they never change `status`
                            "voice": {"shadow_partials": voice_metrics.COUNTERS.snapshot(),
                                      "warm_calendar": dict(warmcache.STATS)}}
    return (503 if failing else 200), body


def reset() -> None:
    """Tests only."""
    _LLM.update(at=0.0, out=None)
