# SPDX-License-Identifier: MPL-2.0
"""`GET /health/deep`: is brain-assist actually working (review 2026-10-13, #2).

`/health` stays the fast, static liveness probe of the Docker healthcheck. This
one checks, without authentication and without personal data:

- `workers`: every supervised background loop (`workers.py`) with the age of
  its last heartbeat; a critical one stale or dead fails the check;
- `db`: the SQLite stores answer `SELECT 1` (history, background jobs);
- `data`: the data directory accepts a write (full disk, read-only mount);
- `llm`: the LiteLLM endpoint answers (any HTTP status below 500) AND each
  configured model really generates (a tiny, thinking-off completion; any
  4xx/5xx fails it and the alias is named: `llm:<alias>`; reliability audit
  2026-12-04, R4: `/models` stayed green while a key had lost access to the
  model and llama-swap could not start the backend). Down = `degraded` (200)
  unless `HEALTH_LLM_CRITICAL=1`.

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
# The generation probe costs a real (tiny) completion and may wake a model: a
# long cache keeps a 1-minute pinger from loading/swapping GPUs, and its own
# timeout leaves room for a cold load.
GEN_CACHE_S = float(os.getenv("HEALTH_GEN_CACHE_S", "300"))
GEN_TIMEOUT_S = float(os.getenv("HEALTH_GEN_TIMEOUT_S", "30"))
_LLM_LOCKS: "Dict[Any, asyncio.Lock]" = {}   # one probe at a time per event loop: a burst after the cache expires must not fan out
GEN_FAIL_CACHE_S = float(os.getenv("HEALTH_GEN_FAIL_CACHE_S", "30"))   # a failure is re-probed sooner
_LLM: Dict[str, Any] = {"at": 0.0, "out": None}
_GEN: Dict[str, Dict[str, Any]] = {}   # alias -> {"at": float, "out": dict}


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


def _probe_models() -> List[str]:
    """The distinct models brain-assist generates with (chat default and batch role), or the
    comma list in HEALTH_GEN_MODELS. Deduplicated; paid (BYOK) models are never probed: it would
    spend the user's money. Probing two aliases of ONE local model costs no swap; if your two
    roles are different models of one swap group, list only the one you want in HEALTH_GEN_MODELS
    so the probe cannot make the GPUs swap back and forth."""
    from .llm import _is_cloud
    s = settings()
    forced = [m.strip() for m in os.getenv("HEALTH_GEN_MODELS", "").split(",") if m.strip()]
    out: List[str] = []
    for m in (forced or [s.model_default, s.batch_model]):
        if m and m not in out and not _is_cloud(m):
            out.append(m)
    return out


async def _gen_probe(alias: str, now: float) -> Dict[str, Any]:
    """One tiny completion with thinking off. Success = HTTP 200 (a reasoning model may
    legitimately return an empty `content`); any 4xx/5xx or transport error = failed."""
    c = _GEN.get(alias)
    if c and now - c["at"] < (GEN_CACHE_S if c["out"].get("ok") else min(GEN_CACHE_S, GEN_FAIL_CACHE_S)):
        return c["out"]
    from brain_core import model_roles
    s = settings()
    hdr = {"Authorization": f"Bearer {s.litellm_key}"} if s.litellm_key else {}
    body = {"model": alias, "messages": [{"role": "user", "content": "ok"}], "max_tokens": 4,
            "temperature": 0, "stream": False,
            "chat_template_kwargs": model_roles.thinking_kwargs("off")}
    t0 = time.perf_counter()
    try:
        r = await http.client().post(f"{s.litellm_base}/chat/completions", json=body, headers=hdr,
                                     timeout=GEN_TIMEOUT_S)
        out: Dict[str, Any] = {"ok": r.status_code == 200, "status": r.status_code,
                               "ms": round((time.perf_counter() - t0) * 1000)}
    except httpx.HTTPError as e:
        out = {"ok": False, "error": type(e).__name__}
    _GEN[alias] = {"at": now, "out": out}
    return out


async def _llm(now: float) -> Dict[str, Any]:
    if _LLM["out"] is not None and now - _LLM["at"] < LLM_CACHE_S:
        return _LLM["out"]
    loop = asyncio.get_running_loop()
    async with _LLM_LOCKS.setdefault(loop, asyncio.Lock()):
        if _LLM["out"] is not None and now - _LLM["at"] < LLM_CACHE_S:
            return _LLM["out"]       # filled by a call that held the lock before us
        return await _llm_probe(now)


async def _llm_probe(now: float) -> Dict[str, Any]:
    s = settings()
    t0 = time.perf_counter()
    hdr = {"Authorization": f"Bearer {s.litellm_key}"} if s.litellm_key else {}
    try:
        r = await http.client().get(f"{s.litellm_base}/models", headers=hdr, timeout=CHECK_TIMEOUT_S)
        out: Dict[str, Any] = {"ok": r.status_code < 500, "status": r.status_code,
                               "ms": round((time.perf_counter() - t0) * 1000)}
    except httpx.HTTPError as e:
        out = {"ok": False, "error": type(e).__name__}
    if out["ok"]:
        aliases = _probe_models()
        probes = await asyncio.gather(*[_gen_probe(a, now) for a in aliases])
        out["models"] = dict(zip(aliases, probes))
        bad = [a for a, p in out["models"].items() if not p["ok"]]
        if bad:
            out["ok"] = False
            out["failed_models"] = bad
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
        # name the alias that failed: "llm:<base-alias>", plain "llm" when the proxy itself is down
        names = [f"llm:{a}" for a in results["llm"].get("failed_models", [])] or ["llm"]
        (failing if _flag("HEALTH_LLM_CRITICAL") else degraded).extend(names)
    from .code import key_access
    # 19/12: a Code model the runner's LiteLLM key does not allow (alias_check's periodic doctor fills it)
    degraded += [f"code_key:{x}" for x in key_access.status()["problems"]]
    from . import mail_intake
    try:        # audit 26/12: owner intake was dead for two weeks and nothing said so; counts and codes only
        intake = await asyncio.wait_for(asyncio.to_thread(mail_intake.health, now), timeout=CHECK_TIMEOUT_S)
    except Exception as e:  # noqa: BLE001 - reported, never raised
        intake = {"warnings": [], "error": type(e).__name__}
    degraded += [f"mail_intake:{w.split(':', 1)[0]}" for w in intake.get("warnings", [])]
    status = "fail" if failing else ("degraded" if degraded else "ok")
    from . import __version__, warmcache
    from . import voice as _voice
    body: Dict[str, Any] = {"status": status, "version": __version__, "failing": failing,
                            "degraded": degraded, "checks": results, "workers": ws,
                            "lifecycle": lifecycle.snapshot(),
                            # SPEC §224: counters only, they never change `status`
                            "voice": {"shadow_partials": _voice.COUNTERS.snapshot(),
                                      "warm_calendar": dict(warmcache.STATS)}}
    if intake.get("enabled"):
        body["mail_intake"] = intake
    from . import websearch
    ws_status = websearch.status()      # SPEC §931: names and numbers, never changes `status`
    if ws_status:
        body["web_search"] = ws_status
    return (503 if failing else 200), body


_STARTED = time.time()


def metrics_text() -> str:
    """`GET /metrics` (reliability audit A10): Prometheus text, counts and states only. It READS the
    caches of `/health/deep` and never probes (a scrape every 15 s must not wake a GPU model)."""
    from brain_core import prom
    now = time.time()
    snap = lifecycle.snapshot()
    ws = workers.status(now)
    m = [("assist_up", "gauge", "1 while the process answers", [(None, 1)]),
         ("assist_uptime_seconds", "gauge", "seconds since process start", [(None, now - _STARTED)]),
         ("assist_active_turns", "gauge", "turns a restart would cut now", [(None, snap["active_turns"])]),
         ("assist_draining", "gauge", "1 while a graceful shutdown is draining", [(None, 1 if snap["draining"] else 0)]),
         ("assist_event_loop_lag_max_ms", "gauge", "worst event loop lag seen",
          [(None, (snap.get("loop_lag") or {}).get("max_ms") or 0)])]
    m.append(("assist_lifecycle_total", "counter", "lifecycle counters (restarts, interrupted turns...)",
              [({"name": k}, v) for k, v in sorted(snap["counters"].items())]))
    m.append(("assist_worker_stale", "gauge", "1 when a supervised worker is dead or its heartbeat is stale",
              [({"worker": n, "critical": str(w["critical"]).lower()}, 1 if w["stale"] else 0) for n, w in ws.items()]))
    m.append(("assist_worker_restarts_total", "counter", "supervisor restarts of a worker",
              [({"worker": n}, w["restarts"]) for n, w in ws.items()]))
    llm = _LLM["out"]
    if llm is not None:
        m.append(("assist_llm_ok", "gauge", "last LiteLLM probe (1 ok); see /health/deep", [(None, 1 if llm["ok"] else 0)]))
    gen = [({"model": a}, 1 if c["out"]["ok"] else 0) for a, c in sorted(_GEN.items())]
    if gen:
        m.append(("assist_llm_generation_ok", "gauge", "last tiny completion per model alias (1 ok)", gen))
        m.append(("assist_llm_generation_age_seconds", "gauge",
                  "age of that probe: it only refreshes when /health/deep is called (cron it)",
                  [({"model": a}, now - c["at"]) for a, c in sorted(_GEN.items())]))
    from . import tool_archive
    m.extend(tool_archive.metrics())      # SPEC §927 phase 1: empty unless TOOL_ARCHIVE=shadow
    from . import llm_telemetry
    m.extend(llm_telemetry.metrics())     # empty unless LLM_CONTEXT_TELEMETRY=1
    return prom.render(m)


def reset() -> None:
    """Tests only."""
    _LLM.update(at=0.0, out=None)
    _GEN.clear()
