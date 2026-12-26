# SPDX-License-Identifier: MPL-2.0
"""Which of the person's own addresses a message was written TO, decided by the message and not by whoever collected it.

A work alias forwarded to a Gmail box is read through Gmail, but it belongs to the work identity: the unified inbox shows it
under that account (the coloured dot), and a reply defaults to the identity it was addressed to. The cascade, first hit wins:

1. `To`, then `Cc`: an address that is one of the identities (or its aliases);
2. `X-Original-To`, `Delivered-To`, `Envelope-To`, `X-Forwarded-To` (what the final delivery agent wrote, which survives a forward
   and a Bcc, where the visible headers do not).

Addresses compare lower-case; a `+tag` suffix is ignored (`erin+bills@example.com` is `erin@example.com`). Pure and offline:
`identities` maps an account id to the addresses it answers to, and nothing here reads mail from a provider.
"""
from __future__ import annotations

from email.utils import getaddresses
from typing import Dict, Iterable, List, Mapping, Optional, Tuple

DELIVERY_HEADERS = ("x-original-to", "delivered-to", "envelope-to", "x-forwarded-to")
VISIBLE_HEADERS = ("to", "cc")


def _norm(addr: str) -> str:
    a = (addr or "").strip().strip("<>").lower()
    local, sep, domain = a.partition("@")
    return (local.split("+", 1)[0] + sep + domain) if sep else a


def _addresses(value: str) -> List[str]:
    return [_norm(a) for _n, a in getaddresses([value or ""]) if a]


def match_recipient(headers: Mapping[str, str], identities: Mapping[str, Iterable[str]]) -> Optional[Tuple[str, str]]:
    """`(account id, the address that matched)`, or None when no header names one of the identities."""
    owner: Dict[str, str] = {}
    for acc, addrs in identities.items():
        for a in addrs:
            owner.setdefault(_norm(a), acc)
    low = {k.lower(): v for k, v in headers.items()}
    for group in (VISIBLE_HEADERS, DELIVERY_HEADERS):
        for h in group:
            for a in _addresses(low.get(h, "")):
                if a in owner:
                    return owner[a], a
    return None


def account_by_recipient(headers: Mapping[str, str], identities: Mapping[str, Iterable[str]]) -> Optional[str]:
    """The account id the message was addressed to, or None when no header names one of the identities."""
    hit = match_recipient(headers, identities)
    return hit[0] if hit else None


def reply_identity(headers: Mapping[str, str], identities: Mapping[str, Iterable[str]], default: str) -> str:
    """The identity a reply is sent from: the one the message was addressed to, else `default` (the mailbox that holds it)."""
    return account_by_recipient(headers, identities) or default


def identity_map(boxes: Iterable[object], aliases_of) -> Dict[str, List[str]]:
    """{mailbox id: the addresses it answers to}: its own address (and the twin's), plus the send-as addresses the person listed for it
    (`aliases_of(box)`, from the mailbox's settings). An archive from a file or an agent mailbox is not an identity of the person."""
    out: Dict[str, List[str]] = {}
    for b in boxes:
        if getattr(b, "is_agent", False) or getattr(b, "is_file", False):
            continue
        acc = getattr(b, "acc", None)
        twin = getattr(getattr(acc, "twin", None), "email", "") or ""
        addrs = [a for a in [getattr(b, "address", "") or "", twin] + list(aliases_of(b) or []) if a]
        if addrs:
            out[b.id] = list(dict.fromkeys(addrs))
    return out


def headers_of(to: Iterable[str], cc: Iterable[str], extra: Optional[Mapping[str, str]] = None) -> Dict[str, str]:
    """The header map `account_by_recipient` reads, from the envelope lists (and the delivery headers when a full message is at hand)."""
    h = {k.lower(): v for k, v in (extra or {}).items()}
    h["to"], h["cc"] = ", ".join(to), ", ".join(cc)
    return h
