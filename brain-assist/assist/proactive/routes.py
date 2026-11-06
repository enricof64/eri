"""`/v1/proactive` (SPEC §164.5): the person's settings, the «Cosa ha fatto
ERI oggi» log, the noise counters, and the accept / dismiss of a proposal.
Always the CALLER's own data (no `user_id` parameter); a service token is
refused. The web Settings and the apps use the same routes."""
from __future__ import annotations

import time
from datetime import datetime
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from ..auth import Principal, require_principal
from ..errors import ApiError
from . import engine, prefs, store

router = APIRouter(prefix="/v1/proactive")


def _person(p: Principal) -> str:
    if p.unrestricted:
        raise ApiError(403, "proactive.person_only", "proactive ERI works on a person's own token")
    from .. import spaces
    return spaces.person(p)


def _view(uid: str) -> Dict[str, Any]:
    return {**prefs.get(uid), "defaults": prefs.DEFAULTS, "default_sources": prefs.DEFAULT_SOURCES,
            "limits": {k: {"min": a, "max": b} for k, (a, b) in prefs.LIMITS.items()},
            "infra_owner": uid == engine.infra_user(), "infra_active": engine.infra_active()
            if uid == engine.infra_user() else False, "server_enabled": engine.enabled()}


class PrefsIn(BaseModel):
    enabled: Optional[bool] = None
    sources: Optional[Dict[str, bool]] = None
    budget_hour: Optional[int] = None
    budget_day: Optional[int] = None
    batch_minutes: Optional[int] = None
    quiet_start: Optional[str] = Field(None, max_length=5)
    quiet_end: Optional[str] = Field(None, max_length=5)
    digest_enabled: Optional[bool] = None
    digest_time: Optional[str] = Field(None, max_length=5)
    vip_senders: Optional[Any] = None
    deny_senders: Optional[Any] = None
    important_keywords: Optional[Any] = None
    infra_benign: Optional[Any] = None
    infra_critical: Optional[Any] = None
    infra_agent: Optional[str] = Field(None, max_length=80)
    doc_deadline_days: Optional[int] = None


@router.get("/prefs")
async def get_prefs(p: Principal = Depends(require_principal)):
    return _view(_person(p))


@router.put("/prefs")
async def put_prefs(req: PrefsIn, p: Principal = Depends(require_principal)):
    uid = _person(p)
    fields = req.model_dump(exclude_none=True)
    if uid != engine.infra_user():
        for k in ("infra_benign", "infra_critical", "infra_agent"):
            fields.pop(k, None)
        if "sources" in fields:
            fields["sources"].pop("infra", None)
    await prefs.put(uid, fields)
    return _view(uid)


def public(e: Dict[str, Any]) -> Dict[str, Any]:
    """What the log page shows: never the mail body, the payload or a nonce."""
    a = e.get("action") or None
    act = None
    if a:
        act = {k: a.get(k) for k in ("kind", "state", "date", "summary", "verb", "arg", "to", "subject",
                                     "draft", "approval_id", "error") if a.get(k) not in (None, "")}
    return {"id": e["id"], "source": e["source"], "title": e["title"], "status": e["status"],
            "rule": e.get("rule") or "", "severity": e.get("severity"), "count": e.get("count", 1),
            "created": e["created"], "updated": e["updated"], "outcome": e.get("outcome") or "",
            "notified": bool(e.get("notified")), "action": act}


@router.get("/events")
async def list_events(day: Optional[str] = Query(None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
                      limit: int = Query(300, ge=1, le=500), p: Principal = Depends(require_principal)):
    uid = _person(p)
    now = time.time()
    if day:
        try:
            d = datetime.fromisoformat(day).replace(tzinfo=engine._tz())
        except ValueError:
            raise ApiError(422, "proactive.day", "day must be YYYY-MM-DD")
        start = d.timestamp()
    else:
        start = engine.day_start(now)
    end = start + 86400
    rows: List[Dict[str, Any]] = store.day_events(uid, start, end, limit)
    return {"day": datetime.fromtimestamp(start, engine._tz()).date().isoformat(),
            "events": [public(e) for e in rows], "stats": engine.stats(uid, min(now, end - 1))}


@router.get("/stats")
async def get_stats(p: Principal = Depends(require_principal)):
    return engine.stats(_person(p))


class AcceptIn(BaseModel):
    confirm: bool = False
    draft: Optional[str] = Field(None, max_length=8000)


def _mine(eid: str, uid: str) -> Dict[str, Any]:
    e = store.get(eid)
    if e is None or e["user_id"] != uid:
        raise ApiError(404, "proactive.not_found", "event not found")
    if not e.get("action"):
        raise ApiError(409, "proactive.no_action", "this event has no proposal")
    return e


@router.post("/events/{eid}/accept")
async def accept(eid: str, req: AcceptIn, p: Principal = Depends(require_principal)):
    uid = _person(p)
    e = _mine(eid, uid)
    a = dict(e["action"])
    if a.get("kind") == "fix":
        raise ApiError(409, "proactive.use_approval", "a server fix is approved from its approval notification")
    if a.get("state") != "pending":
        raise ApiError(409, "proactive.already", f"this proposal is already {a.get('state')}")
    if not req.confirm:
        raise ApiError(422, "proactive.confirm", "confirm must be true")
    if req.draft is not None and a.get("kind") == "reply":
        a["draft"] = req.draft.strip()[:8000]
    working = {**a, "state": "running"}
    if not store.set_action(eid, working, "pending"):
        raise ApiError(409, "proactive.already", "this proposal was already handled")
    try:
        detail = await (_send_reply(uid, a) if a.get("kind") == "reply" else _create_reminder(uid, a))
    except ApiError as err:
        store.set_action(eid, {**a, "state": "pending", "error": err.message[:200]}, "running")
        raise
    store.set_action(eid, {**a, "state": "accepted", "done": detail[:200]}, "running")
    return {"event": public(store.get(eid) or e), "detail": detail}


@router.post("/events/{eid}/dismiss")
async def dismiss(eid: str, p: Principal = Depends(require_principal)):
    uid = _person(p)
    e = _mine(eid, uid)
    a = dict(e["action"])
    if not store.set_action(eid, {**a, "state": "dismissed"}, "pending"):
        raise ApiError(409, "proactive.already", f"this proposal is already {a.get('state')}")
    return {"event": public(store.get(eid) or e)}


async def _send_reply(uid: str, a: Dict[str, Any]) -> str:
    """The prepared reply, from the mailbox the mail arrived in, as the person
    (their explicit «Invia» on the page is the confirmation)."""
    from .. import himalaya, mailboxes
    acc = next((x for x in await mailboxes.for_user(uid) if x.name == a.get("account")), None)
    if acc is None:
        raise ApiError(409, "proactive.mailbox", "the mailbox is no longer available")
    draft = str(a.get("draft") or "").strip()
    if not draft or not himalaya.valid_address(str(a.get("to") or "")):
        raise ApiError(422, "proactive.reply", "nothing to send")
    subj = str(a.get("subject") or "")
    subj = subj if subj.lower().startswith(("re:", "r:")) else f"Re: {subj}"
    msg = himalaya.build_message(acc, [a["to"]], subj, draft, in_reply_to=str(a.get("in_reply_to") or ""),
                                 references=str(a.get("references") or ""))
    try:
        await himalaya.send_raw(acc, msg, confirmed_by_user=True)
    except himalaya.SentButNotSaved:
        return f"inviata a {a['to']} (copia in Inviati non salvata)"
    except himalaya.MailError as e:
        raise ApiError(502, "proactive.send", str(e)[:200])
    return f"inviata a {a['to']}"


async def _create_reminder(uid: str, a: Dict[str, Any]) -> str:
    from .. import brain
    if await brain.calendar_linked(uid) is False:
        raise ApiError(409, "proactive.no_calendar", "no calendar linked")
    ev = await brain.calendar_create(uid, {"summary": str(a.get("summary") or "Scadenza")[:200],
                                           "start": str(a.get("date") or "")[:10], "all_day": True,
                                           "description": f"Da: {str(a.get('doc_title') or '')[:200]}"})
    return f"promemoria creato in «{ev.get('calendar') or 'calendario'}» per il {a.get('date')}"
