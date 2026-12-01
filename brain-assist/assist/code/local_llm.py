# SPDX-License-Identifier: AGPL-3.0-only
"""ERI's models for a LOCAL `eri` session (SPEC §93.5): an OpenAI-compatible
endpoint at `/v1/code/llm/v1`, relayed to code-egress.

    GET  /v1/code/llm/v1/models             the caller's ERI Code models (registry ids), with their roles
    GET  /v1/code/llm/v1/budget             what the caller spent on paid models and the cap (SPEC §480)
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
ids the egress token allows), and stores no prompt or answer: they pass
through, they are never logged.

Paid (API) models are METERED here (SPEC §371), exactly like the chat and
ERI Code paths: the budget (§200: the key's monthly cap and the person's own
share of a shared key) is checked before the call, the usage the provider
reports is recorded into `paid_usage` after it — streamed or not — and a call
that ends without usage (stream cut, timeout, client gone) is recorded as an
ESTIMATE, flagged `source=cli_estimated`, never as zero.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import threading
import time
from typing import Any, AsyncIterator, Dict, List, Optional, Tuple

import httpx
from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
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
    with _lock:
        _inflight.clear()


def enabled() -> bool:
    return os.environ.get("CODE_LOCAL_LLM", "") in ("1", "true", "yes")


def egress_url() -> str:
    return os.environ.get("CODE_EGRESS_URL", "http://code-egress:8080/v1").rstrip("/")


# ── metering of paid models (SPEC §371) ─────────────────────────────────────

SRC_EXACT = "cli"                 # the provider reported the usage
SRC_ESTIMATED = "cli_estimated"   # no usage came back: estimated, flagged, deliberately on the high side
CHARS_PER_TOKEN = 3               # real text is ~4 chars/token: 3 over-counts a little (the safe side)
BILLED_STATUS = (408, 504)        # an answer that may still have been billed: estimated (input only)
IMAGE_TOKENS = 1600               # one inline image, whatever its size
INFLIGHT_TTL_S = 1800             # a reservation nobody released (a leak) is forgotten after this
DEFAULT_MAX_OUT = 16384

_lock = threading.Lock()
# call id -> (provider id, person, reserved amount, started monotonic, model id, estimated input tokens)
_inflight: Dict[int, Tuple[str, str, float, float, str, int]] = {}
_seq = [0]


def _text_tokens(s: str) -> int:
    return len(s) // CHARS_PER_TOKEN + 1


def estimate_input(body: Dict[str, Any]) -> int:
    """Tokens of what is sent: text by length, an inline image as a flat figure (its base64 is not text)."""
    n = 0

    def walk(v: Any) -> None:
        nonlocal n
        if isinstance(v, str):
            n += _text_tokens(v)
        elif isinstance(v, list):
            for x in v:
                walk(x)
        elif isinstance(v, dict):
            if v.get("type") in ("image_url", "image", "input_image"):
                n += IMAGE_TOKENS
                return
            for x in v.values():
                walk(x)
    walk(body.get("messages"))
    walk(body.get("tools"))
    walk(body.get("functions"))
    return n


def _int(v: Any) -> int:
    try:
        return max(0, int(v))
    except (TypeError, ValueError):
        return 0


def usage_of(d: Any) -> Optional[Tuple[int, int]]:
    """(input, output) tokens of an OpenAI `usage` object, None when absent or empty."""
    u = d.get("usage") if isinstance(d, dict) else None
    if not isinstance(u, dict):
        return None
    tin = _int(u.get("prompt_tokens") if u.get("prompt_tokens") is not None else u.get("input_tokens"))
    tout = _int(u.get("completion_tokens") if u.get("completion_tokens") is not None else u.get("output_tokens"))
    return (tin, tout) if (tin or tout) else None


def cache_of(d: Any) -> Tuple[int, int]:
    """(cache read, cache write) tokens of an OpenAI `usage` object (SPEC §373), (0, 0) when it has none."""
    from .. import paid_models
    sp = paid_models.split_usage(d.get("usage") if isinstance(d, dict) else None)
    return sp["cache_read"], sp["cache_write"]


def _sweep() -> None:
    """Drop the reservations of calls that never finished. It only FORGETS them: whoever holds the call
    (the stream's `finally`, Starlette's background task) records it, and a stream that legitimately runs past
    the TTL must not be charged twice."""
    now = time.monotonic()
    with _lock:
        for k in [k for k, v in _inflight.items() if now - v[3] > INFLIGHT_TTL_S]:
            _inflight.pop(k, None)


def check_and_reserve(model_id: str, person: str, est_in: int, max_out: int) -> int:
    """The budget BEFORE the call (402 `models.budget_exceeded`, as every other path) plus a reservation for
    the calls still in flight, so a burst of parallel calls cannot all pass a check that none has been charged
    for yet. Returns the reservation id for `release`."""
    from .. import paid_models
    _sweep()
    paid_models.ensure_budget(model_id, person)
    m = paid_models.model(model_id)
    if m is None:
        return 0
    p = paid_models.provider(m["provider_id"]) or {}
    amount = paid_models.cost_of(json.loads(m["cost"]), est_in, max_out)
    with _lock:
        others = [v for v in _inflight.values() if v[0] == m["provider_id"]]
        if others:
            reserved = sum(v[2] for v in others)
            if paid_models.spent_month(p["id"]) + reserved >= float(p["monthly_budget"]):
                raise ApiError(402, "models.budget_exceeded",
                               f"monthly budget of {p.get('label') or p.get('kind')} used up "
                               f"(calls in flight would exceed {p['monthly_budget']} {p['currency']})")
            cap = p.get("per_user_budget")
            if cap is not None and paid_models.shared_with_person(p, person):
                mine = sum(v[2] for v in others if v[1] == person)
                if paid_models.spent_by(p["id"], person) + mine >= float(cap):
                    raise ApiError(402, "models.budget_exceeded",
                                   f"your monthly budget on {p.get('label') or p.get('kind')} used up "
                                   f"({cap} {p['currency']})")
        _seq[0] += 1
        rid = _seq[0]
        _inflight[rid] = (m["provider_id"], person, amount, time.monotonic(), model_id, est_in)
    return rid


def release(rid: int) -> None:
    with _lock:
        _inflight.pop(rid, None)


class Meter:
    """What one paid call used. `feed` sees the bytes of an SSE answer as they pass; `finish` records ONCE,
    whatever happened (end, error, timeout, client gone): the exact usage when the provider sent it, else an
    estimate flagged `cli_estimated`."""

    def __init__(self, model_id: str, person: str, ref: str, est_in: int, rid: int) -> None:
        self.model_id, self.person, self.ref, self.est_in, self.rid = model_id, person, ref, est_in, rid
        self.usage: Optional[Tuple[int, int]] = None
        self.cache: Tuple[int, int] = (0, 0)       # (read, write) tokens, part of the input figure
        self.out_chars = 0
        self.complete = False         # [DONE] or a finish_reason was seen
        self.done = False
        self._buf = b""

    def _event(self, line: bytes) -> None:
        line = line.strip()
        if not line.startswith(b"data:"):
            return
        data = line[5:].strip()
        if data == b"[DONE]":
            self.complete = True
            return
        if not data:
            return
        try:
            d = json.loads(data)
        except ValueError:
            return
        u = usage_of(d)
        if u is not None:
            self.usage = u
            self.cache = cache_of(d)
        for ch in (d.get("choices") or []) if isinstance(d, dict) else []:
            if (ch or {}).get("finish_reason"):
                self.complete = True
            delta = (ch or {}).get("delta") or {}
            for k in ("content", "reasoning_content", "reasoning"):
                if isinstance(delta.get(k), str):
                    self.out_chars += len(delta[k])
            for tc in delta.get("tool_calls") or []:
                fn = (tc or {}).get("function") or {}
                self.out_chars += len(str(fn.get("arguments") or "")) + len(str(fn.get("name") or ""))

    def feed(self, chunk: bytes) -> None:
        self._buf += chunk
        *lines, self._buf = self._buf.split(b"\n")
        for ln in lines:
            self._event(ln)
        if len(self._buf) > 1_000_000:         # a line that never ends: do not hoard it
            self._buf = b""

    def set_json(self, raw: bytes) -> None:
        try:
            d = json.loads(raw)
        except ValueError:
            return
        self.usage = usage_of(d)
        self.cache = cache_of(d) if self.usage is not None else (0, 0)
        self.complete = True
        if self.usage is None and isinstance(d, dict):
            for ch in d.get("choices") or []:
                msg = (ch or {}).get("message") or {}
                self.out_chars += len(str(msg.get("content") or "")) + len(json.dumps(msg.get("tool_calls") or []))

    def finish(self) -> Optional[Dict[str, Any]]:
        if self.done:
            return None
        self.done = True
        release(self.rid)
        from .. import paid_models
        try:
            self._event(self._buf)               # a last line without a newline
            est_out = self.out_chars // CHARS_PER_TOKEN + 1 if self.out_chars else 0
            crd, cwr = (self.cache if self.usage is not None else (0, 0))
            if self.usage is not None and self.complete:
                tin, tout, src = self.usage[0], self.usage[1], SRC_EXACT
            elif self.usage is not None:
                # usage came early but the answer was cut: the provider's input figure, the larger output figure
                tin, tout, src = self.usage[0], max(self.usage[1], est_out), SRC_ESTIMATED
            else:
                tin, tout, src = self.est_in, est_out, SRC_ESTIMATED
            rec = paid_models.record(self.person, self.model_id, src, self.ref, tin, tout, crd, cwr)
            try:
                paid_models.ensure_budget(self.model_id, self.person)     # the budget AFTER the call
            except ApiError:
                log.info("budget of a paid model used up by this call; the next one is refused")
            return rec
        except Exception:  # noqa: BLE001 - accounting never breaks a call
            log.exception("paid usage of a CLI call not recorded")
            return None


def _clamp_paid(body: Dict[str, Any], m: model_registry.Model) -> int:
    """A paid call is bounded by the registry, not by the client: one choice, an output cap, usage in the
    stream. Returns the output cap used for the reservation."""
    cap = max(1, int(m.max_tokens or DEFAULT_MAX_OUT))
    for k in ("max_tokens", "max_completion_tokens"):
        if k in body:
            body[k] = min(_int(body[k]) or cap, cap)
    if "max_tokens" not in body and "max_completion_tokens" not in body:
        body["max_tokens"] = cap
    body.pop("n", None)           # one choice (the default); not forced, some providers reject the parameter
    if body.get("stream"):
        so = body.get("stream_options") if isinstance(body.get("stream_options"), dict) else {}
        body["stream_options"] = {**so, "include_usage": True}
    return _int(body.get("max_tokens") or body.get("max_completion_tokens")) or cap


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
    for row in model_registry.visible(person, "code", reg, scope=scope, surface="queri"):
        m = reg.models.get(row["id"])
        if m is not None and row.get("available") and "executor" in m.code_roles:
            out.append(m)
    return out


def _advisors(p: Principal) -> List[model_registry.Model]:
    """The API models the caller may consult as the CLI's advisor (SPEC §193, §480): the executors of the relay that pass
    ERI Code's own advisor rule (`service._advisor_usable`: paid, enabled, for Code, the person's to use, available).
    Never a model the relay would not already answer: the advisor widens nothing."""
    return [m for m in _models(p) if svc._advisor_usable(p, m.id)]


def _price(m: model_registry.Model) -> Optional[Dict[str, float]]:
    """The model's price per million tokens as the SERVER knows it (pi's `cost` shape), or None when it has none
    or is not in USD (pi writes «$»: a EUR key shows no price rather than a wrong sign). Never computed here."""
    from .. import paid_models
    c = m.cost or {}
    if not m.paid or (c.get("currency") or "USD") != "USD":
        return None
    rd, wr = paid_models.cache_prices(c)
    return {"input": float(c.get("input_per_mtok") or 0), "output": float(c.get("output_per_mtok") or 0),
            "cacheRead": rd, "cacheWrite": wr}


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
    usable = _models(p)
    adv = {m.id for m in _advisors(p)}
    from .. import local_models
    dflt = local_models.default_for("queri")
    usable = sorted(usable, key=lambda m: m.id != dflt)       # the owner's default first
    out = []
    for m in usable:
        row = {"id": m.id, "object": "model", "owned_by": "eri", "name": m.label, "default": m.id == dflt,
               "context_window": m.context_window, "max_tokens": m.max_tokens, "paid": m.paid, "vision": m.vision,
               "roles": ["executor", *(["advisor"] if m.id in adv else [])]}
        price = _price(m)
        if price:
            row["cost"] = price
        out.append(row)
    return {"object": "list", "data": out}


@router.get("/v1/code/llm/v1/budget")
async def budget(p: Principal = Depends(require_principal)):
    """SPEC §480: what this person spent on the paid models of the relay and the cap that stops them, from the
    server's ledger (the same one the 402 reads). `paid: false` when they have no API model."""
    from .. import paid_models
    _caller(p)
    usable = _models(p)
    pids = []
    for m in usable:
        if m.paid:
            row = paid_models.model(m.id)
            if row:
                pids.append(row["provider_id"])
    return paid_models.budget_status(model_registry.caller(p)[0], pids)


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
    meter: Optional[Meter] = None
    if chosen.paid:
        person = model_registry.caller(p)[0]
        max_out = _clamp_paid(body, chosen)
        est_in = estimate_input(body)
        try:
            rid = check_and_reserve(chosen.id, person, est_in, max_out)
        except ApiError as e:
            return _openai_error(402, "code.budget_exceeded", e.message)
        meter = Meter(chosen.id, person, local_sid(p), est_in, rid)
    if not chosen.paid:
        # the QuERI setting of the owner (Settings, «Local models»): fills only what the client left out, so a flag
        # the person passed on the command line (--temperature …) wins
        from .. import llm, local_models
        thinking = llm._local_thinking(chosen.id, body.get("chat_template_kwargs")) or bool(body.get("reasoning_effort"))
        for k, v in local_models.sampling_for("queri", chosen.id, thinking).items():
            body.setdefault(k, v)
    body["model"] = chosen.upstream or chosen.id
    upstreams = tuple(sorted({m.upstream or m.id for m in usable}))
    payload = json.dumps(body).encode()
    client = http.client()
    resp: Optional[httpx.Response] = None
    for attempt in (0, 1):
        try:
            tok = await _egress_token(p, upstreams, fresh=attempt == 1)
        except BaseException:
            if meter:
                release(meter.rid)
            raise
        req = client.build_request("POST", f"{egress_url()}/chat/completions", content=payload,
                                   headers={"Authorization": f"Bearer {tok}", "Content-Type": "application/json",
                                            "Accept": request.headers.get("accept", "application/json")},
                                   timeout=httpx.Timeout(600.0, connect=10.0))
        try:
            resp = await client.send(req, stream=True)
        except httpx.HTTPError as e:
            log.warning("code-egress unreachable for a local session (%s)", type(e).__name__)
            if meter:
                # never reached the provider when it did not even connect; a timeout after the request left may have
                if isinstance(e, (httpx.ReadTimeout, httpx.WriteTimeout, httpx.PoolTimeout)) or not isinstance(
                        e, (httpx.ConnectError, httpx.ConnectTimeout)):
                    meter.finish()
                else:
                    release(meter.rid)
            return _openai_error(502, "code.egress_down", "the model proxy is unreachable")
        if resp.status_code == 401 and attempt == 0:
            # the cached token expired in between (or the egress key rotated): once more, fresh
            await resp.aclose()
            continue
        break
    assert resp is not None
    # decoded bytes (`aiter_bytes`): a compressed upstream answer is passed on plain
    headers = {"Cache-Control": "no-store", "X-Accel-Buffering": "no"}
    ctype = resp.headers.get("content-type", "application/json")
    if meter is None:
        return StreamingResponse(resp.aiter_bytes(), status_code=resp.status_code, media_type=ctype,
                                 headers=headers, background=BackgroundTask(resp.aclose))
    if resp.status_code >= 300:
        if resp.status_code in BILLED_STATUS:
            # the gateway gave up waiting: the provider may well have kept working and billing
            meter.finish()
        else:
            # refused (auth, validation, rate limit, overload): nothing was generated, nothing is billed
            release(meter.rid)
        return StreamingResponse(resp.aiter_bytes(), status_code=resp.status_code, media_type=ctype,
                                 headers=headers, background=BackgroundTask(resp.aclose))
    if not ctype.startswith("text/event-stream"):
        try:
            raw = await resp.aread()
        except httpx.HTTPError:
            meter.finish()                              # sent, no answer read: the input was probably billed
            await resp.aclose()
            return _openai_error(502, "code.egress_down", "the model proxy dropped the answer")
        await resp.aclose()
        meter.set_json(raw)
        meter.finish()
        return Response(raw, status_code=resp.status_code, media_type=ctype, headers=headers)
    return StreamingResponse(_metered(resp, meter), status_code=resp.status_code, media_type=ctype,
                             headers=headers, background=BackgroundTask(_close, resp, meter))


async def _metered(resp: httpx.Response, meter: Meter) -> AsyncIterator[bytes]:
    """The SSE answer, passed on as it comes and read for its usage. Whatever ends it (the last chunk, an
    upstream error, the client leaving), the call is recorded once."""
    try:
        async for chunk in resp.aiter_bytes():
            meter.feed(chunk)
            yield chunk
    finally:
        meter.finish()
        await resp.aclose()


async def _close(resp: httpx.Response, meter: Meter) -> None:
    meter.finish()
    await resp.aclose()
