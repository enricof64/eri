# SPDX-License-Identifier: MPL-2.0
"""Notes (SPEC §24): the user's Nextcloud Notes, for the ERI Note app.

A thin proxy of the Nextcloud Notes API v1
(`<nextcloud>/index.php/apps/notes/api/v1/notes`) through the user's own
Nextcloud connector (`docstores.nextcloud_conf`, the registry of eri-brain-api).
The app never sees Nextcloud credentials: one host, one `sbmcp_` token.

Owner-scoped. A note always belongs to the token's principal user, and only a
user with HIS OWN Nextcloud account has notes here. A shared account (e.g.
`family`) only reaches Nextcloud through `NEXTCLOUD_FALLBACK_ROOTS`, a folder
inside the primary user's account — the Notes API cannot be confined to a
folder, so it would expose the primary user's notes: refused
(`configured: false`, reason `shared_account`).

Sync contract (what the app relies on):
- `GET /v1/notes?prune_before=<last_modified of the last pull>` with
  `If-None-Match: <etag of the last list>` → 304, or every note: full when it
  changed after `prune_before`, `{"id"}` only otherwise. A note that is not in
  the list was deleted on the server.
- `PUT /v1/notes/{id}` with `If-Match: "<note etag>"` → 412 `notes.conflict`
  with the server's current note in `note` when someone changed it meanwhile.

The trash (SPEC §74.5): a deleted note goes to Nextcloud's own trash bin (the
`files_trashbin` app — the Notes API deletes the file, Nextcloud keeps it).
`/v1/notes/trash` lists, restores and deletes for good the trashed files that
were notes (in the Notes folder), through the same connector over WebDAV. The
notes are not copied into a trash of ours: Nextcloud's IS the trash.
"""
from __future__ import annotations

import logging
import re
import time
import uuid
from email.utils import parsedate_to_datetime
from urllib.parse import quote, unquote, urlsplit
from xml.etree import ElementTree as ET
from typing import Any, Dict, List, Optional

import httpx
from fastapi import APIRouter, Depends, File, Form, Header, Query, Request, UploadFile
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field

from . import assistant_identity, docstores, http, llm, notes_backend, notes_files, notes_internal, notes_providers, notes_push, trash, untrusted
from .auth import Principal, require_principal
from .docstores import NextcloudConf
from .errors import ApiError, body
from .lang import default_lang

log = logging.getLogger("brain-assist.notes")

router = APIRouter(prefix="/v1/notes")

API = "/index.php/apps/notes/api/v1"
FIELDS = ("id", "etag", "readonly", "title", "category", "content", "favorite", "modified")
CONTENT_MAX = 1_000_000          # characters of one note
TITLE_MAX = 200
CATEGORY_MAX = 300
AUDIO_MAX_BYTES = 25 * 1024 * 1024
TIMEOUT_S = 20.0


# ── configuration ───────────────────────────────────────────────────────────

async def conf_for(p: Principal) -> tuple[Optional[NextcloudConf], Optional[str]]:
    """(connector, None) or (None, why): `not_linked` | `shared_account`."""
    conf = await docstores.nextcloud_conf(p.user_id)
    if conf is None:
        return None, "not_linked"
    if conf.root:
        # a fallback root inside someone else's account: Notes would leak it
        return None, "shared_account"
    return conf, None


async def _require(p: Principal, write: bool = False) -> Optional[NextcloudConf]:
    """The person's Nextcloud connector, or None when their notes are in ERI's own
    store (`notes_backend`, SPEC §243: written on first use, never re-derived).
    Raises 503 when they have no notes at all (a shared account) or the lookup failed."""
    b = await notes_backend.resolve(p)
    if b.kind == "nextcloud":
        return b.conf
    if b.kind == "files":
        notes_files.bind(p)                     # `notes_internal.call` is answered by the Files provider for the rest of this request
        return None
    if b.kind == "internal":
        if write and b.read_only:
            raise ApiError(403, "notes.read_only", "you can read this space's notes, not change them")
        return None
    raise notes_backend.unavailable(b)


# ── Nextcloud Notes client ──────────────────────────────────────────────────

async def _nc(conf: NextcloudConf, method: str, path: str, **kw) -> httpx.Response:
    headers = {"Accept": "application/json", "OCS-APIRequest": "true", **kw.pop("headers", {})}
    try:
        return await http.client().request(method, f"{conf.url}{API}{path}",
                                           auth=httpx.BasicAuth(conf.user, conf.password),
                                           headers=headers, timeout=TIMEOUT_S, **kw)
    except httpx.TimeoutException:
        raise ApiError(504, "notes.timeout", "Nextcloud did not answer in time")
    except httpx.HTTPError as e:
        raise ApiError(502, "notes.provider_error", f"Nextcloud unreachable ({type(e).__name__})")


def _provider_error(r: httpx.Response) -> ApiError:
    if r.status_code in (401, 403):
        return ApiError(502, "notes.provider_error", "Nextcloud refused the connector's credentials")
    if r.status_code == 404:
        return ApiError(503, "notes.unavailable", "the Notes app is not enabled on this Nextcloud")
    return ApiError(502, "notes.provider_error", f"Nextcloud Notes answered HTTP {r.status_code}")


def _json(r: httpx.Response) -> Any:
    try:
        return r.json()
    except ValueError:
        raise ApiError(502, "notes.provider_error", "unreadable answer from Nextcloud Notes")


def public(n: Dict[str, Any]) -> Dict[str, Any]:
    """Only the fields of the contract (a pruned entry keeps just `id`)."""
    return {k: n[k] for k in FIELDS if k in n}


def _quoted(etag: str) -> str:
    e = etag.strip()
    if e.startswith("W/"):
        return e
    return e if (len(e) >= 2 and e[0] == e[-1] == '"') else f'"{e}"'


def _note_id(note_id: str) -> int:
    if not note_id.isdigit() or len(note_id) > 18:
        raise ApiError(404, "notes.not_found", "note not found")
    return int(note_id)


def _clean(payload: Dict[str, Any], *, create: bool) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    if "content" in payload or create:
        c = payload.get("content", "")
        if not isinstance(c, str) or len(c) > CONTENT_MAX:
            raise ApiError(422, "notes.invalid", "content must be a string up to 1,000,000 characters")
        out["content"] = c
    if "title" in payload and payload["title"] is not None:
        t = payload["title"]
        if not isinstance(t, str):
            raise ApiError(422, "notes.invalid", "title must be a string")
        # a title is a file name on Nextcloud: one line, no path separators
        t = " ".join(t.replace("/", "-").replace("\\", "-").split())[:TITLE_MAX]
        out["title"] = t
    if "category" in payload and payload["category"] is not None:
        c = payload["category"]
        if not isinstance(c, str) or len(c) > CATEGORY_MAX or any(
                s in (".", "..") for s in c.split("/")) or any(ord(ch) < 32 for ch in c):
            raise ApiError(422, "notes.invalid", "invalid category")
        out["category"] = "/".join(s.strip() for s in c.split("/") if s.strip())
    if "favorite" in payload and payload["favorite"] is not None:
        if not isinstance(payload["favorite"], bool):
            raise ApiError(422, "notes.invalid", "favorite must be a boolean")
        out["favorite"] = payload["favorite"]
    if "modified" in payload and payload["modified"] is not None:
        m = payload["modified"]
        if not isinstance(m, int) or isinstance(m, bool) or m < 0:
            raise ApiError(422, "notes.invalid", "modified must be a Unix timestamp (seconds)")
        out["modified"] = m
    return out


async def _body(request: Request) -> Dict[str, Any]:
    raw = await request.body()
    if len(raw) > CONTENT_MAX * 4 + 4096:
        raise ApiError(413, "notes.too_large", "note too large")
    try:
        import json
        d = json.loads(raw or b"{}")
    except ValueError:
        raise ApiError(422, "notes.invalid", "body must be JSON")
    if not isinstance(d, dict):
        raise ApiError(422, "notes.invalid", "body must be a JSON object")
    return d


# ── routes ──────────────────────────────────────────────────────────────────

@router.get("/status")
async def status(p: Principal = Depends(notes_backend.require_notes_principal)):
    """Whether this profile has notes, and in which store (`backend`: nextcloud |
    internal), without touching Nextcloud Notes. `migration_available`: on the
    internal store with a Nextcloud connector now linked (SPEC §243)."""
    b = await notes_backend.resolve(p)
    return {"configured": b.kind is not None, "reason": b.reason, "user_id": p.user_id,
            "backend": b.kind, "migration_available": b.migration_available,
            # SPEC §989, additive: which provider, what it can do (the apps hide what it cannot), what else exists,
            # what the person asked for in Settings and where the migration would take them
            **notes_providers.describe(b.kind), "desired": b.desired, "migration_to": b.migration_to,
            "space": b.space, "read_only": b.read_only}


@router.get("")
async def list_notes(prune_before: Optional[int] = Query(None, ge=0, alias="prune_before"),
                     category: Optional[str] = Query(None, max_length=CATEGORY_MAX),
                     exclude: Optional[str] = Query(None, max_length=100),
                     if_none_match: Optional[str] = Header(None),
                     p: Principal = Depends(notes_backend.require_notes_principal)):
    """Every note (incremental with `prune_before` + `If-None-Match`).

    `{notes, last_modified, etag}`; the same `ETag` and `X-Notes-LastModified`
    as response headers; 304 when nothing changed."""
    conf = await _require(p)
    if conf is None:
        keep = ",".join(f.strip() for f in (exclude or "").split(",")
                        if f.strip() in FIELDS and f.strip() != "id")
        return await notes_internal.list_notes(p.user_id, prune_before, category, keep, if_none_match)
    params: Dict[str, Any] = {}
    if prune_before:
        params["pruneBefore"] = prune_before
    if category is not None:
        params["category"] = category
    if exclude:
        keep = [f.strip() for f in exclude.split(",") if f.strip() in FIELDS and f.strip() != "id"]
        if keep:
            params["exclude"] = ",".join(keep)
    headers = {"If-None-Match": if_none_match} if if_none_match else {}
    r = await _nc(conf, "GET", "/notes", params=params, headers=headers)
    if r.status_code == 304:
        out = Response(status_code=304)
        if r.headers.get("etag"):
            out.headers["ETag"] = r.headers["etag"]
        return out
    if r.status_code != 200:
        raise _provider_error(r)
    data = _json(r)
    if not isinstance(data, list):
        raise ApiError(502, "notes.provider_error", "unexpected answer from Nextcloud Notes")
    lm = last_modified(r.headers)
    etag = r.headers.get("etag")
    res = JSONResponse({"notes": [public(n) for n in data if isinstance(n, dict) and "id" in n],
                        "last_modified": lm, "etag": etag})
    if etag:
        res.headers["ETag"] = etag
    if lm is not None:
        res.headers["X-Notes-LastModified"] = str(lm)
    return res


def last_modified(headers: httpx.Headers) -> Optional[int]:
    """The list's last change, epoch seconds: `X-Notes-LastModified` (older Notes
    versions) or the standard `Last-Modified` (what current versions send,
    verified 2026-10-08). The next pull passes it back as `pruneBefore`."""
    raw = (headers.get("x-notes-lastmodified") or "").strip()
    if raw.isdigit():
        return int(raw)
    http_date = headers.get("last-modified")
    if http_date:
        try:
            return int(parsedate_to_datetime(http_date).timestamp())
        except (TypeError, ValueError, IndexError, OverflowError):
            return None
    return None


@router.get("/categories")
async def categories(p: Principal = Depends(notes_backend.require_notes_principal)):
    """`{categories: [{name, count}]}` — the folders in use (Notes has no
    endpoint of its own: derived from the list without contents)."""
    conf = await _require(p)
    if conf is None:
        return await notes_internal.categories(p.user_id)
    r = await _nc(conf, "GET", "/notes", params={"exclude": "content,etag,title,readonly"})
    if r.status_code != 200:
        raise _provider_error(r)
    counts: Dict[str, int] = {}
    for n in _json(r) or []:
        if isinstance(n, dict):
            c = str(n.get("category") or "")
            counts[c] = counts.get(c, 0) + 1
    return {"categories": [{"name": k, "count": v}
                           for k, v in sorted(counts.items(), key=lambda kv: (kv[0].casefold(), kv[0]))]}


# ── the trash: Nextcloud's own trash bin, notes only (SPEC §74.5) ──────────

_NS = {"d": "DAV:", "nc": "http://nextcloud.org/ns", "oc": "http://owncloud.org/ns"}
_TRASH_PROPFIND = (b'<?xml version="1.0"?><d:propfind xmlns:d="DAV:" xmlns:nc="http://nextcloud.org/ns" '
                   b'xmlns:oc="http://owncloud.org/ns"><d:prop><d:resourcetype/><d:getcontentlength/>'
                   b'<nc:trashbin-filename/><nc:trashbin-original-location/><nc:trashbin-deletion-time/>'
                   b'</d:prop></d:propfind>')
# a trash bin entry is `<name>.d<deletion time>`; nothing that could walk a path
_TRASH_ITEM = re.compile(r"[^/\\\x00-\x1f]{1,250}\.d[0-9]{1,12}")
TRASH_MAX_ITEMS = 2000


def _trash_url(conf: NextcloudConf, *parts: str) -> str:
    return (f"{conf.url}/remote.php/dav/trashbin/{quote(conf.user, safe='')}/"
            + "/".join(quote(x, safe="") for x in parts))


async def _dav(conf: NextcloudConf, method: str, url: str, **kw) -> httpx.Response:
    try:
        return await http.client().request(method, url, auth=httpx.BasicAuth(conf.user, conf.password),
                                           timeout=TIMEOUT_S, **kw)
    except httpx.TimeoutException:
        raise ApiError(504, "notes.timeout", "Nextcloud did not answer in time")
    except httpx.HTTPError as e:
        raise ApiError(502, "notes.provider_error", f"Nextcloud unreachable ({type(e).__name__})")


async def _notes_settings(conf: NextcloudConf) -> tuple[str, str]:
    """(the Notes folder, the note file suffix) from the Notes app settings."""
    s = await _nc(conf, "GET", "/settings")
    notes_path, suffix = "Notes", ".md"
    if s.status_code == 200:
        d = _json(s)
        if isinstance(d, dict):
            if str(d.get("notesPath") or "").strip("/"):
                notes_path = str(d["notesPath"]).strip("/")
            if str(d.get("fileSuffix") or "").startswith("."):
                suffix = str(d["fileSuffix"])
    return notes_path, suffix


def _trash_entries(xml: bytes) -> List[Dict[str, Any]]:
    try:
        root = ET.fromstring(xml)
    except ET.ParseError:
        raise ApiError(502, "notes.provider_error", "unreadable answer from the Nextcloud trash bin")
    out = []
    for resp in root.findall("d:response", _NS):
        href = unquote(urlsplit(resp.findtext("d:href", default="", namespaces=_NS)).path).rstrip("/")
        item = href.rsplit("/", 1)[-1]
        prop = resp.find("d:propstat/d:prop", _NS)
        if prop is None or not _TRASH_ITEM.fullmatch(item):
            continue                                   # the trash folder itself, anything odd
        is_dir = prop.find("d:resourcetype/d:collection", _NS) is not None
        try:
            deleted = int(prop.findtext("nc:trashbin-deletion-time", default="0", namespaces=_NS) or 0)
        except ValueError:
            deleted = 0
        try:
            size = int(prop.findtext("d:getcontentlength", default="0", namespaces=_NS) or 0)
        except ValueError:
            size = 0
        out.append({"item": item, "dir": is_dir, "deleted": deleted, "size": size,
                    "name": prop.findtext("nc:trashbin-filename", default="", namespaces=_NS) or "",
                    "location": (prop.findtext("nc:trashbin-original-location", default="",
                                               namespaces=_NS) or "").strip("/")})
    return out


def _as_note(e: Dict[str, Any], notes_path: str, suffixes: tuple) -> Optional[Dict[str, Any]]:
    """A trash bin entry that was a note: a file under the Notes folder with a
    note suffix, never an attachments folder or anything else of the account."""
    loc = e["location"]
    if e["dir"] or not loc.startswith(notes_path + "/") or not loc.lower().endswith(suffixes):
        return None
    rel = loc[len(notes_path) + 1:]
    segs = rel.split("/")
    if any(x.startswith(".attachments.") or x in ("", ".", "..") for x in segs):
        return None
    name = segs[-1]
    title = name[: name.rfind(".")] if "." in name else name
    deleted = e["deleted"] or None
    return {"id": e["item"], "title": title, "category": "/".join(segs[:-1]),
            "deleted_at": deleted, "purge_after": trash.purge_after(deleted), "size": e["size"]}


async def _trash(conf: NextcloudConf) -> Optional[List[Dict[str, Any]]]:
    """The notes in Nextcloud's trash bin; None when the account has no trash
    bin (the app is disabled: deletes there are permanent)."""
    r = await _dav(conf, "PROPFIND", _trash_url(conf, "trash") + "/", headers={"Depth": "1"},
                   content=_TRASH_PROPFIND)
    if r.status_code in (404, 405, 501):
        return None
    if r.status_code in (401, 403):
        raise ApiError(502, "notes.provider_error", "Nextcloud refused the connector's credentials")
    if r.status_code != 207:
        raise ApiError(502, "notes.provider_error", f"Nextcloud trash bin answered HTTP {r.status_code}")
    notes_path, suffix = await _notes_settings(conf)
    suffixes = tuple({suffix.lower(), ".md", ".txt"})
    out = [n for n in (_as_note(e, notes_path, suffixes) for e in _trash_entries(r.content)) if n]
    out.sort(key=lambda n: (-(n["deleted_at"] or 0), n["id"]))
    return out[:TRASH_MAX_ITEMS]


async def _trashed_note(conf: NextcloudConf, item: str) -> Dict[str, Any]:
    if not _TRASH_ITEM.fullmatch(item or ""):
        raise ApiError(404, "notes.not_found", "not in the trash")
    for n in await _trash(conf) or []:
        if n["id"] == item:
            return n
    raise ApiError(404, "notes.not_found", "not in the trash")


async def _forever(conf: NextcloudConf, item: str) -> bool:
    r = await _dav(conf, "DELETE", _trash_url(conf, "trash", item))
    return r.status_code in (200, 204, 404)


@router.get("/trash")
async def list_trash(p: Principal = Depends(notes_backend.require_notes_principal)):
    """`{available, retention_days, items: [{id, title, category, deleted_at,
    purge_after, size}]}` — the person's deleted notes. Those older than
    TRASH_RETENTION_DAYS are deleted for good on the way (Nextcloud's own
    expiry, `trashbin_retention_obligation`, does it for everyone else)."""
    conf = await _require(p)
    if conf is None:
        return await notes_internal.list_trash(p.user_id)
    items = await _trash(conf)
    if items is None:
        return {"available": False, "retention_days": trash.retention_days(), "items": []}
    now, keep = time.time(), []
    for n in items:
        if n["purge_after"] is not None and n["purge_after"] < now:
            try:
                if await _forever(conf, n["id"]):
                    continue
            except ApiError:
                pass
        keep.append(n)
    return {"available": True, "retention_days": trash.retention_days(), "items": keep}


@router.post("/trash/{item}/restore")
async def restore_note(item: str, p: Principal = Depends(notes_backend.require_notes_principal)):
    """Back where it was (Nextcloud renames it if that name is taken now); the
    app sees it at its next pull."""
    conf = await _require(p, write=True)
    if conf is None:
        return await notes_internal.restore(p.user_id, item)
    n = await _trashed_note(conf, item)
    r = await _dav(conf, "MOVE", _trash_url(conf, "trash", n["id"]),
                   headers={"Destination": _trash_url(conf, "restore", n["id"]), "Overwrite": "F"})
    if r.status_code not in (200, 201, 204):
        raise ApiError(502, "notes.provider_error", f"Nextcloud did not restore it (HTTP {r.status_code})")
    return {"restored": n["id"], "title": n["title"], "category": n["category"]}


@router.delete("/trash/{item}")
async def purge_note(item: str, p: Principal = Depends(notes_backend.require_notes_principal)):
    conf = await _require(p, write=True)
    if conf is None:
        return await notes_internal.purge(p.user_id, item)
    n = await _trashed_note(conf, item)
    if not await _forever(conf, n["id"]):
        raise ApiError(502, "notes.provider_error", "Nextcloud did not delete it")
    return {"purged": n["id"]}


@router.delete("/trash")
async def empty_trash(p: Principal = Depends(notes_backend.require_notes_principal)):
    """«Svuota cestino» of the NOTES only: the rest of the account's trash bin
    (files deleted in Nextcloud) is never touched."""
    conf = await _require(p, write=True)
    if conf is None:
        return await notes_internal.empty_trash(p.user_id)
    n = 0
    for x in await _trash(conf) or []:
        if await _forever(conf, x["id"]):
            n += 1
    return {"purged": n}


@router.get("/{note_id}")
async def get_note(note_id: str, p: Principal = Depends(notes_backend.require_notes_principal)):
    conf = await _require(p)
    nid = _note_id(note_id)
    if conf is None:
        return await notes_internal.get_note(p.user_id, str(nid))
    r = await _nc(conf, "GET", f"/notes/{nid}")
    if r.status_code == 404:
        raise ApiError(404, "notes.not_found", "note not found")
    if r.status_code != 200:
        raise _provider_error(r)
    n = public(_json(r))
    res = JSONResponse(n)
    if n.get("etag"):
        res.headers["ETag"] = _quoted(n["etag"])
    return res


def _changed(p: Principal, request: Request) -> None:
    """SPEC §188.2: the person's other ERI Note phones sync now (data-only push)."""
    try:
        notes_push.changed(p.user_id, request.headers.get("X-Push-Device"))
    except Exception:  # noqa: BLE001 - a refresh never fails the edit
        log.exception("notes: refresh not scheduled")


@router.post("", status_code=201)
async def create_note(request: Request, p: Principal = Depends(notes_backend.require_notes_principal)):
    conf = await _require(p, write=True)
    payload = _clean(await _body(request), create=True)
    if conf is None:
        res = await notes_internal.create_note(p.user_id, payload)
        if res.status_code == 201:
            _changed(p, request)
        return res
    r = await _nc(conf, "POST", "/notes", json=payload)
    if r.status_code not in (200, 201):
        if r.status_code == 404:
            raise ApiError(503, "notes.unavailable", "the Notes app is not enabled on this Nextcloud")
        raise _provider_error(r)
    n = public(_json(r))
    _changed(p, request)
    res = JSONResponse(n, status_code=201)
    if n.get("etag"):
        res.headers["ETag"] = _quoted(n["etag"])
    return res


@router.put("/{note_id}")
async def update_note(note_id: str, request: Request, if_match: Optional[str] = Header(None),
                      p: Principal = Depends(notes_backend.require_notes_principal)):
    """Update with optimistic locking: `If-Match` (header) or `etag` (body).
    Someone changed the note meanwhile → 412 `notes.conflict` + `note` (the
    server's current version): the client keeps both, never loses text."""
    conf = await _require(p, write=True)
    nid = _note_id(note_id)
    raw = await _body(request)
    payload = _clean(raw, create=False)
    etag = (if_match or "").strip() or str(raw.get("etag") or "").strip()
    if conf is None:
        res = await notes_internal.update_note(p.user_id, str(nid), payload, etag)
        if res.status_code == 200:
            _changed(p, request)
        return res
    headers = {"If-Match": _quoted(etag)} if etag else {}
    r = await _nc(conf, "PUT", f"/notes/{nid}", json=payload, headers=headers)
    if r.status_code == 412:
        current: Optional[Dict[str, Any]] = None
        try:
            d = r.json()
            if isinstance(d, dict) and "id" in d and "content" in d:
                current = public(d)
        except ValueError:
            pass
        if current is None:
            g = await _nc(conf, "GET", f"/notes/{nid}")
            if g.status_code == 200:
                current = public(_json(g))
        return JSONResponse({**body("notes.conflict", "the note changed on the server meanwhile"),
                             "note": current}, status_code=412)
    if r.status_code == 404:
        raise ApiError(404, "notes.not_found", "note not found")
    if r.status_code == 403:
        raise ApiError(403, "notes.read_only", "this note is read-only")
    if r.status_code != 200:
        raise _provider_error(r)
    n = public(_json(r))
    _changed(p, request)
    res = JSONResponse(n)
    if n.get("etag"):
        res.headers["ETag"] = _quoted(n["etag"])
    return res


@router.delete("/{note_id}", status_code=204)
async def delete_note(note_id: str, request: Request, p: Principal = Depends(notes_backend.require_notes_principal)):
    conf = await _require(p, write=True)
    nid = _note_id(note_id)
    if conf is None:
        res = await notes_internal.delete_note(p.user_id, str(nid))
        if res.status_code == 204:
            _changed(p, request)
        return res
    r = await _nc(conf, "DELETE", f"/notes/{nid}")
    if r.status_code == 404:
        raise ApiError(404, "notes.not_found", "note not found")
    if r.status_code == 403:
        raise ApiError(403, "notes.read_only", "this note is read-only")
    if r.status_code not in (200, 204):
        raise _provider_error(r)
    _changed(p, request)
    return Response(status_code=204)


@router.post("/transcribe")
async def transcribe(audio: UploadFile = File(...), lang: Optional[str] = Form(None),
                     p: Principal = Depends(notes_backend.require_notes_principal)):
    """Dictation into a note: the server's STT, nothing stored. `{text}`."""
    raw = await audio.read(AUDIO_MAX_BYTES + 1)
    if not raw:
        raise ApiError(422, "audio.empty", "empty audio")
    if len(raw) > AUDIO_MAX_BYTES:
        raise ApiError(413, "audio.too_large", "audio over 25 MB")
    lg = (lang or "").strip().lower()[:5] or None
    if lg and not lg.replace("-", "").isalpha():
        lg = None
    text = await llm.transcribe(raw, audio.filename or "dictation.m4a", lang=lg,
                                mime=audio.content_type or "audio/mp4")
    return {"text": text}


# ── ERI on a note (SPEC §24.5) ──────────────────────────────────────────────
#
# «Chiedi a ERI» in the editor: ONE model call, no tools, nothing stored. The
# phone sends the note it shows (also a note not synced yet), so this does not
# touch Nextcloud. The note is the user's own text but it may contain pasted
# mail or web pages: it reaches the model as data (`untrusted.wrap_untrusted`).
# What ERI then does with it goes through the existing per-user APIs:
# «Crea task» → `POST /v1/app/tasks`, «Salva in memoria» → `POST /v1/app/memories`.

ERI_INPUT_MAX = 20_000         # characters of the note sent to the model
ERI_TASKS_MAX = 10
ERI_TASK_CHARS = 200

_ERI_LANG = {"it": "Italian", "en": "English", "fr": "French", "de": "German", "es": "Spanish"}

_ERI_ASK = {
    "brief": ("In two sentences at most: what the note is about and what useful things it contains. "
              "No lists, no preamble."),
    "summary": ("Summarize the note in 3-6 short points, one per line, each starting with «- ». "
                "Keep important names, dates and numbers. No preamble."),
    "tasks": ("List the things to do that the note contains or implies, one per line, each "
              f"starting with «- », at most {ERI_TASKS_MAX}. Each item is a short task title "
              "starting with a verb. If there are none, answer only «-». No preamble."),
}


class EriIn(BaseModel):
    action: str = Field(pattern="^(brief|summary|tasks)$")
    title: str = Field("", max_length=TITLE_MAX * 2)
    content: str = Field("", max_length=CONTENT_MAX)
    lang: Optional[str] = Field(None, max_length=8)


def _eri_model() -> str:
    import os
    from .config import settings
    return (os.getenv("NOTES_ERI_MODEL") or "").strip() or settings().model_default


def _eri_messages(req: EriIn, person: Optional[str] = None) -> List[dict]:
    lang = _ERI_LANG.get((req.lang or default_lang()).strip().lower()[:2], "Italian")
    body = req.content.strip()
    cut = len(body) > ERI_INPUT_MAX
    if cut:
        body = body[:ERI_INPUT_MAX] + "\n[…]"
    note = (f"Title: {req.title.strip() or '(untitled)'}\n\n{body or '(empty note)'}")
    system = (f"You are {assistant_identity.name_for(person)}, the user's personal assistant, inside the notes app. "
              f"Reply in {lang}, simply and directly. " + untrusted.PROMPT_RULE)
    user = (untrusted.wrap_untrusted("the user's note", note) + "\n\n" + _ERI_ASK[req.action]
            + (" The note is long: you only have its beginning." if cut else ""))
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


_BULLET = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s*(?:\[[ xX]\]\s*)?")


def eri_tasks(text: str) -> List[str]:
    """The model's «- task» lines → clean task titles (deduplicated, capped)."""
    out: List[str] = []
    seen = set()
    for line in (text or "").splitlines():
        if not _BULLET.match(line):
            continue
        t = _BULLET.sub("", line).strip().strip("*_`").strip()
        if not t or t == "-":
            continue
        t = " ".join(t.split())[:ERI_TASK_CHARS]
        k = t.casefold()
        if k in seen:
            continue
        seen.add(k)
        out.append(t)
        if len(out) >= ERI_TASKS_MAX:
            break
    return out


@router.post("/eri")
async def eri(req: EriIn, p: Principal = Depends(notes_backend.require_notes_principal)):
    """`{action: brief|summary|tasks, title, content, lang?}` → `{text}`
    (brief, summary) or `{tasks: [title…]}` (tasks). Per user (Bearer), no
    Nextcloud needed, nothing stored: the app then uses the tasks / memories
    APIs to act on the answer."""
    if not (req.title.strip() or req.content.strip()):
        raise ApiError(422, "notes.eri_empty", "the note is empty")
    r = await llm.chat(_eri_messages(req, p.user_id), None, _eri_model(),
                       max_tokens=600 if req.action != "brief" else 300)
    text = str((r.get("message") or {}).get("content") or "").strip()
    log.info("notes.eri user=%s action=%s chars=%d ms=%s", p.user_id, req.action,
             len(req.content), r.get("ms"))
    if req.action == "tasks":
        return {"tasks": eri_tasks(text)}
    if not text:
        raise ApiError(502, "notes.eri_empty_answer", "the model gave no answer")
    return {"text": text}


# ── images in a note (SPEC §24.6) ───────────────────────────────────────────
#
# Stored the way Nextcloud Notes stores them: `.attachments.<note id>/<name>`
# next to the note's file (`<notesPath>/<category>/`), referenced from the
# Markdown with that relative path, so the Notes web app shows them too.

IMAGE_MAX_BYTES = 10 * 1024 * 1024
IMAGE_TYPES = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp", "image/gif": "gif",
               "image/heic": "heic"}
_ATTACH = re.compile(r"^\.attachments\.(\d+)/([^/\\\x00-\x1f]{1,200})$")


async def _note_dir(conf: NextcloudConf, nid: int) -> str:
    """The folder of note `nid` in the user's files (Notes settings + category)."""
    r = await _nc(conf, "GET", f"/notes/{nid}", params={"exclude": "content"})
    if r.status_code == 404:
        raise ApiError(404, "notes.not_found", "note not found")
    if r.status_code != 200:
        raise _provider_error(r)
    category = str(_json(r).get("category") or "")
    s = await _nc(conf, "GET", "/settings")
    notes_path = "Notes"
    if s.status_code == 200:
        d = _json(s)
        if isinstance(d, dict) and str(d.get("notesPath") or "").strip("/"):
            notes_path = str(d["notesPath"]).strip("/")
    segs = [x for x in (notes_path + "/" + category).split("/") if x.strip()]
    if any(x in (".", "..") for x in segs):
        raise ApiError(502, "notes.provider_error", "unexpected notes folder")
    return "/".join(segs)


def _store_error(e: Exception) -> ApiError:
    return ApiError(502, "notes.provider_error", str(e)[:200])


@router.post("/{note_id}/attachments", status_code=201)
async def add_image(note_id: str, file: UploadFile = File(...),
                    p: Principal = Depends(notes_backend.require_notes_principal)):
    """An image into note `note_id` → `{path, markdown}`; the app puts
    `markdown` in the note. Only images, ≤ 10 MB, never overwrites."""
    conf = await _require(p, write=True)
    nid = _note_id(note_id)
    mime = (file.content_type or "").split(";")[0].strip().lower()
    ext = IMAGE_TYPES.get(mime)
    if ext is None:
        raise ApiError(415, "notes.image_type", "only JPEG, PNG, WebP, GIF or HEIC images")
    raw = await file.read(IMAGE_MAX_BYTES + 1)
    if not raw:
        raise ApiError(422, "notes.image_empty", "empty image")
    if len(raw) > IMAGE_MAX_BYTES:
        raise ApiError(413, "notes.image_too_large", "image over 10 MB")
    if conf is None:
        return await notes_internal.add_image(p.user_id, str(nid), raw, mime)
    folder = await _note_dir(conf, nid) + f"/.attachments.{nid}"
    try:
        await docstores.make_folders(conf, folder, folder.split("/"))
        name = await docstores.put_new(conf, folder, f"{uuid.uuid4().hex[:16]}.{ext}", raw, mime)
    except docstores.StoreError as e:
        raise _store_error(e)
    path = f".attachments.{nid}/{name}"
    log.info("notes.image user=%s note=%s bytes=%d", p.user_id, nid, len(raw))
    return {"path": path, "markdown": f"![]({path})"}


# ── drawings (SPEC §24.7) ───────────────────────────────────────────────────
# A handwritten / drawn block of a note: a PNG every Notes client shows, plus a
# vector sidecar (`.ink.json`, ERI Note's strokes) that makes it editable again.
# Both live next to the note's images: `.attachments.<id>/drawing-<hex>.png` and
# `.attachments.<id>/drawing-<hex>.ink.json`. Each save is a NEW pair (the path
# in the note changes, so other devices see the edit); old pairs are kept.

INK_MAX_BYTES = 2 * 1024 * 1024
INK_FORMAT = "eri-ink"
_DRAWING = re.compile(r"^\.attachments\.(\d+)/drawing-([0-9a-f]{16})\.png$")
_PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


def _ink_doc(raw: bytes) -> Dict[str, Any]:
    """The sidecar must be an `eri-ink` JSON object (checked, stored as sent)."""
    import json
    try:
        d = json.loads(raw)
    except ValueError:
        raise ApiError(422, "notes.ink_invalid", "ink must be JSON")
    if not isinstance(d, dict) or d.get("format") != INK_FORMAT or not isinstance(d.get("version"), int) \
            or not isinstance(d.get("strokes"), list):
        raise ApiError(422, "notes.ink_invalid", "ink must be an eri-ink document")
    return d


async def _put_exclusive(conf: NextcloudConf, path: str, data: bytes, mime: str) -> bool:
    """PUT that never overwrites: False when the name is taken."""
    try:
        r = await docstores._dav(conf, "PUT", conf.dav(path), timeout=docstores.UPLOAD_TIMEOUT_S,
                                 content=data, headers={"If-None-Match": "*", "Content-Type": mime})
    except docstores.StoreError as e:
        raise _store_error(e)
    if r.status_code in (201, 204):
        return True
    if r.status_code == 412:
        return False
    if r.status_code == 507:
        raise ApiError(507, "notes.storage_full", "Nextcloud storage is full")
    raise ApiError(502, "notes.provider_error", f"Nextcloud answered HTTP {r.status_code}")


@router.post("/{note_id}/drawings", status_code=201)
async def save_drawing(note_id: str, png: UploadFile = File(...), ink: UploadFile = File(...),
                       p: Principal = Depends(notes_backend.require_notes_principal)):
    """A drawing into note `note_id` → `{path, ink_path, markdown}`; the app puts
    `markdown` in the note (or swaps it for the line of the drawing it edited)."""
    conf = await _require(p, write=True)
    nid = _note_id(note_id)
    if (png.content_type or "").split(";")[0].strip().lower() != "image/png":
        raise ApiError(415, "notes.image_type", "a drawing is a PNG")
    img = await png.read(IMAGE_MAX_BYTES + 1)
    if not img.startswith(_PNG_MAGIC):
        raise ApiError(422, "notes.image_empty", "not a PNG")
    if len(img) > IMAGE_MAX_BYTES:
        raise ApiError(413, "notes.image_too_large", "image over 10 MB")
    vec = await ink.read(INK_MAX_BYTES + 1)
    if len(vec) > INK_MAX_BYTES:
        raise ApiError(413, "notes.ink_too_large", "ink over 2 MB")
    _ink_doc(vec)
    if conf is None:
        return await notes_internal.save_drawing(p.user_id, str(nid), img, vec)
    rel_dir = f".attachments.{nid}"
    folder = await _note_dir(conf, nid) + "/" + rel_dir
    try:
        await docstores.make_folders(conf, folder, folder.split("/"))
    except docstores.StoreError as e:
        raise _store_error(e)
    for _ in range(5):
        stem = f"drawing-{uuid.uuid4().hex[:16]}"
        # the sidecar first: a PNG that exists always has its strokes
        if not await _put_exclusive(conf, f"{folder}/{stem}.ink.json", vec, "application/json"):
            continue
        if not await _put_exclusive(conf, f"{folder}/{stem}.png", img, "image/png"):
            continue
        path = f"{rel_dir}/{stem}.png"
        log.info("notes.drawing user=%s note=%s png=%d ink=%d", p.user_id, nid, len(img), len(vec))
        return {"path": path, "ink_path": f"{rel_dir}/{stem}.ink.json", "markdown": f"![drawing]({path})"}
    raise ApiError(409, "notes.name_taken", "could not find a free name for the drawing")


@router.get("/{note_id}/drawing")
async def get_drawing(note_id: str, path: str = Query(..., max_length=260),
                      p: Principal = Depends(notes_backend.require_notes_principal)):
    """The strokes of a drawing of note `note_id` (`path` = its PNG as written in the note)."""
    conf = await _require(p)
    nid = _note_id(note_id)
    m = _DRAWING.match(path)
    if not m or int(m.group(1)) != nid:
        raise ApiError(404, "notes.not_found", "drawing not found")
    if conf is None:
        return await notes_internal.get_drawing(p.user_id, str(nid), f"drawing-{m.group(2)}.ink.json")
    folder = await _note_dir(conf, nid)
    try:
        r = await docstores._dav(conf, "GET", conf.dav(f"{folder}/.attachments.{nid}/drawing-{m.group(2)}.ink.json"))
    except docstores.StoreError as e:
        raise _store_error(e)
    if r.status_code == 404:
        raise ApiError(404, "notes.not_found", "drawing not found")
    if r.status_code != 200:
        raise ApiError(502, "notes.provider_error", f"Nextcloud answered HTTP {r.status_code}")
    if len(r.content) > INK_MAX_BYTES:
        raise ApiError(413, "notes.ink_too_large", "ink over 2 MB")
    _ink_doc(r.content)
    return Response(content=r.content, media_type="application/json",
                    headers={"Cache-Control": "private, max-age=86400", "X-Content-Type-Options": "nosniff"})


@router.get("/{note_id}/attachment")
async def get_image(note_id: str, path: str = Query(..., max_length=260),
                    p: Principal = Depends(notes_backend.require_notes_principal)):
    """The bytes of an image of note `note_id` (`path` as written in the note:
    `.attachments.<id>/<name>`). Images only; the note's own folder only."""
    conf = await _require(p)
    nid = _note_id(note_id)
    m = _ATTACH.match(path)
    if not m or int(m.group(1)) != nid or m.group(2) in (".", ".."):
        raise ApiError(404, "notes.not_found", "attachment not found")
    if conf is None:
        return await notes_internal.get_image(p.user_id, str(nid), m.group(2))
    folder = await _note_dir(conf, nid)
    try:
        r = await docstores._dav(conf, "GET", conf.dav(f"{folder}/{path}"))
    except docstores.StoreError as e:
        raise _store_error(e)
    if r.status_code == 404:
        raise ApiError(404, "notes.not_found", "attachment not found")
    if r.status_code != 200:
        raise ApiError(502, "notes.provider_error", f"Nextcloud answered HTTP {r.status_code}")
    mime = (r.headers.get("content-type") or "").split(";")[0].strip().lower()
    if mime not in IMAGE_TYPES:
        ext = path.rsplit(".", 1)[-1].lower()
        mime = next((k for k, v in IMAGE_TYPES.items() if v == ext or (ext == "jpeg" and v == "jpg")), "")
    if not mime or len(r.content) > IMAGE_MAX_BYTES:
        raise ApiError(415, "notes.image_type", "not an image")
    return Response(content=r.content, media_type=mime,
                    headers={"Cache-Control": "private, max-age=86400",
                             "X-Content-Type-Options": "nosniff"})
