# SPDX-License-Identifier: AGPL-3.0-only
"""The outbound rules of tracker sync that brain-assist needs (SPEC §69).

The same as ``packages/brain_core/scopes/ticket_sync.py`` (the brain-assist
image does not carry brain_core's scopes); ``tests/test_ticket_sync_out.py``
checks they agree.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Mapping, Optional, Tuple

MAPPED: Tuple[str, ...] = ("title", "body", "status_category", "labels", "assignee")
_MARKER_RE = re.compile(r"\s*<!-- second-brain:(tk_[0-9A-HJKMNP-TV-Z]{26}) -->\s*$")


def snapshot(fields: Mapping[str, Any]) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for k in MAPPED:
        v = fields.get(k)
        if k == "labels":
            v = sorted(set(v or []), key=str.lower)
        elif k in ("title", "body"):
            v = str(v or "")
        out[k] = v
    return out


def marker(ticket_id: str) -> str:
    return f"<!-- second-brain:{ticket_id} -->"


def strip_marker(body: str) -> str:
    return _MARKER_RE.sub("", body or "")


def with_marker(body: str, ticket_id: str) -> str:
    b = strip_marker(body or "")
    return (b + "\n\n" if b else "") + marker(ticket_id)


def remote_state(category: str) -> Tuple[str, Optional[str]]:
    if category == "done":
        return "closed", "completed"
    if category == "cancelled":
        return "closed", "not_planned"
    return "open", None


def outbound_fields(local: Mapping[str, Any], synced: Optional[Mapping[str, Any]]) -> List[str]:
    lo = snapshot(local)
    if not synced:
        return list(MAPPED)
    base = snapshot(synced)
    return [k for k in MAPPED if lo[k] != base[k]]


def attribution(body: str, author_name: str) -> str:
    name = " ".join(str(author_name or "").replace("*", "").split())[:80] or "?"
    return f"**{name}** (via ERI Brain):\n\n{body}"
