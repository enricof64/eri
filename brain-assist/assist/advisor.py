# SPDX-License-Identifier: AGPL-3.0-only
"""A second opinion inside an ERI Chat conversation (SPEC §193.2).

While chatting, the person asks ANOTHER model — an API model of theirs — for an independent opinion on the
conversation, without changing the conversation's model: one call, the answer lands in the chat as a message
labelled with the model's name, and the assistant sees it from then on like any other message. Nothing is
sent until the person asks; the model is always an API model (the point is a stronger second look), its
budget is checked first and its cost recorded as the conversation's paid usage (`source=second_opinion`).

The ERI Code advisor (Pi's advisor tool, in the sandbox) is a different path: see code-runner `advisor`.
"""
from __future__ import annotations

import asyncio
import datetime
import json
import logging
import os
from typing import Any, Dict, List, Optional

from . import attachment_files, attachments, llm, model_registry, paid_models
from .errors import ApiError
from .history import service as svc
from .mcp_client.texts import lang

log = logging.getLogger("brain-assist.advisor")

CONTEXT_CHARS = 200_000    # of conversation text shown up front (~50k tokens): the newest messages, whole
CLIP = 30_000              # characters kept of one message
ATT_TEXT = 15_000          # characters of one attachment's extracted text shown up front
ATT_TOTAL = 60_000         # … and of all attachments together
IMAGES_MAX = 6             # the newest images of the conversation are shown to the model
MAX_ROUNDS = 6             # tool rounds the model may use to look things up in the conversation
TOOL_CLIP = 8000           # characters of one tool answer
MAX_TOKENS = 1800

SYSTEM = (
    "You are consulted for an independent second opinion on a conversation between a person and an AI assistant. "
    "Read it, then give YOUR assessment: what is right, what is wrong or missing, and what you would do. "
    "Be direct and concise (under 350 words), in the language of the conversation. Do not repeat the conversation "
    "and do not address the assistant: you speak to the person. Messages are numbered [#n]; attached files appear "
    "with their extracted text (scanned or long files may be cut). If something you need is not shown (older "
    "messages, a cut file), look it up with your tools before you judge, instead of guessing."
)
ASK_DEFAULT = "Give your independent second opinion on the assistant's last answer and on where this is heading."

TITLE = {"it": "Secondo parere", "en": "Second opinion", "fr": "Deuxième avis"}

TOOLS = [
    {"type": "function", "function": {
        "name": "search_chat", "description": "Search this conversation's messages (and attachment names) for a word or phrase.",
        "parameters": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}}},
    {"type": "function", "function": {
        "name": "read_messages", "description": "Read messages of this conversation by number: from_n to to_n (at most 15).",
        "parameters": {"type": "object", "properties": {"from_n": {"type": "integer"}, "to_n": {"type": "integer"}},
                       "required": ["from_n"]}}},
    {"type": "function", "function": {
        "name": "read_attachment", "description": "Read the extracted text of an attached file by its id, from a character offset.",
        "parameters": {"type": "object", "properties": {"id": {"type": "string"}, "offset": {"type": "integer"}},
                       "required": ["id"]}}},
]


def _clip(text: str, n: int = CLIP) -> str:
    text = (text or "").strip()
    return text if len(text) <= n else text[:n].rstrip() + " […]"


class _Chat:
    """The conversation's active branch, numbered, with its attachments read once (extracted text, images)."""

    def __init__(self, conv: Dict[str, Any]):
        st = svc.store()
        self.rows = [m for m in st.branch(conv["id"], conv.get("current_leaf_id")) if m.get("role") in ("user", "assistant")]
        atts = st.attachments_for([m["id"] for m in self.rows])
        self.atts: Dict[str, List[Dict[str, Any]]] = {m["id"]: atts.get(m["id"], []) for m in self.rows}
        self._read: Dict[str, Any] = {}

    async def attachment(self, a: Dict[str, Any]) -> Any:
        """The `attachments.Attachment` of a stored file (extracted text, image), or None."""
        aid = a["id"]
        if aid not in self._read:
            self._read[aid] = await asyncio.to_thread(_extract, a)
        return self._read[aid]

    def find(self, aid: str) -> Optional[Dict[str, Any]]:
        return next((a for lst in self.atts.values() for a in lst if a["id"] == aid), None)


def _extract(a: Dict[str, Any]) -> Any:
    if not a.get("available"):
        return None
    got = attachment_files.open_fd(a["id"])
    if got is None:
        return None
    fd, size = got
    try:
        with os.fdopen(fd, "rb") as f:
            raw = f.read(min(size, attachments.max_bytes()))
    except OSError:
        return None
    try:
        return attachments.from_bytes(raw, a.get("name"), a.get("mime"))
    except ApiError:
        return None


async def build_context(chat: _Chat):
    """`(text, images)`: the newest messages that fit `CONTEXT_CHARS`, numbered, with attached files' text, and the
    newest images. Older messages are left out (the model can read them with its tools)."""
    used, first = 0, len(chat.rows)
    for i in range(len(chat.rows) - 1, -1, -1):
        used += len(_clip(chat.rows[i].get("content") or ""))
        if used > CONTEXT_CHARS and first < len(chat.rows):
            break
        first = i
    budget, images, rows = ATT_TOTAL, [], []
    for i in range(first, len(chat.rows)):
        m = chat.rows[i]
        lines = [f"[#{i + 1}] {m['role']}: {_clip(m.get('content') or '') or '(no text)'}"]
        for a in chat.atts.get(m["id"], []):
            got = await chat.attachment(a)
            head = f"   📎 {a['name']} ({a['kind']}, id {a['id']})"
            if got is not None and got.text and budget > 0:
                t = _clip(got.text, min(ATT_TEXT, budget))
                budget -= len(t)
                lines.append(f"{head}: extracted text:\n{t}")
            elif got is not None and got.image is not None:
                images.append((f"#{i + 1} {a['name']}", got.image))
                lines.append(f"{head}: image, shown below")
            elif got is not None and got.read_note:
                lines.append(f"{head}: content NOT read: {got.read_note}")
            elif got is not None and got.kind == "pdf":
                lines.append(f"{head}: text not extractable (scanned or protected)")
            else:
                lines.append(f"{head}: content not available")
        rows.append("\n".join(lines))
    text = "\n\n".join(rows)
    if first:
        text = f"(The first {first} messages are not shown; read them with your tools.)\n\n" + text
    return text, images[-IMAGES_MAX:]


async def run_tool(chat: _Chat, name: str, args: Dict[str, Any]) -> str:
    try:
        if name == "search_chat":
            q = str(args.get("query") or "").strip().lower()
            if not q:
                return "empty query"
            hits = []
            for i, m in enumerate(chat.rows):
                body = (m.get("content") or "")
                names = " ".join(a["name"] for a in chat.atts.get(m["id"], []))
                low = (body + " " + names).lower()
                k = low.find(q)
                if k >= 0:
                    hits.append(f"[#{i + 1}] {m['role']}: …{body[max(0, k - 80):k + 160]}…")
            return _clip("\n".join(hits[:20]) or "no match", TOOL_CLIP)
        if name == "read_messages":
            a = max(1, int(args.get("from_n") or 1))
            b = min(len(chat.rows), int(args.get("to_n") or a), a + 14)
            out = [f"[#{i}] {chat.rows[i - 1]['role']}: {_clip(chat.rows[i - 1].get('content') or '', 4000)}"
                   for i in range(a, b + 1)]
            return _clip("\n\n".join(out) or "no such message", TOOL_CLIP * 2)
        if name == "read_attachment":
            att = chat.find(str(args.get("id") or ""))
            got = await chat.attachment(att) if att else None
            if got is None or not got.text:
                return "no extractable text for this attachment"
            off = max(0, int(args.get("offset") or 0))
            return _clip(got.text[off:off + TOOL_CLIP], TOOL_CLIP) + f"\n(total {len(got.text)} characters)"
    except (TypeError, ValueError):
        return "bad arguments"
    return "unknown tool"


def check_model(p: Any, model_id: str) -> Any:
    """The API model the person may consult, else 422 `advisor.model` (never a local model, never another person's)."""
    person, scope = model_registry.caller(p)
    if not model_id or not model_registry.is_paid(model_id) or not model_registry.chat_model_ok(person, model_id, scope):
        raise ApiError(422, "advisor.model", "a second opinion comes from an API model of yours")
    return model_registry.load().models[model_id]



async def second_opinion(p: Any, conv: Dict[str, Any], model_id: str, question: str = "") -> Dict[str, Any]:
    """Ask `model_id` about `conv`; the answer is appended to the conversation. Returns
    `{message_id, text, model, label, cost}`. The model sees the whole conversation (the newest part up front,
    the rest through tools), the attached files' extracted text and the newest images."""
    m = check_model(p, model_id)
    paid_models.ensure_budget(model_id, model_registry.caller(p)[0])    # 402 models.budget_exceeded
    chat = _Chat(conv)
    if not chat.rows:
        raise ApiError(409, "advisor.empty", "nothing to give an opinion on yet")
    ask = (question or "").strip()[:4000] or ASK_DEFAULT
    text_ctx, images = await build_context(chat)

    def user_msg(with_images: bool) -> Dict[str, Any]:
        today = datetime.date.today()          # the model has no clock: without it dates in the chat are judged in its own year
        body = f"Today is {today.isoformat()} ({today.strftime('%A')}).\n\n<conversation>\n{text_ctx}\n</conversation>\n\n{ask}"
        if not (with_images and images):
            return {"role": "user", "content": body}
        parts: List[Dict[str, Any]] = [{"type": "text", "text": body + "\n\nImages of the conversation: "
                                        + "; ".join(lab for lab, _ in images)}]
        parts += [{"type": "image_url", "image_url": {"url": img.data_url()}} for _, img in images]
        return {"role": "user", "content": parts}

    llm.allow_chosen_model(model_id)          # the advisor model is an explicit, paid choice (SPEC 73): the privacy gate lets it through
    use_images = bool(images)
    msgs: List[Dict[str, Any]] = [{"role": "system", "content": SYSTEM}, user_msg(use_images)]
    tot = {"input": 0, "output": 0, "cache_read": 0, "cache_write": 0}
    text = ""
    for rnd in range(MAX_ROUNDS + 1):
        tools = TOOLS if rnd < MAX_ROUNDS else None
        try:
            out = await llm.chat(msgs, tools, model_id, max_tokens=MAX_TOKENS, timeout=180)
        except ApiError:
            if not use_images:
                raise
            use_images, msgs[1] = False, user_msg(False)       # a model that refuses images still gives an opinion
            out = await llm.chat(msgs, tools, model_id, max_tokens=MAX_TOKENS, timeout=180)
        for k, v in paid_models.split_usage(out.get("usage") or {}).items():
            tot[k] += v
        msg = out.get("message") or {}
        calls = msg.get("tool_calls") or []
        if not calls:
            text = svc._llm_text(out)
            break
        msgs.append({"role": "assistant", "content": msg.get("content") or "", "tool_calls": calls})
        for c in calls:
            fn = c.get("function") or {}
            try:
                args = json.loads(fn.get("arguments") or "{}")
            except ValueError:
                args = {}
            msgs.append({"role": "tool", "tool_call_id": c.get("id"), "content": await run_tool(chat, fn.get("name") or "", args)})
    if not text:
        raise ApiError(502, "advisor.empty_answer", "the model returned no answer")
    person, _scope = model_registry.caller(p)
    u = tot
    cost = paid_models.record(person, model_id, "second_opinion", conv["id"], u["input"], u["output"],
                              u["cache_read"], u["cache_write"])
    label = m.label or model_id
    content = f"**{TITLE.get(lang(), TITLE['en'])} · {label}**\n\n{text}"
    mid = svc.append_note(conv["id"], conv["owner"], content, "second_opinion",
                          extra={"model": model_id, "label": label, "cost": cost, "question": ask[:300]})
    if mid is None:
        raise ApiError(409, "advisor.not_saved", "the answer could not be added to the conversation")
    return {"message_id": mid, "text": content, "model": model_id, "label": label, "cost": cost}
