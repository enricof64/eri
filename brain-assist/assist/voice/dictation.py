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
from typing import Optional

from fastapi import WebSocket, WebSocketDisconnect

from .. import config, llm
from . import live_stt
from ..auth import cross_site, principal_from_headers, set_peer, verify_token
from ..errors import ApiError
from .ws import _close, _proxied, pcm_to_wav
from ..lang import default_lang

log = logging.getLogger("brain-assist.dictation_ws")

MAX_BYTES = 10 * 1024 * 1024        # like POST /v1/app/transcribe: ~5 min of PCM16 16 kHz


def _lang(raw) -> Optional[str]:
    lg = str(raw or default_lang()).strip().lower()[:5]
    return None if lg == "auto" or not lg.replace("-", "").isalpha() else lg


async def _send(ws: WebSocket, obj: dict) -> None:
    await ws.send_text(json.dumps(obj, ensure_ascii=False))


async def dictation_ws(websocket: WebSocket):
    if _proxied(websocket.headers) and cross_site(websocket.headers):
        await websocket.close(code=1008)
        return
    await websocket.accept()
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
        return

    lang = _lang(hello.get("lang"))
    person = getattr(p, "user_id", None)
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
            m = await websocket.receive()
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
