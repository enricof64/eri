# SPDX-License-Identifier: MPL-2.0
"""ERI Share as the provider of the assistant's public links (`SHARE_PROVIDER=eri`).

The other provider (`external`, the default) talks to an external share service and is in `share_links.py`; nothing here changes it.
This one talks to the ERI Files server (`POST/GET/DELETE /v1/share-links`), as the PERSON: the call carries a short-lived Files
session minted for the caller (`files_session.mint`), never a service credential, so the Files server decides who owns a link,
who may publish from a space and who may revoke. The assistant downloads no bytes on this path: the Files server takes the
snapshot and runs the virus scan itself (required by default: a scanner that is down fails closed, a file too big for it is published marked "not scanned").

What it can share: items that are ALREADY in ERI Files (a file or a folder of a space), named `<space>/<path>`. A file attached
to the chat or kept elsewhere is not copied into Files here: the person saves it to Files first.

Everything a server error says is mapped to a fixed text of ours: a file name echoed by the server is never put in front of the
model unless it is wrapped as untrusted data by the caller.
"""
from __future__ import annotations

import logging
import os
import time
from typing import Any, Dict, List, Optional, Tuple

import httpx

from . import http

log = logging.getLogger("brain-assist.share-eri")

URL_ENVS = ("SHARE_FILES_URL", "MAIL_FILING_FILES_URL")     # the Files server's internal address
MAX_DAYS = 90                                               # the Files server's own ceiling; it enforces any lower setting
PW_MIN = 12                                                 # what the Files server asks of a chosen password
MAX_VIEWS = 100_000
MAX_ITEMS = 50
TREE_PAGES = 40


class ShareError(Exception):
    """A failure with a message that is safe to show (a fixed text, never a token, a password or a name from the server)."""


def files_url() -> str:
    for k in URL_ENVS:
        v = (os.getenv(k) or "").strip().rstrip("/")
        if v:
            return v
    return ""


def configured() -> bool:
    return files_url().startswith(("http://", "https://"))


def session_token(principal: Any) -> str:
    """A Files session for THIS person (the same short-lived token the apps use). A tool has no app token to bind a device to,
    so the device id is derived from the token's name: the Files server can still deny it by id."""
    from . import files_session
    from .errors import ApiError
    try:
        return str(files_session.mint(principal, "assist-tool:" + str(getattr(principal, "token_name", "")), time.time())["token"])
    except ApiError:
        raise ShareError("This profile cannot publish links from ERI Files.") from None


# ── error texts ─────────────────────────────────────────────────────────────

_TEXT = {
    "scan_unavailable": "The virus scan is not available right now (or no scanner is set up), so no link was created. Try again later, or ask the administrator.",
    "unscanned": "A file is too big to be scanned for viruses, so no link was created.",
    "blocked": "The virus scan refused a file, so no link was created.",
    "quota": "The limit on active links, or on the room they take, was reached: revoke a link or wait for one to expire.",
    "too_large": "The selection is bigger than the limit this server sets for one link.",
    "too_many_files": "There are too many files in one link.",
    "bad_name": "A file or folder name in the selection cannot be shared (special characters, too long or too deep).",
    "changed": "A file changed while it was being copied: try again.",
    "no_space": "The server has not enough free space for a snapshot right now.",
    "forbidden": "Only the owner of the space can publish a public link from it.",
    "not_found": "The files were not found, or public links are not turned on on this server.",
    "lifetime_cap": "This link already has the longest life it can have.",
    "not_active": "This link is no longer active.",
}


def explain(r: httpx.Response) -> str:
    """The fixed text for a Files server refusal. `bad_request` keeps the server's own sentence (it names a limit, never a file)."""
    code, msg = "", ""
    try:
        e = (r.json() or {}).get("error") or {}
        code, msg = str(e.get("code") or ""), str(e.get("message") or "")
    except (ValueError, AttributeError):
        pass
    if code == "bad_request" and msg:
        return "The Files server refused the request: " + msg[:160].replace("`", "'")
    if code in _TEXT:
        return _TEXT[code]
    if r.status_code in (401, 403):
        return "The Files server refused this person's session."
    if r.status_code == 404:
        return _TEXT["not_found"]
    if r.status_code == 503:
        return _TEXT["scan_unavailable"]
    if r.status_code == 507:
        return _TEXT["no_space"]
    return f"The Files server could not do it (HTTP {r.status_code})."


# ── the client ──────────────────────────────────────────────────────────────

class Client:
    """One person's calls to the Files server."""

    def __init__(self, principal: Any, token: Optional[str] = None):
        if not configured():
            raise ShareError("ERI Share links are not set up on this server.")
        self.base = files_url()
        self.token = token or session_token(principal)

    async def req(self, method: str, path: str, **kw: Any) -> httpx.Response:
        try:
            extra = kw.pop("headers", None) or {}
            return await http.client().request(method, self.base + path, timeout=kw.pop("timeout", 60.0),
                                               headers={**extra, "Authorization": f"Bearer {self.token}"}, **kw)
        except httpx.TimeoutException:
            raise ShareError("The Files server did not answer in time.") from None
        except httpx.HTTPError as e:
            raise ShareError(f"The Files server is unreachable ({type(e).__name__}).") from None

    async def _json(self, r: httpx.Response) -> Dict[str, Any]:
        if r.status_code >= 400:
            raise ShareError(explain(r))
        try:
            j = r.json()
        except ValueError:
            raise ShareError("The Files server sent an unreadable answer.") from None
        return j if isinstance(j, dict) else {}

    async def spaces(self) -> List[Dict[str, Any]]:
        return list((await self._json(await self.req("GET", "/v1/files/spaces"))).get("spaces") or [])

    async def children(self, space: str, parent: str) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        after: Optional[str] = None
        for _ in range(TREE_PAGES):
            q: Dict[str, Any] = {"limit": 500, "parent": parent}
            if after:
                q["after"] = after
            page = await self._json(await self.req("GET", f"/v1/files/{space}/tree", params=q))
            out.extend(x for x in page.get("items") or [] if isinstance(x, dict))
            after = page.get("next")
            if not after:
                break
        return out

    async def resolve(self, ref: str, spaces: Optional[List[Dict[str, Any]]] = None) -> Tuple[Optional[Dict[str, Any]], str]:
        """`<space>/<path>` -> ({src, ref (the item id), name, size, space, is_dir}, "") or (None, why)."""
        parts = [p for p in (ref or "").strip().strip("/").split("/") if p]
        if len(parts) < 2:
            return None, f"«{_short(ref)}»: give the file as <space>/<path inside the space>."
        sps = spaces if spaces is not None else await self.spaces()
        sp = next((s for s in sps if str(s.get("name") or "") == parts[0]), None) or next(
            (s for s in sps if str(s.get("name") or "").casefold() == parts[0].casefold()), None)
        if sp is None or not sp.get("root"):
            return None, f"«{_short(parts[0])}» is not a space you can read in ERI Files."
        space, cur, found = str(sp["name"]), str(sp["root"]), None
        for seg in parts[1:]:
            kids = await self.children(space, cur)
            found = next((k for k in kids if k.get("name") == seg), None) or next(
                (k for k in kids if str(k.get("name") or "").casefold() == seg.casefold()), None)
            if found is None:
                return None, f"«{_short(ref)}» was not found in ERI Files."
            cur = str(found["id"])
        assert found is not None
        return {"src": "eri", "ref": str(found["id"]), "name": str(found.get("name") or parts[-1]),
                "size": int(found.get("size") or 0), "space": space, "is_dir": bool(found.get("is_dir"))}, ""

    async def create(self, body: Dict[str, Any]) -> Dict[str, Any]:
        return await self._json(await self.req("POST", "/v1/share-links", json=body, timeout=900.0))

    async def mine_active(self) -> List[Dict[str, Any]]:
        """The caller's OWN live links (the server also lists those of spaces the caller manages: not shown here)."""
        rows = (await self._json(await self.req("GET", "/v1/share-links"))).get("shares") or []
        return [s for s in rows if isinstance(s, dict) and s.get("mine") and s.get("state") == "active"]

    async def revoke(self, share_id: str) -> None:
        r = await self.req("DELETE", f"/v1/share-links/{share_id}")
        if r.status_code in (200, 204, 404):
            return
        raise ShareError(explain(r))


def _short(s: str, n: int = 60) -> str:
    return "".join(c for c in str(s or "") if c.isprintable())[:n]


def link_of(made: Dict[str, Any]) -> str:
    """The full link, or the path on the gateway when the Files server has no public address configured."""
    url = made.get("url")
    if isinstance(url, str) and url:
        return url
    return str(made.get("url_path") or "")
