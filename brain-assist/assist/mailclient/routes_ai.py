# SPDX-License-Identifier: MPL-2.0
"""`/v1/mail/…` AI routes (M6; contract in docs/dev/eri-mail-ai-api.md). Person-only like every route of ERI Mail, and every one of them
PROPOSES: nothing here sends, moves, deletes or writes to a mailbox. Another person's mailbox is a 404 (`_box`)."""
from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field

from ..auth import Principal, require_principal
from ..errors import ApiError
from .ai import core, summary as SUM, thread as TH, vault
from .routes_common import _box, _check_ref, _guard, _person, _rate

router = APIRouter()


def _state(uid: str, box: Any) -> Dict[str, Any]:
    model = core.model_for("fast")
    from . import assist as AI
    local = not AI.is_cloud(model)
    allowed = local or bool(box.audience.get("ai_cloud"))
    return {"prefs": vault.prefs(uid, box.id), "model": {"name": model.split("/")[-1], "local": local, "allowed": allowed},
            "cloud_allowed": bool(box.audience.get("ai_cloud")), "kept": vault.available(),
            "background": {"used": core.METER.bg_used(), "budget": core.bg_budget()}}


@router.get("/mailboxes/{mailbox}/ai")
async def ai_state(mailbox: str, p: Principal = Depends(require_principal)):
    uid = _person(p)
    _rate(uid, "ai", 60)
    return _state(uid, await _box(uid, mailbox))


class PrefsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: Optional[bool] = None
    summaries: Optional[str] = Field(None, max_length=8)
    triage: Optional[str] = Field(None, max_length=4)
    extraction: Optional[str] = Field(None, max_length=4)
    style_learning: Optional[bool] = None
    triage_live: Optional[bool] = None
    reply_cloud: Optional[bool] = None
    semantic_index: Optional[bool] = None


@router.put("/mailboxes/{mailbox}/ai")
async def ai_prefs(mailbox: str, req: PrefsIn, p: Principal = Depends(require_principal)):
    """The person's AI settings for this mailbox. On by default; a cloud model is not a setting here: it is `audience.ai_cloud`, the person's own key."""
    uid = _person(p)
    _rate(uid, "ai", 30)
    box = await _box(uid, mailbox)
    ch = {k: v for k, v in req.model_dump().items() if v is not None}
    for k, ok in vault.PREF_CHOICES.items():
        if k in ch and ch[k] not in ok:
            raise ApiError(422, "mail.ai_pref", f"{k} is one of " + ", ".join(ok))
    if ch.get("triage_live") is not None:
        from .ai import flags, smart
        before = vault.prefs(uid, box.id)["triage_live"]
        if ch["triage_live"] and not before:
            flags.require("triage_live")                       # the operator's switch first: a server that has not switched it on says so
        elif before and not ch["triage_live"]:
            await _guard(_smart_off(uid, box))                 # switching off takes the labels away: the rollback is part of the switch
    if ch.get("semantic_index") is False:
        from .ai import semindex
        semindex.forget(uid, box)                              # switching the index off forgets its vectors
    if ch.get("semantic_index"):
        from .ai import flags
        flags.require("semantic")
    vault.set_prefs(uid, box.id, ch)
    return _state(uid, box)


async def _smart_off(uid: str, box: Any):
    import asyncio
    from . import service as V
    from .ai import smart
    st = await asyncio.to_thread(V._open_store, box)
    return smart.disable(uid, box, st)


@router.delete("/mailboxes/{mailbox}/ai/cache")
async def ai_forget(mailbox: str, p: Principal = Depends(require_principal)):
    """Forget everything the AI layer kept for this mailbox (summaries, verdicts, proposals' cache, the learned style). Settings stay."""
    uid = _person(p)
    _rate(uid, "ai", 10)
    box = await _box(uid, mailbox)
    prefs = vault.prefs(uid, box.id)
    if prefs["triage_live"]:
        await _guard(_smart_off(uid, box))                     # the ledger of labels goes with the cache: take the labels away first
        prefs = dict(prefs, triage_live=False)
    n = vault.forget_mailbox(uid, box.id)
    vault.set_prefs(uid, box.id, prefs)
    return {"forgotten": n}


class SummaryIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: str = Field("on_demand", max_length=10)
    lang: str = Field("auto", max_length=8)
    force: bool = False


@router.get("/mailboxes/{mailbox}/threads/{tid}/ai/summary")
async def get_summary(mailbox: str, tid: str, lang: str = "auto", p: Principal = Depends(require_principal)):
    """The cached summary of this version of the thread, if any. Never calls a model."""
    uid = _person(p)
    _rate(uid, "ai", 120)
    box = await _box(uid, mailbox)
    th = await _guard(TH.load(box, _check_ref(tid)))
    return dict(SUM.peek(uid, box, th["messages"], lang[:8]), thread_id=tid)


@router.post("/mailboxes/{mailbox}/threads/{tid}/ai/summary")
async def post_summary(mailbox: str, tid: str, req: SummaryIn, p: Principal = Depends(require_principal)):
    """Summarise a conversation. `mode: on_demand` always; `mode: auto` only for long threads, when the mailbox says `summaries: auto`,
    in the background lane. A skipped run is a 200 with `state: skipped` and a reason, not an error."""
    uid = _person(p)
    _rate(uid, "ai-gen", 20)
    if req.mode not in ("on_demand", "auto"):
        raise ApiError(422, "mail.ai_mode", "mode is on_demand or auto")
    box = await _box(uid, mailbox)
    return await _guard(SUM.run(uid, box, _check_ref(tid), mode=req.mode, lang_pref=req.lang[:8], force=req.force))


class TriageIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    message_ids: list = Field(..., min_length=1, max_length=25)


def _auth(h: Dict[str, str]) -> Dict[str, str]:
    """`spf|dkim|dmarc` = pass|fail|none from an Authentication-Results header."""
    import re
    ar = (h.get("authentication-results") or "").lower()
    out = {}
    for k in ("spf", "dkim", "dmarc"):
        m = re.search(k + r"=(\w+)", ar)
        out[k] = "pass" if m and m.group(1) == "pass" else ("fail" if m and m.group(1) in ("fail", "softfail", "permerror") else "none")
    return out


@router.post("/mailboxes/{mailbox}/ai/triage")
async def post_triage(mailbox: str, req: TriageIn, p: Principal = Depends(require_principal)):
    """Verdicts for up to 25 messages (label, confidence, one-line reason). Proposals only: nothing is moved or marked. Throttled, background lane."""
    from . import service as V
    uid = _person(p)
    _rate(uid, "ai-gen", 20)
    box = await _box(uid, mailbox)
    items = []
    for mid in req.message_ids:
        m = await _guard(V._message(box, _check_ref(str(mid))))
        e, h = m.envelope, {k.lower(): v for k, v in (m.headers or {}).items()}
        items.append({"id": e.id, "from_name": e.from_name, "from_addr": e.from_addr, "subject": e.subject, "text": (V.body_of(m)[0] or e.snippet)[:2400],
                      "list_id": h.get("list-id", ""), "list_unsubscribe": h.get("list-unsubscribe", ""), "auth": _auth(h), "reply_to": (h.get("reply-to") or "").split("<")[-1].rstrip(">").strip(),
                      "is_contact": False, "replied_before": False})
    from .ai import triage as TR
    return await TR.run_batch(uid, box, items, max_items=25)

class ReplyIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    instruction: str = Field("", max_length=500)
    tone: str = Field("neutral", max_length=10)
    length: str = Field("medium", max_length=8)
    lang: str = Field("thread", max_length=8)
    variants: int = Field(2, ge=1, le=3)
    use_context: bool = True


@router.post("/mailboxes/{mailbox}/threads/{tid}/ai/reply")
async def post_reply(mailbox: str, tid: str, req: ReplyIn, p: Principal = Depends(require_principal)):
    """2-3 draft variants from a short instruction, with the list of context used. Never sent, never saved."""
    from .ai import draft as DR
    uid = _person(p)
    _rate(uid, "ai-gen", 20)
    box = await _box(uid, mailbox)
    return await _guard(DR.reply(uid, box, _check_ref(tid), instruction=req.instruction, tone=req.tone, length=req.length, lang=req.lang,
                                 variants=req.variants, use_context=req.use_context))


@router.post("/mailboxes/{mailbox}/threads/{tid}/ai/smart-replies")
async def post_smart_replies(mailbox: str, tid: str, p: Principal = Depends(require_principal)):
    """2-3 one-line suggestions for the last message. Behind `MAIL_AI_REPLIES` (off). Never sent."""
    from .ai import draft as DR, flags
    flags.require("replies")
    uid = _person(p)
    _rate(uid, "ai-gen", 60)
    box = await _box(uid, mailbox)
    return await _guard(DR.smart(uid, box, _check_ref(tid)))


class AskTurn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: str = Field("user", max_length=9)
    text: str = Field("", max_length=1200)


class AskIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: str = Field(..., min_length=1, max_length=1000)
    history: list[AskTurn] = Field(default_factory=list, max_length=12)
    message_id: str = Field("", max_length=200)


@router.post("/mailboxes/{mailbox}/threads/{tid}/ai/ask")
async def post_ask(mailbox: str, tid: str, req: AskIn, p: Principal = Depends(require_principal)):
    """A question about this conversation, answered in short text with the messages it relied on. Read-only: no tool, no write, nothing sent.
    Behind `MAIL_AI_ASK` (follows `MAIL_AI_REPLIES` when unset)."""
    from .ai import ask as AK, flags
    flags.require("ask")
    uid = _person(p)
    _rate(uid, "ai-ask", 30)
    box = await _box(uid, mailbox)
    return await _guard(AK.run(uid, box, _check_ref(tid), question=req.question, history=[t.model_dump() for t in req.history],
                               message_id=_check_ref(req.message_id) if req.message_id else ""))


class TranslateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    lang: str = Field("", max_length=12)


@router.post("/mailboxes/{mailbox}/messages/{mid}/ai/translate")
async def post_translate(mailbox: str, mid: str, req: TranslateIn, p: Principal = Depends(require_principal)):
    """One message translated into `lang` (default: the person's language). Read-only: no tool, no write, nothing stored or sent.
    Behind `MAIL_AI_TRANSLATE` (follows `MAIL_AI_REPLIES` when unset)."""
    from .ai import flags, translate as TR
    flags.require("translate")
    uid = _person(p)
    _rate(uid, "ai-translate", 30)
    box = await _box(uid, mailbox)
    return await _guard(TR.run(uid, box, _check_ref(mid), lang=req.lang))


# ── «Send to the Finance agent» (behind MAIL_AI_FINANCE_ORDER) ──────────────────────────────────────────────────────────────────

@router.post("/mailboxes/{mailbox}/messages/{mid}/ai/finance-order")
async def post_finance_order(mailbox: str, mid: str, p: Principal = Depends(require_principal)):
    """This message is an order the person made: read it, prepare the activity for the native portfolio and put ONE approval card on their
    phone. Records nothing. Answers `state`: pending | needs_info | duplicate | unavailable | off | recorded (already) ."""
    from .ai import finance_order as FO, flags
    flags.require("finance_order")
    uid = _person(p)
    _rate(uid, "ai-finance-order", 10)
    return await _guard(FO.run(uid, await _box(uid, mailbox), _check_ref(mid)))


@router.get("/mailboxes/{mailbox}/messages/{mid}/ai/finance-order")
async def get_finance_order(mailbox: str, mid: str, p: Principal = Depends(require_principal)):
    """Where the order sent for this message stands: none | pending | recorded | rejected | needs_info | duplicate. Read live from the card."""
    from .ai import finance_order as FO, flags
    flags.require("finance_order")
    uid = _person(p)
    _rate(uid, "ai", 60)
    return FO.status(uid, await _box(uid, mailbox), _check_ref(mid))


# ── extraction proposals (behind MAIL_AI_EXTRACT) ─────────────────────────────────────────────────────────────────────────────────

@router.post("/mailboxes/{mailbox}/threads/{tid}/ai/extract")
async def post_extract(mailbox: str, tid: str, p: Principal = Depends(require_principal)):
    """Dates, tasks and commitments found in the thread, as proposals. Nothing is created until the person accepts one."""
    from .ai import extract as EX, flags
    flags.require("extract")
    uid = _person(p)
    _rate(uid, "ai-gen", 30)
    return await _guard(EX.run(uid, await _box(uid, mailbox), _check_ref(tid)))


@router.get("/mailboxes/{mailbox}/threads/{tid}/ai/extract")
async def get_extract(mailbox: str, tid: str, p: Principal = Depends(require_principal)):
    from .ai import extract as EX, flags
    flags.require("extract")
    uid = _person(p)
    _rate(uid, "ai", 60)
    return EX.peek(uid, await _box(uid, mailbox), _check_ref(tid))


class ExtractDecisionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: str = Field(..., max_length=8)
    title: Optional[str] = Field(None, max_length=160)
    text: Optional[str] = Field(None, max_length=300)
    start: Optional[str] = Field(None, max_length=16)
    end: Optional[str] = Field(None, max_length=16)
    due: Optional[str] = Field(None, max_length=10)
    target: Optional[str] = Field(None, pattern="^(task|calendar)$")      # a payment proposal: a reminder (default) or an all-day event


@router.post("/mailboxes/{mailbox}/threads/{tid}/ai/extract/{pid}")
async def post_extract_decision(mailbox: str, tid: str, pid: str, req: ExtractDecisionIn, p: Principal = Depends(require_principal)):
    """The person accepts (optionally with a corrected title or date) or dismisses one proposal. Accepting is what creates the event, task or commitment."""
    from .ai import extract as EX, flags
    flags.require("extract")
    uid = _person(p)
    _rate(uid, "ai", 30)
    edits = {k: v for k, v in req.model_dump().items() if k not in ("action", "target") and v}
    return await _guard(EX.decide(uid, await _box(uid, mailbox), _check_ref(tid), pid[:8], req.action, edits, req.target or ""))


# ── the opt-in semantic index (behind MAIL_AI_SEMANTIC and the mailbox's own `semantic_index`) ─────────────────────────────────

@router.get("/mailboxes/{mailbox}/ai/semantic")
async def get_semantic(mailbox: str, q: str = Query("", max_length=300), limit: int = Query(20, ge=1, le=50), p: Principal = Depends(require_principal)):
    """Without `q`: the state of the index. With `q`: message ids and scores (never text) of the mail closest in meaning."""
    from .ai import flags, semindex
    flags.require("semantic")
    uid = _person(p)
    _rate(uid, "ai", 60)
    box = await _box(uid, mailbox)
    if not q:
        return semindex.status(uid, box)
    return await _guard(semindex.search(uid, box, q, limit))


@router.post("/mailboxes/{mailbox}/ai/semantic/backfill")
async def post_semantic_backfill(mailbox: str, p: Principal = Depends(require_principal)):
    """Index the newest mail that has no vector yet (up to 50 per call)."""
    import asyncio
    from . import service as V
    from .ai import flags, semindex
    flags.require("semantic")
    uid = _person(p)
    _rate(uid, "ai-gen", 6)
    box = await _box(uid, mailbox)
    st = await asyncio.to_thread(V._open_store, box)
    return await _guard(semindex.backfill(uid, box, st))


@router.delete("/mailboxes/{mailbox}/ai/semantic")
async def delete_semantic(mailbox: str, p: Principal = Depends(require_principal)):
    from .ai import flags, semindex
    flags.require("semantic")
    uid = _person(p)
    _rate(uid, "ai", 10)
    return {"forgotten": semindex.forget(uid, await _box(uid, mailbox))}


class RewriteIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: str = Field(..., max_length=10)
    text: str = Field(..., max_length=8000)
    param: str = Field("", max_length=20)


@router.post("/mailboxes/{mailbox}/ai/rewrite")
async def post_rewrite(mailbox: str, req: RewriteIn, p: Principal = Depends(require_principal)):
    from .ai import draft as DR
    uid = _person(p)
    _rate(uid, "ai-gen", 30)
    box = await _box(uid, mailbox)
    return await _guard(DR.rewrite(uid, box, req.action, req.text, req.param))


@router.post("/mailboxes/{mailbox}/ai/style/learn")
async def post_style_learn(mailbox: str, p: Principal = Depends(require_principal)):
    """Learn the person's usual greetings, sign-offs and length from their sent mail. Opt-in (`style_learning`), local, counted not read by a model."""
    from .ai import style as STY
    uid = _person(p)
    _rate(uid, "ai-gen", 6)
    box = await _box(uid, mailbox)
    return await _guard(STY.learn(uid, box))


@router.delete("/mailboxes/{mailbox}/ai/style")
async def delete_style(mailbox: str, p: Principal = Depends(require_principal)):
    from .ai import style as STY
    uid = _person(p)
    _rate(uid, "ai", 10)
    box = await _box(uid, mailbox)
    return {"forgotten": STY.forget(uid, box)}


# ── the live smart inbox (behind MAIL_AI_TRIAGE_LIVE and the mailbox's own `triage_live`) ─────────────────────────────────────────

async def _smart_store(box: Any):
    import asyncio
    from . import service as V
    return await asyncio.to_thread(V._open_store, box)


@router.get("/mailboxes/{mailbox}/ai/smart")
async def get_smart(mailbox: str, p: Principal = Depends(require_principal)):
    """What the triage proposes for this mailbox: the label and priority each verdict would add. Reads the vault only; nothing is applied."""
    from .ai import flags, smart
    flags.require("triage_live")
    uid = _person(p)
    _rate(uid, "ai", 120)
    return smart.proposals(uid, await _box(uid, mailbox))


class SmartIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    accept: list = Field(default_factory=list, max_length=100)
    dismiss: list = Field(default_factory=list, max_length=100)


@router.post("/mailboxes/{mailbox}/ai/smart")
async def post_smart(mailbox: str, req: SmartIn, p: Principal = Depends(require_principal)):
    """The person accepts or dismisses proposals. Accepting adds a local label and priority (never written to the provider)."""
    from .ai import flags, smart
    flags.require("triage_live")
    uid = _person(p)
    _rate(uid, "ai", 30)
    box = await _box(uid, mailbox)
    if not smart.live(uid, box):
        raise ApiError(409, "mail.smart_off", "the smart inbox is not switched on for this mailbox")
    return smart.accept(uid, box, await _smart_store(box), [str(i)[:300] for i in req.accept], [str(i)[:300] for i in req.dismiss])


@router.post("/mailboxes/{mailbox}/ai/smart/rollback")
async def post_smart_rollback(mailbox: str, p: Principal = Depends(require_principal)):
    """Take away every label and priority the smart inbox added. The person's own labels are never touched."""
    from .ai import flags, smart
    flags.require("triage_live")
    uid = _person(p)
    _rate(uid, "ai", 10)
    box = await _box(uid, mailbox)
    return smart.rollback(uid, box, await _smart_store(box))


# ── writing help for the mail app: text only, local model only (docs/brain-assist/mail-assist.md) ──────────────────────────────

class AssistDraftIn(BaseModel):
    model_config = ConfigDict(extra="ignore")
    account_id: str = Field(..., max_length=300)
    message_id: Optional[str] = Field(None, max_length=300)
    mode: str = Field(..., max_length=12)
    instruction: Optional[str] = Field(None, max_length=4000)
    tone: Optional[str] = Field(None, max_length=10)
    current_text: Optional[str] = Field(None, max_length=40000)


@router.post("/assist/draft")
async def post_assist_draft(req: AssistDraftIn, p: Principal = Depends(require_principal)):
    """`{text, subject?, language}`: draft text for the owner to edit. Never sent, never saved; another person's account or message is a 404."""
    from .ai import assist_draft as AD
    uid = _person(p)
    if not AD.enabled():
        raise AD.unavailable()
    box = await _box(uid, _check_ref(req.account_id))
    mid = _check_ref(req.message_id) if req.message_id else ""
    return await _guard(AD.draft(uid, box, mode=req.mode, message_id=mid, instruction=req.instruction or "", tone=req.tone or "",
                                 current_text=req.current_text or ""))
