# SPDX-License-Identifier: AGPL-3.0-only
"""The original PDF of a Brain document, so a citation opens at its page (SPEC §156).

`GET /v1/app/document/file?doc_id=&user_id=` streams the PDF the document was
indexed from: Paperless (its archived PDF, the one with the text layer) or a
Nextcloud file. Access is the Brain's own: the document must be readable by the
caller in eri-rag-api first (`brain.document` with the checked user, 404
otherwise), and only then is the original fetched with the connector's
credentials. The clients add `#page=N` (the browser's PDF viewer) or open the
page themselves (the phone).
"""
from __future__ import annotations

import re
from typing import Any, Dict, Optional, Tuple
from urllib.parse import unquote, urlencode

import httpx

from . import brain, docstores, http
from .errors import ApiError

MAX_BYTES = 50 * 1024 * 1024   # the phone refuses more too (ConversationViewModel.PDF_MAX_BYTES)
_PAPERLESS = re.compile(r"^paperless:(\d+)$")
_NC_USER = re.compile(r"^/?remote\.php/dav/files/([^/]+)/")


def has_pages(doc: Dict[str, Any]) -> bool:
    return any(isinstance(c, dict) and isinstance(c.get("page_start"), int)
               for c in doc.get("chunks") or [])


def servable(doc: Dict[str, Any]) -> bool:
    """A PDF this route can fetch: Paperless, or a Nextcloud `.pdf`, with page
    numbers or a PDF file name (a document without pages still opens)."""
    src = str(doc.get("source") or "").lower()
    did = str(doc.get("doc_id") or "")
    if src == "paperless":
        return bool(_PAPERLESS.match(did)) and (has_pages(doc) or doc.get("file_type") == "pdf")
    if src == "nextcloud":
        return bool(_NC_USER.match(did)) and did.lower().endswith(".pdf")
    return False


def file_url(doc: Dict[str, Any], user_id: str) -> Optional[str]:
    """The path (relative to the API base) of the PDF, or None."""
    if not servable(doc):
        return None
    return "/v1/app/document/file?" + urlencode({"doc_id": doc.get("doc_id") or "", "user_id": user_id})


def with_file_url(doc: Dict[str, Any], user_id: str) -> Dict[str, Any]:
    if isinstance(doc, dict):
        u = file_url(doc, user_id)
        if u:
            doc = {**doc, "file_url": u}
    return doc


async def _get(url: str, *, cap: int, **kw) -> bytes:
    buf = bytearray()
    try:
        async with http.client().stream("GET", url, timeout=120.0, **kw) as r:
            if r.status_code == 404:
                raise ApiError(404, "not_found", "the original file is gone")
            if r.status_code >= 400:
                raise ApiError(502, "upstream.error", f"HTTP {r.status_code}")
            async for part in r.aiter_bytes():
                buf.extend(part)
                if len(buf) > cap:
                    raise ApiError(413, "file.too_large", "the PDF is too large to open here")
    except httpx.TimeoutException:
        raise ApiError(504, "upstream.timeout", "the document store did not answer")
    except httpx.HTTPError as e:
        raise ApiError(502, "upstream.unreachable", type(e).__name__)
    return bytes(buf)


async def _nextcloud_conf(nc_user: str) -> Optional[docstores.NextcloudConf]:
    """The connector account that owns the WebDAV path (any brain user's
    connection may hold it; the path names the Nextcloud account)."""
    d = await docstores._connection("nextcloud")
    for c in (d.get("users") or {}).values():
        if c and c.get("url") and c.get("password") and str(c.get("user") or "") == nc_user:
            return docstores.NextcloudConf(str(c["url"]).rstrip("/"), str(c["user"]), str(c["password"]), "")
    return None


async def fetch(doc_id: str, user_id: str, cap: int = MAX_BYTES) -> Tuple[bytes, str]:
    """(PDF bytes, file name). Raises ApiError (404 / 415 / 502…)."""
    doc = await brain.document(doc_id, user_id)          # the access check
    if not servable(doc):
        raise ApiError(415, "file.not_pdf", "this document has no PDF to open")
    did = str(doc.get("doc_id") or doc_id)
    name = (str(doc.get("title") or "") or did.rsplit("/", 1)[-1] or "document")[:120]
    src = str(doc.get("source") or "").lower()
    if src == "paperless":
        conf = await docstores.paperless_conf()
        if conf is None:
            raise ApiError(404, "file.not_configured", "Paperless is not configured")
        n = _PAPERLESS.match(did).group(1)
        data = await _get(f"{conf.url}/api/documents/{n}/download/", cap=cap,
                          headers={"Authorization": f"Token {conf.token}"})
    else:
        nc_user = unquote(_NC_USER.match(did).group(1))
        conf = await _nextcloud_conf(nc_user)
        if conf is None:
            raise ApiError(404, "file.not_configured", "no Nextcloud connection for this file")
        path = did if did.startswith("/") else "/" + did
        data = await _get(f"{conf.url}{path}", cap=cap, auth=(conf.user, conf.password))
    if not data.startswith(b"%PDF"):
        raise ApiError(415, "file.not_pdf", "the original is not a PDF")
    if not name.lower().endswith(".pdf"):
        name += ".pdf"
    return data, name
