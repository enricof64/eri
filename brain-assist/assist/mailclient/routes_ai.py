# SPDX-License-Identifier: MPL-2.0
"""`/v1/mail/…` AI routes (M6; contract in docs/dev/eri-mail-ai-api.md). Person-only like every route of ERI Mail, and every one of them
PROPOSES: nothing here sends, moves, deletes or writes to a mailbox. Another person's mailbox is a 404 (`_box`)."""
from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends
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
    vault.set_prefs(uid, box.id, ch)
    return _state(uid, box)


@router.delete("/mailboxes/{mailbox}/ai/cache")
async def ai_forget(mailbox: str, p: Principal = Depends(require_principal)):
    """Forget everything the AI layer kept for this mailbox (summaries, verdicts, proposals' cache, the learned style). Settings stay."""
    uid = _person(p)
    _rate(uid, "ai", 10)
    box = await _box(uid, mailbox)
    prefs = vault.prefs(uid, box.id)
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
