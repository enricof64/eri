# SPDX-License-Identifier: MPL-2.0
"""The sender card and the recipient suggestions of ERI Mail (M9 slices 2 and 3): what the person's own address book says about an
address. Read only: nothing is created in the address book, and addresses are taken ONLY from contacts the person already has, never
from message bodies. The address book is asked as the person (`brain.contacts` / `brain.contact`, sensitive notes left out)."""
from __future__ import annotations

import asyncio
import os
import re
from typing import Any, Dict, Iterable, List, Optional

from .. import brain
from ..errors import ApiError

_ADDR = re.compile(r"^[^\s@<>\",;:]{1,64}@[^\s@<>\",;:]{1,190}$")
_FIND = re.compile(r"[^\s@<>\",;:()]{1,64}@[^\s@<>\",;:()]{1,190}")
ASK_S = 6.0
MAX_SUGGEST = 8
MAX_CANDIDATES = 3


def enabled() -> bool:
    return (os.getenv("MAIL_CONTACTS_ENABLED") or "").strip().lower() in ("1", "true", "yes", "on")


def clean_address(v: str) -> str:
    a = (v or "").strip().lower()
    return a if _ADDR.match(a) else ""


def _strings(x: Any, depth: int = 0) -> Iterable[str]:
    if depth > 6:
        return
    if isinstance(x, str):
        yield x
    elif isinstance(x, dict):
        for v in x.values():
            yield from _strings(v, depth + 1)
    elif isinstance(x, (list, tuple)):
        for v in x:
            yield from _strings(v, depth + 1)


def addresses_of(detail: Dict[str, Any]) -> List[str]:
    """The e-mail addresses written in the `fields` of a contact (and its own `email`), lower case, in order, without duplicates."""
    found: List[str] = []
    srcs = [detail.get("fields"), (detail.get("contact") or {}).get("email") if isinstance(detail.get("contact"), dict) else None, detail.get("email")]
    for s in srcs:
        for t in _strings(s):
            for m in _FIND.findall(t):
                a = clean_address(m)
                if a and a not in found:
                    found.append(a)
    return found


def _name(c: Dict[str, Any]) -> str:
    return str(c.get("complete_name") or c.get("name") or " ".join(x for x in (c.get("first_name"), c.get("last_name")) if x) or "")[:120].strip()


def _last_date(detail: Dict[str, Any]) -> str:
    best = ""
    for a in detail.get("activities") or []:
        if isinstance(a, dict):
            d = str(a.get("happened_at") or "")[:10]
            if re.fullmatch(r"\d{4}-\d{2}-\d{2}", d) and d > best:
                best = d
    return best


def _card(detail: Dict[str, Any], c: Dict[str, Any]) -> Dict[str, Any]:
    base = detail.get("contact") if isinstance(detail.get("contact"), dict) else c
    info = base.get("information") if isinstance(base.get("information"), dict) else {}
    career = info.get("career") or {}
    company = str(career.get("company") or base.get("company") or "")[:120]
    job = str(career.get("job") or base.get("job") or "")[:120]
    return {"id": c.get("id"), "name": _name(base) or _name(c), "company": company, "job": job, "last_interaction": _last_date(detail),
            "notes": len([n for n in (detail.get("notes") or []) if isinstance(n, dict)]),
            "tags": [str((t.get("name") if isinstance(t, dict) else t) or "")[:40] for t in (detail.get("tags") or [])][:6]}


async def sender_card(uid: str, address: str, pinned: Optional[str] = None) -> Dict[str, Any]:
    """`{address, known, contact?, category?}`. `known` is True only when a contact of THIS person lists exactly this address;
    None when the address book cannot be asked right now (a missing answer is not «unknown sender»)."""
    addr = clean_address(address)
    if not addr:
        raise ApiError(400, "mail.bad_address", "not an address")
    out: Dict[str, Any] = {"address": addr, "known": False}
    if pinned:
        out["category"] = pinned
    try:
        rows = ((await asyncio.wait_for(brain.contacts(uid, addr, limit=MAX_CANDIDATES), ASK_S)) or {}).get("contacts") or []
        for c in [r for r in rows if isinstance(r, dict) and r.get("id") is not None][:MAX_CANDIDATES]:
            detail = await asyncio.wait_for(brain.contact(uid, int(c["id"])), ASK_S)
            if addr in addresses_of(detail or {}):
                out.update(known=True, contact=_card(detail or {}, c))
                break
    except (asyncio.TimeoutError, ApiError, ValueError, TypeError):
        out["known"] = None
    return out


async def suggest(uid: str, q: str) -> List[Dict[str, Any]]:
    """Contacts of THIS person matching `q` that have at least one address: `[{id, name, addresses}]`, at most MAX_SUGGEST."""
    q = " ".join((q or "").split())[:80]
    if len(q) < 2:
        return []
    try:
        rows = ((await asyncio.wait_for(brain.contacts(uid, q, limit=MAX_SUGGEST), ASK_S)) or {}).get("contacts") or []
        rows = [r for r in rows if isinstance(r, dict) and r.get("id") is not None][:MAX_SUGGEST]
        details = await asyncio.gather(*(asyncio.wait_for(brain.contact(uid, int(r["id"])), ASK_S) for r in rows), return_exceptions=True)
    except (asyncio.TimeoutError, ApiError, ValueError, TypeError):
        return []
    out = []
    for r, d in zip(rows, details):
        if isinstance(d, BaseException) or not isinstance(d, dict):
            continue
        addrs = addresses_of(d)
        if addrs:
            out.append({"id": r["id"], "name": _name(d.get("contact") if isinstance(d.get("contact"), dict) else r) or _name(r), "addresses": addrs[:5]})
    return out
