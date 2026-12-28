# SPDX-License-Identifier: MPL-2.0
"""The share-link card's server side (SPEC §863): file previews, the person's file selection, the typed password,
and the one-shot reveal of the finished link.

Three rules, each pinned by a test:

1. **The model never sees the password.** It asks for a card (`share_stage(password="ask")`); the PERSON types the
   password into a secret card (kind `share_password`, the transport of SPEC §838); `set_password` writes it straight
   into the in-memory draft of `tools/share.py`. Never into the card row, a tool result, the history, a log or the ledger.
2. **The finished link is shown, not told.** `share_create` puts the link and the password into a one-shot, in-memory
   reveal (30 minutes) and gives the model a constant sentence; the card (kind `share_result`) reads it once.
3. **A preview is the person's own, bound to a live draft.** `GET /v1/share/drafts/{id}/files/{i}/{thumb|preview}`
   answers only to the person who staged the draft, only while it is open, and only with PDF, PNG or JPEG (never HTML
   or SVG), re-encoded when it is an image.
"""
from __future__ import annotations

import io
import logging
import mimetypes
import re
import time
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, Depends, Request
from fastapi.responses import Response

from . import attachment_files as af
from . import attachments, authz, docstores, orchestrator, share_links
from .auth import Principal, require_principal
from .errors import ApiError
from .tools import files as ftools

log = logging.getLogger("brain-assist.share_card")

router = APIRouter(prefix="/v1/share")

DRAFT = "share_create"
_ID = re.compile(r"^[0-9a-f]{8}$")
PW_MIN, PW_MAX = 3, 30
ERI_PW_MIN = 12                              # the Files server asks for at least 12 characters (provider `eri`)
THUMB_PX, PREVIEW_PX = 240, 1600
_CACHE_TTL_S, _CACHE_MAX = 600.0, 40
try:                                         # like attachment_files: no Pillow = no re-encoding, no image previews
    from PIL import Image, ImageOps
except Exception:  # noqa: BLE001
    Image = ImageOps = None  # type: ignore


# ── the draft behind a card ─────────────────────────────────────────────────

def draft_of(person: str, draft_id: str):
    """The open share draft of this person, else None (another person's draft looks exactly like a missing one)."""
    ftools._purge()
    d = ftools.DRAFTS.get(draft_id or "")
    if d is None or d.tool != DRAFT or d.user_id != person:
        return None
    return d


def off_of(d) -> set:
    return set(d.params.get("off") or ())


def selected(d) -> List[Dict[str, Any]]:
    """The staged items the person left ticked (all of them until they untick one)."""
    off = off_of(d)
    return [it for i, it in enumerate(d.params["items"]) if i not in off]


def kind_of(name: str) -> str:
    mime = mimetypes.guess_type(name or "")[0] or ""
    if mime in ("image/png", "image/jpeg", "image/gif", "image/webp", "image/heic", "image/heif"):
        return "image"
    return "pdf" if mime == "application/pdf" else "other"


def draft_view(d) -> Dict[str, Any]:
    off = off_of(d)
    items = d.params["items"]
    pw = d.params.get("password") or ""
    return {"id": d.id,
            "files": [{"i": i, "name": it["name"], "size": it["size"], "source": it["src"], "kind": kind_of(it["name"]),
                       "include": i not in off} for i, it in enumerate(items)],
            "total": sum(it["size"] for i, it in enumerate(items) if i not in off),
            "expires_days": d.params["days"], "max_views": d.params["max_views"],
            "password": "typed" if d.params.get("pw_typed") else ("generated" if pw else "none")}


def set_selection(d, include: Any) -> None:
    n = len(d.params["items"])
    if (not isinstance(include, list) or not include or len(include) > n
            or any(not isinstance(i, int) or isinstance(i, bool) or not 0 <= i < n for i in include)):
        raise ApiError(422, "share.selection", "choose at least one of the staged files")
    d.params["off"] = sorted(set(range(n)) - set(include))


# ── the typed password (the secret card's Save) ─────────────────────────────

def set_password(person: str, draft_id: str, values: Any) -> str:
    """Put the typed password into the draft. Returns "stored", or "failed" when the draft is gone. A bad shape is a
    generic 422 that never says what was wrong (the body may hold the password)."""
    if not isinstance(values, dict) or not isinstance(values.get("password"), str):
        raise ApiError(422, "secret_card.values", "nothing to save")
    pw = values["password"].strip()
    lo = ERI_PW_MIN if share_links.provider() == "eri" else PW_MIN
    if not lo <= len(pw) <= PW_MAX or re.search(r"[\x00-\x1f\x7f]", pw):
        raise ApiError(422, "secret_card.values", "invalid field")
    d = draft_of(person, draft_id)
    if d is None:
        return "failed"
    d.params["password"] = pw
    d.params["pw_typed"] = True
    return "stored"


# ── the one-shot reveal of the finished link ────────────────────────────────

_REVEALS: Dict[str, Dict[str, Any]] = {}
REVEAL_TTL_S = 1800.0


def reset() -> None:
    _REVEALS.clear()
    _CACHE.clear()


def put_reveal(card_id: str, person: str, link: str, password: str, files: List[str], days: int) -> None:
    now = time.time()
    for k in [k for k, v in _REVEALS.items() if v["until"] < now]:
        _REVEALS.pop(k, None)
    _REVEALS[card_id] = {"person": person, "link": link, "password": password, "files": list(files), "days": days,
                         "until": now + REVEAL_TTL_S}


def _take_reveal(card_id: str, person: str) -> Optional[Dict[str, Any]]:
    v = _REVEALS.get(card_id)
    if v is None or v["person"] != person or v["until"] < time.time():
        _REVEALS.pop(card_id, None)
        return None
    _REVEALS.pop(card_id, None)             # once: a second view (a reload) no longer shows the password
    return v


def card_view(r, person: str, outcome: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """What the client draws for a share card row. NEVER the nonce; the reveal is handed out once."""
    base = {"id": r["id"], "kind": r["kind"], "connector": "share", "label": "Share link", "docs": "", "unlocks": "",
            "scope": "person", "state": r["state"], "tries": r["tries"], "max_tries": 1, "outcome": outcome,
            "expires_in_s": max(0, int(r["expires"] - time.time())) if r["state"] == "open" else 0}
    if r["kind"] == "share_password":
        base["fields"] = [{"key": "password", "label": "Password", "type": "secret", "required": True, "secret": True,
                           "placeholder": "", "help": f"{ERI_PW_MIN if share_links.provider() == 'eri' else PW_MIN} to {PW_MAX} characters. ERI never sees it."}]
        return base
    base["fields"] = []
    base["reveal"] = _take_reveal(r["id"], person)
    return base


def note_line(r, outcome: Dict[str, Any]) -> Optional[str]:
    """The server-built note the model reads next. Constant sentences: no value, no link."""
    if r["kind"] == "share_result":
        return None
    did = (__import__("json").loads(r["prefill"] or "{}")).get("draft", "")
    if r["state"] == "done" and outcome.get("status") == "stored":
        return (f"[share] The person typed the link password on the card (you cannot see it). Now call share_stage with "
                f"confirm_id=\"{did}\" to show the approval card again; do not ask for or repeat any password.")
    if r["state"] == "cancelled":
        return "[share] The person cancelled the password card: ask whether to create the link without a password."
    if r["state"] == "expired":
        return "[share] The password card expired before it was saved: ask again."
    if r["state"] == "failed":
        return "[share] The password could not be attached (the preview expired). Stage the files again."
    return None


# ── previews ────────────────────────────────────────────────────────────────

_CACHE: Dict[Tuple[str, int, str, str], Tuple[float, bytes, str]] = {}


def _cache_get(key):
    v = _CACHE.get(key)
    if v is None or time.time() - v[0] > _CACHE_TTL_S:
        _CACHE.pop(key, None)
        return None
    return v[1], v[2]


def _cache_put(key, data: bytes, media: str) -> None:
    now = time.time()
    for k in [k for k, v in _CACHE.items() if now - v[0] > _CACHE_TTL_S]:
        _CACHE.pop(k, None)
    while len(_CACHE) >= _CACHE_MAX:
        _CACHE.pop(next(iter(_CACHE)), None)
    _CACHE[key] = (now, data, media)


def _reencode(data: bytes, px: int) -> Optional[Tuple[bytes, str]]:
    """A raster image as a bounded JPEG (PNG when it has transparency). None when Pillow cannot read it."""
    if Image is None:
        return None
    try:
        with Image.open(io.BytesIO(data)) as im:
            w, h = im.size
            if w * h > af.MAX_THUMB_PIXELS:
                return None
            im.seek(0)
            im = ImageOps.exif_transpose(im) or im
            im.thumbnail((px, px))
            out = io.BytesIO()
            if "A" in im.getbands() or im.mode == "P":
                im.convert("RGBA").save(out, "PNG", optimize=True)
                return out.getvalue(), "image/png"
            im.convert("RGB").save(out, "JPEG", quality=82)
            return out.getvalue(), "image/jpeg"
    except Exception:  # noqa: BLE001 — undecodable (HEIC without pillow_heif, a bomb, a broken file)
        return None


async def _remote_preview(d, it: Dict[str, Any], px: int) -> Optional[Tuple[bytes, str]]:
    """The source's own renderer, for what Pillow cannot decode (HEIC, a PDF's first page): Nextcloud's preview API,
    Paperless' thumbnail. None when it has none."""
    try:
        if it["src"] == "nextcloud":
            conf = await docstores.files_conf(d.user_id)
            if conf is None or not conf.caps.preview:      # only Nextcloud renders previews; the others fall back to an icon
                return None
            body, _mime = await conf.store.preview(it["ref"], px, px)
            return _reencode(body, px) if body and len(body) <= share_links.max_file_bytes() else None
        elif it["src"] == "paperless":
            conf = await docstores.paperless_conf()
            if conf is None or not str(it["ref"]).isdigit():
                return None
            r = await docstores._pl(conf, "GET", f"/api/documents/{it['ref']}/thumb/", timeout=30.0)
        else:
            return None
    except docstores.StoreError:
        return None
    if r.status_code != 200 or not r.content or len(r.content) > share_links.max_file_bytes():
        return None
    return _reencode(r.content, px)


async def _original(d, it: Dict[str, Any]) -> Optional[bytes]:
    from . import brain, doc_files, project_folders
    cap = share_links.max_file_bytes()
    if it["src"] == "eri":                          # a file of ERI Files: the Files server holds it, the card shows an icon
        return None
    try:
        if it["src"] == "attachment":
            a = attachments.find(orchestrator.SESSIONS.get(d.session_id), it["ref"])
            return a.data if a is not None else None
        if it["src"] == "upload":                   # a file the person picked on their device (the mail card's own folder)
            from . import mail_attachments
            return mail_attachments.upload_bytes(d.id, it["ref"])
        if it["src"] == "artifact":                 # a document ERI made (the mail card's attachments, SPEC §865)
            from . import mail_attachments
            return await mail_attachments.artifact_bytes(d.user_id, it["ref"])
        if it["src"] == "nextcloud":
            conf = await docstores.files_conf(d.user_id)
            if conf is None:
                return None
            return (await project_folders.download(conf, it["ref"], cap))[1]
        doc = await brain.document(f"paperless:{it['ref']}", d.user_id)         # the Brain's access check, again
        pconf = await docstores.paperless_conf()
        if not isinstance(doc, dict) or str(doc.get("source") or "").lower() != "paperless" or pconf is None:
            return None
        return await doc_files._get(f"{pconf.url}/api/documents/{it['ref']}/download/", cap=cap,
                                    params={"original": "true"}, headers={"Authorization": f"Token {pconf.token}"})
    except (docstores.StoreError, ApiError):
        return None


async def render(d, index: int, variant: str) -> Tuple[bytes, str]:
    """(bytes, media type) of one staged file's thumbnail or full preview, or 404 `share.no_preview`."""
    items = d.params["items"]
    if variant not in ("thumb", "preview", "page") or not 0 <= index < len(items):
        raise ApiError(404, "not_found", "not found")
    it = items[index]
    key = (d.id, index, variant, it["name"])
    hit = _cache_get(key)
    if hit:
        return hit
    # `page` (the apps): always a raster (an image, or the source's first page of a PDF), never the PDF itself
    px = THUMB_PX if variant == "thumb" else PREVIEW_PX
    got: Optional[Tuple[bytes, str]] = None
    # a PDF's first page comes from the source's renderer (no rasterizer here): its bytes are fetched only for the full view
    data = (await _original(d, it) if it["src"] in ("attachment", "artifact") or variant in ("preview", "page")
            or kind_of(it["name"]) != "pdf" else None)
    if data is not None:
        mime = af.sniff(data, it["name"])
        if mime == "application/pdf":
            got = (data, "application/pdf") if variant == "preview" else None
        elif mime.startswith("image/") and mime != "image/svg+xml":
            got = _reencode(data, px)
    if got is None:
        got = await _remote_preview(d, it, px)
    if got is None:
        raise ApiError(404, "share.no_preview", "no preview for this file")
    _cache_put(key, *got)
    return got


# ── routes (cookie or bearer; the draft is the capability) ──────────────────

def _person(p: Principal) -> str:
    uid = (p.user_id or "").strip().lower()
    if (not share_links.available() or uid not in authz.owners("SHARE_OWNERS")
            or str(getattr(p, "token_name", "")).startswith("channel:")):
        raise ApiError(404, "not_found", "not found")
    return uid


def _need(p: Principal, did: str):
    uid = _person(p)
    d = draft_of(uid, did) if _ID.match(did or "") else None
    if d is None:
        raise ApiError(404, "not_found", "not found")
    return uid, d


@router.get("/drafts/{did}")
async def get_draft(did: str, p: Principal = Depends(require_principal)):
    return draft_view(_need(p, did)[1])


@router.post("/drafts/{did}/select")
async def select(did: str, request: Request, p: Principal = Depends(require_principal)):
    _uid, d = _need(p, did)
    try:
        body = await request.json()
    except ValueError:
        raise ApiError(422, "share.selection", "expected a JSON object")
    set_selection(d, body.get("include") if isinstance(body, dict) else None)
    return draft_view(d)


def preview_response(data: bytes, media: str) -> Response:
    """The headers every file preview carries (share draft and mail card alike): inline, never sniffed, sandboxed."""
    return Response(content=data, media_type=media, headers={
        "Cache-Control": "private, max-age=300", "X-Content-Type-Options": "nosniff",
        "Content-Disposition": "inline; filename=\"preview\"",
        "Content-Security-Policy": "default-src 'none'; object-src 'self'; frame-ancestors 'self'",
        "Cross-Origin-Resource-Policy": "same-origin"})


@router.get("/drafts/{did}/files/{index}/{variant}")
async def file_preview(did: str, index: int, variant: str, p: Principal = Depends(require_principal)):
    uid, d = _need(p, did)
    if not af.rate_ok("share:" + uid, 300):
        raise ApiError(429, "share.rate_limited", "too many requests, slow down")
    return preview_response(*await render(d, index, variant))
