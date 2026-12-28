# SPDX-License-Identifier: MPL-2.0
"""`/v1/mail/saved-searches` (ERI Mail M9 slice 5): a person's saved search texts (list, save, rename, delete). Person-only like every mail route, rate limited,
off (404 `mail.saved_searches_disabled`) unless `MAIL_SAVED_SEARCHES_ENABLED`. It reads no mail and sends nothing."""
from __future__ import annotations

import asyncio
import re

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field

from ..auth import Principal, require_principal
from ..errors import ApiError
from . import saved_searches as S
from .routes_common import _person, _rate

router = APIRouter()
_ID = re.compile(r"^ss_[0-9a-f]{16}$")


def _on() -> None:
    if not S.enabled():
        raise ApiError(404, "mail.saved_searches_disabled", "saved searches are not enabled on this server")


async def _run(fn, *a):
    try:
        return await asyncio.to_thread(fn, *a)
    except S.SavedSearchError as e:
        raise ApiError(e.status, e.code, str(e)) from None


class SavedIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field("", max_length=S.MAX_NAME * 2)
    text: str = Field(..., max_length=S.MAX_TEXT * 2)


@router.get("/saved-searches")
async def list_saved(p: Principal = Depends(require_principal)):
    uid = _person(p)
    _on()
    _rate(uid, "saved_searches", 120)
    return {"saved": await _run(S.list_all, uid), "limit": S.MAX_SAVED}


@router.post("/saved-searches")
async def create_saved(req: SavedIn, p: Principal = Depends(require_principal)):
    uid = _person(p)
    _on()
    _rate(uid, "saved_searches_w", 30)
    return await _run(S.create, uid, req.name, req.text)


@router.put("/saved-searches/{sid}")
async def update_saved(sid: str, req: SavedIn, p: Principal = Depends(require_principal)):
    uid = _person(p)
    _on()
    _rate(uid, "saved_searches_w", 30)
    if not _ID.match(sid):
        raise ApiError(404, "mail.saved_search_not_found", "no such saved search")
    return await _run(S.update, uid, sid, req.name, req.text)


@router.delete("/saved-searches/{sid}")
async def delete_saved(sid: str, p: Principal = Depends(require_principal)):
    uid = _person(p)
    _on()
    _rate(uid, "saved_searches_w", 30)
    if not _ID.match(sid):
        raise ApiError(404, "mail.saved_search_not_found", "no such saved search")
    await _run(S.delete, uid, sid)
    return {"deleted": True}
