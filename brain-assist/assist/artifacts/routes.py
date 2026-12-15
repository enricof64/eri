# SPDX-License-Identifier: MPL-2.0
"""Artifacts REST API (SPEC §18.2). Bearer `sbmcp_*` or the dashboard's
trusted-proxy identity, like the history API.

Visibility follows the conversation: whoever can read the conversation
(its owner, or a member of the shared account that owns it — SPEC §16.6)
can read its artifacts; anything else is 404. An artifact whose conversation
row does not exist YET (created during the first turn of a new conversation,
before the turn is recorded) is visible to its owner for a short while.
"""
from __future__ import annotations

import asyncio
import gzip
import time
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field

from ..auth import Principal, require_principal
from ..errors import ApiError
from ..history import service as history
from . import render, spec
from .store import store, store_for, is_ephemeral

router = APIRouter()

PENDING_S = 3600.0


def public(art: Dict[str, Any], versions: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    out = {"id": art["id"], "conversation_id": art["conversation_id"], "owner": art["owner"],
           "type": art["type"], "language": art.get("language"), "title": art["title"],
           "latest_version": int(art["latest_version"]), "created_at": art["created_at"],
           "updated_at": art["updated_at"]}
    if art.get("space_id"):            # SPEC §54.5 (personal rows: shape unchanged)
        out["space_id"] = art["space_id"]
    if versions is not None:
        out["versions"] = [{"version": v["version"], "type": v["type"], "title": v["title"],
                            "language": v.get("language"), "size": v["size"],
                            # SPEC §867: a sent file's name and type (None for every other artifact)
                            "filename": v.get("filename"), "mime": v.get("mime"),
                            "message_id": v.get("message_id"), "created_at": v["created_at"],
                            # SPEC §116: updates folded into this version, last one
                            "edits": int(v.get("edits") or 1),
                            "updated_at": v.get("updated_at") or v["created_at"]}
                           for v in versions]
    return out


async def visible(aid: str, p: Principal) -> Dict[str, Any]:
    art = store_for(aid).get(aid)
    if art is None:
        raise ApiError(404, "artifact.not_found", "artifact not found")
    if is_ephemeral(art["conversation_id"]):
        # SPEC §713: a temporary chat's artifact is its person's, while that chat's session lives
        from ..orchestration.state import SESSIONS
        s = SESSIONS.get(art["conversation_id"][len("eph-"):])
        if s is None or not s.ephemeral or s.user_id != p.user_id:
            raise ApiError(404, "artifact.not_found", "artifact not found")
        return art
    conv = history.store().get_conversation(art["conversation_id"])
    if conv is None and history.store().conversation_any(art["conversation_id"]) is not None:
        raise ApiError(404, "artifact.not_found", "artifact not found")     # in the trash (SPEC §74)
    if conv is not None:
        try:
            await history.readable(conv["id"], p)
        except ApiError:
            raise ApiError(404, "artifact.not_found", "artifact not found")
        return art
    acc = await history.access(p)
    if (not acc.can_read(art["owner"]) or time.time() - float(art["created_at"]) > PENDING_S
            or (art.get("space_id") or None) != acc.space_id):
        raise ApiError(404, "artifact.not_found", "artifact not found")
    return art


def _version(art: Dict[str, Any], version: Optional[int]) -> Dict[str, Any]:
    v = store_for(art["id"]).version(art["id"], version)
    if v is None:
        raise ApiError(404, "artifact.version_not_found", "version not found")
    return v


def _cache(art: Dict[str, Any], version: Optional[int]) -> str:
    # an older numbered version never changes; "latest" does, and so does the
    # latest NUMBER while its turn amends it in place (SPEC §116)
    if is_ephemeral(art["conversation_id"]):
        return "no-store"                      # SPEC §713: nothing of a temporary chat in an HTTP cache
    if version is not None and int(version) < int(art["latest_version"]):
        return "private, max-age=86400, immutable"
    return "no-store"


@router.get("/v1/history/conversations/{cid}/artifacts")
async def list_for_conversation(cid: str, p: Principal = Depends(require_principal)):
    if is_ephemeral(cid):
        # SPEC §713.11: a temporary chat's artifacts (for the viewer's switcher): its person's, while its session lives
        from ..orchestration.state import SESSIONS
        s = SESSIONS.get(cid[len("eph-"):])
        if s is None or not s.ephemeral or s.user_id != p.user_id:
            raise ApiError(404, "history.not_found", "conversation not found")
        from .store import ephemeral_store
        st = ephemeral_store()
        return {"conversation_id": cid,
                "artifacts": [public(a, st.versions(a["id"])) for a in st.by_conversation(cid)]}
    await history.readable(cid, p)
    st = store()
    return {"conversation_id": cid,
            "artifacts": [public(a, st.versions(a["id"])) for a in st.by_conversation(cid)]}


@router.get("/v1/artifacts")
async def list_all(before: Optional[float] = None, limit: int = Query(50, ge=1, le=200),
                   project_id: Optional[str] = None,
                   p: Principal = Depends(require_principal)):
    """Every artifact the caller can read, across conversations, newest first
    (the chat apps' "Artifacts" page). Visibility = the conversation's, so
    artifacts of deleted or hidden conversations are left out. `project_id`
    keeps only the artifacts of the chats filed in that project (the project
    page's "Artifacts" row)."""
    acc = await history.access(p)
    st, hs = store(), history.store()
    out: List[Dict[str, Any]] = []
    cursor = before
    titles: Dict[str, Optional[str]] = {}
    in_project: Dict[str, bool] = {}
    while len(out) < limit:
        rows = st.by_owners(acc.scoped("all"), cursor, limit * 2, space_id=acc.space_id)
        if not rows:
            cursor = None
            break
        for a in rows:
            cid = a["conversation_id"]
            if cid not in titles:
                conv = hs.get_conversation(cid)
                titles[cid] = (conv.get("title") or "") if history.sees(conv, acc) else None
                in_project[cid] = bool(conv) and (not project_id or conv.get("project_id") == project_id)
            if titles[cid] is None or not in_project[cid]:
                continue
            out.append({**public(a), "conversation_title": titles[cid]})
            if len(out) >= limit:
                break
        cursor = rows[-1]["updated_at"]
        if len(rows) < limit * 2:
            if len(out) < limit:
                cursor = None
            break
    more = cursor is not None and len(out) >= limit
    return {"results": out, "next_before": out[-1]["updated_at"] if more and out else None}


@router.get("/v1/artifacts/{aid}")
async def get_artifact(aid: str, version: Optional[int] = Query(None, ge=1),
                       p: Principal = Depends(require_principal)):
    art = await visible(aid, p)
    v = _version(art, version)
    out = public(art, store_for(aid).versions(aid))
    out.update({"version": v["version"], "content": v["content"], "size": v["size"],
                "version_title": v["title"], "version_type": v["type"],
                "filename": spec.file_name(v, art),
                "mime": spec.served_mime(v["mime"], v["type"]) if v.get("mime") else spec.MIME[v["type"]]})
    if spec.is_binary(v["type"]):
        # SPEC §81: `content` is the summary; the bytes come from /download
        out["binary"] = True
        if v.get("preview"):
            out["preview"] = True          # SPEC §867: a card image is at /preview
    return out


@router.get("/v1/artifacts/{aid}/download")
async def download(aid: str, version: Optional[int] = Query(None, ge=1),
                   p: Principal = Depends(require_principal)):
    art = await visible(aid, p)
    v = _version(art, version)
    name = spec.file_name(v, art)
    if spec.is_binary(v["type"]):
        # SPEC §81; SPEC §867: a file handed over by `send_file` is served as its sniffed type, an opaque byte stream
        # when that type could be rendered by a browser (html, svg, xml...)
        body = bytes(v.get("data") or b"")
        media = spec.served_mime(v["mime"], v["type"]) if v.get("mime") else spec.MIME[v["type"]]
    else:
        body, media = v["content"].encode(), spec.MIME[v["type"]] + "; charset=utf-8"
    # Always an attachment, never rendered here: the CSP sandbox is a second
    # lock in case a browser decides to display it anyway.
    return Response(body, media_type=media,
                    headers={"Content-Disposition": spec.content_disposition(name),
                             "Content-Security-Policy": "sandbox; default-src 'none'",
                             "X-Content-Type-Options": "nosniff",
                             "Cache-Control": _cache(art, version)})


PREVIEW_MIMES = ("image/jpeg", "image/png")


@router.get("/v1/artifacts/{aid}/preview")
async def preview(aid: str, version: Optional[int] = Query(None, ge=1),
                  variant: str = Query("full", pattern="^(thumb|full)$"),
                  p: Principal = Depends(require_principal)):
    """SPEC §867: the card image of a file handed over by `send_file` (a bounded JPEG or PNG made when it was sent: an
    image re-encoded, a PDF's first page from the source's own renderer). Visibility = the conversation's. Never the
    original bytes, never SVG or HTML; 404 `artifact.no_preview` when the file has none (the card shows its type icon)."""
    from .. import share_card
    art = await visible(aid, p)
    v = _version(art, version)
    raw = bytes(v.get("preview") or b"")
    media = str(v.get("preview_mime") or "")
    if not raw or media not in PREVIEW_MIMES:
        raise ApiError(404, "artifact.no_preview", "no preview for this file")
    if variant == "thumb":
        small = share_card._reencode(raw, share_card.THUMB_PX)
        if small is not None:
            raw, media = small
    resp = share_card.preview_response(raw, media)
    resp.headers["Cache-Control"] = _cache(art, version).replace("no-store", "private, no-cache")
    if is_ephemeral(art["conversation_id"]):
        resp.headers["Cache-Control"] = "no-store"
    return resp


class CardActionIn(BaseModel):
    version: int = Field(ge=1)
    action: str = Field(min_length=2, max_length=4)
    form: Dict[str, str] = Field(default_factory=dict)


@router.post("/v1/artifacts/{aid}/action")
async def card_action(aid: str, req: CardActionIn, p: Principal = Depends(require_principal)):
    """#354: an action tapped in an OpenUI card. Never executes: it becomes an
    approval request (card_actions.request), with the caller as the person."""
    from .. import card_actions
    art = await visible(aid, p)
    if is_ephemeral(art["conversation_id"]):
        raise ApiError(409, "ephemeral.unsupported", "a card action becomes an approval, which a temporary chat does not keep")
    v = _version(art, req.version)
    try:
        return await card_actions.request(p, art, v, req.action, req.form,
                                          {"channel": "app", "client": "chat"})
    except card_actions.Refused as e:
        raise ApiError(e.status, e.code, e.message)


@router.get("/v1/artifacts/{aid}/render")
async def render_artifact(request: Request, aid: str,
                          version: Optional[int] = Query(None, ge=1),
                          theme: str = Query("light", pattern="^(light|dark)$"),
                          lang: str = Query("en", pattern="^[a-z]{2}$"),
                          p: Principal = Depends(require_principal)):
    art = await visible(aid, p)
    v = _version(art, version)
    # rasterising a PDF (SPEC §938) is blocking work: off the event loop, whatever the type
    from . import doc_preview
    v = await doc_preview.prepare(v)           # SPEC §939: Office files -> PDF through the converter, spreadsheets parsed
    doc, nonce = await asyncio.to_thread(render.document, art, v, theme=theme, lang=lang)
    body = doc.encode()
    hdrs = dict(render.headers(v["type"], nonce))
    hdrs["Cache-Control"] = _cache(art, version)
    hdrs["Vary"] = "Accept-Encoding"
    # mermaid is ~2.8 MB of inline script: gzip makes it ~0.8 MB
    if len(body) > 4096 and "gzip" in request.headers.get("accept-encoding", ""):
        body = gzip.compress(body, compresslevel=5)
        hdrs["Content-Encoding"] = "gzip"
    return Response(body, media_type="text/html; charset=utf-8", headers=hdrs)


def delete_for_conversation(cid: str) -> None:
    try:
        store().delete_conversation(cid)
    except Exception:  # noqa: BLE001
        pass


def sweep() -> int:
    """Delete artifacts whose conversation no longer exists (retention,
    project deletion, the trash purge) and is not just in flight. A
    conversation in the trash keeps them (SPEC §74: a restore brings them back)."""
    st, hs, n = store(), history.store(), 0
    now = time.time()
    for cid in st.conversation_ids():
        if hs.conversation_any(cid) is None:
            arts = st.by_conversation(cid)
            if all(now - float(a["created_at"]) > PENDING_S for a in arts):
                n += st.delete_conversation(cid)
    return n
