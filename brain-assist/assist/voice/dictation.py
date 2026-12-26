# SPDX-License-Identifier: MPL-2.0
"""WebSocket /v1/app/transcribe/ws — live dictation (SPEC §91).

The streaming twin of `POST /v1/app/transcribe`: the phone sends the PCM
while the person speaks, gets tentative `partial` texts (live_stt), and on
`end` the `final` text made exactly like the POST (`transcribe_speech`, the
whole utterance). The audio is already here when the person stops, so the
final also arrives sooner than an upload at the end.

    client: {"type":"hello", "lang"?: "it"|"auto"|…, "token"?}   (Bearer at the handshake preferred)
    server: {"type":"ready", "partials": bool}
    client: binary PCM16 mono 16 kHz frames …
    server: {"type":"partial", "text"}              (throttled, may be revised)
    client: {"type":"end"}
    server: {"type":"final", "text"}  then closes
    errors: {"type":"error", "code", "message"}, then closes

One connection = one dictation. Nothing is stored: the audio lives in this
connection's memory and is dropped when it closes.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
from typing import Dict, Optional

from fastapi import WebSocket, WebSocketDisconnect

from .. import config, llm, ratelimit
from . import live_stt
from ..auth import cross_site, principal_from_headers, set_peer, verify_token
from ..errors import ApiError
from .ws import _cap, _close, _peer, _proxied, _release, _take, pcm_to_wav
from ..lang import default_lang

log = logging.getLogger("brain-assist.dictation_ws")

MAX_BYTES = 10 * 1024 * 1024        # like POST /v1/app/transcribe: ~5 min of PCM16 16 kHz

# Open dictations per person and per address: each one holds up to 10 MB and runs partial STT on a timer. The
# per-address cap is high on purpose (behind the dashboard's nginx every web user shares the proxy's address).
_OPEN_BY_USER: Dict[str, int] = {}
_OPEN_BY_IP: Dict[str, int] = {}


def _idle_s() -> float:
    """Longest wait for the next frame or message (`DICTATION_IDLE_S`, default 60 s): a dictation is spoken live."""
    try:
        return max(0.1, float(os.getenv("DICTATION_IDLE_S") or 60))
    except ValueError:
        return 60.0


def _lang(raw) -> Optional[str]:
    lg = str(raw or default_lang()).strip().lower()[:5]
    return None if lg == "auto" or not lg.replace("-", "").isalpha() else lg


async def _send(ws: WebSocket, obj: dict) -> None:
    await ws.send_text(json.dumps(obj, ensure_ascii=False))


async def dictation_ws(websocket: WebSocket):
    if _proxied(websocket.headers) and cross_site(websocket.headers):
        await websocket.close(code=1008)
        return
    peer = _peer(websocket)
    if not _take(_OPEN_BY_IP, peer, _cap("DICTATION_MAX_PER_IP", 100)):
        await websocket.close(code=1013)
        return
    await websocket.accept()
    user_key = ""
    try:
        user_key = await _dictation(websocket)
    finally:
        _release(_OPEN_BY_IP, peer)
        if user_key:
            _release(_OPEN_BY_USER, user_key)


async def _dictation(websocket: WebSocket) -> str:
    """The dictation itself. Returns the person's key once it has taken a per-person slot ("" = none held)."""
    try:
        set_peer(websocket)
        p = await principal_from_headers(websocket.headers)
        hello = json.loads(await asyncio.wait_for(websocket.receive_text(), timeout=15))
        if not isinstance(hello, dict) or hello.get("type") != "hello":
            raise ApiError(400, "ws.hello_required", "first message must be 'hello'")
        if p is None:
            p = await verify_token(str(hello.get("token") or ""))
    except (ApiError, asyncio.TimeoutError, ValueError, WebSocketDisconnect) as e:
        if isinstance(e, ApiError):
            try:
                await _send(websocket, {"type": "error", "code": e.code, "message": e.message})
            except Exception:  # noqa: BLE001
                pass
        auth_fail = isinstance(e, ApiError) and e.status_code in (401, 403, 503)
        await _close(websocket, 4401 if auth_fail else 4400)
        return ""

    person = getattr(p, "user_id", None)
    if not _take(_OPEN_BY_USER, person or "?", _cap("DICTATION_MAX_PER_USER", 6)):
        await _send(websocket, {"type": "error", "code": "ws.too_many_connections",
                                "message": "too many open dictations for this profile"})
        await _close(websocket, 4429)
        return ""
    user_key = person or "?"
    try:
        ratelimit.check("voice", user_key)           # one dictation = one STT run (SPEC §909)
    except ApiError as e:
        await _send(websocket, {"type": "error", "code": e.code, "message": e.message})
        await _close(websocket, 4429)
        return user_key
    await _run(websocket, hello, person)
    return user_key


async def _run(websocket: WebSocket, hello: dict, person: Optional[str]) -> None:
    lang = _lang(hello.get("lang"))
    audio = bytearray()
    ms = config.settings().stt_partials_ms

    async def emit(text: str) -> None:
        await _send(websocket, {"type": "partial", "text": text})

    async def stt(pcm: bytes) -> str:
        return await llm.transcribe_partial(pcm_to_wav(pcm), "partial.wav", lang, person=person)

    live = live_stt.LivePartials(audio, emit, stt, interval_s=ms / 1000).start()
    await _send(websocket, {"type": "ready", "partials": ms > 0})
    try:
        while True:
            try:
                m = await asyncio.wait_for(websocket.receive(), timeout=_idle_s())
            except asyncio.TimeoutError:
                await live.stop()
                await _send(websocket, {"type": "error", "code": "ws.idle", "message": "no audio for too long"})
                await _close(websocket, 4408)
                return
            if m.get("type") == "websocket.disconnect":
                return
            if m.get("bytes") is not None:
                if len(audio) + len(m["bytes"]) > MAX_BYTES:
                    await live.stop()
                    await _send(websocket, {"type": "error", "code": "audio.too_large",
                                            "message": "audio over 10 MB"})
                    await _close(websocket, 4400)
                    return
                audio.extend(m["bytes"])
                continue
            try:
                t = json.loads(m.get("text") or "{}").get("type")
            except (ValueError, AttributeError):
                t = None
            if t == "cancel":
                await live.stop()
                await _close(websocket, 1000)
                return
            if t != "end":
                continue
            await live.stop()           # no partial after the final
            if not audio:
                await _send(websocket, {"type": "error", "code": "audio.empty", "message": "empty audio"})
                await _close(websocket, 4400)
                return
            try:
                text = await llm.transcribe_speech(pcm_to_wav(bytes(audio)), "dictation.wav", lang=lang,
                                                   mime="audio/wav", person=person)
            except ApiError as e:
                await _send(websocket, {"type": "error", "code": e.code, "message": e.message})
                await _close(websocket, 4502)
                return
            log.info("dictation: %d ms of audio", len(audio) * 1000 // live_stt.BYTES_PER_S)
            await _send(websocket, {"type": "final", "text": text})
            await _close(websocket, 1000)
            return
    except WebSocketDisconnect:
        return
    finally:
        await live.stop()
        audio.clear()
