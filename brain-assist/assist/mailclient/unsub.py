# SPDX-License-Identifier: MPL-2.0
"""The unsubscribe assistant of ERI Mail (M9 slice 4): what a message's own headers offer, and the two ways to use it.

`List-Unsubscribe` (RFC 2369) lists `<https://...>` and/or `<mailto:...>`; `List-Unsubscribe-Post: List-Unsubscribe=One-Click`
(RFC 8058) says the https address takes a bare POST. Rules, all closed by default:

* only `https` and `mailto` are used; plain `http`, other schemes, a user-info part or an address that is not public are refused;
* nothing happens by itself: the reader only SHOWS the offer (the host it would call, or the address it would write to); the
  person's click on one named method is the approval, one message and one method at a time (no bulk, no «all newsletters»);
* the one-click POST carries no cookie, no referrer and no mail content: the fixed body `List-Unsubscribe=One-Click`, the address
  pinned after a public-address check, redirects never followed, a short timeout and the answer's body never read;
* the `mailto:` way never writes the message itself: it makes a draft card the person reads and sends like any message.
"""
from __future__ import annotations

import os
import re
from typing import Any, Dict, List, Optional
from urllib.parse import parse_qs, unquote, urlsplit

import httpx

from ..mcp_client import netguard

_ANGLE = re.compile(r"<([^<>\s]{1,2000})>")
_ADDR = re.compile(r"^[^\s@<>\",;:]{1,64}@[^\s@<>\",;:]{1,190}$")
ONE_CLICK_BODY = "List-Unsubscribe=One-Click"
TIMEOUT_S = 10.0


def enabled() -> bool:
    return (os.getenv("MAIL_UNSUBSCRIBE_ENABLED") or "").strip().lower() in ("1", "true", "yes", "on")


def parse(headers: Dict[str, str]) -> Dict[str, Any]:
    """`{https: url|None, mailto: {to, subject}|None, one_click: bool, host: str}` from the message headers (any case)."""
    h = {str(k).lower(): str(v) for k, v in (headers or {}).items()}
    https: Optional[str] = None
    mailto: Optional[Dict[str, str]] = None
    for raw in _ANGLE.findall(h.get("list-unsubscribe", "")):
        try:
            u = urlsplit(raw)
        except ValueError:
            continue
        sch = u.scheme.lower()
        if sch == "https" and https is None and u.hostname and not u.username and not u.password and len(raw) <= 2000:
            https = raw
        elif sch == "mailto" and mailto is None:
            to = unquote(u.path).strip().lower()
            if _ADDR.match(to) and "," not in to:
                subj = " ".join((parse_qs(u.query).get("subject") or [""])[0].split())[:200]
                mailto = {"to": to, "subject": subj or "unsubscribe"}
    post = h.get("list-unsubscribe-post", "").replace(" ", "").lower()
    one_click = bool(https) and post == "list-unsubscribe=one-click"
    return {"https": https, "mailto": mailto, "one_click": one_click, "host": (urlsplit(https).hostname or "") if https else ""}


def offer(headers: Dict[str, str]) -> Dict[str, Any]:
    """What the reader shows: the methods by name, with the host or address each would use. Never a full URL (it may carry a token)."""
    p = parse(headers)
    methods: List[Dict[str, str]] = []
    if p["one_click"]:
        methods.append({"method": "one_click", "host": p["host"]})
    if p["mailto"]:
        methods.append({"method": "mailto", "to": p["mailto"]["to"]})
    return {"methods": methods, "link_only": bool(p["https"]) and not p["one_click"], "host": p["host"]}


class Refused(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


async def one_click(url: str, *, transport: Optional[httpx.AsyncBaseTransport] = None) -> Dict[str, Any]:
    """POST the fixed one-click body to `url` (an https address taken from the message's own header). `{status: done|redirect|refused|error}`."""
    if urlsplit(url).scheme.lower() != "https":
        raise Refused("mail.unsubscribe_bad_url", "only https addresses are used")
    try:
        target = await netguard.vet(url, allowlist=False)
    except netguard.BlockedURL:
        raise Refused("mail.unsubscribe_blocked", "that address is not a public one: nothing was sent") from None
    pinned, extra, ext = target.pinned()
    headers = {**extra, "Content-Type": "application/x-www-form-urlencoded", "User-Agent": "ERI-Mail-Unsubscribe", "Accept": "*/*"}
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT_S, follow_redirects=False, trust_env=False, cookies=None, transport=transport) as cl:
            async with cl.stream("POST", pinned, content=ONE_CLICK_BODY.encode(), headers=headers, extensions=ext) as r:
                code = r.status_code                            # the answer's body is never read
    except (httpx.TimeoutException, httpx.TransportError):
        return {"status": "error"}
    if 200 <= code < 300:
        return {"status": "done"}
    if 300 <= code < 400:
        return {"status": "redirect"}                          # not followed: the sender must answer the POST itself
    return {"status": "refused" if code in (400, 401, 403, 404, 405, 410) else "error", "code": code}
