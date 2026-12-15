# SPDX-License-Identifier: MPL-2.0
"""`/v1/mail/…` read routes of ERI Mail (SPEC §941.8), slice 1: list, thread, message, search, folders, sync status,
attachments through the gate, providers and discovery stubs. Mounted by `assist/main.py` right after the card's router (`mail_routes.py`).

EVERY route is the person's own session (`mail_card.require_person`): never a service token, an agent profile, a work
space, a shared chat or the LAN break-glass; reads included. Another person's mailbox or message is a 404. All of it is
OFF (404 `mail.disabled`) unless `MAIL_CLIENT_ENABLED`. There is no write route here: no flag, move, label, send,
backfill or export (later slices). Mail text never goes in a URL or a log line; errors carry stable codes only.
"""
from __future__ import annotations

import asyncio
import logging
import re
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field

from .. import attachment_files as af
from .. import attachment_gate, mail_attachments, mail_card, share_card
from ..auth import Principal, require_principal
from ..errors import ApiError
from . import audience as A
from . import backend as B
from . import crypto, discovery, enabled, service as V
from . import store as S

log = logging.getLogger("brain-assist.mailclient")
router = APIRouter(prefix="/v1/mail")

_STATUS = {"mail.not_found": 404, "mail.bad_cursor": 400, "mail.needs_reauth": 409, "mail.rate_limited": 429,
           "mail.not_enabled": 403, "mail.login_failed": 502, "mail.unreachable": 502, "mail.provider": 502,
           "mail.tls_required": 502, "mail.attachment_too_large": 413}
_MSG = {"mail.needs_reauth": "the provider no longer accepts this connection: reconnect the mailbox in Settings",
        "mail.rate_limited": "the provider asked to slow down: try again in a minute",
        "mail.login_failed": "the mail server refused the login: check the app password in Settings",
        "mail.unreachable": "the mail server could not be reached", "mail.provider": "the provider did not answer correctly",
        "mail.not_found": "not found", "mail.bad_cursor": "this page cursor does not fit this list",
        "mail.not_enabled": "mail access is not enabled for this account",
        "mail.attachment_too_large": "this attachment is over the size limit"}
_RISKY = {"exe", "scr", "bat", "cmd", "com", "msi", "js", "jse", "vbs", "vbe", "wsf", "ps1", "jar", "apk", "dmg", "app",
          "lnk", "hta", "cpl", "reg", "sh", "bin", "pkg", "iso", "docm", "xlsm", "pptm"}


def _person(p: Principal) -> str:
    if not enabled():
        raise ApiError(404, "mail.disabled", "ERI Mail is not enabled on this server")
    return mail_card.require_person(p)


def _rate(uid: str, what: str, per_min: int) -> None:
    if not af.rate_ok(f"mailclient:{what}:{uid}", per_min):
        raise ApiError(429, "mail.rate", "too many requests, slow down")


def _err(e: B.MailError) -> ApiError:
    return ApiError(_STATUS.get(e.code, 502), e.code, _MSG.get(e.code, "the mail request failed"))


async def _box(uid: str, mailbox_id: str) -> V.Box:
    box = await V.box_of(uid, mailbox_id)
    if box is None:
        raise ApiError(404, "mail.mailbox", "that mailbox is not yours")
    if not box.supported:
        raise ApiError(409, "mail.unsupported", "this mailbox is set up on the server itself, not through your connections, so it cannot be opened here yet")
    return box


def _check_ref(v: str, rx: str = r"^[A-Za-z0-9_.:~=-]{1,300}$") -> str:
    if not re.match(rx, v or ""):
        raise ApiError(404, "mail.not_found", "not found")
    return v


async def _guard(coro):
    try:
        return await coro
    except B.MailError as e:
        raise _err(e) from None
    except crypto.StoreUnavailable as e:
        raise ApiError(503, "mail.store_unavailable", "the mail store is not available: live mailboxes keep working") from None


# ── the person's mailboxes ──────────────────────────────────────────────────

def _box_json(box: V.Box) -> Dict[str, Any]:
    mode, why = V.mode_of(box)
    aud = box.audience
    out: Dict[str, Any] = {
        "id": box.id, "label": box.label, "address": box.address, "provider": box.provider, "kind": box.kind,
        "owner_kind": "agent" if box.is_agent else "person", "mode": mode, "mode_note": why, "depth": "connect",
        "host_variant": None, "caps": sorted(B.CAPS_READ | ({"labels"} if box.provider == "gmail_api" else set())), "write_enabled": False, "rag": False,
        "audience": {"chat": aud["chat"], "agents": sorted(aud["agents"]), "ai_cloud": aud["ai_cloud"], "legacy": aud["legacy"],
                     "label": A.label_key(box.acc.audience)},
        "consent": None, "supported": box.supported, "status": {"state": "live" if mode == "live" else "idle"},
        "usage": {"messages": 0}}
    if box.is_agent:
        out["agent"] = {"label": box.label}
    return out


@router.get("/mailboxes")
async def mailboxes_list(p: Principal = Depends(require_principal)):
    uid = _person(p)
    _rate(uid, "list", 120)
    out = []
    for box in await V.boxes_of(uid):
        j = _box_json(box)
        st = V._STORES.get((uid, box.id)) if j["mode"] == "index" else None     # never opens (or creates) a store just to list
        if st is not None:
            j["status"] = V.status_of(st)
            j["usage"] = {"messages": await asyncio.to_thread(lambda: st.meta.execute("SELECT COUNT(*) FROM message").fetchone()[0])}
        out.append(j)
    return {"mailboxes": out}


@router.get("/mailboxes/{mailbox}/folders")
async def folders(mailbox: str, p: Principal = Depends(require_principal)):
    uid = _person(p)
    _rate(uid, "list", 120)
    return await _guard(V.folders_view(await _box(uid, mailbox)))


@router.get("/mailboxes/{mailbox}/messages")
async def messages(mailbox: str, container: Optional[str] = Query(None, max_length=300), view: Optional[str] = Query(None, max_length=20),
                   q: str = Query("", max_length=500), unread: bool = False, cursor: Optional[str] = Query(None, max_length=1200),
                   limit: int = Query(50, ge=1, le=100), provider: bool = False, p: Principal = Depends(require_principal)):
    uid = _person(p)
    _rate(uid, "search" if q.strip() else "list", 30 if q.strip() else 120)
    if view is not None and view not in S.VIEWS:
        raise ApiError(400, "mail.bad_view", "unknown view")
    box = await _box(uid, mailbox)
    return await _guard(V.list_messages(box, container=container, view=view, q=q, unread=unread, cursor=cursor,
                                        limit=limit, provider=provider))


@router.get("/mailboxes/{mailbox}/threads/{tid}")
async def thread(mailbox: str, tid: str, open: str = Query("", max_length=1200), p: Principal = Depends(require_principal)):
    uid = _person(p)
    _rate(uid, "message", 240)
    box = await _box(uid, mailbox)
    ids = [_check_ref(x) for x in open.split(",") if x][:6]
    return await _guard(V.thread_view(box, _check_ref(tid), ids))


@router.get("/mailboxes/{mailbox}/messages/{mid}")
async def message(mailbox: str, mid: str, quotes: bool = False, p: Principal = Depends(require_principal)):
    """One message as cleaned text (§940). `quotes=true` keeps the quoted chain the cleaner folds by default."""
    uid = _person(p)
    _rate(uid, "message", 240)
    return await _guard(V.message_view(await _box(uid, mailbox), _check_ref(mid), quotes=quotes))


@router.get("/mailboxes/{mailbox}/messages/{mid}/html")
async def message_html(mailbox: str, mid: str, p: Principal = Depends(require_principal)):
    """The sanitised formatted view, as the document the page loads in `<iframe sandbox="" src>` (the dashboard never
    uses `srcdoc`). Three layers: the allow-list sanitiser, this response's CSP (no network, `data:` images only) and the
    frame's own `sandbox` (no scripts, no origin)."""
    uid = _person(p)
    _rate(uid, "message", 240)
    d = await _guard(V.html_view(await _box(uid, mailbox), _check_ref(mid)))
    if d is None:
        raise ApiError(404, "mail.no_html", "this message has no formatted version")
    return Response(content=d["html"], media_type="text/html; charset=utf-8", headers={
        "Content-Security-Policy": d["csp"] + "; frame-ancestors 'self'", "X-Content-Type-Options": "nosniff",
        "Cache-Control": "private, no-store", "Referrer-Policy": "no-referrer", "X-Eri-Images-Blocked": str(d["images_blocked"])})


@router.get("/mailboxes/{mailbox}/messages/{mid}/source")
async def message_source(mailbox: str, mid: str, p: Principal = Depends(require_principal)):
    uid = _person(p)
    _rate(uid, "message", 240)
    return await _guard(V.source_view(await _box(uid, mailbox), _check_ref(mid)))


# ── attachments: never provider bytes straight to the browser ────────────────

async def _scanned(uid: str, box: V.Box, mid: str, aid: str):
    """(attachment, bytes) that the gate let through (`av_only`: scanned, not opened), or 422."""
    cap = mail_attachments.max_total_bytes()
    att, data = await _guard(V.attachment_bytes(box, mid, _check_ref(aid, r"^p\d{1,3}$"), cap))
    v = await asyncio.to_thread(attachment_gate.scan, uid, att.name, data, sender="", channel="share")
    if v.verdict != "delivered":
        raise ApiError(422, "mail.attachment_blocked", "this attachment was not let through: " + (v.reason or v.verdict)[:60])
    return att, data


@router.get("/mailboxes/{mailbox}/messages/{mid}/attachments/{aid}/preview")
async def attachment_preview(mailbox: str, mid: str, aid: str, p: Principal = Depends(require_principal)):
    uid = _person(p)
    _rate(uid, "attachment", 120)
    att, data = await _scanned(uid, await _box(uid, mailbox), _check_ref(mid), aid)
    mime = af.sniff(data, att.name)
    if mime == "application/pdf":
        return share_card.preview_response(data, "application/pdf")
    if mime.startswith("image/") and mime != "image/svg+xml":
        got = await asyncio.to_thread(share_card._reencode, data, share_card.PREVIEW_PX)
        if got:
            return share_card.preview_response(*got)
    raise ApiError(404, "mail.no_preview", "no preview for this file: download it")


@router.get("/mailboxes/{mailbox}/messages/{mid}/attachments/{aid}/download")
async def attachment_download(mailbox: str, mid: str, aid: str, confirm: bool = False, p: Principal = Depends(require_principal)):
    uid = _person(p)
    _rate(uid, "attachment", 120)
    box = await _box(uid, mailbox)
    m = await _guard(V._message(box, _check_ref(mid)))
    meta = next((a for a in m.attachments if a.id == aid), None)
    ext = (meta.name.rsplit(".", 1)[-1].lower() if meta and "." in meta.name else "")
    if ext in _RISKY and not confirm:
        raise ApiError(409, "mail.attachment_risky", "this kind of file can run programs on your computer: confirm to download it")
    att, data = await _scanned(uid, box, mid, aid)
    name = re.sub(r"[^A-Za-z0-9._ -]", "_", attachment_gate.name_label(att.name, 100)) or "attachment"
    return Response(content=data, media_type="application/octet-stream", headers={
        "Content-Disposition": f'attachment; filename="{name}"', "X-Content-Type-Options": "nosniff",
        "Cache-Control": "private, no-store", "Content-Security-Policy": "default-src 'none'; sandbox"})


# ── sync status ─────────────────────────────────────────────────────────────

class SyncIn(BaseModel):
    force: bool = Field(True)


@router.post("/mailboxes/{mailbox}/sync")
async def sync_now(mailbox: str, req: SyncIn, p: Principal = Depends(require_principal)):
    """Refresh now (the «Refresh» button): the provider is asked for what is new. Not a backfill, not a write."""
    uid = _person(p)
    _rate(uid, "sync", 20)
    box = await _box(uid, mailbox)
    return {"status": await V.sync(box, force=req.force)}


@router.get("/mailboxes/{mailbox}/changes")
async def changes(mailbox: str, cursor: int = Query(0, ge=0), p: Principal = Depends(require_principal)):
    """What changed in the STORE since `cursor` (its version counter): the page polls this and reloads the list when
    it moves. Cheap, local, no provider call."""
    uid = _person(p)
    _rate(uid, "list", 120)
    box = await _box(uid, mailbox)
    st = await asyncio.to_thread(V._open_store, box)
    if st is None:
        return {"cursor": 0, "changed": False, "reset": False, "status": {"state": "live"}}
    s = V.status_of(st)
    return {"cursor": s["version"], "changed": s["version"] != cursor, "reset": cursor > s["version"], "status": s}


@router.get("/mailboxes/{mailbox}/usage")
async def usage(mailbox: str, p: Principal = Depends(require_principal)):
    uid = _person(p)
    _rate(uid, "list", 120)
    return await _guard(V.usage_view(await _box(uid, mailbox)))


# ── catalog and discovery (stubs) ───────────────────────────────────────────

class DiscoverIn(BaseModel):
    address: str = Field(..., max_length=320)


@router.get("/providers")
async def providers(p: Principal = Depends(require_principal)):
    _person(p)
    return {"providers": discovery.providers()}


@router.post("/discover")
async def discover(req: DiscoverIn, p: Principal = Depends(require_principal)):
    uid = _person(p)
    _rate(uid, "discover", 20)
    return discovery.discover(req.address)
