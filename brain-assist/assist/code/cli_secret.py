# SPDX-License-Identifier: AGPL-3.0-only
"""The secure setup card for the `eri` CLI (QuERI) — docs/design/2026-11-17-conversational-setup.md §13.1, SPEC §838.6.

    POST /v1/code/cli/secret/cards                   {connector, prefill?}  ->  {card: {...}, id, nonce}
    GET  /v1/code/cli/secret/cards/{id}              the form to draw in the terminal (never a value)
    POST /v1/code/cli/secret/cards/{id}/save         {nonce, values}        ->  {card}  (the closed outcome)

The terminal has no card to draw: the CLI asks the person on the keyboard (masked, read by the CLI itself, never by the
model) and posts the values here. Same machinery as the web card (`secret_card`): the card row, the nonce, the single use,
the verify-then-save at mem0-api, the closed outcome. What differs, and why:

- the caller is a CLI device token (`require_person` refuses those on purpose: an agent can hold one);
- **personal connectors only**: a shared (administrator) connector is refused here, use the dashboard;
- the row is **memory only** (a terminal session keeps nothing on the server);
- off unless `SECRET_CARD=1` AND `CODE_CLI_SECRET=1`; 10 requests a minute per token;
- honest limit: software running as the same user can read the token and call these routes. The CLI's guarantee is the
  model's: its tools never receive a value and the person types it where the model's tools cannot read.
"""
from __future__ import annotations

import json
import os
import re
import time
from collections import defaultdict, deque
from typing import Any, Deque, Dict

from fastapi import APIRouter, Depends, Request

from .. import secret_card
from ..auth import Principal, require_principal
from ..errors import ApiError
from . import service as svc

router = APIRouter(prefix="/v1/code/cli/secret")

_CLI_NAME = re.compile(r"^(eri-cli-[a-z0-9_.-]+-.+|app-[a-z0-9_.-]+-eri-cli-.+)$")
RATE_PER_MIN = 10
_hits: Dict[str, Deque[float]] = defaultdict(deque)
MAX_BODY = 64 * 1024


def enabled() -> bool:
    return secret_card.enabled() and os.environ.get("CODE_CLI_SECRET", "").strip().lower() in ("1", "true", "yes", "on")


def reset() -> None:
    _hits.clear()


def _person(p: Principal) -> str:
    if not enabled():
        raise ApiError(404, "not_found", "not found")
    if not _CLI_NAME.match(str(getattr(p, "token_name", "") or "")):
        raise ApiError(403, "cli_secret.cli_only", "only the eri CLI of the person can use this route")
    if getattr(p, "space", None) is not None:
        raise ApiError(409, "cli_secret.personal_only", "personal space only")
    svc.require_code(p)
    key = f"{p.user_id}\0{p.token_name}"
    now = time.monotonic()
    q = _hits[key]
    while q and now - q[0] > 60:
        q.popleft()
    if len(q) >= RATE_PER_MIN:
        raise ApiError(429, "cli_secret.rate", "too many requests: wait a minute")
    q.append(now)
    return p.user_id


async def _json(request: Request) -> Dict[str, Any]:
    raw = await request.body()
    if len(raw) > MAX_BODY:
        raise ApiError(413, "cli_secret.too_big", "too large")
    try:
        d = json.loads(raw or b"{}")
    except ValueError:
        raise ApiError(422, "cli_secret.json", "expected a JSON object")
    if not isinstance(d, dict):
        raise ApiError(422, "cli_secret.json", "expected a JSON object")
    return d


@router.get("")
async def probe(p: Principal = Depends(require_principal)):
    """The CLI asks once at the start of a session whether to offer the tool: 404 when this server has it off."""
    _person(p)
    return {"enabled": True}


@router.post("/cards")
async def make_card(request: Request, p: Principal = Depends(require_principal)):
    who = _person(p)
    d = await _json(request)
    try:
        card = await secret_card.create(who, "", str(d.get("connector") or ""), d.get("prefill"), volatile=True,
                                        personal_only=True)
    except secret_card.CardRefused as e:
        raise ApiError(422, "cli_secret.refused", str(e))
    view = await secret_card.view(card["id"], who)
    return {"id": card["id"], "nonce": card["nonce"], "card": view}


@router.get("/cards/{card_id}")
async def get_card(card_id: str, p: Principal = Depends(require_principal)):
    return {"card": await secret_card.view(card_id, _person(p))}


@router.post("/cards/{card_id}/save")
async def save_card(card_id: str, request: Request, p: Principal = Depends(require_principal)):
    who = _person(p)
    d = await _json(request)
    return {"card": await secret_card.save(who, card_id, str(d.get("nonce") or ""), d.get("values"))}
