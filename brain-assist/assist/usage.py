# SPDX-License-Identifier: MPL-2.0
"""`GET /v1/usage`: what the assistant used, per day, per model or per agent (SPEC §1007).

Read-only. It adds NO instrumentation to the router and no new table: it folds what is already stored.

* chat answers: the history store (`messages` of role assistant joined to their conversation). The token counts of a
  local answer live in `meta.timings.tokens` (stored from §1007 on); an older answer has none, and is reported as
  «not measured» (never as zero). Seconds of model time (`meta.timings.llm_total`) exist for older answers too.
* paid models (own API key): `paid_usage`, exact tokens and amounts, whatever the source (chat, Code, agent runs).
* agent counters (`agents.meta.usage`): the month's tokens and today's runs, in the `agent` view.

Scope: the caller's own use, always. An administrator may ask `scope=system` for the whole installation; nobody else
can, and a service token is not a person. Answers are cached 60 s per (scope, view, days). It counts the chats of
brain-assist, not the whole server: the router's own numbers (every client) stay in the operator's dashboards.
"""
from __future__ import annotations

import logging
import os
import time
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, Depends, Query

from . import authz, spaces
from .auth import Principal, require_principal
from .errors import ApiError

log = logging.getLogger("brain-assist.usage")

router = APIRouter(prefix="/v1/usage")

MAX_DAYS = 90
CACHE_S = 60.0
CACHE_MAX = 256
GROUPS = ("day", "model", "agent")
NO_AGENT = "eri"                  # a chat bound to no agent: the assistant itself
_CACHE: Dict[Tuple[Any, ...], Tuple[float, Dict[str, Any]]] = {}

_TOK = "CASE WHEN json_valid(m.meta) THEN json_extract(m.meta, '$.timings.tokens.%s') END"


def enabled() -> bool:
    return (os.environ.get("USAGE_PAGE", "on") or "on").strip().lower() not in ("0", "off", "false", "no")


def tokens_of(timings_llm: Any) -> Optional[Dict[str, int]]:
    """`{in, out, cached}` summed over the LLM calls of a turn, or None when no call reported its tokens.
    Stored in `meta.timings.tokens` by the history recorder."""
    got, tin, tout, cached = False, 0, 0, 0
    for x in timings_llm or []:
        if not isinstance(x, dict) or x.get("prompt_tokens") is None:
            continue
        got = True
        tin += int(x.get("prompt_tokens") or 0)
        tout += int(x.get("completion_tokens") or 0)
        cached += int(x.get("cached_tokens") or 0)
    return {"in": tin, "out": tout, "cached": cached} if got else None


def _offset_s(tz_name: Optional[str]) -> int:
    from .dates import tz
    from zoneinfo import ZoneInfo
    try:
        zone = ZoneInfo(tz_name) if tz_name else tz()
    except Exception:  # noqa: BLE001 - an unknown zone name: the home zone
        zone = tz()
    off = datetime.now(zone).utcoffset()
    return int(off.total_seconds()) if off else 0


def _blank(key: str, label: str) -> Dict[str, Any]:
    return {"key": key, "label": label, "messages": 0, "local_in": 0, "local_out": 0, "local_cached": 0,
            "measured": 0, "unmeasured": 0, "llm_seconds": 0.0, "paid_in": 0, "paid_out": 0, "paid_calls": 0,
            "paid_cost": {}}


def _add_local(row: Dict[str, Any], r: Dict[str, Any]) -> None:
    n = int(r["n"] or 0)
    row["messages"] += n
    row["llm_seconds"] += float(r["ms"] or 0) / 1000.0
    row["measured"] += int(r["measured"] or 0)
    row["unmeasured"] += n - int(r["measured"] or 0) if not r["paid"] else 0
    if not r["paid"]:                   # a paid answer's tokens come exact from `paid_usage`
        row["local_in"] += int(r["tin"] or 0)
        row["local_out"] += int(r["tout"] or 0)
        row["local_cached"] += int(r["tcached"] or 0)


def _add_paid(row: Dict[str, Any], r: Dict[str, Any]) -> None:
    row["paid_in"] += int(r["i"] or 0)
    row["paid_out"] += int(r["o"] or 0)
    row["paid_calls"] += int(r["n"] or 0)
    cur = r["c"] or "USD"
    row["paid_cost"][cur] = round(row["paid_cost"].get(cur, 0.0) + float(r["a"] or 0), 6)


def _message_rows(st: Any, since: float, off: int, owner: Optional[str]) -> List[Dict[str, Any]]:
    who, args = "", [off, since]
    if owner is not None:
        who, args = " AND c.owner=? AND c.space_id IS NULL", [off, since, owner]
    sql = ("SELECT strftime('%Y-%m-%d', m.created_at + ?, 'unixepoch') AS day, COALESCE(m.model, '') AS mdl, "
           "COALESCE(CASE WHEN json_valid(c.meta) THEN json_extract(c.meta, '$.agent_id') END, '') AS agent, "
           "(CASE WHEN json_valid(m.meta) AND json_extract(m.meta, '$.timings.paid') IS NOT NULL THEN 1 ELSE 0 END) AS paid, "
           "COUNT(*) AS n, "
           "SUM(CASE WHEN json_valid(m.meta) THEN COALESCE(json_extract(m.meta, '$.timings.llm_total'), 0) ELSE 0 END) AS ms, "
           f"SUM(CASE WHEN {_TOK % 'in'} IS NOT NULL THEN 1 ELSE 0 END) AS measured, "
           f"SUM(COALESCE({_TOK % 'in'}, 0)) AS tin, SUM(COALESCE({_TOK % 'out'}, 0)) AS tout, "
           f"SUM(COALESCE({_TOK % 'cached'}, 0)) AS tcached "
           "FROM messages m JOIN conversations c ON c.id = m.conversation_id "
           f"WHERE m.role='assistant' AND m.created_at >= ?{who} GROUP BY day, mdl, agent, paid")
    return st.execute(sql, tuple(args))


def _paid_rows(since: float, off: int, owner: Optional[str]) -> List[Dict[str, Any]]:
    from . import paid_models
    who, args = "", [off, since]
    if owner is not None:
        who, args = " AND user_id=?", [off, since, owner]
    return paid_models._q(
        "SELECT strftime('%Y-%m-%d', ts + ?, 'unixepoch') AS day, model, source, COALESCE(ref, '') AS ref, "
        "COUNT(*) AS n, SUM(input) AS i, SUM(output) AS o, SUM(amount) AS a, MAX(currency) AS c "
        f"FROM paid_usage WHERE ts >= ?{who} GROUP BY day, model, source, ref", tuple(args))


def _paid_agents(st: Any, rows: List[Dict[str, Any]]) -> Dict[str, str]:
    """ref (a conversation id) -> its agent, for the paid rows of a chat."""
    refs = sorted({r["ref"] for r in rows if r["source"] == "chat" and r["ref"]})
    out: Dict[str, str] = {}
    for i in range(0, len(refs), 400):
        part = refs[i:i + 400]
        got = st.execute("SELECT id, CASE WHEN json_valid(meta) THEN json_extract(meta, '$.agent_id') END AS agent "
                         f"FROM conversations WHERE id IN ({','.join('?' * len(part))})", tuple(part))
        out.update({g["id"]: g["agent"] or "" for g in got})
    return out


def _agent_key(source: str, ref: str, conv_agent: Dict[str, str]) -> str:
    if source == "chat":
        return conv_agent.get(ref) or NO_AGENT
    if source == "agent_run" and ref:
        return ref
    return f"source:{source or 'other'}"


def _agent_labels(keys: List[str]) -> Dict[str, Dict[str, Any]]:
    """name + month counters of the agents in `keys` (an agent deleted since is just its id)."""
    out: Dict[str, Dict[str, Any]] = {}
    try:
        from .agents import caps, service as agents
        st, now = agents.store(), time.time()
        for k in keys:
            if k == NO_AGENT or k.startswith("source:"):
                continue
            a = st.get(k)
            if a is None:
                continue
            u = caps.usage_of(a.get("meta"), now)
            out[k] = {"name": a.get("name") or k, "month_tokens": u["month_tokens"], "runs_today": u["runs_today"]}
    except Exception:  # noqa: BLE001 - the counters are a nicety, the table does not need them
        log.warning("usage: agent names not read", exc_info=True)
    return out


def compute(st: Any, owner: Optional[str], days: int, group: str, tz_name: Optional[str], now: float) -> Dict[str, Any]:
    off = _offset_s(tz_name)
    since = now - days * 86400
    msgs = _message_rows(st, since, off, owner)
    paid = _paid_rows(since, off, owner)
    conv_agent = _paid_agents(st, paid) if group == "agent" else {}
    rows: Dict[str, Dict[str, Any]] = {}
    total = _blank("total", "total")

    def pick(key: str) -> Dict[str, Any]:
        return rows.setdefault(key, _blank(key, key))

    for r in msgs:
        key = {"day": r["day"], "model": r["mdl"] or "default", "agent": r["agent"] or NO_AGENT}[group]
        _add_local(pick(key), r)
        _add_local(total, r)
    for r in paid:
        key = {"day": r["day"], "model": r["model"], "agent": _agent_key(r["source"], r["ref"], conv_agent)}[group]
        _add_paid(pick(key), r)
        _add_paid(total, r)
    names = _agent_labels(list(rows)) if group == "agent" else {}
    for k, row in rows.items():
        if k in names:
            row["label"] = names[k]["name"]
            row["month_tokens"] = names[k]["month_tokens"]
            row["runs_today"] = names[k]["runs_today"]
        elif k == NO_AGENT:
            row["label"] = "eri"
    ordered = sorted(rows.values(), key=(lambda x: x["key"]) if group == "day"
                     else (lambda x: -(x["local_in"] + x["local_out"] + x["paid_in"] + x["paid_out"] + x["messages"])))
    for r in ordered + [total]:
        r["llm_seconds"] = round(r["llm_seconds"], 1)
    return {"days": days, "group": group, "tz_offset_s": off, "generated_at": round(now), "rows": ordered,
            "total": total, "note": "chats of this assistant only; tokens exist for answers stored since the "
                                    "token counts were added (`measured` of `messages`)"}


def _cached(key: Tuple[Any, ...], now: float) -> Optional[Dict[str, Any]]:
    hit = _CACHE.get(key)
    if hit and now - hit[0] < CACHE_S:
        return hit[1]
    return None


def _put(key: Tuple[Any, ...], now: float, val: Dict[str, Any]) -> None:
    if len(_CACHE) >= CACHE_MAX:
        for k in sorted(_CACHE, key=lambda x: _CACHE[x][0])[:CACHE_MAX // 2]:
            _CACHE.pop(k, None)
    _CACHE[key] = (now, val)


@router.get("")
async def get_usage(days: int = Query(30, ge=1, le=MAX_DAYS), group: str = Query("day"),
                    scope: str = Query("me"), tz: Optional[str] = Query(None, max_length=64),
                    p: Principal = Depends(require_principal)):
    if not enabled():
        raise ApiError(404, "usage.off", "usage page is off")
    if group not in GROUPS:
        raise ApiError(400, "usage.group", "group must be day, model or agent")
    if scope not in ("me", "system"):
        raise ApiError(400, "usage.scope", "scope must be me or system")
    if authz.is_service(p) or getattr(p, "speaker", ""):
        raise ApiError(403, "usage.person_only", "usage is shown to a person")
    admin = await authz.is_admin(p)
    if scope == "system" and not admin:
        raise ApiError(403, "usage.admin_only", "only an administrator sees the whole installation")
    person = spaces.person(p)
    owner = None if scope == "system" else person
    now = time.time()
    key = (owner or "*", days, group, tz or "")
    hit = _cached(key, now)
    if hit is None:
        import asyncio
        from .history import service as history
        hit = await asyncio.to_thread(compute, history.store(), owner, days, group, tz, now)
        _put(key, now, hit)
    return {**hit, "scope": scope, "can_system": admin}
