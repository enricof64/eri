# SPDX-License-Identifier: MPL-2.0
"""Lock-screen ask (SPEC §850.5): one read-only, closed-toolset turn for a locked phone.

ERI Brain's lock-screen panel answers time, date, weather and timers by itself. With the
owner's voice recognised on the phone (speaker gate, §850) and the person's own "Da bloccato"
setting, it may also ask the server a question, but only through THIS endpoint, which can do
less than the normal pill:

* the tool set is closed and chosen from the categories the phone says are "locked ok"
  (`low_risk` by default, `personal` only if the person turned it on); nothing else is offered;
* the turn is an eval (read-only) turn: even a tool that slipped in could not write
  (`eval.policy.READ_ONLY` is enforced at execution, not only at offer time);
* a question that needs anything else (mail, messages, payments, calls, home control,
  deleting, doors/alarm) is answered with the marker `[[NEEDS_UNLOCK]]`, which the phone turns
  into the usual unlock prompt. The marker is stripped from the text returned.

The caller can only NARROW the tool set: unknown categories are ignored, and `acts` and
`security` do not exist here at all, whatever the phone sends. The phone's claim "locked"
and "voice recognised" is not trusted for anything beyond this narrowed set: an attacker with
the token has the normal pill anyway.
"""
from __future__ import annotations

from typing import Dict, List, Tuple

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field

from . import orchestrator
from .auth import Principal, require_principal

router = APIRouter(prefix="/v1/app")

NEEDS_UNLOCK = "[[NEEDS_UNLOCK]]"

#: category → closed server tools. Every name must be in `eval.policy.READ_ONLY` (asserted by tests).
CATEGORY_TOOLS: Dict[str, Tuple[str, ...]] = {
    # general knowledge and the outside world; nothing that reads the owner's data
    "low_risk": ("web_search", "read_url", "weather"),
    # the owner's own data, read only; opt-in on the phone
    "personal": ("ask_brain", "calendar_list", "calendar_free", "task_list", "contact_info", "agenda_brief"),
}

NOTE = (
    "The phone is LOCKED and the owner's voice was recognised, but the lock is still on. "
    "Answer in at most two short spoken sentences, in the language of the question. "
    "Use only the tools you have; they are read-only. Never name the owner's address or "
    "exact whereabouts. If the question needs anything you cannot do with these tools "
    "(sending or changing anything, mail, messages, calls, payments, home or door control, "
    "personal data you have no tool for), answer with exactly " + NEEDS_UNLOCK + " and nothing else."
)


NOTE_GENERAL = (
    "The phone is LOCKED and nobody proved who is holding it. Answer in at most two short spoken sentences, "
    "in the language of the question. Use only the tools you have; they are read-only. If the question needs "
    "anything else (personal data, sending or changing anything), answer with exactly " + NEEDS_UNLOCK + " and nothing else."
)


def tools_for(categories: List[str]) -> Tuple[str, ...]:
    """The closed tool set for the categories the phone allows (unknown ones ignored)."""
    out: List[str] = []
    for c in categories:
        for t in CATEGORY_TOOLS.get(str(c).strip().lower(), ()):
            if t not in out:
                out.append(t)
    return tuple(out)


class LockedAskBody(BaseModel):
    model_config = ConfigDict(extra="ignore")
    question: str = Field(min_length=1, max_length=1_000)
    categories: List[str] = Field(default_factory=lambda: ["low_risk"], max_length=8)


class LockedGeneralBody(BaseModel):
    model_config = ConfigDict(extra="ignore")
    question: str = Field(min_length=1, max_length=1_000)


async def _turn(p: Principal, question: str, tools: Tuple[str, ...], *, note: str = NOTE, variant: str = "assistant") -> str:
    """Same shape as messaging's ask panel: throwaway session, read-only, local model."""
    sess = orchestrator.get_session(p, None)
    try:
        async with sess.lock:
            res = await orchestrator.start_turn(
                p, sess, question,
                context={"channel_note": note},
                allowed_tools=tools,
                prompt_variant=variant,
                device_allowed=(),
                channel={"eval": True},
                client="api")
        return (res.text or "").strip()
    finally:
        orchestrator.SESSIONS.pop(sess.id, None)


@router.post("/locked-ask")
async def locked_ask(body: LockedAskBody, p: Principal = Depends(require_principal)) -> Dict[str, object]:
    """`{"answer": str, "needs_unlock": bool}`. No tool set (no allowed category) = needs unlock, no turn."""
    tools = tools_for(body.categories)
    if not tools:
        return {"answer": "", "needs_unlock": True}
    text = await _turn(p, body.question.strip(), tools)
    if NEEDS_UNLOCK in text or not text:
        return {"answer": "", "needs_unlock": True}
    return {"answer": text[:1_000], "needs_unlock": False}


@router.post("/locked-general")
async def locked_general(body: LockedGeneralBody, p: Principal = Depends(require_principal)) -> Dict[str, object]:
    """A GENERAL question on a locked phone, no voice proof needed (the owner's voice is not asked here).

    What makes that safe is on the server, not on the phone: the tool set is the fixed `low_risk` one (no
    data tool), the turn is read-only, and the system prompt is the `locked` variant, which carries no
    persona, no owner name and no Brain data. The body has no `categories`: the caller cannot widen it.
    `{"answer": str, "needs_unlock": bool}` like `/locked-ask`."""
    text = await _turn(p, body.question.strip(), CATEGORY_TOOLS["low_risk"], note=NOTE_GENERAL, variant="locked")
    if NEEDS_UNLOCK in text or not text:
        return {"answer": "", "needs_unlock": True}
    return {"answer": text[:1_000], "needs_unlock": False}
