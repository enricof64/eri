# SPDX-License-Identifier: AGPL-3.0-only
"""The `ask_user` server tool: interactive question cards (SPEC §22).

The model calls `ask_user(questions=[{title, question, options:[{label,
description}], allow_other, multi}])` when it needs a choice from the user to
go on. The turn ENDS there: no further model step. The questions are stored on
the assistant message (`meta.ask`), sent in `done.ask`, and the client shows
them as a card (radio/checkbox options, "Other" free text, a pager when there
are several questions). The user's choice comes back as the NEXT user turn,
with a structured `ask_answer` next to its text; the server rewrites the
user message from it, so every client produces the same text for the model.

Because the questions live on the stored message, a card can still be
answered after the app was closed: clients show it as answerable while it is
the last message of the branch.

Offered with `artifact`, to chat clients only, AFTER it: the tool block stays
identical byte for byte across turns (prompt cache), and the description is
short on purpose.
"""
from __future__ import annotations

import re
import uuid
from typing import Any, Dict, List, Optional

from .tools import ServerTool, ToolContext, register, report

NAME = "ask_user"

MAX_QUESTIONS = 8
MAX_OPTIONS = 6
TITLE_CHARS = 40
QUESTION_CHARS = 300
LABEL_CHARS = 60
DESCRIPTION_CHARS = 160
OTHER_CHARS = 500

DESCRIPTION = (
    "Ask the user before going on: a card with up to 8 questions, each with options and a "
    "free-text field; it ENDS your turn and the answers arrive as the next user message. Use it "
    "when a real choice blocks you or a big job's direction is unclear (as many focused "
    "questions as needed), never chit-chat.")

PARAMETERS: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "questions": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "title": {"type": "string", "description": "1-3 words"},
                    "question": {"type": "string"},
                    "options": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {"label": {"type": "string"},
                                           "description": {"type": "string"}},
                            "required": ["label"],
                        },
                    },
                    "allow_other": {"type": "boolean",
                                    "description": "default true; false only for strictly closed choices"},
                    "multi": {"type": "boolean"},
                },
                "required": ["question", "options"],
            },
        },
    },
    "required": ["questions"],
}


class AskInvalid(ValueError):
    """A message for the MODEL (it can fix the call)."""


def _clean(raw: Any, n: int) -> str:
    return re.sub(r"\s+", " ", str(raw or "")).strip()[:n]


def normalise(args: Dict[str, Any]) -> Dict[str, Any]:
    """The questions as stored and sent to clients; AskInvalid if unusable."""
    raw = args.get("questions")
    if isinstance(raw, dict):           # a single question passed without the list
        raw = [raw]
    if not isinstance(raw, list) or not raw:
        raise AskInvalid("questions must be a non-empty list")
    if len(raw) > MAX_QUESTIONS:
        raise AskInvalid(f"at most {MAX_QUESTIONS} questions")
    out: List[Dict[str, Any]] = []
    for i, q in enumerate(raw, 1):
        if not isinstance(q, dict):
            raise AskInvalid(f"question {i} must be an object")
        text = _clean(q.get("question"), QUESTION_CHARS)
        if not text:
            raise AskInvalid(f"question {i} has no text")
        options = []
        seen = set()
        for o in q.get("options") or []:
            if isinstance(o, str):
                o = {"label": o}
            if not isinstance(o, dict):
                continue
            label = _clean(o.get("label"), LABEL_CHARS)
            if not label or label.lower() in seen:
                continue
            seen.add(label.lower())
            opt = {"label": label}
            desc = _clean(o.get("description"), DESCRIPTION_CHARS)
            if desc:
                opt["description"] = desc
            options.append(opt)
        if len(options) > MAX_OPTIONS:
            raise AskInvalid(f"question {i}: at most {MAX_OPTIONS} options")
        allow_other = bool(q.get("allow_other", True))
        if len(options) < 2 and not allow_other:
            raise AskInvalid(f"question {i} needs at least 2 options")
        if not options and not allow_other:
            raise AskInvalid(f"question {i} has no options")
        out.append({"title": _clean(q.get("title"), TITLE_CHARS) or f"{i}",
                    "question": text, "options": options,
                    "allow_other": allow_other, "multi": bool(q.get("multi", False))})
    return {"id": "ask_" + uuid.uuid4().hex[:10], "questions": out}


def as_text(ask: Dict[str, Any]) -> str:
    """The questions as plain text: what the model sees of an archived card
    when the context is rebuilt from the history (text only)."""
    lines = []
    for q in ask.get("questions") or []:
        opts = " / ".join(o.get("label", "") for o in q.get("options") or [])
        lines.append(f"- {q.get('question', '')}" + (f" [{opts}]" if opts else ""))
    return "(Questions shown to the user:\n" + "\n".join(lines) + ")"


def answer_text(answer: Dict[str, Any]) -> str:
    """The user message of an answered card, one line per question:
    `Title: label, label, other text` (`Title: —` when skipped). Clients use
    the same format for their optimistic bubble."""
    if answer.get("cancelled"):
        return "(I skipped your questions.)"
    lines = []
    for a in answer.get("answers") or []:
        picked = [x for x in a.get("selected") or [] if x]
        if a.get("other"):
            picked.append(a["other"])
        lines.append(f"{a.get('title') or '?'}: {', '.join(picked) if picked else '—'}")
    return "\n".join(lines)


def parse_answer(raw: Any) -> Optional[Dict[str, Any]]:
    """The `ask_answer` of a turn, cleaned; None if absent or unusable (the
    turn then goes on with its plain text)."""
    if not isinstance(raw, dict):
        return None
    ask_id = _clean(raw.get("ask_id"), 40)
    if not ask_id:
        return None
    answers = []
    for a in (raw.get("answers") or [])[:MAX_QUESTIONS]:
        if not isinstance(a, dict):
            continue
        selected = [_clean(x, LABEL_CHARS) for x in (a.get("selected") or [])[:MAX_OPTIONS]
                    if isinstance(x, str) and x.strip()]
        answers.append({"title": _clean(a.get("title"), TITLE_CHARS) or "?",
                        "selected": selected, "other": _clean(a.get("other"), OTHER_CHARS)})
    cancelled = bool(raw.get("cancelled"))
    if not answers and not cancelled:
        return None
    return {"ask_id": ask_id, "answers": answers, "cancelled": cancelled}


def offer(names: List[str], client: str) -> List[str]:
    """The tool list with `ask_user` LAST for chat clients (they render the
    card), removed for everyone else (voice, WhatsApp, secretary)."""
    from .artifacts.tool import enabled_for
    names = [n for n in names if n != NAME]
    if enabled_for(client):
        names.append(NAME)
    return names


async def handle(ctx: ToolContext, args: Dict[str, Any]) -> str:
    try:
        ask = normalise(args)
    except AskInvalid as e:
        report(source="ask_user", err="invalid")
        return f"Questions NOT shown: {e}. Fix the call."
    ctx.ask = ask
    report(source="ask_user", results=len(ask["questions"]))
    return "Shown to the user. Stop now: the answers will come as the next user message."


TOOL = register(ServerTool(name=NAME, description=DESCRIPTION, parameters=PARAMETERS,
                           handler=handle, source="ask_user", timeout_s=5, idempotency="natural"))
