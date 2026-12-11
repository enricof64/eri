# SPDX-License-Identifier: AGPL-3.0-only
"""`/v1/agents/{id}/tool-modes`: per person, per agent, per tool `allow` | `ask` | `deny` (SPEC §891).

The decision logic and the enforcement live in `mcp_client/agent_modes.py` and `mcp_client/registry.py`; this is
the API the Agent Studio (and, later, the apps) use:

- `GET  /v1/agents/{id}/tool-modes`          every connected integration with ALL its tools: kind (read, preview,
                                             write, destructive), annotations, the default, the stored mode, the
                                             effective mode and, for a tool that can never be `allow`, why (a code).
                                             Reads the stored tool list; it never calls a tool or a server.
- `PUT  /v1/agents/{id}/tool-modes`          `{"modes": {"mcp:<slug>:<tool>": "allow"|"ask"|"deny"|null}}`, null =
                                             back to the default. All or nothing; each refusal has its own code.
- `GET  /v1/agents/{id}/tool-modes/history`  who changed what and when (the caller's own changes only).

Rows are the CALLER's: another person using the same shared agent has their own. A service token is refused.
"""
from __future__ import annotations

import time
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from ..auth import Principal, require_principal
from ..errors import ApiError
from ..history import service as history
from ..mcp_client import agent_modes as AM
from ..mcp_client import registry, store
from . import service as svc

router = APIRouter(prefix="/v1/agents")
MAX_CHANGES = 400


class ModesIn(BaseModel):
    modes: Dict[str, Optional[str]] = Field(default_factory=dict)


def _kind_of(e: Dict[str, Any]) -> str:
    """The badge: read | preview | write | destructive."""
    ann = e.get("annotations") or {}
    if e.get("preview"):
        return "preview"
    if e.get("risk") == "read":
        return "read"
    return "destructive" if ann.get("destructiveHint") is True else "write"


def _clip(s: Any, n: int) -> str:
    s = " ".join(str(s or "").split())
    return s if len(s) <= n else s[: n - 1] + "…"


async def _agent(aid: str, p: Principal) -> Dict[str, Any]:
    if not AM.enabled():
        raise ApiError(404, "agents.tool_modes_off", "per-agent tool modes are switched off on this server")
    if p.unrestricted:
        raise ApiError(403, "agents.tool_modes_person_only", "tool modes belong to a person, not to a service token")
    acc = await history.access(p)
    a = svc.store().get(aid)
    if a is None or not svc.can_use(a, acc):
        raise ApiError(404, "agents.not_found", "agent not found")
    return a


async def _servers(p: Principal) -> List[Dict[str, Any]]:
    from .. import spaces
    return list(store.for_owners(await registry.owners_for_async(p), spaces.space_id(p)))


def _offered(a: Dict[str, Any], s: Dict[str, Any], e: Dict[str, Any]) -> bool:
    """Is the tool in the agent's allowlist (null = what the role offers)?"""
    tools = a.get("tools")
    if tools is None:
        return bool(s.get("offer_to_eri"))
    return registry.matches([str(x) for x in tools], s["slug"], e["name"], e["exposed_name"], s["kind"])


def _tool_view(a: Dict[str, Any], s: Dict[str, Any], e: Dict[str, Any], p: Principal, rows: Dict[tuple, str],
               meta: Dict[str, Any], widen: bool, confirm: bool) -> Dict[str, Any]:
    needs = bool(e["needs_approval"])
    res = AM.resolve(a["id"], p, s, e, confirm_step=confirm, rows=rows, meta=meta)
    floor = None
    if needs:
        floor = AM.floor_reason(s["slug"], e["name"], e["exposed_name"], e["selector"], confirm_step=confirm,
                                schema_changed=bool(e.get("schema_changed") or e.get("pinned_write")),
                                destructive=(e.get("annotations") or {}).get("destructiveHint") is True)
        if floor is None and not widen:
            floor = "not_manager"
    default = AM.ASK if needs else AM.ALLOW
    ann = e.get("annotations") or {}
    out = {"name": e["name"], "exposed_name": e["exposed_name"], "selector": e["selector"],
           "title": _clip(e.get("title") or "", 120), "description": _clip(e.get("description"), 240),
           "kind": _kind_of(e), "annotations": {k: ann[k] for k in ("readOnlyHint", "destructiveHint", "idempotentHint",
                                                                       "openWorldHint") if k in ann},
           "default": default, "set": res.explicit if res else None, "source": res.source if res else "default",
           "mode": res.mode if res else default, "locked": floor, "available": bool(e["available"]),
           "reason": e.get("reason"), "offered": _offered(a, s, e),
           "ask_blocked": "preview" if e.get("preview") else None}
    if e.get("openapi"):
        out["hint"] = f"{e['openapi'].get('method', '')} {e['openapi'].get('path', '')}".strip()
    return out


async def view(a: Dict[str, Any], p: Principal) -> Dict[str, Any]:
    rows = AM.rows_for(a["id"], p.user_id)
    meta = a.get("meta") or {}
    widen = AM.may_widen(p)
    servers = []
    for s in await _servers(p):
        ents = registry.entries(s)
        steps = {x["name"] for x in ents if x["available"] and registry._NOT_PREVIEW_NAME.search(x["name"])}
        has_preview = any(x.get("preview") and x["available"] for x in ents)
        tools = [_tool_view(a, s, e, p, rows, meta, widen,
                            confirm=bool(e["needs_approval"]) and has_preview
                            and (e["name"] in steps or registry._is_confirm_step(s, e)))
                 for e in ents]
        servers.append({"id": s["id"], "slug": s["slug"], "name": s["name"], "type": s["kind"],
                        "enabled": bool(s["enabled"]), "shared": s["owner"] != p.user_id,
                        "tools_fetched_at": s.get("tools_fetched_at"), "tools": tools})
    return {"agent_id": a["id"], "enabled": True, "modes": list(AM.MODES), "can_widen": widen,
            "approvals_available": registry.approvals_possible(), "defaults": AM.defaults_of(meta),
            "servers": servers}


@router.get("/{aid}/tool-modes")
async def get_modes(aid: str, p: Principal = Depends(require_principal)):
    return await view(await _agent(aid, p), p)


def _index(servers: List[Dict[str, Any]]) -> Dict[str, tuple]:
    out: Dict[str, tuple] = {}
    for s in servers:
        for e in registry.entries(s):
            out[e["selector"]] = (s, e)
    return out


@router.put("/{aid}/tool-modes")
async def put_modes(aid: str, req: ModesIn, p: Principal = Depends(require_principal)):
    a = await _agent(aid, p)
    if len(req.modes) > MAX_CHANGES:
        raise ApiError(422, "agents.tool_modes_too_many", f"at most {MAX_CHANGES} tools per request")
    servers = await _servers(p)
    index = _index(servers)
    widen = AM.may_widen(p)
    changes = []
    for sel, mode in req.modes.items():
        if mode is not None and mode not in AM.MODES:
            raise ApiError(422, "agents.tool_mode_invalid", f"mode must be allow, ask, deny or null ({sel[:60]})")
        hit = index.get(sel)
        if hit is None:
            raise ApiError(422, "agents.tool_unknown", f"no such tool among your connected servers: {sel[:80]}")
        s, e = hit
        if mode == AM.ASK and e.get("preview"):
            raise ApiError(422, "agents.tool_mode_preview",
                           f"{sel[:80]} is a preview step: it changes nothing and cannot be put behind a card")
        if mode == AM.ALLOW and e["needs_approval"]:
            ents = registry.entries(s)
            confirm = any(x.get("preview") and x["available"] for x in ents) and registry._is_confirm_step(s, e)
            why = AM.floor_reason(s["slug"], e["name"], e["exposed_name"], e["selector"], confirm_step=confirm,
                                  schema_changed=bool(e.get("schema_changed") or e.get("pinned_write")),
                                  destructive=(e.get("annotations") or {}).get("destructiveHint") is True)
            if why is None and not widen:
                raise ApiError(403, "agents.tool_mode_forbidden",
                               "letting a tool that changes data run without a card needs the same right as marking it trusted")
            if why is not None:
                raise ApiError(422, "agents.tool_mode_floor", f"{sel[:80]} always asks ({why})")
        changes.append((s["id"], e["name"], mode))
    n = svc.store().set_tool_modes(a["id"], p.user_id, changes, by=p.token_name or p.user_id, via="api")
    out = await view(a, p)
    out["changed"] = n
    return out


@router.get("/{aid}/tool-modes/history")
async def modes_history(aid: str, limit: int = Query(100, ge=1, le=300), p: Principal = Depends(require_principal)):
    a = await _agent(aid, p)
    names = {s["id"]: (s["slug"], s["name"]) for s in await _servers(p)}
    out = []
    for r in svc.store().tool_mode_log(a["id"], p.user_id, limit):
        slug, name = names.get(r["server_id"], ("", ""))
        out.append({"server": slug, "server_name": name, "tool": r["tool"], "before": r["before"], "after": r["after"],
                    "by": r["by"], "via": r["via"], "at": r["at"]})
    return {"agent_id": a["id"], "results": out, "now": time.time()}


def capabilities() -> Dict[str, Any]:
    """The flag clients read from `GET /v1/agents/tools` (they never probe the route)."""
    return {"tool_modes": True} if AM.enabled() else {}
