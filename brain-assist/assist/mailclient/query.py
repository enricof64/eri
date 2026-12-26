# SPDX-License-Identifier: MPL-2.0
"""The search box as a small neutral AST (SPEC §941.2): `from:alice has:attachment after:2026-01-01 invoice`.

Parsed once, rendered by each adapter into its own language (Gmail `q`, IMAP SEARCH, SQL over the store). An
operator we do not know is plain text, never an error.
"""
from __future__ import annotations

import re
import shlex
from dataclasses import dataclass, field
from datetime import date
from typing import List, Optional

_OPS = {"from", "to", "subject", "in", "label", "has", "before", "after", "is", "category", "filename", "attachment"}


@dataclass
class Query:
    text: List[str] = field(default_factory=list)
    from_: List[str] = field(default_factory=list)
    to: List[str] = field(default_factory=list)
    subject: List[str] = field(default_factory=list)
    filename: List[str] = field(default_factory=list)      # words of an attachment's name
    att_text: List[str] = field(default_factory=list)      # words inside an attachment's TEXT (`attachment:`): the person's own index only
    container: Optional[str] = None
    has_attachment: bool = False
    has_invite: bool = False                  # `has:invite`: a calendar invitation (an `.ics` part, which the index knows by its name)
    everywhere: bool = False                  # `in:all` (or `in:anywhere`): every folder, spam and trash included
    before: Optional[str] = None              # ISO date
    after: Optional[str] = None
    unread: bool = False
    starred: bool = False
    important: bool = False
    category: Optional[str] = None

    def empty(self) -> bool:
        return not (self.text or self.from_ or self.to or self.subject or self.filename or self.att_text or self.container or self.has_attachment or self.has_invite or self.everywhere
                    or self.before or self.after or self.unread
                    or self.starred or self.important or self.category)


def _iso(v: str) -> Optional[str]:
    v = v.replace("/", "-")
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", v):
        return None
    try:
        return date.fromisoformat(v).isoformat()
    except ValueError:
        return None


def parse(s: str) -> Query:
    q = Query()
    try:
        words = shlex.split((s or "")[:500])
    except ValueError:                      # an unbalanced quote: split on spaces instead of failing
        words = (s or "")[:500].split()
    for w in words[:30]:
        op, sep, val = w.partition(":")
        op = op.lower()
        if not sep or op not in _OPS or not val:
            q.text.append(w)
            continue
        if op == "from":
            q.from_.append(val)
        elif op == "to":
            q.to.append(val)
        elif op == "subject":
            q.subject.append(val)
        elif op == "filename":
            q.filename.append(val)
        elif op == "attachment":
            q.att_text.append(val)
        elif op == "in" and val.lower() in ("all", "anywhere"):
            q.everywhere, q.container = True, None
        elif op in ("in", "label"):
            q.container, q.everywhere = val, False
        elif op == "has" and val.lower() == "attachment":
            q.has_attachment = True
        elif op == "has" and val.lower() == "invite":
            q.has_invite = True
        elif op == "is" and val.lower() == "unread":
            q.unread = True
        elif op == "is" and val.lower() in ("starred", "flagged"):
            q.starred = True
        elif op == "is" and val.lower() == "important":
            q.important = True
        elif op == "category" and val.lower() in ("people", "transactional", "notification", "newsletter", "promo", "spam", "unknown"):
            q.category = val.lower()
        elif op in ("before", "after") and _iso(val):
            setattr(q, op, _iso(val))
        else:
            q.text.append(w)                # unknown value of a known operator: plain text
    return q


def to_gmail(q: Query) -> str:
    """Gmail `q`. Values are quoted; nothing from the person reaches the string unquoted."""
    def quote(v: str) -> str:
        return '"' + v.replace('"', "") + '"'
    parts = [quote(t) if " " in t else t.replace('"', "") for t in q.text]
    parts += [f"from:{quote(v)}" for v in q.from_] + [f"to:{quote(v)}" for v in q.to]
    parts += [f"subject:{quote(v)}" for v in q.subject]
    parts += [f"filename:{quote(v)}" for v in q.filename]
    if q.has_attachment:
        parts.append("has:attachment")
    if q.has_invite:
        parts.append("filename:ics")
    if q.everywhere:
        parts.append("in:anywhere")
    if q.before:
        parts.append("before:" + q.before.replace("-", "/"))
    if q.after:
        parts.append("after:" + q.after.replace("-", "/"))
    if q.unread:
        parts.append("is:unread")
    if q.starred:
        parts.append("is:starred")
    if q.important:
        parts.append("is:important")
    return " ".join(p for p in parts if p)


def filename_terms(q: Query) -> List[str]:
    """Words of `filename:` as separate tokens for the `atts` column of the local index (names split on `.`, `_`, `-` there)."""
    out: List[str] = []
    for v in q.filename:
        out += re.findall(r"[\w]{2,}", v.lower())
    if q.has_invite:
        out.append("ics")
    return out[:12]


def att_terms(q: Query) -> List[str]:
    """Words of `attachment:` for the attachment-text index (whole words; never sent to a provider)."""
    out: List[str] = []
    for v in q.att_text:
        out += re.findall(r"\w{2,40}", v.lower())
    return out[:12]


def fts_parts(q: Query) -> "tuple[List[str], List[str], List[str]]":
    """(words anywhere, words of `from:`, words of `subject:`) as separate tokens, for the local index."""
    def tok(vals: List[str]) -> List[str]:
        out: List[str] = []
        for v in vals:
            out += re.findall(r"[\w@.+-]{2,}", v.lower())
        return out[:12]
    return tok(q.text), tok(q.from_), tok(q.subject)
