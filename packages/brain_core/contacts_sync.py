# SPDX-License-Identifier: AGPL-3.0-only
"""Contacts sync plan: one CardDAV address book per person ⇄ that person's Monica.

`vdirsyncer` (its own container) does the syncing; this module decides WHAT it syncs,
from the connections people saved (`carddav` + `monica` in the registry), instead of from
one set of environment variables (SPEC §784.2c). mem0-api serves the result at
`/v1/internal/contacts/sync-plan` (service token, secrets in clear, like
`/v1/internal/connections/<service>`), and `vdirsyncer/syncer.py` renders the config.

Everything here is pure except `resolve_book`, which runs RFC 6764 discovery
(`brain_core.dav`, SSRF-guarded); tests inject their own resolver.

Rules:
- one pair per person, named `p_<sha1(user)[:10]>` (stable, opaque, no collisions): the
  sync state of a person survives a rename of the address book or of the server;
- a person without a Monica account, or whose Monica login e-mail is unknown, is SKIPPED
  with a reason, never paired with somebody else's: nobody's contacts reach another
  person's Monica;
- values with control characters are refused (they would break the config file);
- reasons never carry an address, a user or a password.
"""
from __future__ import annotations

import hashlib
import re
from typing import Any, Callable, Dict, Optional, Tuple
from urllib.parse import quote

from . import dav

DEFAULT_MONICA = "http://monica:80"
_EMAIL = re.compile(r"^[^\s/@\\]+@[^\s/@\\]+$")
_BAD = re.compile(r"[\x00-\x1f\x7f]")

Resolver = Callable[[str, str, str, str, str], Tuple[str, str]]   # url,user,pwd,book,flavor -> (book_url, reason)


def pair_name(owner: str) -> str:
    return "p_" + hashlib.sha1((owner or "").strip().lower().encode()).hexdigest()[:10]


def nextcloud_book(url: str, user: str) -> str:
    return f"{url.rstrip('/')}/remote.php/dav/addressbooks/users/{quote(user, safe='')}/contacts/"


def resolve_book(url: str, user: str, password: str, book: str = "", flavor: str = "") -> Tuple[str, str]:
    """(address-book URL, "") or ("", reason)."""
    found, why = dav.resolve("carddav", url, user, password)
    if found is not None:
        try:
            return dav.pick_collection(found, book)[0], ""
        except dav.DavError as e:
            return "", str(e)
    if (flavor or "").strip().lower() == "nextcloud":
        return nextcloud_book(url, user), ""
    return "", why or "no address book found"


def _clean(*vals: str) -> bool:
    return not any(_BAD.search(v or "") for v in vals)


def build_plan(carddav: Dict[str, Dict[str, Any]], monica: Dict[str, Dict[str, Any]], *,
               monica_url: str = DEFAULT_MONICA, resolver: Optional[Resolver] = None) -> Dict[str, Any]:
    resolver = resolver or resolve_book
    pairs, skipped = [], []

    def skip(owner: str, reason: str) -> None:
        skipped.append({"owner": owner, "reason": reason})

    for owner in sorted(carddav):
        c = carddav[owner] or {}
        url, user, pwd = (str(c.get(k) or "").strip() for k in ("url", "user", "password"))
        if not (url and user and pwd):
            skip(owner, "incomplete connection")
            continue
        m = monica.get(owner) or {}
        token = str(m.get("token") or "").strip()
        email = str(m.get("dav_email") or "").strip()
        if not token:
            skip(owner, "no Monica account linked")
            continue
        if not _EMAIL.match(email):
            skip(owner, "Monica login e-mail missing (Monica connection, field «E-mail del login Monica»)")
            continue
        if not _clean(url, user, pwd, token, email):
            skip(owner, "a value has control characters")
            continue
        a_url, why = resolver(url, user, pwd, str(c.get("addressbook") or ""), str(c.get("flavor") or ""))
        if not a_url:
            skip(owner, why or "address book not found")
            continue
        base = str(m.get("url") or monica_url or DEFAULT_MONICA).strip().rstrip("/")
        pairs.append({
            "name": pair_name(owner), "owner": owner,
            "a": {"url": a_url, "username": user, "password": pwd},
            "b": {"url": f"{base}/dav/addressbooks/{email}/contacts/", "username": email, "password": token},
            "conflict": "b wins" if str(c.get("master") or "").strip().lower() == "monica" else "a wins",
        })
    return {"pairs": pairs, "skipped": skipped}
