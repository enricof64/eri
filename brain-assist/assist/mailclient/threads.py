# SPDX-License-Identifier: MPL-2.0
"""Conversation grouping (ERI Mail M2a): which messages of one mailbox are one conversation.

A conversation has a KEY (`ckey`), stored on every message. The order of the rules:

1. **The provider's thread id**, when the provider has one (Gmail; the IMAP adapter derives one from the root
   Message-ID). It is trusted: `p:<id>`.
2. **Headers**, for a message without a provider id, or from a provider that does not group (IMAP adapter ids start
   with `m`/`s`, see `adapters/imap.py`): the conversation of a message this one answers (In-Reply-To, References),
   or of a message that already answered this one (it arrived first: out-of-order delivery).
3. **Normalised subject**, last resort: a reply (`Re:`, `Fwd:`, `AW:` ...) whose subject matches a stored message
   within `SUBJECT_WINDOW_DAYS` AND who shares at least one correspondent with it. A bare «Invoice» from a stranger
   never joins another «Invoice».
4. Otherwise a new conversation: `m:<hash of Message-ID>`, or `i:<hash of the provider id>` with no Message-ID.

Two conversations that turn out to be one (the reply that links two chains arrives last) are MERGED: the one with
the older first message keeps its key, the others are re-keyed. Everything here is a pure function over a small
`Lookup` protocol, so the rules are tested without a store.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import List, Protocol, Sequence, Set

SUBJECT_WINDOW_DAYS = 30
_RE_PREFIX = re.compile(r"^(?:\s*(?:re|fwd?|tr|r|aw|sv|vs|rv|antw|enc|rif|wg)(?:\[\d+\])?\s*:\s*)+", re.I)
_RE_TAG = re.compile(r"^(?:\s*\[[^\]]{1,30}\]\s*)+")             # «[list-name] Subject»
_MSGID = re.compile(r"<[^<>\s]{1,300}>")
_SAFE_KEY = re.compile(r"^[A-Za-z0-9_.:~=-]{1,300}$")


def norm_subject(s: str) -> str:
    """The subject without reply/forward prefixes and list tags, lower case, single spaces."""
    s = s or ""
    for _ in range(3):
        s2 = _RE_TAG.sub("", _RE_PREFIX.sub("", s))
        if s2 == s:
            break
        s = s2
    return re.sub(r"\s+", " ", s).strip().lower()[:200]


def is_reply_subject(s: str) -> bool:
    return bool(_RE_PREFIX.match(s or ""))


def message_ids(*headers: str) -> List[str]:
    """Every `<id>` of the given headers (In-Reply-To, References), lower case, in order, without duplicates."""
    out: List[str] = []
    for h in headers:
        for m in _MSGID.findall(h or ""):
            m = m.lower()
            if m not in out:
                out.append(m)
    return out[:50]


def safe_key(prefix: str, value: str, digest: str) -> str:
    """`prefix:value` when the value is made of URL-safe characters (the key travels in paths), else `prefix:` + the
    digest. A key is opaque to clients either way."""
    k = f"{prefix}:{value}"
    return k if _SAFE_KEY.match(k) else f"{prefix}:{digest}"


class Lookup(Protocol):
    """What the grouping needs to ask a mailbox. Every hash is the store's keyed hash: the lookup never sees text."""

    def keys_of_msgids(self, hashes: Sequence[str]) -> Set[str]:
        """Conversation keys of the stored messages whose own Message-ID hash is in `hashes`."""

    def keys_citing(self, own_hash: str) -> Set[str]:
        """Conversation keys of the stored messages that name `own_hash` in In-Reply-To/References."""

    def keys_by_subject(self, subject_hash: str, ts: int, window_s: int, people: Sequence[str]) -> Set[str]:
        """Keys of stored messages with this normalised-subject hash dated within the window of `ts` that have one of
        `people` (keyed hashes of addresses) among their correspondents."""


@dataclass
class Placement:
    key: str
    merge: List[str] = field(default_factory=list)      # other keys that are the same conversation: re-key them to `key`
    how: str = "new"                                    # provider | headers | cited | subject | new


def place(*, provider_thread: str, is_gmail: bool, own_hash: str, ref_hashes: Sequence[str], subject: str, ts: int,
          people: Sequence[str], fallback_id_hash: str, lookup: Lookup, subject_hash: str) -> Placement:
    """Decide the conversation of one incoming message."""
    hint = safe_key("p", provider_thread, fallback_id_hash) if provider_thread else ""
    if hint and is_gmail:
        return Placement(hint, how="provider")
    found: Set[str] = set()
    how = ""
    if ref_hashes:
        found |= lookup.keys_of_msgids(list(ref_hashes))
        how = "headers"
    if own_hash:
        cited = lookup.keys_citing(own_hash)
        if cited:
            found |= cited
            how = how or "cited"
    if not found and hint:
        return Placement(hint, how="provider")           # the IMAP adapter's own root id: a hint, used when nothing is stored
    if not found and subject and is_reply_subject(subject) and subject_hash and people:
        found = lookup.keys_by_subject(subject_hash, ts, SUBJECT_WINDOW_DAYS * 86400, list(people))
        how = "subject"
    if not found:
        return Placement(("m:" + own_hash) if own_hash else ("i:" + fallback_id_hash), how="new")
    keys = sorted(found)
    return Placement(keys[0], merge=keys[1:], how=how)
