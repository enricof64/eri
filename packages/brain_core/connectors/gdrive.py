# SPDX-License-Identifier: AGPL-3.0-only
"""Google Drive, READ ONLY: the first connector plugin (design 2026-12-05-business-projects, 4 and 10).

* ``DriveReadClient`` is a thin client that can only build a GET: its single request path is
  ``_get``, it refuses any host but the Drive API, never follows a redirect, and takes a
  short-lived ACCESS token from a callable (the refresh token stays sealed in mem0-api; this
  module never sees it). An AST test forbids write verbs in this file.
* ``DrivePlugin`` implements the ``sync`` capability at level ``read``: files of a folder tree,
  text of Google Docs/Slides/Sheets (exported) and plain text files; other binaries come back
  with metadata and empty text (the extractors live in the ingest, which downloads them itself).
* Writes do not exist here. ``create_file``/``update_file`` are the doors a later change opens
  behind the approval card; today they only prove that the guard refuses below
  ``write_approved`` and that ``write_auto`` is refused everywhere.
* No OAuth client id or secret is shipped: the installation registers its own Google app
  (Google Connect), and Drive is one more consent of the same account (scope chosen by the
  admin: drive.readonly or drive.file with the Picker).

Offline tests use ``httpx.MockTransport``.
"""
from __future__ import annotations

import hashlib
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional
from urllib.parse import urlsplit

import httpx

from . import plugin as pl

API = "https://www.googleapis.com/drive/v3"
HOSTS = ("www.googleapis.com",)
FOLDER = "application/vnd.google-apps.folder"
#: Google-native types and the text they export to
EXPORT = {"application/vnd.google-apps.document": "text/plain",
          "application/vnd.google-apps.presentation": "text/plain",
          "application/vnd.google-apps.spreadsheet": "text/csv"}      # first sheet only: noted in the doc
FIELDS = "id,name,mimeType,modifiedTime,md5Checksum,headRevisionId,webViewLink,parents,trashed,size"
MAX_FILES = 2000
MAX_TEXT = 200_000
MAX_DEPTH = 20


class DriveError(RuntimeError):
    pass


class NeedsReauth(DriveError):
    """The access token was refused: the account must be reconnected."""


class DriveReadClient:
    def __init__(self, token: Callable[[], str], client: Optional[httpx.Client] = None,
                 timeout: float = 20.0):
        self._token = token
        self._c = client or httpx.Client(timeout=timeout, follow_redirects=False)

    def _get(self, path: str, params: Optional[Mapping[str, Any]] = None, raw: bool = False) -> Any:
        url = API + path
        if urlsplit(url).hostname not in HOSTS or not url.startswith("https://"):
            raise DriveError("refused: not the Drive API")
        try:
            r = self._c.get(url, params=dict(params or {}), headers={"Authorization": f"Bearer {self._token()}"})
        except httpx.HTTPError as e:
            raise DriveError(f"Google could not be reached ({type(e).__name__})") from None
        if r.status_code == 401:
            raise NeedsReauth("Google no longer accepts this connection: reconnect it")
        if r.status_code == 429 or r.status_code >= 500:
            raise DriveError(f"Drive is busy or unavailable ({r.status_code})")
        if r.status_code >= 300:           # 3xx included: redirects are never followed
            raise DriveError(f"Drive refused the request ({r.status_code})")
        if raw:
            return r.content
        try:
            return r.json()
        except ValueError:
            raise DriveError("Drive answered with something that is not JSON") from None

    def file(self, file_id: str) -> Dict[str, Any]:
        return self._get(f"/files/{file_id}", {"fields": FIELDS, "supportsAllDrives": "true"})

    def children(self, folder_id: str, page_token: str = "") -> Dict[str, Any]:
        q = f"'{folder_id}' in parents and trashed=false"
        p = {"q": q, "fields": f"nextPageToken,files({FIELDS})", "pageSize": 200,
             "supportsAllDrives": "true", "includeItemsFromAllDrives": "true"}
        if page_token:
            p["pageToken"] = page_token
        return self._get("/files", p)

    def download(self, file_id: str) -> bytes:
        return self._get(f"/files/{file_id}", {"alt": "media", "supportsAllDrives": "true"}, raw=True)

    def export(self, file_id: str, mime: str) -> bytes:
        return self._get(f"/files/{file_id}/export", {"mimeType": mime}, raw=True)

    def start_token(self) -> str:
        return self._get("/changes/startPageToken", {"supportsAllDrives": "true"}).get("startPageToken", "")

    def changes(self, page_token: str) -> Dict[str, Any]:
        return self._get("/changes", {"pageToken": page_token, "supportsAllDrives": "true",
                                      "includeItemsFromAllDrives": "true",
                                      "fields": f"nextPageToken,newStartPageToken,changes(fileId,removed,file({FIELDS}))"})


def _version(f: Mapping[str, Any]) -> str:
    return "|".join(str(f.get(k) or "") for k in ("modifiedTime", "md5Checksum", "headRevisionId"))


def _item(account_id: str, f: Mapping[str, Any]) -> pl.SyncItem:
    # stable across renames and moves: the file id, never the path
    return pl.SyncItem(ref_id=f"gdrive:{account_id}/{f['id']}", title=str(f.get("name") or ""),
                       version=_version(f), url=str(f.get("webViewLink") or ""),
                       source_date=str(f.get("modifiedTime") or ""), mime=str(f.get("mimeType") or ""))


class DrivePlugin:
    info = pl.Info(
        key="gdrive", label="Google Drive (read only)", capabilities=("sync",),
        levels={"sync": "read"}, cost="free", hosts=HOSTS, docs="docs/connectors/google-drive.md",
        manual_fallback="Put the files in a Nextcloud or local folder, or link them as URLs; "
                        "nothing here needs Google.")

    def __init__(self, client_for: Callable[[Mapping[str, Any]], DriveReadClient]):
        """``client_for(account)`` builds a client with a short-lived access token for that account."""
        self._client_for = client_for

    # -- sync -------------------------------------------------------------------
    def list(self, account: Mapping[str, Any], scope: Mapping[str, Any]) -> Iterable[pl.SyncItem]:
        """Files under the folders of ``scope["folders"]`` (ids), breadth first, bounded."""
        cl, acc = self._client_for(account), str(account.get("id") or "")
        seen, queue, n = set(), [(str(f), 0) for f in (scope.get("folders") or [])], 0
        while queue:
            folder, depth = queue.pop(0)
            if folder in seen or depth > MAX_DEPTH:
                continue
            seen.add(folder)
            token = ""
            while True:
                page = cl.children(folder, token)
                for f in page.get("files", []):
                    if f.get("trashed"):
                        continue
                    if f.get("mimeType") == FOLDER:
                        queue.append((f["id"], depth + 1))
                        continue
                    n += 1
                    if n > MAX_FILES:
                        return
                    yield _item(acc, f)
                token = page.get("nextPageToken") or ""
                if not token:
                    break

    def fetch(self, account: Mapping[str, Any], ref_id: str) -> Mapping[str, Any]:
        cl = self._client_for(account)
        fid = ref_id.rsplit("/", 1)[-1]
        meta = cl.file(fid)
        mime = str(meta.get("mimeType") or "")
        text = ""
        if mime in EXPORT:
            text = cl.export(fid, EXPORT[mime]).decode("utf-8", "replace")
        elif mime.startswith("text/") and int(meta.get("size") or 0) <= MAX_TEXT * 4:
            text = cl.download(fid).decode("utf-8", "replace")
        text = text[:MAX_TEXT]
        return {"ref_id": ref_id, "title": meta.get("name") or "", "text": text, "mime": mime,
                "source_date": meta.get("modifiedTime") or "", "url": meta.get("webViewLink") or "",
                "version": _version(meta),
                "content_hash": hashlib.sha256(text.encode()).hexdigest() if text else ""}

    def changes(self, account: Mapping[str, Any], cursor: str) -> Mapping[str, Any]:
        """Changed and removed file ids since ``cursor`` and the next cursor. An empty cursor
        starts a new one (the caller does a full ``list`` first). Tree membership is the
        caller's: the ingest keeps the folder ids and walks parents (``in_tree``)."""
        cl = self._client_for(account)
        if not cursor:
            return {"changed": [], "removed": [], "cursor": cl.start_token()}
        changed, removed, tok, newest = [], [], cursor, cursor
        for _ in range(50):                                    # bounded: a huge backlog continues next cycle
            page = cl.changes(tok)
            for c in page.get("changes", []):
                (removed if c.get("removed") or (c.get("file") or {}).get("trashed") else changed).append(
                    c.get("fileId"))
            if page.get("newStartPageToken"):
                return {"changed": changed, "removed": removed, "cursor": page["newStartPageToken"]}
            tok = newest = page.get("nextPageToken") or tok
            if not page.get("nextPageToken"):
                break
        return {"changed": changed, "removed": removed, "cursor": newest}

    def in_tree(self, account: Mapping[str, Any], file_id: str, roots: Iterable[str]) -> bool:
        """Does ``file_id`` sit under one of ``roots``? Parent walk, bounded."""
        cl, rootset = self._client_for(account), set(roots)
        cur, seen = file_id, set()
        for _ in range(MAX_DEPTH):
            if cur in rootset:
                return True
            if cur in seen:
                return False
            seen.add(cur)
            parents = cl.file(cur).get("parents") or []
            if not parents:
                return False
            if any(p in rootset for p in parents):
                return True
            cur = parents[0]
        return False

    # -- writes: guarded doors, not implemented ----------------------------------
    def create_file(self, account: Mapping[str, Any], granted: str, *_a: Any, **_k: Any) -> None:
        pl.guard_write(granted)
        raise NotImplementedError("Drive writes arrive with the approval card (design 4.1)")

    def update_file(self, account: Mapping[str, Any], granted: str, *_a: Any, **_k: Any) -> None:
        pl.guard_write(granted)
        raise NotImplementedError("Drive writes arrive with the approval card (design 4.1)")
