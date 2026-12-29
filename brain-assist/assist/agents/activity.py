# SPDX-License-Identifier: MPL-2.0
"""`GET /v1/agents/activity`: one read-only list of «who is doing what» across the agent surfaces.

Rows are derived on read and never stored. Each source (roster, crews, consults, code sessions, mail agents) runs in its
own thread-less coroutine with its own time budget and its own failure: a source that is slow or broken is named in
`degraded` and the others still answer. Every source only returns what the caller may see (their own agents, their own
background jobs, the sessions visible to them in the active space). Off unless `AGENTS_ACTIVITY` is set.

Row: `{kind, id, name, state, detail, since, step_count, tokens, open}` with `kind` in agent|crew|consult|code|mail and
`state` in working|waiting|idle|failed|paused. `open` is `{"route": ...}`, the API path or deep link a client opens."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

log = logging.getLogger("brain-assist.agents.activity")

KINDS = ("agent", "crew", "consult", "code", "mail")
STATES = ("working", "waiting", "idle", "failed", "paused")
_ORDER = {s: i for i, s in enumerate(("waiting", "working", "failed", "paused", "idle"))}
SOURCE_BUDGET_S = 1.5
MAX_ROWS = 100


def enabled() -> bool:
    return os.getenv("AGENTS_ACTIVITY", "").strip().lower() in ("1", "true", "yes", "on")


def row(kind: str, rid: str, name: str, state: str, *, detail: str = "", since: Optional[float] = None,
        step_count: Optional[int] = None, tokens: Optional[int] = None, route: str = "") -> Dict[str, Any]:
    return {"kind": kind, "id": rid, "name": str(name or "")[:120], "state": state, "detail": str(detail or "")[:160],
            "since": since, "step_count": step_count, "tokens": tokens, "open": {"route": route}}


# ── sources (async, take the caller, return rows) ───────────────────────────

async def _roster(p: Any) -> List[Dict[str, Any]]:
    from . import roster_routes
    got = await roster_routes.get_roster(p)
    out = []
    for a in got.get("agents") or []:
        st = {"waiting_for_you": "waiting"}.get(a.get("state"), a.get("state"))
        lr = a.get("last_run") or {}
        failed = st == "idle" and lr.get("status") in ("failed", "interrupted")
        out.append(row("agent", a["id"], a.get("name"), "failed" if failed else st, detail=a.get("detail") or
                       (a.get("last_error") or ""), since=lr.get("at"), tokens=(a.get("usage") or {}).get("month_tokens"),
                       route=f"/v1/agents/{a['id']}/home"))
    return out


def _meta(r: Dict[str, Any]) -> Dict[str, Any]:
    try:
        m = json.loads(r.get("meta") or "{}")
    except ValueError:
        return {}
    return m if isinstance(m, dict) else {}


async def _jobs(p: Any, origin: str, kind: str) -> List[Dict[str, Any]]:
    from .. import bgtasks
    from ..crews import gate
    w, a = bgtasks._mine_sql(p)
    rows = await asyncio.to_thread(
        bgtasks._exec, f"SELECT * FROM bg_tasks WHERE {w} AND origin=? AND status IN ('queued','running') "
        "ORDER BY created DESC LIMIT 30", (*a, origin))
    out = []
    for r in rows:
        waiting = kind == "crew" and bool(await asyncio.to_thread(gate.pending, r["id"]))
        out.append(row(kind, r["id"], r.get("goal"), "waiting" if waiting else "working",
                       detail="queued" if r.get("status") == "queued" else "",
                       since=r.get("started") or r.get("created"), step_count=int(r.get("steps") or 0),
                       route=(f"/v1/crews/runs/{r['id']}" if kind == "crew" else
                              f"brain://chat/{r['conversation_id']}" if r.get("conversation_id") else "")))
    return out


async def _crews(p: Any) -> List[Dict[str, Any]]:
    from .. import bgtasks
    return await _jobs(p, bgtasks.ORIGIN_CREW, "crew")


async def _consults(p: Any) -> List[Dict[str, Any]]:
    from .. import bgtasks
    return await _jobs(p, bgtasks.ORIGIN_CONSULT, "consult")


async def _code(p: Any) -> List[Dict[str, Any]]:
    from ..code import session_store as ss
    rows = await asyncio.to_thread(ss.list_visible, p, None, 50)
    out = []
    for r in rows:
        if r.get("status") not in ss.ACTIVE:
            continue
        st = "waiting" if r["status"] == "waiting_approval" else "working"
        out.append(row("code", r["id"], r.get("title") or r.get("path") or r["id"], st,
                       detail=r.get("branch") or "", since=r.get("created"), route=f"/v1/code/sessions/{r['id']}"))
    return out


async def _mail(p: Any) -> List[Dict[str, Any]]:
    from ..mailclient import agents as ag
    from ..mailclient.ai import flags
    if not flags.agents_page():
        return []
    from ..mailclient import routes_common
    uid = routes_common._person(p)
    sc = await ag.scope_of(p, uid)
    out = []
    for a in await ag.agents_for(sc):
        n = int(a.get("pending") or 0)
        if n > 0:
            out.append(row("mail", a["id"], a.get("label"), "waiting", detail=str(n), since=a.get("last_ts"),
                           route="/v1/mail/agents"))
    return out


SOURCES: Dict[str, Callable[[Any], Awaitable[List[Dict[str, Any]]]]] = {
    "roster": _roster, "crews": _crews, "consults": _consults, "code": _code, "mail": _mail,
}


async def _safe(name: str, fn: Callable[[Any], Awaitable[List[Dict[str, Any]]]], p: Any) -> Tuple[List[Dict[str, Any]], bool]:
    try:
        return await asyncio.wait_for(fn(p), SOURCE_BUDGET_S), False
    except Exception as e:  # noqa: BLE001 - one source failing never drops the others
        log.warning("activity source %s unavailable (%s)", name, type(e).__name__)
        return [], True


def order(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Waiting first, then working, failed, paused, idle; newest first within a state."""
    return sorted(rows, key=lambda r: (_ORDER.get(r["state"], 9), -(r.get("since") or 0)))


async def collect(p: Any, sources: Optional[Dict[str, Callable[[Any], Awaitable[List[Dict[str, Any]]]]]] = None) -> Dict[str, Any]:
    src = SOURCES if sources is None else sources
    names = list(src)
    res = await asyncio.gather(*[_safe(n, src[n], p) for n in names])
    rows: List[Dict[str, Any]] = []
    degraded: List[str] = []
    for n, (got, bad) in zip(names, res):
        rows += got
        if bad:
            degraded.append(n)
    rows = order(rows)
    counts = {s: sum(1 for r in rows if r["state"] == s) for s in STATES}
    return {"rows": rows[:MAX_ROWS], "counts": counts, "degraded": degraded, "at": time.time()}
