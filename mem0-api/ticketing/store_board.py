# SPDX-License-Identifier: AGPL-3.0-only
"""Ticket store: what the project board needs beyond the ticket rows (SPEC §778)."""
from __future__ import annotations

from typing import Any, Dict, List, Mapping, Optional

from .common import TRASH, _iso


class _Board:
    """Links of a whole project in one query, trashed ids, and the atomic move."""

    def project_links(self, project_id: str) -> List[Dict[str, Any]]:
        """Every `ticket`, `pr` and `code_session` link of the project's live tickets
        (dependencies, PR chips, «agent working»), without N queries."""
        live = " AND t.deleted_at IS NULL" if TRASH["on"] else ""
        rows = self._q("SELECT l.ticket_id, l.kind, l.ref, l.relation FROM brain_ticket_links l "
                       "JOIN brain_tickets t ON t.id = l.ticket_id WHERE t.project_id=%s "
                       "AND l.kind IN ('ticket','pr','code_session')" + live, (project_id,))
        return [{"ticket_id": r[0], "kind": r[1], "ref": r[2], "relation": r[3]} for r in rows]

    def blocking_me(self, ticket_id: str) -> List[str]:
        """Ids of tickets that carry `blocks` towards this one (the reverse direction of a
        `blocked_by` link is never stored on this ticket)."""
        return [r[0] for r in self._q(
            "SELECT ticket_id FROM brain_ticket_links WHERE kind='ticket' AND ref=%s "
            "AND relation='blocks'", (ticket_id,))]

    def trashed_since(self, project_id: str, since: str) -> List[str]:
        if not TRASH["on"]:
            return []
        return [r[0] for r in self._q(
            "SELECT id FROM brain_tickets WHERE project_id=%s AND deleted_at IS NOT NULL "
            "AND deleted_at > %s::timestamptz", (project_id, since))]

    def move_ticket(self, ticket_id: str, version: Optional[int], fields: Mapping[str, Any],
                    rank: str, rewrites: Mapping[str, str], event: Optional[Mapping[str, Any]]) -> bool:
        """The status change (if any) and the ranks in ONE transaction. `version` is checked
        only when `fields` change the status: a reorder never fights a text edit and does not
        bump the version. False on a version mismatch (nothing written)."""
        def run(cur):
            sets = [f"{k}=%s" for k in fields] + ["rank=%s", "updated_at=now()"]
            vals = [*fields.values(), rank]
            if fields:
                sets.append("version=version+1")
            sql = (f"UPDATE brain_tickets SET {', '.join(sets)} WHERE id=%s" +
                   (" AND version=%s" if fields and version is not None else "") +
                   " RETURNING project_id")
            cur.execute(sql, (*vals, ticket_id, *([int(version)] if fields and version is not None else [])))
            r = cur.fetchone()
            if not r:
                return False
            for tid, rk in rewrites.items():
                cur.execute("UPDATE brain_tickets SET rank=%s, updated_at=now() "
                            "WHERE id=%s AND project_id=%s", (rk, tid, r[0]))
            if event is not None:
                self._event(cur, {**event, "ticket_id": ticket_id, "project_id": r[0]})
            return True
        return bool(self._tx(run))
