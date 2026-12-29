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

from .. import attachment_files as af, himalaya, mailboxes
from .. import attachment_gate, mail_attachments, mail_card, share_card
from ..auth import Principal, require_principal
from ..errors import ApiError
from . import audience as A
from . import backend as B
from . import crypto, discovery, enabled, service as V
from . import settings as cfg
from .send import switch as _sw
from .write import actions as W
from .routes_common import _STATUS, _MSG, _person, _rate, _err, _box, _check_ref, _guard  # noqa: F401
from . import contacts as _contacts
from . import saved_searches as _saved_searches
from . import templates as _templates
from . import unsub as _unsub
from . import store as S

log = logging.getLogger("brain-assist.mailclient")
from .ai import assist_draft as _assist_draft

router = APIRouter(prefix="/v1/mail")

_RISKY = {"exe", "scr", "bat", "cmd", "com", "msi", "js", "jse", "vbs", "vbe", "wsf", "ps1", "jar", "apk", "dmg", "app",
          "lnk", "hta", "cpl", "reg", "sh", "bin", "pkg", "iso", "docm", "xlsm", "pptm"}


# ── the person's mailboxes ──────────────────────────────────────────────────

def copy_modes(box: V.Box) -> List[str]:
    """The copy modes this mailbox can be switched to now: only a personal mailbox connected in Settings, and only with a usable store."""
    if box.is_file:
        return ["full"]
    if not box.supported or box.kind != "personal" or box.is_agent or V.store_ready() is not None:
        return ["live"]
    return ["live", "index", "full"]


def _is_default_name(name: str) -> bool:
    from .. import assistant_identity
    return assistant_identity.is_default(name)


def _identity(box: V.Box) -> Optional[Dict[str, Any]]:
    """How the assistant's own mailbox is presented: its NAME (the instance's assistant name, from config) plus its real address
    (`primary`, also `box.address`: triage, sent-by-owner and the store read it) and its aliases, which are DISTINCT addresses shown
    next to it, never in its place. None for every other mailbox and for an install that has neither a name nor an
    alias to show."""
    if not box.is_agent or box.acc.name.lower() != himalaya.autoreply_account():
        return None
    from .. import assistant_identity, mail_assistants
    a = mail_assistants.for_account(box.acc.name)           # the per-person table is the one source of the name and the aliases
    if a is not None and a.person != box.user:
        return None                                          # another person's assistant is never shown under this person's name
    name = mail_assistants.name_of(a) if a is not None else assistant_identity.name_for(box.user)
    aliases = list(a.aliases if a is not None else himalaya.autoreply_aliases())
    if assistant_identity.is_default(name) and not aliases:
        return None
    return {"name": name, "address": box.address, "aliases": [x for x in aliases if x != box.address.lower()], "primary": box.address}


def _box_json(box: V.Box) -> Dict[str, Any]:
    mode, why = V.mode_of(box)
    sett = cfg.get(box.user, box.id)
    wr = {"operator": W.operator_released(), "enabled": sett["write_enabled"], "supported": bool(box.supported and not box.is_agent),
          "available": bool(W.operator_released() and box.supported and not box.is_agent)}
    send = {"operator": W.operator_released(), "enabled": sett["send_enabled"], "mode": _sw.mode(box.acc),
            "signature": sett["signature"], "aliases": sett["aliases"], "undo_s": sett["undo_s"],
            "available": bool(box.acc.source not in ("google", "microsoft") or (W.operator_released() and sett["send_enabled"] and (box.acc.source == "google" or "send" in mailboxes.microsoft_can(box.user, box.acc.ref)))) and not box.is_agent and not box.is_file}
    aud = box.audience
    out: Dict[str, Any] = {
        "id": box.id, "label": box.label, "address": box.address, "provider": box.provider, "kind": "file" if box.is_file else box.kind,
        "owner_kind": "agent" if box.is_agent else "person", "mode": mode, "mode_note": why,
        "depth": "organize" if wr["available"] and wr["enabled"] else "connect",
        "host_variant": None, "caps": sorted(B.CAPS_READ | ({"labels"} if box.provider == "gmail_api" else set())
                                             | ({"write"} if wr["available"] else set())),
        "write_enabled": wr["enabled"], "write": wr, "send": send, "limits": sett["limits"], "copy_modes": copy_modes(box), "rag": False,
        "audience": {"chat": aud["chat"], "agents": sorted(aud["agents"]), "ai_cloud": aud["ai_cloud"], "legacy": aud["legacy"],
                     "label": A.label_key(box.acc.audience)},
        "consent": None, "supported": box.supported or box.is_file, "status": {"state": "live" if mode == "live" else "idle"},
        "usage": {"messages": 0}}
    if box.is_agent:
        out["agent"] = {"label": box.label}
        ident = _identity(box)
        if ident is not None:                                                     # presentation only: the app shows what the server says
            out["identity"] = ident
            out["label"] = ident["name"] if not _is_default_name(ident["name"]) else out["label"]
            # `address` stays the mailbox's REAL address; the aliases are separate addresses the app lists beside it (never instead of it)
    return out


@router.get("/mailboxes")
async def mailboxes_list(p: Principal = Depends(require_principal)):
    uid = _person(p)
    _rate(uid, "list", 120)
    out = []
    for box in await V.boxes_of(uid):
        j = _box_json(box)
        if box.is_agent:                                                                      # additive and read only: the agents page shows it
            n = await V.agent_unread(box)
            if n is not None:
                j["unread"] = n
        st = V._STORES.get((uid, box.id)) if j["mode"] in ("index", "full") else None     # never opens (or creates) a store just to list
        if st is not None:
            j["status"] = V.status_of(st)
            j["usage"] = {"messages": await asyncio.to_thread(lambda: st.meta.execute("SELECT COUNT(*) FROM message").fetchone()[0])}
            from . import jobs
            j["job"] = await asyncio.to_thread(jobs.latest, st)
            from . import atext_run
            j["attachment_text"] = await asyncio.to_thread(atext_run.view, st, box)
        out.append(j)
    return {"mailboxes": out}


@router.get("/mailboxes/{mailbox}/folders")
async def folders(mailbox: str, p: Principal = Depends(require_principal)):
    uid = _person(p)
    _rate(uid, "list", 120)
    return await _guard(V.folders_view(await _box(uid, mailbox, read=True)))


@router.get("/mailboxes/{mailbox}/messages")
async def messages(mailbox: str, container: Optional[str] = Query(None, max_length=300), view: Optional[str] = Query(None, max_length=20),
                   q: str = Query("", max_length=500), unread: bool = False, cursor: Optional[str] = Query(None, max_length=1200),
                   limit: int = Query(50, ge=1, le=100), provider: bool = False, p: Principal = Depends(require_principal)):
    uid = _person(p)
    _rate(uid, "search" if q.strip() else "list", 30 if q.strip() else 120)
    if view is not None and view not in S.VIEWS:
        raise ApiError(400, "mail.bad_view", "unknown view")
    box = await _box(uid, mailbox, read=True)
    return await _guard(V.list_messages(box, container=container, view=view, q=q, unread=unread, cursor=cursor,
                                        limit=limit, provider=provider))


@router.get("/mailboxes/{mailbox}/threads/{tid}")
async def thread(mailbox: str, tid: str, open: str = Query("", max_length=1200), p: Principal = Depends(require_principal)):
    uid = _person(p)
    _rate(uid, "message", 240)
    box = await _box(uid, mailbox, read=True)
    ids = [_check_ref(x) for x in open.split(",") if x][:6]
    return await _guard(V.thread_view(box, _check_ref(tid), ids))


@router.get("/mailboxes/{mailbox}/messages/{mid}")
async def message(mailbox: str, mid: str, quotes: bool = False, p: Principal = Depends(require_principal)):
    """One message as cleaned text (§940). `quotes=true` keeps the quoted chain the cleaner folds by default."""
    uid = _person(p)
    _rate(uid, "message", 240)
    return await _guard(V.message_view(await _box(uid, mailbox, read=True), _check_ref(mid), quotes=quotes))


@router.get("/mailboxes/{mailbox}/messages/{mid}/html")
async def message_html(mailbox: str, mid: str, p: Principal = Depends(require_principal)):
    """The sanitised formatted view, as the document the page loads in `<iframe sandbox="" src>` (the dashboard never
    uses `srcdoc`). Three layers: the allow-list sanitiser, this response's CSP (no network, `data:` images only) and the
    frame's own `sandbox` (no scripts, no origin)."""
    uid = _person(p)
    _rate(uid, "message", 240)
    d = await _guard(V.html_view(await _box(uid, mailbox, read=True), _check_ref(mid)))
    if d is None:
        raise ApiError(404, "mail.no_html", "this message has no formatted version")
    return Response(content=d["html"], media_type="text/html; charset=utf-8", headers={
        "Content-Security-Policy": d["csp"] + "; frame-ancestors 'self'", "X-Content-Type-Options": "nosniff",
        "Cache-Control": "private, no-store", "Referrer-Policy": "no-referrer", "X-Eri-Images-Blocked": str(d["images_blocked"])})


@router.get("/features")
async def features(p: Principal = Depends(require_principal)):
    """Which of the M9 «complete client» pieces the server has switched on (each is off by default). The page asks once."""
    uid = _person(p)
    _rate(uid, "features", 60)
    return {"invites": V.invites_enabled(), "invite_answers": V.invite_answers_enabled(), "contacts": _contacts.enabled(), "unsubscribe": _unsub.enabled(), "signals": routes_signals.enabled(), "templates": _templates.enabled(), "saved_searches": _saved_searches.enabled(), "mail_assist": _assist_draft.available(), "mail_filter": routes_filter.features()}


@router.get("/mailboxes/{mailbox}/messages/{mid}/invite")
async def message_invite(mailbox: str, mid: str, p: Principal = Depends(require_principal)):
    """The calendar invitation of a message, to show it (M9). Read-only: it answers nothing and saves nothing. OFF (404
    `mail.invites_disabled`) unless `MAIL_INVITES_ENABLED` is on next to `MAIL_CLIENT_ENABLED`."""
    uid = _person(p)
    if not V.invites_enabled():
        raise ApiError(404, "mail.invites_disabled", "calendar invitations in mail are not enabled on this server")
    _rate(uid, "invite", 240)
    return await _guard(V.invite_view(await _box(uid, mailbox), _check_ref(mid)))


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


# slices 2-5: the copy, organise/compose/assist and rules routes share this prefix and the same gate (`routes_common`)
from . import routes_agents, routes_ai, routes_ai_agents, routes_atext, routes_contacts, routes_copy, routes_events, routes_filing, routes_filter, routes_import, routes_rules, routes_saved, routes_signals, routes_templates, routes_unified, routes_unsub, routes_write  # noqa: E402

router.include_router(routes_copy.router)
router.include_router(routes_filing.router)      # attachments into ERI Files: proposals the person approves (SPEC §941.3.8)
router.include_router(routes_atext.router)       # attachment text in the search index (opt-in, SPEC §941.3.6)
router.include_router(routes_write.router)
router.include_router(routes_unified.router)      # M2a: unified inbox, global search
router.include_router(routes_contacts.router)     # M9: sender card and recipient suggestions from the address book (off unless MAIL_CONTACTS_ENABLED)
router.include_router(routes_unsub.router)         # M9: the unsubscribe assistant (off unless MAIL_UNSUBSCRIBE_ENABLED)
router.include_router(routes_templates.router)    # M9: reply templates with a closed set of variables (off unless MAIL_TEMPLATES_ENABLED)
router.include_router(routes_saved.router)        # M9: saved searches (off unless MAIL_SAVED_SEARCHES_ENABLED)
router.include_router(routes_signals.router)      # M9: the safety signals of a message (off unless MAIL_SIGNALS_ENABLED)
router.include_router(routes_import.router)       # mail from a file: upload, check, confirm, run (off unless MAIL_IMPORT_ENABLED)
router.include_router(routes_rules.router)
router.include_router(routes_ai.router)         # M6: proposals only (docs/dev/eri-mail-ai-api.md)
router.include_router(routes_ai_agents.router)  # M6: the agents page and Explain, both behind switches that are off by default
router.include_router(routes_events.router)      # M3: the person's event stream (SSE), off unless MAIL_EVENTS_ENABLED
router.include_router(routes_agents.router)      # SPEC §941.5F: read-only, three GETs
router.include_router(routes_filter.router)      # the mail filter: policy, feedback, status, revert (off unless MAIL_FILTER_ENABLED)
