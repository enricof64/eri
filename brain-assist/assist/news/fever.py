# SPDX-License-Identifier: AGPL-3.0-only
"""FreshRSS through its Fever API (`/api/fever.php`).

Why Fever and not the Google Reader API: one endpoint, one key (no login
round trip and no write token), `since_id` for an incremental read and
`unread_item_ids` for the read state — everything ERI News needs.
The key is `md5("<user>:<api password>")` (FreshRSS → Profile → API password).

Credentials are the CALLER's `freshrss` connector (per person, from the
mem0-api registry, never from a parameter). The URL is typed by the person,
so every request goes through `netguard` like an MCP server: the LAN is
allowed only through `MCP_ALLOWED_NETWORKS` / `MCP_ALLOWED_HOSTS`, the
connection goes to the vetted address, redirects are refused.
"""
from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

import httpx

from .. import docstores, http
from ..mcp_client import netguard

log = logging.getLogger("brain-assist.news")

PAGE = 50            # Fever returns at most 50 items per call


class FeverError(Exception):
    """FreshRSS unreachable, refused or blocked; the text has no secret."""


@dataclass(frozen=True)
class Conf:
    url: str
    api_key: str


async def conf(user_id: str) -> Optional[Conf]:
    """The person's FreshRSS, None when they have not linked one."""
    d = await docstores._connection("freshrss")
    c = (d.get("users") or {}).get(user_id) or {}
    if not isinstance(c, dict):
        return None
    url, user, pwd = (str(c.get(k) or "").strip() for k in ("url", "user", "api_password"))
    if not (url and user and pwd):
        return None
    return Conf(url.rstrip("/"), hashlib.md5(f"{user}:{pwd}".encode()).hexdigest())


async def call(c: Conf, query: str, timeout: float = 30.0) -> Dict[str, Any]:
    """One Fever call: `query` is the part after `?api` (e.g. `&items&since_id=5`)."""
    url = f"{c.url}/api/fever.php?api{query}"
    try:
        target = await netguard.vet(url)
    except netguard.BlockedURL as e:
        raise FeverError(f"FreshRSS URL refused: {e}")
    purl, hdrs, ext = target.pinned()
    try:
        r = await http.client().post(purl, headers=hdrs, extensions=ext or None,
                                     data={"api_key": c.api_key}, timeout=timeout)
    except httpx.HTTPError as e:
        raise FeverError(f"FreshRSS unreachable ({type(e).__name__})")
    if 300 <= r.status_code < 400:
        raise FeverError("FreshRSS answered with a redirect (not followed)")
    if r.status_code >= 400:
        raise FeverError(f"FreshRSS HTTP {r.status_code}")
    try:
        d = r.json()
    except ValueError:
        raise FeverError("FreshRSS did not answer JSON (is the API enabled?)")
    if not isinstance(d, dict) or int(d.get("auth") or 0) != 1:
        raise FeverError("FreshRSS refused the credentials (user / API password)")
    return d


async def feeds(c: Conf) -> Dict[int, str]:
    d = await call(c, "&feeds")
    return {int(f["id"]): str(f.get("title") or "") for f in d.get("feeds") or []
            if isinstance(f, dict) and "id" in f}


async def items_since(c: Conf, since_id: int, limit: int) -> List[Dict[str, Any]]:
    """Items with id > since_id, oldest first, at most `limit`."""
    out: List[Dict[str, Any]] = []
    cur = since_id
    while len(out) < limit:
        batch = (await call(c, f"&items&since_id={int(cur)}")).get("items") or []
        batch = [i for i in batch if isinstance(i, dict) and int(i.get("id") or 0) > cur]
        if not batch:
            break
        batch.sort(key=lambda i: int(i["id"]))
        out.extend(batch)
        cur = int(batch[-1]["id"])
        if len(batch) < PAGE:
            break
    return out[:limit]


async def items_by_ids(c: Conf, ids: List[int]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for i in range(0, len(ids), PAGE):
        chunk = ",".join(str(int(x)) for x in ids[i:i + PAGE])
        out.extend(x for x in (await call(c, f"&items&with_ids={chunk}")).get("items") or []
                   if isinstance(x, dict))
    return out


async def unread_ids(c: Conf) -> List[int]:
    raw = (await call(c, "&unread_item_ids")).get("unread_item_ids") or ""
    return [int(x) for x in str(raw).split(",") if x.strip().isdigit()]


async def mark(c: Conf, item_id: int, read: bool) -> None:
    await call(c, f"&mark=item&as={'read' if read else 'unread'}&id={int(item_id)}", timeout=10)
