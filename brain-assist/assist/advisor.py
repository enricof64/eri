"""A second opinion inside an ERI Chat conversation (SPEC §193.2).

While chatting, the person asks ANOTHER model — an API model of theirs — for an independent opinion on the
conversation, without changing the conversation's model: one call, the answer lands in the chat as a message
labelled with the model's name, and the assistant sees it from then on like any other message. Nothing is
sent until the person asks; the model is always an API model (the point is a stronger second look), its
budget is checked first and its cost recorded as the conversation's paid usage (`source=second_opinion`).

The ERI Code advisor (Pi's advisor tool, in the sandbox) is a different path: see code-runner `advisor`.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from . import llm, model_registry, paid_models
from .errors import ApiError
from .history import service as svc
from .mcp_client.texts import lang

log = logging.getLogger("brain-assist.advisor")

MAX_MESSAGES = 14          # the last turns of the active branch
CLIP = 3500                # characters kept of one message
MAX_TOKENS = 1800

SYSTEM = (
    "You are consulted for an independent second opinion on a conversation between a person and an AI assistant. "
    "Read it, then give YOUR assessment: what is right, what is wrong or missing, and what you would do. "
    "Be direct and concise (under 350 words), in the language of the conversation. Do not repeat the conversation "
    "and do not address the assistant: you speak to the person."
)
ASK_DEFAULT = "Give your independent second opinion on the assistant's last answer and on where this is heading."

TITLE = {"it": "Secondo parere", "en": "Second opinion", "fr": "Deuxième avis"}


def _clip(text: str) -> str:
    text = (text or "").strip()
    return text if len(text) <= CLIP else text[:CLIP].rstrip() + " […]"


def transcript(conv: Dict[str, Any]) -> str:
    """The last turns of the conversation's active branch, as `user: …` / `assistant: …` lines."""
    branch = svc.store().branch(conv["id"], conv.get("current_leaf_id"))
    rows: List[str] = []
    for m in branch:
        if m.get("role") not in ("user", "assistant"):
            continue
        body = _clip(m.get("content") or "")
        if body:
            rows.append(f"{m['role']}: {body}")
    return "\n\n".join(rows[-MAX_MESSAGES:])


def check_model(p: Any, model_id: str) -> Any:
    """The API model the person may consult, else 422 `advisor.model` (never a local model, never another person's)."""
    person, scope = model_registry.caller(p)
    if not model_id or not model_registry.is_paid(model_id) or not model_registry.chat_model_ok(person, model_id, scope):
        raise ApiError(422, "advisor.model", "a second opinion comes from an API model of yours")
    return model_registry.load().models[model_id]


async def second_opinion(p: Any, conv: Dict[str, Any], model_id: str, question: str = "") -> Dict[str, Any]:
    """Ask `model_id` about `conv`; the answer is appended to the conversation. Returns
    `{message_id, text, model, label, cost}`."""
    m = check_model(p, model_id)
    paid_models.ensure_budget(model_id, model_registry.caller(p)[0])    # 402 models.budget_exceeded
    convo = transcript(conv)
    if not convo:
        raise ApiError(409, "advisor.empty", "nothing to give an opinion on yet")
    ask = (question or "").strip()[:4000] or ASK_DEFAULT
    out = await llm.chat(
        [{"role": "system", "content": SYSTEM},
         {"role": "user", "content": f"<conversation>\n{convo}\n</conversation>\n\n{ask}"}],
        None, model_id, max_tokens=MAX_TOKENS, timeout=180)
    text = svc._llm_text(out)
    if not text:
        raise ApiError(502, "advisor.empty_answer", "the model returned no answer")
    usage = out.get("usage") or {}
    person, _scope = model_registry.caller(p)
    u = paid_models.split_usage(usage)
    cost = paid_models.record(person, model_id, "second_opinion", conv["id"], u["input"], u["output"],
                              u["cache_read"], u["cache_write"])
    label = m.label or model_id
    content = f"**{TITLE.get(lang(), TITLE['en'])} · {label}**\n\n{text}"
    mid = svc.append_note(conv["id"], conv["owner"], content, "second_opinion",
                          extra={"model": model_id, "label": label, "cost": cost, "question": ask[:300]})
    if mid is None:
        raise ApiError(409, "advisor.not_saved", "the answer could not be added to the conversation")
    return {"message_id": mid, "text": content, "model": model_id, "label": label, "cost": cost}
