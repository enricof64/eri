# SPDX-License-Identifier: AGPL-3.0-only
"""`/v1/secret-cards/…`: the secure setup card's endpoints. NOT part of the agent loop.

The values the person typed arrive here as the body of ONE request and leave toward mem0-api in the next. They are
read by hand (a FastAPI 422 would send the input back), are never logged, never stored and never in a response.
ALWAYS the caller's own interactive session (`secret_card.require_person`). With the flag off every route is 404.
"""
from __future__ import annotations

import json
from typing import Any, Dict

from fastapi import APIRouter, Depends, Request

from . import discovery, secret_card, setup_host
from .auth import Principal, require_principal
from .errors import ApiError

router = APIRouter(prefix="/v1/secret-cards")

MAX_BODY = 64 * 1024


def _on() -> None:
    if not secret_card.enabled():
        raise ApiError(404, "not_found", "not found")


async def _json(request: Request) -> Dict[str, Any]:
    raw = await request.body()
    if len(raw) > MAX_BODY:
        raise ApiError(413, "secret_card.too_big", "too large")
    try:
        d = json.loads(raw or b"{}")
    except ValueError:
        raise ApiError(422, "secret_card.json", "expected a JSON object")
    if not isinstance(d, dict):
        raise ApiError(422, "secret_card.json", "expected a JSON object")
    return d


@router.get("/{card_id}")
async def get_card(card_id: str, p: Principal = Depends(require_principal)):
    _on()
    return {"card": await secret_card.view(card_id, secret_card.require_person(p))}


@router.post("/{card_id}/save")
async def save_card(card_id: str, request: Request, p: Principal = Depends(require_principal)):
    _on()
    uid = secret_card.require_person(p)
    d = await _json(request)
    return {"card": await secret_card.save(uid, card_id, str(d.get("nonce") or ""), d.get("values"))}


@router.post("/{card_id}/cancel")
async def cancel_card(card_id: str, request: Request, p: Principal = Depends(require_principal)):
    _on()
    uid = secret_card.require_person(p)
    d = await _json(request)
    return {"card": await secret_card.cancel(uid, card_id, str(d.get("nonce") or ""))}


# ── Level 2: the discovery file (SPEC §838.8) ───────────────────────────────

disco = APIRouter(prefix="/v1/setup")


@disco.get("/discovery")
async def discovery_meta(p: Principal = Depends(require_principal)):
    _on()
    return discovery.meta(secret_card.require_person(p))


@disco.post("/discovery")
async def discovery_load(request: Request, p: Principal = Depends(require_principal)):
    _on()
    uid = secret_card.require_person(p)
    raw = await request.body()
    if len(raw) > discovery.MAX_BYTES:
        raise ApiError(413, "discovery.too_big", "too large")
    try:
        d = json.loads(raw or b"{}")
    except ValueError:
        raise ApiError(422, "discovery.json", "expected a JSON object")
    if not isinstance(d, dict):
        raise ApiError(422, "discovery.json", "expected a JSON object")
    return discovery.load(uid, d.get("file"), confirm_cloud=d.get("confirm_cloud") is True)


@disco.delete("/discovery")
async def discovery_drop(p: Principal = Depends(require_principal)):
    _on()
    discovery.drop(secret_card.require_person(p))
    return {"loaded": False}


# ── Level 3: typed host changes, proposed by the chat, approved by the administrator (SPEC §838.10) ──

@disco.get("/host-changes")
async def host_changes_view(p: Principal = Depends(require_principal)):
    _on()
    return setup_host.view(secret_card.require_person(p))


@disco.get("/host-changes/changeset")
async def host_changes_export(p: Principal = Depends(require_principal)):
    _on()
    return setup_host.export(secret_card.require_person(p))


@disco.post("/host-changes/{pid}/approve")
async def host_changes_approve(pid: str, p: Principal = Depends(require_principal)):
    _on()
    return setup_host.decide(secret_card.require_person(p), _pid(pid), True)


@disco.post("/host-changes/{pid}/reject")
async def host_changes_reject(pid: str, p: Principal = Depends(require_principal)):
    _on()
    return setup_host.decide(secret_card.require_person(p), _pid(pid), False)


def _pid(pid: str) -> str:
    import re
    if not re.fullmatch(r"[0-9a-f]{16}", pid or ""):
        raise ApiError(404, "not_found", "not found")
    return pid
