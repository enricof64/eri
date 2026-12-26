# SPDX-License-Identifier: MPL-2.0
"""`/v1/mail/inbox`, `/v1/mail/search`, `/v1/mail/conversations`, `/v1/mail/senders/categories` (ERI Mail M2a): the unified inbox
and global search over ALL the person's mailboxes. Contract: docs/dev/eri-mail-api.md. Same gate as every mail route: the
person's own session only, never a service token. Mail text never goes in a URL or a log line."""
from __future__ import annotations

import re
from typing import List, Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from ..auth import Principal, require_principal
from ..errors import ApiError
from . import safe
from . import service as V
from . import store as S
from . import unified as U
from .routes_common import _person, _rate, _guard, _check_ref

router = APIRouter()
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_CATS = ("people", "transactional", "notification", "newsletter", "promo", "spam", "unknown")


def _date(v: Optional[str]) -> Optional[str]:
    if v is not None and not _DATE.match(v):
        raise ApiError(400, "mail.bad_date", "dates are YYYY-MM-DD")
    return v


async def _accounts(uid: str, account: List[str]) -> List[str]:
    if account:
        mine = {b.id for b in await V.boxes_of(uid)}
        if any(a not in mine for a in account):
            raise ApiError(404, "mail.mailbox", "that mailbox is not yours")
    return account


@router.get("/inbox")
async def inbox(account: List[str] = Query([], max_length=40), label: List[str] = Query([], max_length=40), container: Optional[str] = Query("INBOX", max_length=300),
                unread: bool = False, starred: bool = False, has_attachment: bool = False, after: Optional[str] = Query(None, max_length=10),
                before: Optional[str] = Query(None, max_length=10), view: Optional[str] = Query(None, max_length=20),
                snoozed: str = Query("hide", max_length=10), counts: bool = False, cursor: Optional[str] = Query(None, max_length=3000),
                limit: int = Query(50, ge=1, le=100), by: str = Query("", max_length=10), p: Principal = Depends(require_principal)):
    uid = _person(p)
    _rate(uid, "list", 120)
    if by not in ("", "collector", "recipient"):
        raise ApiError(400, "mail.bad_by", "by is collector or recipient")
    if view is not None and view not in S.VIEWS:
        raise ApiError(400, "mail.bad_view", "unknown view")
    if snoozed not in U.SNOOZED:
        raise ApiError(400, "mail.bad_snoozed", "snoozed is hide, only or include")
    acc = await _accounts(uid, account)
    return safe.annotate(await _guard(U.list_inbox(uid, accounts=acc, container=container or None, labels=label[:10], unread=unread, starred=starred,
                                     has_att=has_attachment, after=_date(after), before=_date(before), view=view, snoozed=snoozed,
                                     cursor=cursor, limit=limit, counts=counts, by_recipient=by == "recipient")))


@router.get("/inbox/counts")
async def inbox_counts(account: List[str] = Query([], max_length=40), container: Optional[str] = Query("INBOX", max_length=300),
                       p: Principal = Depends(require_principal)):
    uid = _person(p)
    _rate(uid, "list", 120)
    return await _guard(U.counts_of(uid, await _accounts(uid, account), container=container or None))


@router.get("/search")
async def search(q: str = Query("", max_length=500), account: List[str] = Query([], max_length=40), sort: str = Query("relevance", max_length=10),
                 unread: bool = False, starred: bool = False, has_attachment: bool = False, after: Optional[str] = Query(None, max_length=10),
                 before: Optional[str] = Query(None, max_length=10), container: Optional[str] = Query(None, max_length=300),
                 semantic: bool = False, cursor: Optional[str] = Query(None, max_length=3000), limit: int = Query(25, ge=1, le=100),
                 p: Principal = Depends(require_principal)):
    uid = _person(p)
    _rate(uid, "search", 30)
    if sort not in ("relevance", "date"):
        raise ApiError(400, "mail.bad_sort", "sort is relevance or date")
    if not q.strip():
        raise ApiError(400, "mail.empty_query", "a search needs at least a word or an operator")
    acc = await _accounts(uid, account)
    return safe.annotate(await _guard(U.search(uid, q, accounts=acc, sort=sort, unread=unread, starred=starred, has_att=has_attachment, after=_date(after),
                                 before=_date(before), container=container, cursor=cursor, limit=limit, semantic_on=semantic)))


@router.get("/conversations/{mailbox}/{cid}")
async def conversation(mailbox: str, cid: str, p: Principal = Depends(require_principal)):
    uid = _person(p)
    _rate(uid, "message", 240)
    got = await _guard(U.conversation(uid, _check_ref(mailbox), _check_ref(cid)))
    if got is None:
        raise ApiError(404, "mail.not_found", "not found")
    return safe.annotate(got)


class CategoryIn(BaseModel):
    address: str = Field(..., max_length=320)
    category: Optional[str] = Field(None, max_length=20)


@router.get("/senders/categories")
async def senders_categories(p: Principal = Depends(require_principal)):
    uid = _person(p)
    _rate(uid, "list", 120)
    return {"senders": await _guard(U.pinned_senders(uid))}


@router.put("/senders/categories")
async def senders_pin(req: CategoryIn, p: Principal = Depends(require_principal)):
    uid = _person(p)
    _rate(uid, "list", 60)
    if req.category is not None and req.category not in _CATS:
        raise ApiError(400, "mail.bad_category", "unknown category")
    if "@" not in req.address:
        raise ApiError(400, "mail.bad_address", "not an address")
    return {"mailboxes": await _guard(U.pin_sender(uid, req.address, req.category))}
