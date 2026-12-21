# SPDX-License-Identifier: MPL-2.0
"""What a narrowed MCP token may call (SPEC §65).

A token bound to a work space (and optionally one project) may also carry
``capabilities``: a subset of :data:`CAPABILITIES`. None = the token's role
decides alone, exactly as before. With a set, every request is matched to the
capability it needs (:func:`needed`) and refused (403 ``token.capability``)
when the token lacks it; a request that maps to nothing is refused too
(fail-closed), except what any client needs to know who it is.

The vocabulary is shared with eri-coding-mcp (``code.read``: graph and
coding-journal tools) and brain-assist's agent gateway (Phase 2 PR 7).
"""
from __future__ import annotations

import re
from typing import FrozenSet, Iterable, Optional

CAPABILITIES = ("memory.read", "memory.write", "tickets.read", "tickets.write",
                "docs.read", "docs.write", "code.read", "code.capture")

#: Always allowed: who am I, which spaces, health.
_ALWAYS = (re.compile(r"^/v1/me/?$"), re.compile(r"^/v1/spaces/?$"), re.compile(r"^/health"),
           re.compile(r"^/v1/mcp-tokens/verify/?$"))

_SPACE = r"/v1/spaces/[^/]+"
_RULES = (
    # (path regex, capability for reads, capability for writes)
    # SPEC §810: the coding-session capture routes, BEFORE the generic rule below. On a segment boundary,
    # like the front door: `/v1/capture` alone maps to nothing (denied), `/v1/capture/` and below to capture.
    #     # or a capture token would fall into memory.write.
    (re.compile(r"^/v1/capture/.*$"), "code.capture", "code.capture"),
    (re.compile(rf"^{_SPACE}/projects/[^/]+/docs(/.*)?$"), "docs.read", "docs.write"),
    (re.compile(rf"^{_SPACE}/projects/[^/]+/memories/?$"), "memory.read", "memory.write"),
    (re.compile(rf"^{_SPACE}/(tickets|attachments)(/.*)?$"), "tickets.read", "tickets.write"),
    (re.compile(rf"^{_SPACE}/projects/[^/]+/(tickets|workflow|labels)(/.*)?$"),
     "tickets.read", "tickets.write"),
    (re.compile(rf"^{_SPACE}/projects(/[^/]+)?/?$"), "tickets.read", None),
    (re.compile(r"^/v1/me/work/?$"), "tickets.read", None),
    (re.compile(r"^/v1/(memories|journal|sessions|ask|search)(/.*)?$"), "memory.read", "memory.write"),
)
#: POSTs that only read.
_READ_POSTS = (re.compile(r"^/v1/memories/search/?$"), re.compile(r"^/v1/ask/?$"),
               re.compile(r"^/v1/search/?$"))


#: The only capability an unbound token (no space) may carry (SPEC §810): it
#: can only narrow what the token reaches, never widen it.
UNBOUND_OK = frozenset({"code.capture"})


def clean(values: Optional[Iterable[str]]) -> Optional[FrozenSet[str]]:
    """Normalised set, or None for «no narrowing». Raises ValueError on an
    unknown capability or an empty list."""
    if values is None:
        return None
    out = frozenset(str(v).strip().lower() for v in values if str(v).strip())
    if not out:
        raise ValueError("capabilities: at least one, or none at all")
    bad = sorted(out - set(CAPABILITIES))
    if bad:
        raise ValueError(f"unknown capabilities: {', '.join(bad)}")
    return out


def needed(method: str, path: str) -> Optional[str]:
    """The capability a request needs; "" = always allowed; None = unmapped."""
    p = "/" + (path or "").split("?", 1)[0].lstrip("/")
    if any(r.match(p) for r in _ALWAYS):
        return ""
    write = (method or "GET").upper() not in ("GET", "HEAD", "OPTIONS") \
        and not any(r.match(p) for r in _READ_POSTS)
    for rx, read_cap, write_cap in _RULES:
        if rx.match(p):
            return write_cap if write else read_cap
    return None


def allows(caps: Optional[FrozenSet[str]], method: str, path: str) -> bool:
    if caps is None:
        return True
    need = needed(method, path)
    return need == "" or (need is not None and need in caps)
