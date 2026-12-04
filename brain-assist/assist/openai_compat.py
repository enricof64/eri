# SPDX-License-Identifier: AGPL-3.0-only
"""OpenAI-compatible channel (P9 §4.1): `POST /v1/chat/completions`, `GET /v1/models`.

For LiteLLM (alias `eri`), Open WebUI and the :8769 dashboard. Behind it is
the orchestrator with ALL the server tools, like the app.

Rules not visible from the code:
- Auth: Bearer `sbmcp_*` like the rest (one token per consumer,
  `litellm-eri`, `dashboard-eri`...). The scope is the token's.
- OpenAI clients are stateless: the history is what the
  client sends (last HISTORY_TURNS turns, text only). The session only serves to
  serialize turns and, in the future, for the end-of-session summary.
- A client `system` message does NOT enter the system prompt (it would break
  the prefix cache): it becomes a `[Istruzioni del client: ...]` line in the user
  message, truncated to 1,000 characters.
- Client `tools`: ignored. `max_tokens`: server-side cap.
- Streaming: SSE `chat.completion.chunk`; during tools SSE COMMENTS
  (`: Cerco sul web…`) are sent as keep-alive, which clients ignore.
- Conversation history (SPEC §16): every turn is stored (unless
  `CHAT_HISTORY_API_MODE=header`). `X-Conversation-Id: <id>` (or the body field
  `conversation_id`, an alias: the header wins) appends to an
  existing conversation of the caller (404 otherwise); the id is returned in
  the `X-Conversation-Id` response header when known before the answer, and
  always as `conversation_id` in the JSON body / the final stream chunk.
- Reasoning (SPEC §37.3.2): optional `reasoning_effort` (`none`/`minimal` = off,
  `low`/`medium`/`high` = on at that level) and `thinking` (bool, `false` wins),
  mapped like the chat's Think toggle; other values -> 422 `request.invalid`.
  With either field `eri-high` no longer forces ASSIST_MODEL_DEEP; without
  them nothing changes.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import re
import time
import uuid
from typing import Any, AsyncIterator, Dict, List, Optional, Tuple

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, StreamingResponse

from . import lifecycle, orchestrator, vision
from .auth import Principal, require_principal
from .config import settings
from .errors import ApiError

router = APIRouter(prefix="/v1")

MODELS = ("eri", "eri-high")
CHANNEL_NOTE = ("text chat (OpenAI API), not read aloud: you may use short lists, "
                "light markdown and links")
KEEPALIVE_S = 15.0
RESTART_TEXT = "Il server si sta riavviando: la risposta è stata interrotta, riprova tra poco."
_SID_RE = re.compile(r"[^A-Za-z0-9_.:-]")


@router.get("/models")
async def models(p: Principal = Depends(require_principal)):
    now = int(time.time())
    return {"object": "list", "data": [
        {"id": m, "object": "model", "created": now, "owned_by": "brain-assist"} for m in MODELS]}


def _text_of(content: Any) -> Tuple[str, List[str]]:
    """(text, [image urls]) from an OpenAI `content` (string or parts)."""
    if isinstance(content, str):
        return content, []
    texts, imgs = [], []
    for part in content or []:
        if not isinstance(part, dict):
            continue
        if part.get("type") == "text":
            texts.append(str(part.get("text") or ""))
        elif part.get("type") == "image_url":
            iu = part.get("image_url")
            url = iu.get("url") if isinstance(iu, dict) else iu
            if isinstance(url, str):
                imgs.append(url)
    return "\n".join(t for t in texts if t), imgs


def _image(urls: List[str]) -> Optional["vision.TurnImage"]:
    """Data URLs only: an http URL would make the server download an address
    chosen by the client (SSRF)."""
    for u in urls:
        m = re.match(r"data:(image/[a-z+.-]+);base64,(.*)$", u, re.S)
        if m:
            try:
                raw = base64.b64decode(m.group(2), validate=False)
            except ValueError:
                raise ApiError(422, "image.invalid", "image_url is not valid base64")
            return vision.from_bytes(raw, m.group(1), "gallery")
    return None


def parse_messages(messages: List[dict]) -> Dict[str, Any]:
    if not isinstance(messages, list) or not messages:
        raise ApiError(422, "request.invalid", "messages must be a non-empty list")
    system_parts: List[str] = []
    convo: List[Tuple[str, str, List[str]]] = []
    for m in messages:
        if not isinstance(m, dict):
            continue
        role = m.get("role")
        text, imgs = _text_of(m.get("content"))
        if role in ("system", "developer"):
            if text.strip():
                system_parts.append(text.strip())
        elif role in ("user", "assistant") and (text.strip() or imgs):
            convo.append((role, text.strip(), imgs))
        # tool / function: ignored (tools are executed by the server)
    if not convo or convo[-1][0] != "user":
        raise ApiError(422, "request.invalid", "the last message must be from the user")
    last = convo.pop()
    hist: List[dict] = []
    for role, text, imgs in convo:
        if imgs and role == "user":
            text = (vision.placeholder("gallery") + " " + text).strip()
        if hist and hist[-1]["role"] == role:       # two in a row: they are merged
            hist[-1]["content"] += "\n" + text
        else:
            hist.append({"role": role, "content": text})
    while hist and hist[0]["role"] != "user":
        hist.pop(0)
    first_user = next((t for r, t, _ in convo if r == "user"), last[1])
    return {"text": last[1], "images": last[2], "history": hist,
            "client_instructions": "\n".join(system_parts), "first_user": first_user}


def _session_id(request: Request, body: Dict[str, Any], p: Principal, first_user: str) -> str:
    raw = (request.headers.get("x-session-id") or body.get("session_id") or body.get("user") or "")
    raw = _SID_RE.sub("", str(raw))[:56]
    if raw:
        return "oa-" + raw
    h = hashlib.sha256(f"{p.token_name}\x00{first_user}".encode()).hexdigest()[:32]
    return "oa-" + h


def _usage(timings: Dict[str, Any]) -> Dict[str, int]:
    pt = sum(int(x.get("prompt_tokens") or 0) for x in timings.get("llm", []))
    ct = sum(int(x.get("completion_tokens") or 0) for x in timings.get("llm", []))
    return {"prompt_tokens": pt, "completion_tokens": ct, "total_tokens": pt + ct}


def _parse_thinking_fields(body: dict) -> Tuple[Optional[bool], Optional[str]]:
    """Parse reasoning_effort and thinking fields. Returns (thinking, reasoning_level).
    Raises ApiError on invalid values."""
    thinking_val = body.get("thinking")
    effort_val = body.get("reasoning_effort")

    # Validate thinking field
    if thinking_val is not None and not isinstance(thinking_val, bool):
        raise ApiError(422, "request.invalid", "thinking must be a boolean")

    # Validate reasoning_effort field
    if effort_val is not None:
        if not isinstance(effort_val, str):
            raise ApiError(422, "request.invalid", "reasoning_effort must be a string")
        if effort_val not in ("none", "minimal", "low", "medium", "high", "xhigh"):
            raise ApiError(422, "request.invalid",
                          "reasoning_effort must be one of none, minimal, low, medium, high, xhigh")

    # Determine thinking and level
    thinking = None
    level = None

    if thinking_val is False:
        # thinking=False wins over any effort
        thinking = False
    elif effort_val in ("none", "minimal"):
        # These turn off thinking
        thinking = False
    elif effort_val in ("low", "medium", "high", "xhigh"):
        # These turn on thinking with a level; one the model lacks (`xhigh` on Qwen, which takes low/medium/high)
        # resolves to the model's default level when the request is built (model_registry.level_or_default), never an error
        thinking = True
        level = effort_val
    elif thinking_val is True:
        # thinking=True with no effort
        thinking = True

    return thinking, level


@router.post("/chat/completions")
async def chat_completions(request: Request, p: Principal = Depends(require_principal)):
    try:
        body = await request.json()
    except ValueError:
        raise ApiError(422, "request.invalid", "body must be JSON")
    if not isinstance(body, dict):
        raise ApiError(422, "request.invalid", "body must be a JSON object")
    req_model = body.get("model") or "eri"
    if req_model not in MODELS:
        raise ApiError(404, "model.not_found", f"model '{req_model}' not available: use eri or eri-high")

    # Parse thinking fields
    thinking, reasoning_level = _parse_thinking_fields(body)

    parsed = parse_messages(body.get("messages"))
    image = await asyncio.to_thread(_image, parsed["images"]) if parsed["images"] else None
    # Only force model_deep for "eri-high" if thinking fields are not present
    model = None
    if req_model == "eri-high" and thinking is None and reasoning_level is None:
        model = settings().model_deep
    ctx = {"channel_note": CHANNEL_NOTE}
    if parsed["client_instructions"]:
        ctx["client_instructions"] = parsed["client_instructions"]
    sid = _session_id(request, body, p, parsed["first_user"])
    sess = orchestrator.get_session(p, sid)
    # the header wins; the body's `conversation_id` is an alias (SPEC §154.13: a client that cannot set headers)
    conv_id = (request.headers.get("x-conversation-id") or str(body.get("conversation_id") or "")).strip()[:64] or None
    if conv_id:
        # Checked before streaming starts: a wrong id is a clean 404/409.
        from .history import service as history
        if (await history.readable(conv_id, p))[0]["read_only"]:
            raise ApiError(409, "history.read_only", "this conversation is read-only")
    hist = orchestrator._trim_history(parsed["history"], settings().history_turns)
    cid = "chatcmpl-" + uuid.uuid4().hex[:24]
    created = int(time.time())

    async def run(on_delta=None, on_status=None):
        with lifecycle.api_turn():          # SPEC §217: counted by /health `active_turns`
            async with sess.lock:
                sess.history = list(hist)
                return await orchestrator.start_turn(
                    p, sess, parsed["text"], ctx, model, on_delta=on_delta, on_status=on_status,
                    image=image, conversation_id=conv_id, client="api",
                    thinking=thinking, reasoning_level=reasoning_level)

    if not body.get("stream"):
        res = await run()
        headers = {"X-Session-Id": sid}
        if res.conversation_id:
            headers["X-Conversation-Id"] = res.conversation_id
        return JSONResponse({
            "id": cid, "object": "chat.completion", "created": created, "model": req_model,
            "choices": [{"index": 0, "message": {"role": "assistant", "content": res.text},
                         "finish_reason": "stop"}],
            "usage": _usage(res.timings), "conversation_id": res.conversation_id},
            headers=headers)

    include_usage = bool((body.get("stream_options") or {}).get("include_usage"))
    headers = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no", "X-Session-Id": sid}
    known = conv_id or (sess.conversation_id if not sess.conversation_new else None)
    if known:
        headers["X-Conversation-Id"] = known
    return StreamingResponse(_stream(run, cid, created, req_model, include_usage),
                             media_type="text/event-stream", headers=headers)


def _chunk(cid: str, created: int, model: str, delta: dict, finish: Optional[str] = None,
           conversation_id: Optional[str] = None) -> str:
    d = {"id": cid, "object": "chat.completion.chunk", "created": created, "model": model,
         "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}
    if conversation_id:
        d["conversation_id"] = conversation_id
    return "data: " + json.dumps(d, ensure_ascii=False) + "\n\n"


async def _stream(run, cid: str, created: int, model: str, include_usage: bool) -> AsyncIterator[str]:
    q: asyncio.Queue = asyncio.Queue()

    async def on_delta(t: str) -> None:
        await q.put(("delta", t))

    async def on_status(t: str) -> None:
        await q.put(("status", t))

    async def worker():
        try:
            await q.put(("done", await run(on_delta, on_status)))
        except ApiError as e:
            await q.put(("error", e))
        except Exception as e:  # noqa: BLE001
            await q.put(("error", ApiError(500, "internal", type(e).__name__)))

    task = asyncio.create_task(worker())
    sent_any = False
    last_out = time.monotonic()
    try:
        yield _chunk(cid, created, model, {"role": "assistant", "content": ""})
        while True:
            # SPEC §217: look every second whether the process started draining
            # and the time uvicorn gives open streams is nearly up (a longer wait
            # begun before SIGTERM would sleep through it)
            try:
                kind, val = await asyncio.wait_for(q.get(), timeout=1.0)
            except asyncio.TimeoutError:
                if lifecycle.stream_deadline_passed():
                    # say goodbye ourselves, with the turn's note written first:
                    # a truncated stream looks like a network failure to the client
                    task.cancel()
                    await asyncio.wait([task], timeout=3)
                    yield _chunk(cid, created, model,
                                 {"content": ("\n\n" if sent_any else "") + RESTART_TEXT})
                    yield _chunk(cid, created, model, {}, "stop")
                    yield "data: " + json.dumps({"error": {"code": "server.restarting",
                                                           "message": RESTART_TEXT}}) + "\n\n"
                    break
                if time.monotonic() - last_out >= KEEPALIVE_S:
                    last_out = time.monotonic()
                    yield ": keep-alive\n\n"
                continue
            last_out = time.monotonic()
            if kind == "delta":
                if val:
                    sent_any = True
                    yield _chunk(cid, created, model, {"content": val})
            elif kind == "status":
                yield f": {str(val)[:80]}\n\n"
            elif kind == "error":
                msg = "Scusa, ho avuto un problema. Riprova tra poco."
                yield _chunk(cid, created, model, {"content": ("\n\n" if sent_any else "") + msg})
                yield _chunk(cid, created, model, {}, "stop")
                yield "data: " + json.dumps({"error": {"code": val.code, "message": val.message}}) + "\n\n"
                break
            else:
                res = val
                if not sent_any and res.text:
                    yield _chunk(cid, created, model, {"content": res.text})
                yield _chunk(cid, created, model, {}, "stop", res.conversation_id)
                if include_usage:
                    yield "data: " + json.dumps({"id": cid, "object": "chat.completion.chunk",
                                                 "created": created, "model": model, "choices": [],
                                                 "usage": _usage(res.timings)}) + "\n\n"
                break
        yield "data: [DONE]\n\n"
    finally:
        if not task.done():
            task.cancel()
