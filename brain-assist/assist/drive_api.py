# SPDX-License-Identifier: MPL-2.0
"""Google Drive for ERI: READ ONLY, through the Google connection the person already made (SPEC §862).

Same shape as `gmail_api.py`, and the same promises:

* `DriveReadClient` can only issue a GET, to the Drive API host, to three paths (`/files`, `/files/<id>`,
  `/files/<id>/export`); a redirect is never followed. There is no create, update, copy, trash, share or upload anywhere
  in this file, and a test fails if one appears.
* The refresh token never reaches this process: eri-brain-api renews it and hands out an access token of about an hour per
  call (`POST /v1/internal/google/drive/<user>/<account>/token`); memory only, never logged.
* A person's Drive is reached only through THEIR OWN account(s) (`accounts_of(user)`): the tools never take a person
  or an account from an argument that is not theirs.
* What comes back (names, text) is somebody's data: the tools wrap it as untrusted before the model sees it.
"""
from __future__ import annotations

import asyncio
import logging
import re
import time
from typing import Any, Dict, List, Optional, Tuple

import httpx

from .errors import ApiError

log = logging.getLogger("brain-assist.drive")

API = "https://www.googleapis.com/drive/v3"
HOST = "www.googleapis.com"
ID_RX = re.compile(r"^[A-Za-z0-9_-]{10,128}$")
READ_PATHS = (re.compile(r"^/files$"), re.compile(r"^/files/[A-Za-z0-9_-]{10,128}$"),
              re.compile(r"^/files/[A-Za-z0-9_-]{10,128}/export$"))
FOLDER = "application/vnd.google-apps.folder"
#: Google-native types and the text they export to (Sheets: the first sheet, as CSV)
EXPORT = {"application/vnd.google-apps.document": "text/plain",
          "application/vnd.google-apps.presentation": "text/plain",
          "application/vnd.google-apps.spreadsheet": "text/csv"}
KIND = {"application/vnd.google-apps.document": "Doc", "application/vnd.google-apps.presentation": "Slides",
        "application/vnd.google-apps.spreadsheet": "Sheet", FOLDER: "Folder", "application/pdf": "PDF"}
LIST_FIELDS = "files(id,name,mimeType,modifiedTime,webViewLink,size,owners(displayName),trashed),nextPageToken"
FILE_FIELDS = "id,name,mimeType,modifiedTime,webViewLink,size,owners(displayName),trashed,description"
MAX_TEXT_BYTES = 1_000_000          # a plain-text file larger than this is not read (metadata only)
MAX_ATTEMPTS = 3
ACCOUNTS_TTL_S = 30.0


class DriveError(Exception):
    """`str(e)` is already clean: no token, no Google body."""
    code = "drive.error"


class NeedsReauth(DriveError):
    code = "drive.needs_reauth"


class NotEnabled(DriveError):
    code = "drive.not_enabled"


class ApiDisabled(DriveError):
    code = "drive.api_disabled"


class RateLimited(DriveError):
    code = "drive.rate_limited"


class NotFound(DriveError):
    code = "drive.not_found"


class TooBig(DriveError):
    code = "drive.too_big"


def http_client() -> httpx.AsyncClient:
    """Overridable in tests (a client with a MockTransport)."""
    return httpx.AsyncClient(timeout=30, follow_redirects=False)


async def _sleep(s: float) -> None:
    await asyncio.sleep(s)


# ── the token, from eri-brain-api ─────────────────────────────────────────────────

_TOK: Dict[Tuple[str, str], Tuple[str, float]] = {}
_ACC: Dict[str, Any] = {"at": 0.0, "users": {}, "task": None}


def reset() -> None:
    _TOK.clear()
    _ACC.update(at=0.0, users={}, task=None)


async def fetch_token(user: str, account_id: str, *, fresh: bool = False) -> str:
    key = (user, account_id)
    hit = _TOK.get(key)
    if hit and not fresh and hit[1] > time.time() + 60:
        return hit[0]
    from . import brain
    try:
        d = await brain._req("POST", brain._m(f"/v1/internal/google/drive/{user}/{account_id}/token"), timeout=15)
    except ApiError as e:
        up = getattr(e, "upstream_code", "") or ""
        if up == "google.needs_reauth":
            raise NeedsReauth("Google no longer accepts this connection: reconnect it in Settings > Connections > Google")
        if up == "google.drive_not_enabled" or e.status_code == 403:
            raise NotEnabled("Drive access is not enabled for this Google account")
        if e.status_code == 429 or up == "google.rate_limited":
            raise RateLimited("Google asked to slow down: try again in a minute")
        raise DriveError("Google could not be reached")
    tok = str((d or {}).get("access_token") or "")
    if not tok:
        raise DriveError("Google sent no access token")
    _TOK[key] = (tok, time.time() + int((d or {}).get("expires_in") or 600))
    return tok


def forget_token(user: str, account_id: str) -> None:
    _TOK.pop((user, account_id), None)


# ── whose Drive: the caller's own accounts only ──────────────────────────────

async def accounts_of(user: str) -> List[Dict[str, Any]]:
    """[{id, email, needs_reauth}] of `user`'s Google accounts with Drive access on ([] if none or eri-brain-api is down)."""
    from . import brain
    if time.time() - float(_ACC["at"]) > ACCOUNTS_TTL_S:
        try:
            d = await brain._req("GET", brain._m("/v1/internal/google/drive/accounts"), timeout=10)
        except ApiError as e:
            log.warning("drive: account registry unavailable (%s)", e.code)
            _ACC.update(at=time.time(), users={})                # one failed try per TTL, not one per tool call
            return []
        _ACC.update(at=time.time(), users={u: r for u, r in ((d or {}).get("users") or {}).items()
                                           if isinstance(r, list)})
    return [r for r in _ACC["users"].get((user or "").strip().lower(), []) if isinstance(r, dict) and r.get("id")]


def _refresh_soon() -> None:
    t = _ACC.get("task")
    if t is not None and not t.done():
        return
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return

    async def _go():
        try:
            _ACC["at"] = 0.0
            await accounts_of("")
        except Exception as e:  # noqa: BLE001
            log.warning("drive: refresh of linked accounts failed (%s)", type(e).__name__)
    _ACC["task"] = loop.create_task(_go())


def offered_to(principal: Any) -> bool:
    """Offer the Drive tools to whoever has Google Drive access on (sync, prompt-cache friendly: the last answer)."""
    uid = (getattr(principal, "user_id", "") or "").strip().lower()
    if not uid:
        return False
    if time.time() - float(_ACC["at"] or 0) > 60:
        _refresh_soon()
    return bool(_ACC["users"].get(uid))


# ── the thin, read-only client ───────────────────────────────────────────────

def _reason(r: httpx.Response) -> str:
    try:
        e = r.json().get("error") or {}
    except (ValueError, AttributeError):
        return ""
    errs = e.get("errors") or []
    reason = str(errs[0].get("reason") or "") if errs and isinstance(errs[0], dict) else ""
    for d in e.get("details") or []:
        if isinstance(d, dict) and d.get("reason") == "SERVICE_DISABLED":
            return "accessNotConfigured"
    return reason


class DriveReadClient:
    """GET only. The one place that talks to Drive."""

    def __init__(self, user: str, account_id: str):
        self.user, self.account_id = user, account_id

    async def _get(self, path: str, params: Optional[Dict[str, Any]] = None, raw: bool = False,
                   max_bytes: int = 0) -> Any:
        if not any(rx.match(path) for rx in READ_PATHS):
            raise DriveError("refused: not a read endpoint")
        delay, refreshed = 1.0, False
        for i in range(MAX_ATTEMPTS):
            tok = await fetch_token(self.user, self.account_id, fresh=refreshed)
            try:
                async with http_client() as cl:
                    r = await cl.get(API + path, params=params or None, headers={"Authorization": f"Bearer {tok}"})
            except httpx.HTTPError as e:
                if i == MAX_ATTEMPTS - 1:
                    raise DriveError(f"Google could not be reached ({type(e).__name__})")
                await _sleep(delay)
                delay *= 2
                continue
            if r.status_code == 200:
                if raw:
                    if max_bytes and len(r.content) > max_bytes:
                        raise TooBig("the file is too large to read as text")
                    return r.content
                return r.json()
            if r.status_code == 401:
                forget_token(self.user, self.account_id)
                if refreshed:
                    raise NeedsReauth("Google no longer accepts this connection: reconnect it")
                refreshed = True
                continue
            reason = _reason(r)
            rate = r.status_code == 429 or (r.status_code == 403 and reason in ("rateLimitExceeded", "userRateLimitExceeded"))
            if rate or r.status_code in (500, 502, 503, 504):
                if i == MAX_ATTEMPTS - 1:
                    raise RateLimited("Google asked to slow down: try again in a minute") if rate \
                        else DriveError("Drive is unavailable")
                await _sleep(delay)
                delay *= 2
                continue
            if r.status_code == 403:
                if reason == "accessNotConfigured":
                    raise ApiDisabled("the Google Drive API is not enabled in the Google Cloud project of this install: "
                                      "the operator must enable it (docs/operate/google-drive.md)")
                if reason == "exportSizeLimitExceeded":
                    raise TooBig("this document is too large for Google to export as text")
                raise DriveError("Google does not allow reading this")
            if r.status_code == 404:
                raise NotFound("not found (or this account cannot see it)")
            raise DriveError(f"Drive answered {r.status_code}")
        raise DriveError("Drive is unavailable")

    async def list(self, q: str, page_size: int = 25) -> List[Dict[str, Any]]:
        d = await self._get("/files", {"q": q, "pageSize": max(1, min(int(page_size), 50)), "fields": LIST_FIELDS,
                                       "orderBy": "modifiedTime desc", "supportsAllDrives": "true",
                                       "includeItemsFromAllDrives": "true", "corpora": "allDrives"})
        return [f for f in d.get("files") or [] if f.get("id") and not f.get("trashed")]

    async def meta(self, fid: str) -> Dict[str, Any]:
        if not ID_RX.match(fid or ""):
            raise DriveError("invalid file id")
        return await self._get(f"/files/{fid}", {"fields": FILE_FIELDS, "supportsAllDrives": "true"})

    async def export_text(self, fid: str, mime: str) -> str:
        data = await self._get(f"/files/{fid}/export", {"mimeType": mime}, raw=True, max_bytes=8_000_000)
        return data.decode("utf-8", "replace")

    async def media_text(self, fid: str) -> str:
        data = await self._get(f"/files/{fid}", {"alt": "media", "supportsAllDrives": "true"}, raw=True,
                               max_bytes=MAX_TEXT_BYTES)
        return data.decode("utf-8", "replace")


# ── the query ────────────────────────────────────────────────────────────────

def escape_q(text: str) -> str:
    """A free-text value for a Drive `q` string literal: only ever inside single quotes, `\\` and `'` escaped,
    control characters dropped."""
    t = re.sub(r"[\x00-\x1f\x7f]", " ", str(text or "")).strip()[:120]
    return t.replace("\\", "\\\\").replace("'", "\\'")


def search_query(text: str, *, kind: str = "") -> str:
    """Name OR content contains the words, never in the trash. `kind`: doc | sheet | slides | pdf | folder."""
    t = escape_q(text)
    parts = ["trashed=false"]
    if t:
        parts.append(f"(name contains '{t}' or fullText contains '{t}')")
    mimes = {"doc": "application/vnd.google-apps.document", "sheet": "application/vnd.google-apps.spreadsheet",
             "slides": "application/vnd.google-apps.presentation", "pdf": "application/pdf", "folder": FOLDER}
    if kind in mimes:
        parts.append(f"mimeType='{mimes[kind]}'")
    return " and ".join(parts)
