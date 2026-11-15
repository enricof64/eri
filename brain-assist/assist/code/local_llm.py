"""ERI's models for a LOCAL `eri` session (SPEC §93.5): an OpenAI-compatible
endpoint at `/v1/code/llm/v1`, relayed to code-egress.

    GET  /v1/code/llm/v1/models             the caller's ERI Code models (registry ids)
    POST /v1/code/llm/v1/chat/completions   relayed to code-egress, streamed back

The `eri` CLI calls these with the person's device token (a «Collega l'app»
pairing, `sbmcp_…`) as an ordinary OpenAI API key. Who may: the same rule as
ERI Code itself (`service.require_code`: CODE_OWNERS from the owner's own
clients, or a work space's code role). Off unless `CODE_LOCAL_LLM=1`.

Why a relay and not a public route to code-egress (plan §6.1): the model
calls still pass through code-egress — interactive-first GPU priority, live
activity, the LiteLLM key swap and the `user=eri-code:<sid>` tag — but the
client holds ONE credential, revocable from the dashboard, and no egress
token: brain-assist asks the runner for a short-lived one (`POST
/egress-tokens`, `local-…` session id per person and client, the person's
model upstream ids only) and keeps it in memory until a minute before it
expires. No new public route, no compose network change.

The relay rewrites `model` from the registry id to its upstream id (the only
ids the egress token allows), and stores nothing: prompts and answers pass
through, they are never logged.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import time
from typing import Any, Dict, List, Optional, Tuple

import httpx
from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, StreamingResponse
from starlette.background import BackgroundTask

from .. import http, model_registry
from ..auth import Principal, require_principal
from ..errors import ApiError
from . import service as svc

log = logging.getLogger("brain-assist.code.local_llm")

router = APIRouter()

MAX_BODY = 8 * 1024 * 1024
TOKEN_TTL_S = 900
REFRESH_BEFORE_S = 60

# (user, client) -> (token, expires at monotonic, models)
_tokens: Dict[Tuple[str, str], Tuple[str, float, Tuple[str, ...]]] = {}


def reset() -> None:
    _tokens.clear()


def enabled() -> bool:
    return os.environ.get("CODE_LOCAL_LLM", "") in ("1", "true", "yes")


def egress_url() -> str:
    return os.environ.get("CODE_EGRESS_URL", "http://code-egress:8080/v1").rstrip("/")


def _caller(p: Principal) -> None:
    if not enabled():
        raise ApiError(404, "code.local_disabled", "local ERI Code sessions are not enabled on this server")
    svc.require_code(p)


def local_sid(p: Principal) -> str:
    """One egress session per person and client: the activity the egress keeps
    for it is the CLI's own, never a runner session's."""
    who = f"{p.user_id}\0{p.token_name or ''}\0{getattr(getattr(p, 'space', None), 'id', '') or ''}"
    return "local-" + hashlib.sha256(who.encode()).hexdigest()[:24]


def _models(p: Principal) -> List[model_registry.Model]:
    """The caller's usable Code models (executor role), as registry entries."""
    person, scope = model_registry.caller(p)
    reg = model_registry.load()
    out = []
    for row in model_registry.visible(person, "code", reg, scope=scope):
        m = reg.models.get(row["id"])
        if m is not None and row.get("available") and "executor" in m.code_roles:
            out.append(m)
    return out


async def _egress_token(p: Principal, upstreams: Tuple[str, ...], fresh: bool = False) -> str:
    key = (p.user_id, f"{p.token_name or ''}/{getattr(getattr(p, 'space', None), 'id', '') or ''}")
    now = time.monotonic()
    hit = _tokens.get(key)
    if hit and not fresh and hit[2] == upstreams and hit[1] - REFRESH_BEFORE_S > now:
        return hit[0]
    d = await svc.runner("POST", "/egress-tokens",
                         {"sid": local_sid(p), "models": list(upstreams), "ttl_s": TOKEN_TTL_S}, timeout=15)
    tok = str(d.get("token") or "")
    if not tok:
        raise ApiError(502, "code.egress_token", "the runner did not issue an egress token")
    _tokens[key] = (tok, now + float(d.get("expires_in") or TOKEN_TTL_S), upstreams)
    return tok


@router.get("/v1/code/llm/v1/models")
async def models(p: Principal = Depends(require_principal)):
    _caller(p)
    return {"object": "list", "data": [
        {"id": m.id, "object": "model", "owned_by": "eri", "name": m.label,
         "context_window": m.context_window, "max_tokens": m.max_tokens, "paid": m.paid, "vision": m.vision}
        for m in _models(p)]}


def _openai_error(status: int, code: str, message: str) -> JSONResponse:
    # the OpenAI error shape: Pi shows `error.message` to the person
    return JSONResponse({"error": {"message": message, "type": "eri", "code": code}}, status_code=status)


@router.post("/v1/code/llm/v1/chat/completions")
async def chat_completions(request: Request, p: Principal = Depends(require_principal)):
    _caller(p)
    raw = await request.body()
    if len(raw) > MAX_BODY:
        return _openai_error(413, "code.too_big", "request too large")
    try:
        body: Dict[str, Any] = json.loads(raw)
    except ValueError:
        return _openai_error(400, "code.json", "invalid JSON")
    if not isinstance(body, dict):
        return _openai_error(400, "code.json", "invalid JSON")
    usable = _models(p)
    chosen: Optional[model_registry.Model] = next((m for m in usable if m.id == body.get("model")), None)
    if chosen is None:
        return _openai_error(404, "code.model", f"model {body.get('model')!r} is not available to you")
    if chosen.paid:
        from .. import paid_models
        try:
            paid_models.ensure_budget(chosen.id, model_registry.caller(p)[0])
        except ApiError as e:
            return _openai_error(402, "code.budget_exceeded", e.message)
    body["model"] = chosen.upstream or chosen.id
    upstreams = tuple(sorted({m.upstream or m.id for m in usable}))
    payload = json.dumps(body).encode()
    client = http.client()
    resp: Optional[httpx.Response] = None
    for attempt in (0, 1):
        tok = await _egress_token(p, upstreams, fresh=attempt == 1)
        req = client.build_request("POST", f"{egress_url()}/chat/completions", content=payload,
                                   headers={"Authorization": f"Bearer {tok}", "Content-Type": "application/json",
                                            "Accept": request.headers.get("accept", "application/json")},
                                   timeout=httpx.Timeout(600.0, connect=10.0))
        try:
            resp = await client.send(req, stream=True)
        except httpx.HTTPError as e:
            log.warning("code-egress unreachable for a local session (%s)", type(e).__name__)
            return _openai_error(502, "code.egress_down", "the model proxy is unreachable")
        if resp.status_code == 401 and attempt == 0:
            # the cached token expired in between (or the egress key rotated): once more, fresh
            await resp.aclose()
            continue
        break
    assert resp is not None
    # decoded bytes (`aiter_bytes`): a compressed upstream answer is passed on plain
    headers = {"Cache-Control": "no-store", "X-Accel-Buffering": "no"}
    return StreamingResponse(resp.aiter_bytes(), status_code=resp.status_code,
                             media_type=resp.headers.get("content-type", "application/json"),
                             headers=headers, background=BackgroundTask(resp.aclose))
