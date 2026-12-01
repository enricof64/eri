# SPDX-License-Identifier: AGPL-3.0-only
"""Tracker sync — the pure rules (Second Brain Work Phase 2 PR 9, SPEC §68).

Design: ``docs/design/work-phase2.md`` §6.4–§6.6. No I/O: the state mapping
between a tracker and a project's workflow, the three-way merge of an
inbound issue against the last synced snapshot, and the hash that recognises
our own writes coming back (PR 10).

A remote issue is normalised by the provider to::

    {remote_id, number, url, title, body, state: open|closed,
     state_reason: completed|not_planned|duplicate|None, labels: [...],
     assignees: [...logins], author: login, created_at, updated_at}

and the fields that sync are :data:`MAPPED`.
"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from . import tickets as tk

#: Ticket fields a tracker owns together with us (design §6.5).
MAPPED: Tuple[str, ...] = ("title", "body", "status_category", "labels", "assignee")
OPEN_CATEGORIES = frozenset({"backlog", "unstarted", "started", "review"})


def state_target(workflow: Sequence[tk.Status], state: str, reason: Optional[str],
                 current_status: Optional[str] = None) -> tk.Status:
    """The local status for a remote state (design §6.6).

    * open: the current status when its category is still open (a ticket
      «In revisione» stays there); else the first `unstarted` status;
    * closed as completed (or no reason): the first `done` status;
    * closed as not planned / duplicate: the first `cancelled` status."""
    if (state or "").lower() == "open":
        if current_status:
            cur = next((s for s in workflow if s.id == current_status), None)
            if cur is not None and cur.category in OPEN_CATEGORIES:
                return cur
        return tk.first_in(workflow, "unstarted") or workflow[0]
    if (reason or "").lower() in ("not_planned", "duplicate"):
        return tk.first_in(workflow, "cancelled") or tk.first_in(workflow, "done") or workflow[-1]
    return tk.first_in(workflow, "done") or workflow[-1]


def remote_state(category: str) -> Tuple[str, Optional[str]]:
    """The tracker state for a local category (outbound, PR 10)."""
    if category == "done":
        return "closed", "completed"
    if category == "cancelled":
        return "closed", "not_planned"
    return "open", None


def clean_remote_labels(values: Iterable[Any]) -> List[str]:
    """Labels a ticket can hold (others are skipped, never fail the sync)."""
    out: List[str] = []
    seen = set()
    for v in values or ():
        try:
            s = tk.clean_label(v)
        except tk.TicketError:
            continue
        if s.lower() not in seen:
            seen.add(s.lower())
            out.append(s)
    return out[:tk.MAX_LABELS]


def snapshot(fields: Mapping[str, Any]) -> Dict[str, Any]:
    """The mapped fields, normalised for comparison and storage."""
    out: Dict[str, Any] = {}
    for k in MAPPED:
        v = fields.get(k)
        if k == "labels":
            v = sorted(set(v or []), key=str.lower)
        elif k in ("title", "body"):
            v = str(v or "")
        out[k] = v
    return out


def merge_inbound(local: Optional[Mapping[str, Any]], synced: Optional[Mapping[str, Any]],
                  remote: Mapping[str, Any]) -> Tuple[Dict[str, Any], List[str]]:
    """(changes to apply locally, fields in conflict) — three-way, field by field.

    * a field the tracker did not change since the last sync keeps the local
      value (a local edit stays, PR 10 pushes it);
    * a field only the tracker changed takes the tracker's value;
    * a field changed on both sides: the tracker wins (outsiders work there),
      reported in `conflicts` so the event log keeps the local loser;
    * labels merge as sets: both sides' additions kept, both sides' removals
      applied — never a conflict.
    `local` None = a new ticket: everything comes from the tracker."""
    r = snapshot(remote)
    if local is None:
        return r, []
    lo = snapshot(local)
    base = snapshot(synced or {}) if synced else None
    changes: Dict[str, Any] = {}
    conflicts: List[str] = []
    for k in MAPPED:
        if k == "labels":
            if base is None:
                new = r[k]
            else:
                b, rr, ll = set(base[k]), set(r[k]), set(lo[k])
                new = sorted((ll | (rr - b)) - (b - rr), key=str.lower)
            if new != lo[k]:
                changes[k] = new
            continue
        if base is not None and r[k] == base[k]:
            continue                                   # the tracker did not touch it
        if r[k] == lo[k]:
            continue
        if base is not None and lo[k] != base[k]:
            conflicts.append(k)                        # both changed: the tracker wins
        changes[k] = r[k]
    return changes, conflicts


def content_hash(fields: Mapping[str, Any]) -> str:
    """Stable hash of the mapped fields (echo suppression, design §6.4)."""
    raw = json.dumps(snapshot(fields), sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(raw.encode()).hexdigest()


_SCP_RE = re.compile(r"^[\w.-]+@([\w.-]+):(.+)$")


def repo_identity(url: str) -> str:
    """``host/owner/name`` lowercase, whatever the URL form (https, ssh,
    scp-like, ``.git``, credentials): a tracker and a repo link name the same
    repository when their identities are equal."""
    u = str(url or "").strip()
    m = _SCP_RE.match(u)
    if m:
        host, path = m.group(1), m.group(2)
    else:
        u = re.sub(r"^[a-z][a-z0-9+.-]*://", "", u, flags=re.I)
        host, _, path = u.partition("/")
        host = host.rsplit("@", 1)[-1].split(":", 1)[0]
    parts = [x for x in path.strip("/").split("/") if x]
    name = "/".join(parts[:2]) if len(parts) >= 2 else "/".join(parts)
    if name.lower().endswith(".git"):
        name = name[:-4]
    return f"{host}/{name}".lower().rstrip("/")


def tracker_problem(tracker_ref: str, links) -> str:
    """'' when a tracker on `tracker_ref` is acceptable among a project's
    links, else an error code: ``tracker_on_mirror`` when that repository is
    linked as a mirror (design §6.2: issues live on the primary)."""
    ident = repo_identity(tracker_ref)
    for lk in links or ():
        if lk.get("kind") == "repo" and lk.get("role") == "mirror" \
                and repo_identity(lk.get("ref") or "") == ident:
            return "tracker_on_mirror"
    return ""


# ── outbound (PR 10, design §6.4) ────────────────────────────────────────────

#: Hidden marker in the body of an issue we created: finds it again after a
#: create whose outcome is unknown (GitHub has no idempotency key).
_MARKER_RE = re.compile(r"\s*<!-- second-brain:(tk_[0-9A-HJKMNP-TV-Z]{26}) -->\s*$")


def marker(ticket_id: str) -> str:
    return f"<!-- second-brain:{ticket_id} -->"


def with_marker(body: str, ticket_id: str) -> str:
    b = strip_marker(body or "")
    return (b + "\n\n" if b else "") + marker(ticket_id)


def strip_marker(body: str) -> str:
    """The body without our trailing marker (inbound never imports it)."""
    return _MARKER_RE.sub("", body or "")


def marker_of(body: str) -> Optional[str]:
    m = _MARKER_RE.search(body or "")
    return m.group(1) if m else None


def outbound_fields(local: Mapping[str, Any], synced: Optional[Mapping[str, Any]]) -> List[str]:
    """The mapped fields to push: those whose local value differs from the
    tracker's view at the last sync (all of them for a new issue)."""
    lo = snapshot(local)
    if not synced:
        return list(MAPPED)
    base = snapshot(synced)
    return [k for k in MAPPED if lo[k] != base[k]]


def attribution(body: str, author_name: str) -> str:
    """A comment written by someone other than the connection's account
    (design §6.6): «**Alice** (via ERI Brain):»."""
    name = " ".join(str(author_name or "").replace("*", "").split())[:80] or "?"
    return f"**{name}** (via ERI Brain):\n\n{body}"
