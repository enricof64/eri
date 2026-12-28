# SPDX-License-Identifier: MPL-2.0
"""`/v1/mail/filter/…`: the mail filter's routes (policy, feedback, status, revert, report). Person-only like every route of ERI Mail
(`_person`), and another person's mailbox is a 404 (`_box`). OFF (404 `mail.feature_off`) unless `MAIL_FILTER_ENABLED` is on, except
`revert`, which always works while the write conditions hold so that switching the filter off never traps mail in its folders.

Nothing here reads or returns mail text: addresses go in as text, are hashed at once, and come back only as `h:<hash>` ids."""
from __future__ import annotations

import asyncio
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field

from ..auth import Principal, require_principal
from ..errors import ApiError
from . import crypto, service as V
from .filtering import db, policy as P, runtime as R
from .routes_common import _box, _check_ref, _person, _rate
from .write import actions as W

router = APIRouter(prefix="/filter")
_ACCOUNT = Field(..., min_length=1, max_length=120)


def require_on() -> None:
    if not R.enabled():
        raise ApiError(404, "mail.feature_off", "the mail filter is not switched on on this server")


def features() -> bool:
    return R.enabled()


async def _store(box: Any) -> Any:
    try:
        return await asyncio.to_thread(V._open_store, box)
    except crypto.StoreUnavailable:
        return None


@router.get("/status")
async def status(account_id: str = Query(..., min_length=1, max_length=120), p: Principal = Depends(require_principal)):
    uid = _person(p)
    require_on()
    _rate(uid, "filter", 60)
    return await R.status(await _box(uid, account_id))


@router.get("/policy")
async def get_policy(account_id: str = Query(..., min_length=1, max_length=120), p: Principal = Depends(require_principal)):
    uid = _person(p)
    require_on()
    _rate(uid, "filter", 60)
    box = await _box(uid, account_id)
    return dict(P.public(await asyncio.to_thread(P.get, uid, box.id)), account_id=box.id, operator={"sort_released": R.sort_released()})


class PolicyIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    account_id: str = _ACCOUNT
    mode: Optional[str] = Field(None, max_length=10)
    notify: Optional[str] = Field(None, max_length=16)
    on_unknown: Optional[str] = Field(None, max_length=8)
    sort_labels: Optional[List[str]] = Field(None, max_length=8)
    folders: Optional[Dict[str, str]] = None
    always_notify: Optional[List[str]] = Field(None, max_length=P.MAX_LIST)
    never_notify: Optional[List[str]] = Field(None, max_length=P.MAX_LIST)
    live_notify: Optional[bool] = None
    live_sort: Optional[bool] = None
    shadow_days: Optional[int] = Field(None, ge=1, le=90)


@router.put("/policy")
async def put_policy(req: PolicyIn, p: Principal = Depends(require_principal)):
    uid = _person(p)
    require_on()
    _rate(uid, "filter", 30)
    box = await _box(uid, req.account_id)
    ch = {k: v for k, v in req.model_dump().items() if k != "account_id" and v is not None}
    if ch.get("mode") is not None and ch["mode"] not in P.MODES:
        raise ApiError(422, "mail.filter_policy", "mode is one of " + ", ".join(P.MODES))
    if ch.get("notify") is not None and ch["notify"] not in P.NOTIFY:
        raise ApiError(422, "mail.filter_policy", "notify is one of " + ", ".join(P.NOTIFY))
    if ch.get("on_unknown") is not None and ch["on_unknown"] not in P.UNKNOWN:
        raise ApiError(422, "mail.filter_policy", "on_unknown is one of " + ", ".join(P.UNKNOWN))
    if "sort_labels" in ch and not all(x in P.SORTABLE for x in ch["sort_labels"]):
        raise ApiError(422, "mail.filter_policy", "sort_labels: any of " + ", ".join(P.SORTABLE))
    new = await asyncio.to_thread(lambda: P.put(uid, box.id, ch, sort_released=R.sort_released()))
    await asyncio.to_thread(db.audit, uid, box.id, "policy", len(ch))
    return dict(P.public(new), account_id=box.id)


class FeedbackIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    account_id: str = _ACCOUNT
    message_id: str = Field(..., min_length=1, max_length=300)
    action: str = Field(..., max_length=20)


@router.post("/feedback")
async def post_feedback(req: FeedbackIn, p: Principal = Depends(require_principal)):
    uid = _person(p)
    require_on()
    _rate(uid, "filter", 120)
    box = await _box(uid, req.account_id)
    mid = _check_ref(req.message_id)
    return await R.feedback(box, await _store(box), mid, req.action)


@router.get("/sorted")
async def sorted_mail(account_id: str = Query(..., min_length=1, max_length=120), limit: int = Query(200, ge=1, le=500), p: Principal = Depends(require_principal)):
    """The undo list: what the filter moved and can still put back (the id each message has now, its kind, the folder). No sender, no subject."""
    uid = _person(p)
    require_on()
    _rate(uid, "filter", 60)
    box = await _box(uid, account_id)
    return {"account_id": box.id, "items": await asyncio.to_thread(R.sorted_list, uid, box.id, limit)}


class RevertIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    account_id: str = _ACCOUNT
    since_hours: Optional[int] = Field(None, ge=1, le=24 * 365)
    message_ids: Optional[List[str]] = Field(None, max_length=500)


@router.post("/revert")
async def post_revert(req: RevertIn, p: Principal = Depends(require_principal)):
    """One call: everything the filter sorted (optionally only the last N hours, or only these messages) goes back where it came from."""
    uid = _person(p)
    _rate(uid, "filter", 10)
    box = await _box(uid, req.account_id)
    st = await _store(box)
    if st is None:
        raise ApiError(409, "mail.needs_store", "the filter's moves are put back through ERI's own copy of the mailbox")
    ids = [_check_ref(i) for i in req.message_ids] if req.message_ids else None
    import time
    since = time.time() - req.since_hours * 3600 if req.since_hours else 0.0
    try:
        out = await R.revert(box, st, since_ts=since, ids=ids)
    except W.WriteError as e:
        from .routes_common import with_extra
        return with_extra(e.status, e.code, str(e), **e.extra)
    V._CACHE.clear()
    return out


@router.get("/report")
async def report(p: Principal = Depends(require_principal)):
    """Per mailbox of the person: the share of each label and the shadow counts, AGGREGATES ONLY (no sender, no subject, no address), so the
    person can choose sort or tag-only for each address."""
    uid = _person(p)
    require_on()
    _rate(uid, "filter", 30)
    out = []
    for b in await V.boxes_of(uid):
        pol = await asyncio.to_thread(P.get, uid, b.id)
        out.append({"account_id": b.id, "mode": pol["mode"], "notify": pol["notify"], "live_notify": pol["live_notify"], "live_sort": pol["live_sort"],
                    "shadow": await asyncio.to_thread(R.shadow_report, uid, b.id, pol)})
    return {"mailboxes": out}
