# SPDX-License-Identifier: AGPL-3.0-only
"""Trigger routes (SPEC §426).

* `/v1/agents/{id}/hooks...`: a PERSON manages the triggers of an agent they own (a service token is refused;
  `agents/.*` is already in the dashboard edge's allowlist, so the web Studio can reach these).
* `POST /v1/hooks/agent/{hook_id}`: the signed webhook. Deliberately NOT in the dashboard edge's allowlist
  (the edge answers 404) and NOT on the webhook-only listener: it lives on brain-assist's own port, reachable from the
  LAN or the VPN. No bearer token: the HMAC is the credential.

Both answer 404 while `AGENT_TRIGGERS_ENABLED` is off.
"""
from __future__ import annotations

import asyncio
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from ..auth import Principal, require_principal
from ..errors import ApiError
from ..history import service as history
from . import service as svc
from . import triggers

router = APIRouter(prefix="/v1/agents")
hooks_router = APIRouter(prefix="/v1/hooks")


class HookIn(BaseModel):
    kind: str = Field(max_length=16)
    name: Optional[str] = Field(None, max_length=80)
    fields: Optional[List[str]] = None
    allow: Optional[List[str]] = None
    rate_per_min: int = 6


class HookPatch(BaseModel):
    name: Optional[str] = Field(None, max_length=80)
    enabled: Optional[bool] = None
    fields: Optional[List[str]] = None
    allow: Optional[List[str]] = None
    rate_per_min: Optional[int] = None


async def _agent(aid: str, p: Principal) -> Dict[str, Any]:
    if not triggers.enabled():
        raise ApiError(404, "triggers.off", "triggers are not enabled on this server")
    if p.unrestricted:
        raise ApiError(403, "triggers.person_only", "triggers are managed by a person, not a service")
    acc = await history.access(p)
    a = svc.editable(aid, acc)
    if a["owner"] != p.user_id or a.get("space_id"):
        raise ApiError(403, "triggers.owner_only", "only the agent's own person can manage its triggers")
    return a


def _hook(aid: str, hid: str) -> Dict[str, Any]:
    h = triggers.get(hid)
    if h is None or h["agent_id"] != aid:
        raise ApiError(404, "triggers.not_found", "trigger not found")
    return h


@router.get("/{aid}/hooks")
async def list_hooks(aid: str, p: Principal = Depends(require_principal)):
    a = await _agent(aid, p)
    return {"mode": triggers.mode(), "mail": triggers.mail_enabled(), "counters": triggers.counters(),
            "hooks": [triggers.public(h) for h in triggers.for_agent(a["id"])]}


@router.post("/{aid}/hooks", status_code=201)
async def create_hook(aid: str, req: HookIn, p: Principal = Depends(require_principal)):
    a = await _agent(aid, p)
    h, secret = triggers.create(a, req.kind, name=req.name or "", fields=req.fields, allow=req.allow,
                                rate_per_min=req.rate_per_min)
    out = triggers.public(h)
    if secret:
        out["secret"] = secret                       # shown ONCE: never returned again
    return out


@router.patch("/{aid}/hooks/{hid}")
async def patch_hook(aid: str, hid: str, req: HookPatch, p: Principal = Depends(require_principal)):
    a = await _agent(aid, p)
    _hook(a["id"], hid)
    return triggers.public(triggers.update(hid, req.model_dump(exclude_unset=True)))


@router.post("/{aid}/hooks/{hid}/rotate")
async def rotate_hook(aid: str, hid: str, p: Principal = Depends(require_principal)):
    a = await _agent(aid, p)
    _hook(a["id"], hid)
    h, secret = triggers.rotate(hid)
    return {**triggers.public(h), "secret": secret, "previous_valid_for_s": triggers.ROTATION_GRACE_S}


@router.delete("/{aid}/hooks/{hid}", status_code=204)
async def delete_hook(aid: str, hid: str, p: Principal = Depends(require_principal)):
    a = await _agent(aid, p)
    _hook(a["id"], hid)
    triggers.delete(hid)


@hooks_router.post("/agent/{hook_id}")
async def webhook(hook_id: str, request: Request):
    if not triggers.enabled():
        return JSONResponse({"error": {"code": "triggers.off", "message": "not found"}}, status_code=404)
    cl = request.headers.get("content-length") or "0"
    if cl.isdigit() and int(cl) > triggers.MAX_BODY:
        return JSONResponse({"error": {"code": "triggers.too_large", "message": "the body is too large"}},
                            status_code=413)
    buf = bytearray()
    async for chunk in request.stream():            # bounded even without a Content-Length (chunked)
        buf += chunk
        if len(buf) > triggers.MAX_BODY:
            return JSONResponse({"error": {"code": "triggers.too_large", "message": "the body is too large"}},
                                status_code=413)
    raw = bytes(buf)
    # SQLite and Fernet: off the event loop (V2-M5), a flood of signed calls must not stall every other request
    out = await asyncio.to_thread(triggers.handle, hook_id, request.headers.get("x-timestamp", ""),
                                  request.headers.get("x-signature", ""), raw)
    return JSONResponse(out.body, status_code=out.status)
