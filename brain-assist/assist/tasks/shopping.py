# SPDX-License-Identifier: AGPL-3.0-only
"""`/v1/tasks/shopping/*` (SPEC §36.10): the Mealie shopping list in ERI Task.

The household's shopping list lives in Mealie; ERI Chef (chef-agent) already
speaks to it as the person who is talking (SPEC §30.6). The app does not get
a second Mealie client: brain-assist forwards each call to chef-agent's JSON
routes (`/app/spesa/*`, hidden from its OpenAPI document, so not tools) with
the CALLER's identity and THEIR OWN Mealie token — exactly the headers an
ERI Chef tool call carries (`userconn.headers_for`). Never anybody else's:
a person without the Mealie connector gets `shopping.not_linked` and
chef-agent is not called. A list shared by a Mealie household is shared by
design (everybody in it sees the same list with their own token).

Which chef-agent: the operator's `MCP_USER_CONNECTORS` rule for `mealie`
(`mealie=http://chef-agent:8000`) — the deployment already trusts that
server with people's Mealie tokens. Its API key (CHEF_API_KEY) is the one
stored, encrypted, on the registered tool server at that URL, if any.
"""
from __future__ import annotations

import json
import logging
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, Depends, Query, Request

from .. import http
from ..auth import Principal, require_principal
from ..errors import ApiError
from ..mcp_client import broker, userconn

log = logging.getLogger("brain-assist.tasks")

router = APIRouter(prefix="/shopping")
CONNECTOR = "mealie"
TIMEOUT_S = 20.0
BODY_MAX = 50_000


def chef() -> Optional[Tuple[str, Dict[str, str]]]:
    """(base URL, service auth headers) of the chef-agent that may receive
    Mealie tokens, or None when the operator configured none."""
    rule = next((url for conn, url in userconn.rules() if conn == CONNECTOR), None)
    if rule is None:
        return None
    try:
        from ..mcp_client import registry, store
        for s in store.all_enabled():
            if userconn.connector_for(str(s.get("url") or "")) == CONNECTOR:
                return str(s["url"]).rstrip("/"), dict(registry.endpoint(s).headers)
    except Exception:  # noqa: BLE001 - no tool-server store: the rule alone (a key-less chef)
        log.warning("shopping: tool-server store unreadable, calling chef-agent without its key")
    return rule.rstrip("/"), {}


async def _target(p: Principal) -> Tuple[str, Dict[str, str]]:
    c = chef()
    if c is None:
        raise ApiError(501, "shopping.unavailable", "no ERI Chef (Mealie) on this server")
    base, auth = c
    try:
        # the broker's headers: the §30.6 token headers AND the signed identity
        # (`X-Brain-Identity`) chef-agent requires since V3-C1
        mine = await broker.headers_for({"url": base}, p.user_id)
    except userconn.MissingConnection:
        raise ApiError(409, "shopping.not_linked",
                       "Mealie is not linked for you: Settings → Connected modules → Mealie")
    except userconn.Unavailable:
        raise ApiError(503, "shopping.unavailable", "the connector registry is not reachable")
    if not mine:
        raise ApiError(501, "shopping.unavailable", "no ERI Chef (Mealie) on this server")
    return base, {**auth, **mine}


def _detail(r: httpx.Response) -> str:
    try:
        d = r.json().get("detail")
    except ValueError:
        d = None
    return str(d)[:300] if isinstance(d, str) and d else f"HTTP {r.status_code}"


async def _call(p: Principal, method: str, path: str, *, params: Optional[Dict[str, str]] = None,
                body: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    base, headers = await _target(p)
    url = base + "/app/spesa" + path
    if params:
        url += "?" + urlencode(params)
    try:
        r = await http.client().request(method, url, headers={"Accept": "application/json", **headers},
                                        json=body, timeout=TIMEOUT_S)
    except httpx.TimeoutException:
        raise ApiError(504, "shopping.timeout", "ERI Chef did not answer in time")
    except httpx.HTTPError as e:
        raise ApiError(502, "shopping.provider_error", f"ERI Chef unreachable ({type(e).__name__})")
    if r.status_code == 404:
        raise ApiError(404, "shopping.not_found", "shopping list not found")
    if r.status_code == 422:
        raise ApiError(422, "shopping.invalid", _detail(r))
    if r.status_code in (401, 403):
        # chef-agent refused brain-assist itself (its API key): an operator problem
        raise ApiError(502, "shopping.provider_error", "ERI Chef refused the request")
    if r.status_code >= 400:
        # Mealie's own errors, already in words (e.g. «va ricollegato…»)
        raise ApiError(502, "shopping.provider_error", _detail(r))
    try:
        d = r.json()
    except ValueError:
        raise ApiError(502, "shopping.provider_error", "unreadable answer from ERI Chef")
    if not isinstance(d, dict):
        raise ApiError(502, "shopping.provider_error", "unreadable answer from ERI Chef")
    return d


async def _json(request: Request) -> Dict[str, Any]:
    raw = await request.body()
    if len(raw) > BODY_MAX:
        raise ApiError(413, "shopping.too_large", "request too large")
    try:
        d = json.loads(raw or b"{}")
    except ValueError:
        raise ApiError(422, "shopping.invalid", "body must be JSON")
    if not isinstance(d, dict):
        raise ApiError(422, "shopping.invalid", "body must be a JSON object")
    return d


def _list_id(d: Dict[str, Any], required: bool = True) -> str:
    lid = str(d.get("list_id") or "").strip()[:100]
    if required and not lid:
        raise ApiError(422, "shopping.invalid", "list_id is required")
    return lid


def _ids(d: Dict[str, Any]) -> List[str]:
    ids = d.get("ids")
    if not isinstance(ids, list) or not ids or len(ids) > 500 or not all(isinstance(x, str) and x for x in ids):
        raise ApiError(422, "shopping.invalid", "ids must be a non-empty list of item ids")
    return [x[:100] for x in ids]


# ── routes ──────────────────────────────────────────────────────────────────

@router.get("/status")
async def status(p: Principal = Depends(require_principal)):
    """Whether the «Spesa» screen applies to this person: an ERI Chef on the
    server AND their own Mealie connector. Never calls Mealie."""
    try:
        await _target(p)
    except ApiError as e:
        return {"available": False, "reason": e.code}
    return {"available": True, "reason": None}


@router.get("/lists")
async def lists(p: Principal = Depends(require_principal)):
    """`{lists: [{id, name, unchecked}], default_id, default_name}`."""
    return await _call(p, "GET", "/liste")


@router.get("")
async def shopping_list(list_id: str = Query("", max_length=100), p: Principal = Depends(require_principal)):
    """`{list: {id, name} | null, items: [...], unchecked}` — items with
    `text, quantity, unit, food, note, checked, position, label: {id, name,
    color, position} | null, recipes: [{id, name, slug, url}]`."""
    return await _call(p, "GET", "", params={"lista": list_id} if list_id else None)


@router.post("/items")
async def add_items(request: Request, p: Principal = Depends(require_principal)):
    """`{list_id?, text}` or `{list_id?, texts: [...]}`: «2 kg patate», parsed
    like Mealie does. No list yet: the default one is created."""
    d = await _json(request)
    texts = d.get("texts") if isinstance(d.get("texts"), list) else [d.get("text")]
    texts = [str(t).strip()[:200] for t in texts if isinstance(t, str) and t.strip()][:50]
    if not texts:
        raise ApiError(422, "shopping.invalid", "text is required")
    return await _call(p, "POST", "/voci", body={"lista": _list_id(d, required=False), "voci": texts})


@router.post("/check")
async def check(request: Request, p: Principal = Depends(require_principal)):
    """`{list_id, ids, checked: true}` (spunta / togli la spunta)."""
    d = await _json(request)
    return await _call(p, "POST", "/spunta", body={"lista": _list_id(d), "ids": _ids(d),
                                                   "checked": bool(d.get("checked", True))})


@router.post("/delete")
async def delete(request: Request, p: Principal = Depends(require_principal)):
    d = await _json(request)
    return await _call(p, "POST", "/elimina", body={"lista": _list_id(d), "ids": _ids(d)})


@router.post("/clear-checked")
async def clear_checked(request: Request, p: Principal = Depends(require_principal)):
    """«Svuota spuntati»: removes the checked items of the list."""
    d = await _json(request)
    return await _call(p, "POST", "/svuota", body={"lista": _list_id(d)})
