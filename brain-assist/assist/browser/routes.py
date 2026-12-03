# SPDX-License-Identifier: AGPL-3.0-only
"""Live view of ERI's browser (SPEC §157.6): watch, take over, save a login.

The same endpoints for the web chat and the apps (web first, Android at
parity through these APIs). Everything acts for the caller only: a session
id of another person answers 404, here and in the service.

- `GET  /v1/browser/sessions`                  the caller's open browser sessions
- `GET  /v1/browser/conversations/{cid}`       the session a conversation drives (or null)
- `GET  /v1/browser/sessions/{id}/screen`      a JPEG of the page now (no-store)
- `POST /v1/browser/sessions/{id}/control`     `{holder: user|agent}`: take over / hand back
- `POST /v1/browser/sessions/{id}/input`       `{kind: click|type|key|scroll|back|navigate, …}` (person only)
- `POST /v1/browser/sessions/{id}/login`       `{site?}`: save this site's login (cookies, encrypted)
- `DELETE /v1/browser/sessions/{id}`           close it
- `GET  /v1/browser/logins`, `DELETE /v1/browser/logins/{site}`  saved logins

The person's typing in the live view never reaches the model, the logs or
the history; the model learns only that the person handed the browser back.
"""
from __future__ import annotations

from typing import Optional
from urllib.parse import quote

from fastapi import APIRouter, Depends
from fastapi.responses import Response
from pydantic import BaseModel, Field

from ..auth import Principal, require_principal
from ..errors import ApiError
from . import client, state
from .client import BrowserError

router = APIRouter(prefix="/v1/browser")


def _owner(p: Principal) -> str:
    if not client.enabled():
        raise ApiError(503, "browser.not_configured", "the browser is not configured on this server")
    return p.user_id


def _tab(p: Principal, sid: str) -> state.Tab:
    tab = state.find(_owner(p), sid)
    if tab is None:
        raise ApiError(404, "browser.not_found", "browser session not found")
    return tab


def _api(e: BrowserError) -> ApiError:
    return ApiError(e.status if 400 <= e.status < 600 else 502, f"browser.{e.code}", e.message)


@router.get("/sessions")
async def sessions(p: Principal = Depends(require_principal)):
    return {"results": [t.public() for t in state.mine(_owner(p))]}


@router.get("/conversations/{cid}")
async def by_conversation(cid: str, p: Principal = Depends(require_principal)):
    owner = _owner(p)
    tab = state.TABS.get((owner, f"c:{cid[:64]}"))
    return {"session": tab.public() if tab is not None else None}


@router.get("/sessions/{sid}/screen")
async def screen(sid: str, p: Principal = Depends(require_principal)):
    tab = _tab(p, sid)
    try:
        raw = await client.image(tab.bsid, tab.owner, quality=60, audience="person")
    except BrowserError as e:
        if e.code == "not_found":
            state.drop(tab.owner, tab.bsid)
        raise _api(e)
    return Response(raw, media_type="image/jpeg", headers={"Cache-Control": "private, no-store"})


class ControlIn(BaseModel):
    holder: str = Field(pattern=r"^(user|agent)$")


@router.post("/sessions/{sid}/control")
async def control(sid: str, req: ControlIn, p: Principal = Depends(require_principal)):
    tab = _tab(p, sid)
    try:
        r = await client.call("POST", f"/sessions/{tab.bsid}/holder", tab.owner, {"holder": req.holder})
    except BrowserError as e:
        raise _api(e)
    if req.holder == "agent":
        _note_back(tab)
    return {"holder": r.get("holder"), "url": r.get("url"), "title": r.get("title")}


def _note_back(tab: state.Tab) -> None:
    """The model's next turn knows the person used the browser (not WHAT
    they typed): its numbered elements are stale, it must read again."""
    tab.reset_visual()          # the person looked at it: a fresh visual budget (SPEC §223)
    if not tab.conversation_id:
        return
    from .. import orchestrator
    orchestrator.note_to_sessions(tab.owner, tab.conversation_id, None,
                                  "(Aggiornamento: the user used ERI's browser in the live view and "
                                  "handed it back: read the page again before acting.)")


class InputIn(BaseModel):
    kind: str = Field(pattern=r"^(click|type|key|scroll|back|navigate)$")
    x: float = Field(0, ge=0, le=4000)
    y: float = Field(0, ge=0, le=4000)
    text: str = Field("", max_length=2000)
    key: str = Field("", max_length=20)
    dy: float = Field(0, ge=-3000, le=3000)


@router.post("/sessions/{sid}/input")
async def user_input(sid: str, req: InputIn, p: Principal = Depends(require_principal)):
    tab = _tab(p, sid)
    try:
        r = await client.call("POST", f"/sessions/{tab.bsid}/input", tab.owner, req.model_dump())
    except BrowserError as e:
        raise _api(e)
    tab.url, tab.title = r.get("url") or tab.url, r.get("title") or tab.title
    return {"url": r.get("url"), "title": r.get("title"), "holder": r.get("holder")}


class LoginIn(BaseModel):
    site: Optional[str] = Field(None, max_length=253)


@router.post("/sessions/{sid}/login")
async def save_login(sid: str, req: LoginIn, p: Principal = Depends(require_principal)):
    from urllib.parse import urlsplit
    tab = _tab(p, sid)
    site = state.site_of(req.site or urlsplit(tab.url).hostname or "")
    if not site or not state.valid_site(site):
        raise ApiError(422, "browser.site", "no site to save")
    try:
        r = await client.call("POST", f"/sessions/{tab.bsid}/login/save", tab.owner, {"site": site})
    except BrowserError as e:
        raise _api(e)
    return {"site": r.get("site"), "cookies": r.get("cookies")}


@router.delete("/sessions/{sid}")
async def close(sid: str, p: Principal = Depends(require_principal)):
    tab = _tab(p, sid)
    state.drop(tab.owner, tab.bsid)
    try:
        await client.call("DELETE", f"/sessions/{tab.bsid}", tab.owner)
    except BrowserError:
        pass
    return {"ok": True}


@router.get("/logins")
async def logins(p: Principal = Depends(require_principal)):
    try:
        return await client.call("GET", "/logins", _owner(p))
    except BrowserError as e:
        raise _api(e)


@router.delete("/logins/{site}")
async def delete_login(site: str, p: Principal = Depends(require_principal)):
    clean = state.site_of(site)
    if not state.valid_site(clean):            # V4-M4: `..`, `a/b`, `%2e%2e` never reach the browser service's path
        raise ApiError(422, "browser.site", "invalid site")
    try:
        return await client.call("DELETE", f"/logins/{quote(clean, safe='')}", _owner(p))
    except BrowserError as e:
        raise _api(e)
