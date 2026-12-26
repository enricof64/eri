# SPDX-License-Identifier: MPL-2.0
"""The spoken news bulletin as audio (SPEC §96.4, roadmap `news-spoken-audio`).

The edition's `spoken_script` (a ~90 s TG-style text, written when
`edition.spoken_script` is on) is turned into speech by the voice every other
surface uses (`llm.speech_stream`). Nothing is stored: the audio is rendered
when the person presses play, from the script kept in the message's `meta`, so
there is no file to expire or to erase (the script goes with the message).

Off by default: `NEWS_SPOKEN_AUDIO=1` turns it on. With it on, a new edition's
message carries `meta.spoken_audio = true` and the clients fetch
`GET /v1/news/spoken/{message_id}`.
"""
from __future__ import annotations

import os
from typing import Optional

from .. import llm
from ..errors import ApiError
from ..lang import person_language

MAX_CHARS = 1500            # the same cap the WhatsApp voice note uses


def enabled() -> bool:
    return (os.getenv("NEWS_SPOKEN_AUDIO") or "").strip().lower() in ("1", "true", "yes", "on")


def script_of(uid: str, message_id: str) -> Optional[str]:
    """The spoken script of one of THE PERSON'S OWN news messages, else None."""
    from ..history import service as history
    st = history.store()
    msg = st.get_message(message_id)
    if not msg:
        return None
    conv = st.get_conversation(msg.get("conversation_id") or "")
    if not conv or conv.get("owner") != uid:
        return None
    meta = msg.get("meta") or {}
    if meta.get("kind") != "news_digest":
        return None
    return (meta.get("spoken_script") or "").strip() or None


async def render(uid: str, message_id: str) -> bytes:
    """The WAV of the bulletin. Errors: 404 `news.audio_off` / `news.no_script`, 502 from the voice."""
    if not enabled():
        raise ApiError(404, "news.audio_off", "the spoken bulletin is not switched on")
    script = script_of(uid, message_id)
    if not script:
        raise ApiError(404, "news.no_script", "this edition has no spoken script")
    buf = bytearray()
    async for chunk in llm.speech_stream(script[:MAX_CHARS], fmt="wav", lang=person_language(uid)):
        buf.extend(chunk)
    if not buf:
        raise ApiError(502, "tts.empty", "the voice returned no audio")
    return bytes(buf)
