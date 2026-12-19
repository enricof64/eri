# SPDX-License-Identifier: MPL-2.0
"""The one confirmation of a temporary chat's writes (SPEC §713.7, plan S1b).

A write tool a temporary chat may run (`ephemeral.DRAFTED`) does not run on the first call: `_exec_tool` holds its arguments here, in the
process's memory, for `DRAFT_TTL_S`, and tells the model to ask. The write runs only when the person's NEXT message is an explicit
yes and the model calls `confirm_action(confirm_id)`. Nothing is written anywhere: no approval row, no conversation, no log of the
arguments (`toollog` is quiet in a temporary turn), and the draft dies with the session. The effect (a task, a light) is the person's own
action towards another system and stays there.
"""
from __future__ import annotations

import json
import time
import uuid
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any, Dict

from .. import mail_rules
from ..tool_core import ServerTool, ToolContext, register, report

DRAFT_TTL_S = 600.0
NAME = "confirm_action"
CONFIRMING: "ContextVar[bool]" = ContextVar("eri_ephemeral_confirming", default=False)


@dataclass
class Draft:
    id: str
    user_id: str
    session_id: str
    turn_id: str
    tool: str
    args: Dict[str, Any]
    text: str
    created: float = field(default_factory=time.time)


DRAFTS: Dict[str, Draft] = {}


def _purge() -> None:
    now = time.time()
    for k in [k for k, d in DRAFTS.items() if now - d.created > DRAFT_TTL_S]:
        DRAFTS.pop(k, None)


def drop_session(session_id: str) -> None:
    for k in [k for k, d in DRAFTS.items() if d.session_id == session_id]:
        DRAFTS.pop(k, None)


def preview(tool: str, args: Dict[str, Any]) -> str:
    body = ", ".join(f"{k}={json.dumps(v, ensure_ascii=False)}" for k, v in args.items() if v not in (None, "", []))
    return f"{tool}({body})"[:400]


def make_draft(ctx: ToolContext, tool: str, args: Dict[str, Any]) -> str:
    """The text the model gets instead of running `tool`; sets `ctx.confirm` so the app can show «Yes/No»."""
    _purge()
    d = Draft(uuid.uuid4().hex[:8], ctx.principal.user_id, getattr(ctx.session, "id", ""), ctx.turn_id, tool, dict(args),
              preview(tool, args))
    DRAFTS[d.id] = d
    ctx.confirm = {"id": d.id, "tool": tool, "text": d.text}
    report(source="ephemeral:draft", results=0)
    return (f"DRAFT, NOT DONE YET: {d.text}\nAsk the user to confirm. Only if their NEXT message is a yes, call "
            f"{NAME} with confirm_id=\"{d.id}\" (valid 10 minutes). If they ask for changes, prepare a new draft.")


async def _confirm(ctx: ToolContext, args: Dict[str, Any]) -> str:
    _purge()
    d = DRAFTS.get(str(args.get("confirm_id") or "").strip())
    if d is None or d.user_id != ctx.principal.user_id or d.session_id != getattr(ctx.session, "id", ""):
        return "Draft expired or unknown: prepare a new one."
    if d.turn_id == ctx.turn_id:
        return "Do not confirm on your own: ask the user and wait for their answer."
    if not mail_rules.is_confirmation(ctx.user_text):
        return ("Not done: the user's message is not an explicit confirmation (yes). Ask again or prepare a new draft.")
    DRAFTS.pop(d.id, None)               # one draft, one write: even if it fails
    from .. import orchestrator
    tok = CONFIRMING.set(True)
    try:
        _cid, _n, out, _ok, _ms, _entry = await orchestrator._exec_tool(ctx, {
            "id": "confirm-" + d.id, "function": {"name": d.tool, "arguments": json.dumps(d.args, ensure_ascii=False)}})
    finally:
        CONFIRMING.reset(tok)
    report(source="ephemeral:confirmed", results=1)
    return out


register(ServerTool(
    NAME,
    "Carry out a DRAFT you prepared earlier in this temporary chat, after the user's explicit yes in their last message. "
    "Never call it in the same turn as the draft.",
    {"type": "object", "properties": {"confirm_id": {"type": "string"}}, "required": ["confirm_id"]},
    _confirm, source="ephemeral", idempotency="none"))
