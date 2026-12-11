# SPDX-License-Identifier: AGPL-3.0-only
"""How an answer is written when it will be SPOKEN in a live conversation (SPEC §892).

Three modes of reply, told apart on the server, no client flag:

- **text**: a typed turn in ERI Chat (Markdown, tables allowed: `STYLE_CHAT`);
- **pill**: the side-key assistant (client `assist`): `STYLE_VOICE` in the system prompt, one to three
  sentences, already the default of that client;
- **live**: a spoken turn (audio in, audio out) of a chat client: ERI Chat's voice mode, the car call, the
  iOS orb. The system prompt of that client is the chat style (Markdown, tables), shared with the typed
  turns of the same conversation, so it is NOT changed: this module only supplies a short block for the
  USER message of the live turn, next to `prompt.VOICE_NOTE` (never in the system prompt: the cached
  prefix stays byte-identical, and the history keeps the plain text, so a later typed turn does not see it).
"""
from __future__ import annotations

import os
from typing import Any, Dict, Optional

TEXT, PILL, LIVE = "text", "pill", "live"

#: the per-turn context key `ws.py` sets on a live voice turn (never on the connection's context)
CONTEXT_KEY = "voice_live"

LIVE_NOTE = (
    "[Live voice conversation: your answer will be SPOKEN ALOUD to a person who cannot look at the "
    "screen. For this turn this replaces the text-chat style above. Write natural speech: short "
    "paragraphs of connected sentences; no tables, no bullet or numbered lists, no Markdown, no headings, "
    "no emoji, no raw URLs, no code. Lead with the answer, then the why. Say numbers and currencies the "
    "way a person says them and round when precision is not needed; turn comparisons into sentences "
    "(«X is higher than Y by about…»). You may be somewhat fuller than a quick pill answer, but stay "
    "conversational. Answer in the user's language. Never read out citations, ids or source markers. If "
    "the content really needs a table or a long structure, say so in a sentence and offer to prepare it "
    "as a document to read later.{artifact}]")

#: added to the note when the turn can start that document without blocking the conversation
LIVE_ARTIFACT = (
    " When the person accepts (or asked for it), start it with consult_agent (background=true, "
    "as_artifact=true) on the specialist agent that owns the data, say in one sentence that it will be "
    "in the chat when ready, and go on talking. If no specialist fits, say it is better read in the text "
    "chat.")

#: no specialist to hand it to (a direct chat with an agent): the artifact tool, which does block the turn
LIVE_ARTIFACT_DIRECT = (
    " When the person accepts (or asked for it), write it with the artifact tool, then say in one "
    "sentence that it is in the chat.")

#: the brief of a background consult whose answer is saved as a document
ARTIFACT_BRIEF = (
    "[Your answer will be saved as a DOCUMENT in the person's chat and read on screen, not spoken: "
    "structure it with short headings and tables where they help, and put the key figures first. Write "
    "it in the person's language.]")


def enabled() -> bool:
    """`VOICE_LIVE_STYLE` (default on): `0` turns the live-voice block off everywhere."""
    return os.getenv("VOICE_LIVE_STYLE", "1").strip().lower() not in ("0", "false", "no", "off", "")


def is_live(context: Optional[Dict[str, Any]], input_kind: str) -> bool:
    """A spoken turn of a chat client the server marked live (`CONTEXT_KEY`)."""
    return (enabled() and input_kind == "voice" and isinstance(context, dict)
            and context.get(CONTEXT_KEY) is True)


def mode_of(client: str, input_kind: str, tts: bool, style: str) -> str:
    """The reply mode of a turn: `style` is `prompt.style_for(client)` (chat | voice)."""
    if input_kind == "voice" and tts and style == "chat":
        return LIVE
    return PILL if input_kind == "voice" else TEXT


def note(consult: bool = False, artifact: bool = False) -> str:
    """The block of a live turn (constant text per tool set): `consult` = consult_agent is offered,
    `artifact` = the artifact tool is."""
    return LIVE_NOTE.format(artifact=LIVE_ARTIFACT if consult else LIVE_ARTIFACT_DIRECT if artifact else "")
