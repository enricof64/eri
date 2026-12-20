# SPDX-License-Identifier: MPL-2.0
"""DAV service discovery (RFC 6764 + RFC 4791 / 6352), shared by CalDAV and CardDAV.

A person pastes the address of a server (`https://dav.example`) or of a collection
(`https://dav.example/alice/contacts/`) and ERI finds the rest:

    1. the URL itself          PROPFIND Depth:0  -> home-set, principal or a collection
    2. /.well-known/<service>  RFC 6764 §6, redirects followed by hand, same origin only
    3. current-user-principal  PROPFIND on the principal -> calendar-home-set /
                               addressbook-home-set
    4. (CardDAV) the address books under the home, PROPFIND Depth:1

It replaces the guess `brain_core.connectors.caldav` used to make: «a URL that does not
contain `/dav/` is Nextcloud, append `/remote.php/dav`» (SPEC §784.1). That guess stays as
the LAST resort, so an existing install whose server does not answer discovery behaves as
before.

Rules that matter for a URL typed by a person (SPEC §784.2e):
- every URL goes through `brain_core.netguard` first (mode `warn` or `enforce` per kind);
- the password is sent only to the origin the person typed: a redirect or a home-set
  pointing at another origin is refused, never followed;
- no redirect is followed by the HTTP client; at most 5 hops by hand;
- errors name the host and the failed step, never the URL, the user or the password;
- responses are capped (2 MB) and refused when they carry a DTD/entity declaration.

Blocking on purpose (stdlib + httpx): the async callers use `aensure`, the sync endpoints
`ensure`. Results are cached per (kind, url, user); the cache never holds the password.
"""
from __future__ import annotations

import asyncio
import logging
import os
import threading
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple
from urllib.parse import urljoin, urlsplit, urlunsplit

import httpx

from . import netguard

log = logging.getLogger("brain_core.dav")

KINDS = ("caldav", "carddav")
NS_DAV = "{DAV:}"
NS_CAL = "{urn:ietf:params:xml:ns:caldav}"
NS_CARD = "{urn:ietf:params:xml:ns:carddav}"
HOME_PROP = {"caldav": NS_CAL + "calendar-home-set", "carddav": NS_CARD + "addressbook-home-set"}
COLLECTION_TYPE = {"caldav": NS_CAL + "calendar", "carddav": NS_CARD + "addressbook"}
MAX_BODY = 2_000_000
MAX_HOPS = 5
TTL_OK_S = 600.0
TTL_FAIL_S = 120.0

_PROPFIND = (
    '<?xml version="1.0" encoding="utf-8"?>'
    '<d:propfind xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav" '
    'xmlns:card="urn:ietf:params:xml:ns:carddav"><d:prop>'
    "<d:current-user-principal/><d:resourcetype/><d:displayname/>"
    "<c:calendar-home-set/><card:addressbook-home-set/></d:prop></d:propfind>")


class DavError(Exception):
    """Discovery failed; the message is safe to show and to log. `code` is a stable
    machine word for the UI (`refused_address`, `bad_credentials`, `no_service`,
    `unreachable`, `timeout`, `other`)."""

    def __init__(self, message: str, code: str = "other"):
        super().__init__(message)
        self.code = code


def reason_code(e: Exception) -> str:
    return getattr(e, "code", "other")


@dataclass
class Resource:
    url: str                          # absolute
    types: frozenset = frozenset()    # clark names of the resourcetype children
    name: str = ""
    principal: str = ""               # absolute, from current-user-principal
    home: str = ""                    # absolute, from the home-set property of `kind`


@dataclass
class Found:
    kind: str
    home: str = ""                    # collection home (calendars / address books), trailing slash
    principal: str = ""
    via: str = ""                     # url | well-known | principal | collection
    collections: List[Tuple[str, str]] = field(default_factory=list)   # [(absolute url, name)]


# ── transport ──────────────────────────────────────────────────────────────────────────
def _origin(url: str) -> Tuple[str, str, int]:
    p = urlsplit(url)
    scheme = (p.scheme or "").lower()
    return scheme, (p.hostname or "").lower(), p.port or (443 if scheme == "https" else 80)


def _slash(url: str) -> str:
    """Trailing slash on the PATH (a query string, if any, stays where it is)."""
    p = urlsplit(url)
    if p.path.endswith("/"):
        return url
    return urlunsplit((p.scheme, p.netloc, p.path + "/", p.query, p.fragment))


def _propfind(client: httpx.Client, url: str, depth: str, auth: httpx.BasicAuth, kind: str,
              origin: Tuple[str, str, int]) -> Optional[Tuple[str, List[Resource]]]:
    """PROPFIND with redirects followed by hand. Returns (final url, resources), or None
    when the server says «nothing here» (404/405/501...). 401/403 raise: a refused
    password is a result, not a reason to try the next candidate."""
    cur = url
    for _hop in range(MAX_HOPS + 1):
        try:
            netguard.guard_sync(cur, kind)
        except netguard.BlockedURL as e:
            raise DavError(f"{urlsplit(cur).hostname or '?'}: address refused ({e})", "refused_address")
        try:
            r = client.request("PROPFIND", cur, content=_PROPFIND, auth=auth, follow_redirects=False,
                               headers={"Depth": depth, "Content-Type": "application/xml; charset=utf-8"})
        except httpx.TimeoutException:
            raise DavError(f"{urlsplit(cur).hostname or '?'}: no answer in time", "timeout")
        except httpx.HTTPError as e:
            raise DavError(f"{urlsplit(cur).hostname or '?'}: not reachable ({type(e).__name__})", "unreachable")
        if r.status_code in (301, 302, 303, 307, 308):
            nxt = urljoin(cur, r.headers.get("location", ""))
            if _origin(nxt) != origin:
                raise DavError("the server redirects to another address: use that address directly")
            cur = nxt
            continue
        if r.status_code in (401, 403):
            raise DavError("the server refused the credentials", "bad_credentials")
        if r.status_code != 207:
            return None
        return cur, _parse(r.content, cur, kind)
    raise DavError("too many redirects")


def _parse(body: bytes, base: str, kind: str) -> List[Resource]:
    if len(body) > MAX_BODY:
        raise DavError("the answer is too large")
    head = body[:4096].upper()
    if b"<!DOCTYPE" in head or b"<!ENTITY" in body.upper():
        raise DavError("the answer carries a DTD: refused")
    try:
        root = ET.fromstring(body)
    except ET.ParseError:
        return []
    out: List[Resource] = []
    for resp in root.iter(NS_DAV + "response"):
        href = (resp.findtext(NS_DAV + "href") or "").strip()
        if not href:
            continue
        res = Resource(url=urljoin(base, href))
        types: set = set()
        for ps in resp.findall(NS_DAV + "propstat"):
            status = ps.findtext(NS_DAV + "status") or ""
            if " 200 " not in f"{status} ":
                continue
            prop = ps.find(NS_DAV + "prop")
            if prop is None:
                continue
            rt = prop.find(NS_DAV + "resourcetype")
            if rt is not None:
                types.update(c.tag for c in rt)
            res.name = (prop.findtext(NS_DAV + "displayname") or res.name).strip()
            cup = prop.find(NS_DAV + "current-user-principal")
            if cup is not None and (cup.findtext(NS_DAV + "href") or "").strip():
                res.principal = urljoin(base, cup.findtext(NS_DAV + "href").strip())
            hs = prop.find(HOME_PROP[kind])
            if hs is not None and (hs.findtext(NS_DAV + "href") or "").strip():
                res.home = urljoin(base, hs.findtext(NS_DAV + "href").strip())
        res.types = frozenset(types)
        out.append(res)
    return out


# ── discovery ──────────────────────────────────────────────────────────────────────────
def _candidates(url: str, kind: str) -> List[Tuple[str, str]]:
    p = urlsplit(url)
    origin = f"{p.scheme}://{p.netloc}"
    well_known = (f"{origin}/.well-known/{kind}", "well-known")
    if p.path.strip("/"):
        return [(_slash(url), "url"), well_known]
    return [well_known, (_slash(url), "url")]


def discover(kind: str, url: str, user: str, password: str, *,
             client: Optional[httpx.Client] = None, timeout: float = 10.0) -> Found:
    """Find the collection home (and, for CardDAV, the address books) behind `url`.
    Raises `DavError`; never returns a half result."""
    if kind not in KINDS:
        raise ValueError(kind)
    url = (url or "").strip()
    if not url:
        raise DavError("no address")
    if urlsplit(url).scheme not in ("http", "https") or not urlsplit(url).hostname:
        raise DavError("the address must start with http:// or https://")
    origin = _origin(url)
    own = client is None
    c = client or httpx.Client(timeout=timeout)
    auth = httpx.BasicAuth(user, password)
    host = origin[1]
    try:
        for cand, via in _candidates(url, kind):
            got = _propfind(c, cand, "0", auth, kind, origin)
            if got is None:
                continue
            final, items = got
            first = items[0] if items else None
            if first is None:
                continue
            # a) the URL is already an address book / calendar
            if COLLECTION_TYPE[kind] in first.types:
                return Found(kind, home=_slash(first.url).rsplit("/", 2)[0] + "/" if kind == "caldav"
                             else _slash(first.url), principal=first.principal, via="collection",
                             collections=[(_slash(first.url), first.name)])
            home = first.home
            principal = first.principal
            if not home and principal:
                if _origin(principal) != origin:
                    raise DavError("the principal is on another address: refused")
                got2 = _propfind(c, principal, "0", auth, kind, origin)
                if got2 and got2[1]:
                    home = got2[1][0].home
            if not home:
                continue
            if _origin(home) != origin:
                raise DavError("the collection home is on another address: refused")
            found = Found(kind, home=_slash(home), principal=principal, via=via)
            if kind == "carddav":
                got3 = _propfind(c, found.home, "1", auth, kind, origin)
                if got3:
                    found.collections = [(_slash(r.url), r.name) for r in got3[1]
                                         if COLLECTION_TYPE[kind] in r.types
                                         and _origin(r.url) == origin]
            return found
    finally:
        if own:
            c.close()
    raise DavError(f"{host}: no {kind} service found (tried the address and /.well-known/{kind})", "no_service")


def pick_collection(found: Found, wanted: str = "") -> Tuple[str, str]:
    """(url, name) of the address book to use. `wanted` is a name or the last path
    segment; empty = the only one, else `contacts`/`default`, else the first."""
    cols = found.collections
    if not cols:
        raise DavError("the server has no address book for this account")
    w = (wanted or "").strip().strip("/").lower()
    if w:
        for u, n in cols:
            if w in (n.lower(), u.rstrip("/").rsplit("/", 1)[-1].lower()):
                return u, n
        raise DavError("no address book with that name")
    if len(cols) == 1:
        return cols[0]
    for u, n in cols:
        if u.rstrip("/").rsplit("/", 1)[-1].lower() in ("contacts", "default", "addressbook") \
                or n.lower() in ("contacts", "default"):
            return u, n
    return cols[0]


# ── cache ──────────────────────────────────────────────────────────────────────────────
_LOCK = threading.Lock()
_CACHE: Dict[Tuple[str, str, str], Tuple[float, Optional[Found], str]] = {}


def _key(kind: str, url: str, user: str) -> Tuple[str, str, str]:
    return kind, (url or "").strip().rstrip("/"), (user or "").strip()


def cached(kind: str, url: str, user: str) -> Optional[Found]:
    """What discovery found, or None (not run, failed, expired). Pure: never does I/O,
    so the sync URL helpers of `connectors.caldav` can consult it."""
    with _LOCK:
        hit = _CACHE.get(_key(kind, url, user))
    return hit[1] if hit and hit[0] > time.monotonic() else None


def forget(kind: str = "", url: str = "", user: str = "") -> None:
    with _LOCK:
        if not kind:
            _CACHE.clear()
        else:
            _CACHE.pop(_key(kind, url, user), None)


def nextcloud_features(home: str, flavor: str = "") -> Dict[str, bool]:
    """What this CalDAV/CardDAV server has that only Nextcloud (sabre/dav and its apps) has: shared lists
    (`oc:share`) and who-changed-it (OCS Activity). SPEC §989.

    `flavor` is what the person said in their connector: `nextcloud` = yes, `generic` = no. Empty or `auto`
    reads the address of the calendar home: Nextcloud's `/remote.php/dav/` (the layout ERI assumes for a plain
    URL, and what discovery answers on a real Nextcloud) = yes, any other path (Radicale, Baikal, SOGo, iCloud)
    = no. So an install that never set a flavor behaves exactly as it always did."""
    f = (flavor or "").strip().lower()
    if f == "generic":
        nc = False
    elif f == "nextcloud":
        nc = True
    else:
        nc = "/remote.php/dav/" in f"{urlsplit(home or '').path.rstrip('/')}/"
    return {"sharing": nc, "attribution": nc}


def explicit_dav_path(url: str) -> bool:
    """`/dav/` in the PATH only (a host called `dav` is not a DAV path). For CalDAV such
    a URL is an explicit collection home and is used as typed, as it always was."""
    return "/dav/" in f"{urlsplit((url or '').strip()).path.rstrip('/')}/"


def disabled() -> bool:
    return os.getenv("DAV_DISCOVERY", "on").strip().lower() in ("off", "0", "false", "no")


def resolve(kind: str, url: str, user: str, password: str) -> Tuple[Optional[Found], str]:
    """(found, reason). Runs discovery once per TTL and remembers the outcome, failures
    too (shorter). `reason` is empty on success, else a short sentence that is safe to
    show: it names the host and the step, never the URL, the user or the password.
    Never raises: a caller that gets `found is None` keeps its legacy rule, so nothing
    that worked stops working."""
    if kind not in KINDS or not (url or "").strip():
        return None, "no address"
    if disabled() or (kind == "caldav" and explicit_dav_path(url)):
        return None, "discovery not applicable"
    k = _key(kind, url, user)
    with _LOCK:
        hit = _CACHE.get(k)
    if hit and hit[0] > time.monotonic():
        return hit[1], hit[2]
    found: Optional[Found] = None
    why = ""
    try:
        found = discover(kind, url, user, password)
    except DavError as e:
        why = str(e)
        log.info("dav discovery (%s): %s", kind, why)
    except Exception as e:  # noqa: BLE001 - discovery must never break the caller
        why = f"discovery failed ({type(e).__name__})"
        log.info("dav discovery (%s) failed: %s", kind, type(e).__name__)
    with _LOCK:
        _CACHE[k] = (time.monotonic() + (TTL_OK_S if found else TTL_FAIL_S), found, why)
    return found, why


def ensure(kind: str, url: str, user: str, password: str) -> Optional[Found]:
    return resolve(kind, url, user, password)[0]


async def aensure(kind: str, url: str, user: str, password: str) -> Optional[Found]:
    return (await asyncio.to_thread(resolve, kind, url, user, password))[0]
