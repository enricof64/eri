# SPDX-License-Identifier: MPL-2.0
"""«Read my Google Drive», the server side (SPEC §862): who has it, which folders are linked, and a short-lived
access token for the ingest and for brain-assist.

Same shape as `google_mail.py`: the refresh token stays sealed here; the services only ever get an access token of
about an hour, per call, requested with the smallest scope (`drive.readonly`). Everything the person does (pick a
folder, link it to a project, unlink it) is on THEIR OWN session and THEIR OWN account; the internal routes need the
service token and never hand out a sealed value.

Drive is READ ONLY: this module issues GETs to two Drive endpoints (`files` list/get) and nothing else (a test scans
the file for write verbs).
"""
import logging
import re
import time
from typing import Any, Dict, Optional
from urllib.parse import urlsplit

import httpx
from fastapi import APIRouter, Body, Depends, HTTPException, Query, Response

from . import google_api as gapi
from . import google_store as gst
from .google_connect import _err, _own_account, _person, _ring, drive_state
from brain_core.auth.deps import require_actor
from .identity import _lc, known_users, require_service

log = logging.getLogger("brain_api.google")
router = APIRouter()

DRIVE_API = "https://www.googleapis.com/drive/v3"
FOLDER_MIME = "application/vnd.google-apps.folder"
_ID = re.compile(r"^[A-Za-z0-9_-]{10,128}$")
_SLUG = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_DRIVE_HOSTS = ("drive.google.com", "docs.google.com")


def parse_folder(ref: str) -> str:
    """The folder id out of what the person pasted: a bare id, or a drive.google.com folder link
    (`/drive/folders/<id>`, `/drive/u/0/folders/<id>`, `?id=<id>`). Anything else is refused: this string is later
    put in a Drive query, so only the id alphabet gets through."""
    r = str(ref or "").strip()
    if _ID.match(r):
        return r
    sp = urlsplit(r)
    if sp.scheme == "https" and (sp.hostname or "") in _DRIVE_HOSTS and not sp.username:
        m = re.search(r"/folders/([A-Za-z0-9_-]{10,128})(?:/|$)", sp.path)
        if m:
            return m.group(1)
        q = dict(p.split("=", 1) for p in sp.query.split("&") if "=" in p)
        if _ID.match(q.get("id", "")):
            return q["id"]
    raise _err(422, "google.drive_bad_folder", "paste the folder's link from Google Drive (or its id)")


def drive_ok(acc: Dict[str, Any]) -> bool:
    """The feature is ON for this account and Google's grant for it holds the read-only Drive scope."""
    sc = gst.feature_scopes(acc["id"]).get("drive_readonly")
    return sc is not None and gapi.DRIVE_READ in sc.split()


async def _token(uid: str, acc: Dict[str, Any], ring) -> str:
    """An access token for this account's Drive; the failure modes become the same errors as the mail route."""
    if not drive_ok(acc):
        raise _err(403, "google.drive_not_enabled", "Drive access is not enabled for this account")
    if acc["needs_reauth"]:
        raise _err(409, "google.needs_reauth", "reconnect this Google account")
    refresh = gst.open_secrets(acc, ring).get("refresh_token", "")
    if not refresh:
        raise _err(409, "google.needs_reauth", "reconnect this Google account")
    try:
        return await gapi.access_token(acc["id"], refresh, gapi.DRIVE_READ)
    except gapi.NeedsReauth as e:
        gst.set_reauth(uid, acc["id"], e.reason)
        raise _err(409, "google.needs_reauth", "reconnect this Google account")
    except gapi.RateLimited as e:
        ex = _err(429, "google.rate_limited", "Google asked to slow down")
        ex.headers["Retry-After"] = str(int(e.retry_after))
        raise ex
    except gapi.GoogleError as e:
        raise _err(502 if e.status >= 500 or e.status < 400 else e.status, e.code, str(e))


async def _get(tok: str, path: str, params: Dict[str, Any]) -> Dict[str, Any]:
    """The ONE Drive call of this module: a GET, never a redirect, the API host only."""
    try:
        async with gapi.http_client() as cl:
            r = await cl.get(DRIVE_API + path, params=params, headers={"Authorization": f"Bearer {tok}"})
    except httpx.HTTPError as e:
        raise _err(502, "google.unreachable", f"Google could not be reached ({type(e).__name__})")
    if r.status_code == 200:
        return r.json()
    if r.status_code == 404:
        raise _err(404, "google.drive_not_found", "this folder does not exist or this account cannot see it")
    if r.status_code == 401:
        raise _err(409, "google.needs_reauth", "reconnect this Google account")
    if r.status_code == 403:
        try:
            why = str((r.json().get("error") or {}).get("errors", [{}])[0].get("reason") or "")
        except (ValueError, AttributeError, IndexError):
            why = ""
        if why == "accessNotConfigured":
            raise _err(409, "google.drive_api_disabled",
                       "the Google Drive API is not enabled in the Google Cloud project of this install: the "
                       "operator must enable it (docs/operate/google-drive.md)")
        raise _err(403, "google.drive_forbidden", "Google does not allow reading this")
    if r.status_code == 429:
        raise _err(429, "google.rate_limited", "Google asked to slow down")
    raise _err(502, "google.drive_error", f"Drive answered {r.status_code}")


def _available() -> None:
    if not gapi.available():
        raise _err(409, "google.unavailable", "this install does not offer «Connect Google»")


# ── the person's own routes: pick, link, unlink, status ─────────────────────

@router.get("/v1/users/{user_id}/google/accounts/{account_id}/drive/folders")
async def drive_browse(user_id: str, account_id: str, parent: str = Query("root"), act=Depends(require_actor)):
    """The sub-folders of `parent` (`root` = My Drive) in THIS person's Drive: the folder picker."""
    uid = _person(user_id, act)
    ring = _ring()
    acc = _own_account(uid, account_id)
    pid = "root" if parent == "root" else parse_folder(parent)
    tok = await _token(uid, acc, ring)
    d = await _get(tok, "/files", {
        "q": f"'{pid}' in parents and mimeType='{FOLDER_MIME}' and trashed=false", "orderBy": "name",
        "pageSize": 100, "fields": "files(id,name),nextPageToken", "supportsAllDrives": "true",
        "includeItemsFromAllDrives": "true"})
    return {"parent": pid, "folders": [{"id": f["id"], "name": str(f.get("name") or "")[:200]}
                                       for f in d.get("files", []) if f.get("id")],
            "more": bool(d.get("nextPageToken"))}


@router.post("/v1/users/{user_id}/google/accounts/{account_id}/drive/folders", status_code=201)
async def drive_link(user_id: str, account_id: str, body: Dict[str, Any] = Body(default={}),
                     act=Depends(require_actor)):
    """{folder: <link or id>, project?: <slug>}: link a Drive folder (and optionally a project) to this account.
    The folder must exist, be a folder and be readable by this account: it is checked at Google first."""
    uid = _person(user_id, act)
    ring = _ring()
    acc = _own_account(uid, account_id)
    fid = parse_folder(str(body.get("folder") or ""))
    project = _lc(str(body.get("project") or ""))
    if project and not _SLUG.match(project):
        raise _err(422, "google.drive_bad_project", "the project is a short name: letters, digits, - and _")
    if len(gst.drive_folders(uid)) >= gst.MAX_DRIVE_FOLDERS and not any(
            f["folder_id"] == fid and f["account_id"] == acc["id"] for f in gst.drive_folders(uid)):
        raise _err(422, "google.drive_folder_limit", f"at most {gst.MAX_DRIVE_FOLDERS} Drive folders per person")
    tok = await _token(uid, acc, ring)
    meta = await _get(tok, f"/files/{fid}", {"fields": "id,name,mimeType,trashed", "supportsAllDrives": "true"})
    if meta.get("mimeType") != FOLDER_MIME or meta.get("trashed"):
        raise _err(422, "google.drive_not_a_folder", "this is not a folder (link a folder, not a file)")
    row = gst.drive_add_folder(uid, acc["id"], str(meta["id"]), str(meta.get("name") or "")[:200], project)
    if row is None:
        raise _err(404, "google.no_account", "no such Google account")
    log.info("google: %s linked a Drive folder (%s)", uid, acc["id"])
    return row


@router.delete("/v1/users/{user_id}/google/accounts/{account_id}/drive/folders/{folder_id}")
def drive_unlink(user_id: str, account_id: str, folder_id: str, act=Depends(require_actor)):
    """Unlink: the next ingest cycle removes what the folder had indexed. Nothing is touched at Google."""
    uid = _person(user_id, act)
    _own_account(uid, account_id)
    if not _ID.match(folder_id) or not gst.drive_remove_folder(uid, account_id, folder_id):
        raise _err(404, "google.drive_no_link", "this folder is not linked")
    return {"status": "unlinked"}


@router.get("/v1/users/{user_id}/google/accounts/{account_id}/drive")
def drive_status(user_id: str, account_id: str, act=Depends(require_actor)):
    uid = _person(user_id, act)
    acc = _own_account(uid, account_id)
    return {**drive_state(acc), "folders": gst.drive_folders(uid, acc["id"])}


# ── internal routes: brain-assist (tools) and eri-brain-ingest (sync) ─────────────

@router.get("/v1/internal/google/drive/accounts")
def internal_drive_accounts(act=Depends(require_service)):
    """{users: {user_id: [{id, email, needs_reauth}]}}: no token, no sealed value."""
    out: Dict[str, list] = {}
    try:
        ring = _ring()
    except HTTPException:
        return {"users": out}
    if not gapi.available():
        return {"users": out}
    known = known_users()
    for acc in gst.drive_accounts():
        if acc["user_id"] not in known or not drive_ok(acc):
            continue
        email = gst.open_secrets(acc, ring).get("email_secret", "")
        out.setdefault(acc["user_id"], []).append(
            {"id": acc["id"], "email": email, "needs_reauth": bool(acc["needs_reauth"])})
    return {"users": out}


@router.get("/v1/internal/google/drive/folders")
def internal_drive_folders(act=Depends(require_service)):
    """The ingest's work list: `folders` of every account whose Drive access is on (each with `active` = the grant
    still works) and `accounts` (the same accounts). An account that is NOT listed (Drive stopped, account
    disconnected) is how the ingest knows it must remove what that account had indexed; an inactive one (needs
    reconnect) is how it knows to keep it and wait."""
    if not gapi.available():
        # NOT an empty list: «not listed» means «remove what it indexed», and «Google is not configured here
        # right now» must never look like that
        raise _err(503, "google.unavailable", "Google is not configured on this install")
    _ring()
    known = known_users()
    accs = {a["id"]: a for a in gst.drive_accounts() if a["user_id"] in known and drive_ok(a)}
    return {"accounts": [{"id": i, "user_id": a["user_id"], "active": not a["needs_reauth"]} for i, a in accs.items()],
            "folders": [{**f, "active": not accs[f["account_id"]]["needs_reauth"]}
                        for f in gst.drive_all_folders() if f["account_id"] in accs and f["user_id"] == accs[f["account_id"]]["user_id"]]}


@router.post("/v1/internal/google/drive/{user_id}/{account_id}/token")
async def internal_drive_token(user_id: str, account_id: str, response: Response, act=Depends(require_service)):
    """An access token for one account's Drive (403 not enabled, 409 `google.needs_reauth`, 429 + Retry-After)."""
    uid = _lc(user_id)
    ring = _ring()
    acc = gst.account(uid, account_id) if uid in known_users() else None
    if not acc:
        raise _err(403, "google.drive_not_enabled", "Drive access is not enabled for this account")
    tok = await _token(uid, acc, ring)
    expires = gapi.access_expiry(acc["id"], gapi.DRIVE_READ)
    response.headers["Cache-Control"] = "no-store"
    return {"access_token": tok, "expires_in": max(60, int(expires - time.time()))}


@router.post("/v1/internal/google/drive/{user_id}/{account_id}/folders/{folder_id}/status")
def internal_drive_status(user_id: str, account_id: str, folder_id: str, body: Dict[str, Any] = Body(default={}),
                          act=Depends(require_service)):
    """The ingest reports what one cycle did to one folder: state ok|error|needs_reauth, a stable error code and counts."""
    uid = _lc(user_id)
    if uid not in known_users() or not gst.account(uid, account_id) or not _ID.match(folder_id):
        raise _err(404, "google.drive_no_link", "this folder is not linked")
    state = str(body.get("state") or "")
    if state not in ("ok", "error", "needs_reauth"):
        raise _err(422, "google.bad_body", "state: ok, error or needs_reauth")
    code = re.sub(r"[^a-z0-9_.-]", "", str(body.get("error") or "").lower())[:80]

    def n(k: str) -> int:
        try:
            return max(0, min(int(body.get(k) or 0), 10_000_000))
        except (TypeError, ValueError):
            return 0
    if not gst.drive_set_status(account_id, folder_id, state, code, n("files"), n("indexed")):
        raise _err(404, "google.drive_no_link", "this folder is not linked")
    return {"ok": True}
