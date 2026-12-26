# SPDX-License-Identifier: MPL-2.0
"""`/v1/news` (SPEC §96): the caller's own ERI News. No `user_id` parameter,
a service token (`all`) is refused, and in a work space it is still the
PERSON's news (like ERI Agenda, SPEC §56)."""
from __future__ import annotations

import time
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field

from ..auth import Principal, require_principal
from ..errors import ApiError
from . import fever, poll, prefs, store, stream

router = APIRouter(prefix="/v1/news")
EVERY_S = 60.0
_LAST: Dict[str, float] = {}
ACTIONS = ("read", "unread", "hide", "unhide", "up", "down", "less", "clear")


def _person(p: Principal) -> str:
    if p.unrestricted:
        raise ApiError(403, "news.person_only", "ERI News works on a person's own token")
    from .. import spaces
    return spaces.person(p)


def _throttle(uid: str, what: str) -> None:
    k = f"{uid}:{what}"
    now = time.time()
    if now - _LAST.get(k, 0.0) < EVERY_S:
        raise ApiError(429, "news.too_soon", "just done: wait a minute")
    _LAST[k] = now


@router.get("/status")
async def status(p: Principal = Depends(require_principal)):
    uid = _person(p)
    c = store.cursor(uid)
    pr = prefs.get(uid)
    st = stream.build(uid, pr, limit=200)
    cnt = store.counts(uid, time.time() - 48 * 3600)
    return {"linked": (await fever.conf(uid)) is not None, "enabled": pr["enabled"],
            "last_poll": c.get("last_poll"), "last_error": c.get("last_error"),
            "counts": {"stories": cnt["stories"], "visible": len(st["stories"]), "unread": cnt["unread"]}}


@router.get("/items")
async def items(include_low: bool = False, include_hidden: bool = False,
                section: Optional[str] = Query(None, max_length=60), limit: int = Query(60, ge=1, le=200),
                p: Principal = Depends(require_principal)):
    uid = _person(p)
    return stream.build(uid, prefs.get(uid), include_low=include_low, include_hidden=include_hidden,
                        section=section, limit=limit)


@router.get("/image/{story_id}")
async def image(story_id: int, p: Principal = Depends(require_principal)):
    """The story's image through this server (§100): only the caller's own
    stories; the clients never contact the image's site."""
    from . import images
    uid = _person(p)
    row = store.story_image(uid, story_id)
    if row is None:
        raise ApiError(404, "news.no_image", "no image for this story")
    try:
        data, ctype = await images.image(story_id, row["image"], row.get("url"))
    except images.Refused:
        raise ApiError(404, "news.no_image", "the image cannot be fetched")
    return Response(content=data, media_type=ctype, headers={
        "Cache-Control": "private, max-age=86400", "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": "default-src 'none'; sandbox", "Content-Disposition": "inline",
        "Referrer-Policy": "no-referrer"})


@router.get("/spoken/{message_id}")
async def spoken(message_id: str, p: Principal = Depends(require_principal)):
    """The spoken bulletin of one of the caller's own editions, as audio (§96.4).
    Rendered on request from the stored script; needs `NEWS_SPOKEN_AUDIO=1`."""
    from . import audio
    uid = _person(p)
    data = await audio.render(uid, message_id)
    return Response(content=data, media_type="audio/wav", headers={
        "Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})


class FeedbackIn(BaseModel):
    action: str = Field(..., max_length=10)


@router.post("/items/{story_id}/feedback")
async def feedback(story_id: int, req: FeedbackIn, p: Principal = Depends(require_principal)):
    """read/unread (also in FreshRSS, best effort), hide/unhide, up/down/less
    (a judgement the filter learns from), clear (drops the judgement)."""
    uid = _person(p)
    if req.action not in ACTIONS:
        raise ApiError(422, "news.action", f"action: one of {', '.join(ACTIONS)}")
    s = store.story(uid, story_id)
    if s is None:
        raise ApiError(404, "news.not_found", "no such story")
    a = req.action
    synced: Optional[bool] = None
    if a in ("read", "unread"):
        store.set_state(uid, story_id, "read" if a == "read" else "new")
        synced = await _sync_read(uid, story_id, a == "read")
    elif a in ("hide", "unhide"):
        store.set_state(uid, story_id, "hidden" if a == "hide" else "new")
    elif a == "clear":
        store.set_state(uid, story_id, feedback=None)
    else:
        store.set_state(uid, story_id, feedback=a)
        items = store.items_of(uid, [story_id]).get(story_id) or [{}]
        store.add_feedback(uid, story_id, a, s.get("section") or "", items[0].get("feed") or "",
                           s.get("title") or "")
    out: Dict[str, Any] = {"story": stream.one(uid, prefs.get(uid), story_id)}
    if synced is not None:
        out["freshrss_synced"] = synced
    return out


async def _sync_read(uid: str, sid: int, read: bool) -> bool:
    c = await fever.conf(uid)
    if c is None:
        return False
    ids: List[int] = [it["item_id"] for it in store.items_of(uid, [sid]).get(sid) or []]
    try:
        for i in ids:
            await fever.mark(c, i, read)
    except fever.FeverError:
        return False
    for i in ids:
        store.x("UPDATE items SET read=? WHERE user_id=? AND item_id=?", (1 if read else 0, uid, i))
    return True


class PrefsIn(BaseModel):
    enabled: Optional[bool] = None
    sections: Optional[List[str]] = Field(None, max_length=30)
    priority_sections: Optional[List[str]] = Field(None, max_length=30)
    filters: Optional[str] = Field(None, max_length=prefs.MAX_FILTERS)
    include_topics: Optional[List[str]] = Field(None, max_length=30)
    exclude_topics: Optional[List[str]] = Field(None, max_length=30)
    subtopics: Optional[Dict[str, List[str]]] = None
    min_score: Optional[int] = None
    per_source_cap: Optional[int] = None
    digest_max: Optional[int] = None
    edition: Optional[Dict[str, Any]] = None
    editions: Optional[List[Dict[str, Any]]] = Field(None, max_length=2)


@router.get("/prefs")
async def get_prefs(p: Principal = Depends(require_principal)):
    return prefs.get(_person(p))


@router.put("/prefs")
async def put_prefs(req: PrefsIn, p: Principal = Depends(require_principal)):
    return await prefs.put(_person(p), req.model_dump(exclude_none=True))


@router.post("/refresh")
async def refresh(p: Principal = Depends(require_principal)):
    """Poll now (at most once a minute), whatever `enabled` says."""
    uid = _person(p)
    _throttle(uid, "refresh")
    r = await poll.poll_user(uid)
    if r.get("skipped"):
        raise ApiError(409, "news.not_linked", "connect FreshRSS in Settings → Connectors first")
    if r.get("error"):
        raise ApiError(502, "news.freshrss", r["error"])
    return r


class DigestIn(BaseModel):
    edition: str = Field("morning", max_length=10)
    send: bool = False


@router.post("/digest")
async def digest_now(req: DigestIn, p: Principal = Depends(require_principal)):
    """`send: false` = preview (nothing posted, sent or marked); `send: true`
    = write and deliver this edition now (at most once a minute)."""
    from .. import jobs
    from . import digest
    uid = _person(p)
    if req.edition not in prefs.EDITIONS:
        raise ApiError(422, "news.edition", f"edition: one of {', '.join(prefs.EDITIONS)}")
    if req.send:
        _throttle(uid, "digest")
    r = await digest.edition_for(uid, req.edition, jobs._now(), dry_run=not req.send)
    if r.get("empty"):
        raise ApiError(409, "news.empty", "not enough news since the last edition")
    return r
