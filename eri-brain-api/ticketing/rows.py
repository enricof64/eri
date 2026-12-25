# SPDX-License-Identifier: MPL-2.0
"""Column lists and row -> dict mappers for tickets and comments."""
from __future__ import annotations

from typing import Any, Dict


from .common import BOARD, GOALS, QUARANTINE, TRASH, _iso


# ── Storage ──────────────────────────────────────────────────────────────────

TICKET_FIELDS = ("id", "project_id", "number", "type", "title", "body", "status",
                 "status_category", "priority", "assignee", "assignee_external", "reporter",
                 "reporter_external", "labels", "parent_id", "due", "estimate", "origin",
                 "trust", "version", "created_at", "updated_at", "closed_at")


#: Columns a PATCH / transition / workflow change may write.
WRITABLE = ("type", "title", "body", "status", "status_category", "priority", "assignee",
            "labels", "parent_id", "due", "estimate", "closed_at", "goal_id")


#: SPEC §778.3: written only once 0022 exists (BOARD on).
BOARD_WRITABLE = ("rank", "agent_prompt")


def _select() -> str:
    """The ticket SELECT; with the trash on it also reads who trashed it, when;
    with goals on it also reads goal_id."""
    sel = ("SELECT " + ", ".join(f"t.{c}" for c in TICKET_FIELDS) +
           ", p.space_id, p.key, p.slug" + (", t.deleted_at, t.deleted_by" if TRASH["on"] else "") +
           ("" if not GOALS["on"] else ", t.goal_id") +
           ("" if not BOARD["on"] else ", t.rank, t.agent_prompt") +
           ("" if not QUARANTINE["on"] else ", t.quarantine") +
           " FROM brain_tickets t JOIN brain_projects p ON p.id = t.project_id ")
    return sel


def _ticket(r) -> Dict[str, Any]:
    n = len(TICKET_FIELDS)
    d = dict(zip(TICKET_FIELDS, r[:n]))
    d["labels"] = list(d.get("labels") or [])
    for k in ("due", "created_at", "updated_at", "closed_at"):
        d[k] = _iso(d.get(k))
    d["space_id"], d["project_key"], d["project_slug"] = r[n:n + 3]
    idx = n + 3
    if TRASH["on"]:
        d["deleted_at"], d["deleted_by"] = _iso(r[idx]), r[idx + 1]
        idx += 2
    else:
        d.pop("deleted_at", None)
        d.pop("deleted_by", None)
    if GOALS["on"]:
        d["goal_id"] = r[idx] if idx < len(r) else None
        idx += 1
    else:
        d.pop("goal_id", None)
    if BOARD["on"]:
        d["rank"], d["agent_prompt"] = r[idx], r[idx + 1]
        idx += 2
    if QUARANTINE["on"]:
        d["quarantine"] = r[idx] if idx < len(r) else None
    return d


_COMMENT_COLS = "id, ticket_id, author, author_external, body, origin, trust, created_at, edited_at"


def _comment_cols() -> str:
    """The comment columns; with the quarantine on, also its state."""
    return _COMMENT_COLS + (", quarantine" if QUARANTINE["on"] else "")


def _comment(r) -> Dict[str, Any]:
    d = dict(zip([c.strip() for c in _comment_cols().split(",")], r))
    d["created_at"], d["edited_at"] = _iso(d["created_at"]), _iso(d["edited_at"])
    return d
