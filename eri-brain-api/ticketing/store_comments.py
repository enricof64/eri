# SPDX-License-Identifier: MPL-2.0
"""Ticket store: comments, links, events and attachment metadata."""
from __future__ import annotations

import json
from typing import Any, Dict, List, Mapping, Optional, Sequence


from .common import OUTBOX, QUARANTINE, TRASH, _iso, _live, _visible
from .rows import _comment, _comment_cols


class _TicketThread:
    """Comments, links, events and attachment metadata of a ticket."""

    # -- comments -------------------------------------------------------------------
    def comments(self, ticket_id: str, quarantined: str = "hide") -> List[Dict[str, Any]]:
        """`quarantined`: ``hide`` (the default: what an agent may read) leaves out the
        quarantined comments; ``show`` is the owner's review view — the pending ones are
        listed (flagged), the dismissed ones stay hidden."""
        cond = _visible("c") if quarantined != "show" or not QUARANTINE["on"] else \
            " AND (c.quarantine IS NULL OR c.quarantine = 'pending')"
        return [_comment(r) for r in self._q(
            f"SELECT {_comment_cols()} FROM brain_ticket_comments c WHERE ticket_id=%s" + _live("c") + cond +
            " ORDER BY created_at, id", (ticket_id,))]

    def get_comment(self, ticket_id: str, comment_id: str) -> Optional[Dict[str, Any]]:
        r = self._q(f"SELECT {_comment_cols()} FROM brain_ticket_comments c WHERE ticket_id=%s AND id=%s"
                    + _live("c"), (ticket_id, comment_id), one=True)
        return _comment(r) if r else None

    def add_comment(self, row: Mapping[str, Any], event: Mapping[str, Any]) -> None:
        def run(cur):
            cur.execute("INSERT INTO brain_ticket_comments (id, ticket_id, author, body, origin, trust) "
                        "VALUES (%s,%s,%s,%s,%s,%s)",
                        (row["id"], row["ticket_id"], row["author"], row["body"],
                         row.get("origin") or "native", row.get("trust") or "member"))
            cur.execute("UPDATE brain_tickets SET updated_at=now() WHERE id=%s", (row["ticket_id"],))
            self._event(cur, event)
        self._tx(run)

    def update_comment(self, comment_id: str, body: str, event: Mapping[str, Any]) -> None:
        def run(cur):
            cur.execute("UPDATE brain_ticket_comments SET body=%s, edited_at=now() WHERE id=%s",
                        (body, comment_id))
            cur.execute("UPDATE brain_tickets SET updated_at=now() WHERE id=%s", (event["ticket_id"],))
            self._event(cur, event)
        self._tx(run)

    def delete_comment(self, comment_id: str, event: Mapping[str, Any]) -> None:
        def run(cur):
            if OUTBOX["on"]:
                import ticket_sync
                ticket_sync.before_comment_delete(cur, event["ticket_id"], comment_id)
            cur.execute("DELETE FROM brain_ticket_comments WHERE id=%s", (comment_id,))
            cur.execute("UPDATE brain_tickets SET updated_at=now() WHERE id=%s", (event["ticket_id"],))
            self._event(cur, event)
        self._tx(run)

    # -- links -------------------------------------------------------------------------
    def links(self, ticket_id: str) -> List[Dict[str, Any]]:
        return [{"kind": r[0], "ref": r[1], "relation": r[2], "meta": r[3] or {},
                 "created_by": r[4], "created_at": _iso(r[5])}
                for r in self._q("SELECT kind, ref, relation, meta, created_by, created_at "
                                 "FROM brain_ticket_links WHERE ticket_id=%s ORDER BY created_at, "
                                 "kind, ref", (ticket_id,))]

    def add_link(self, ticket_id: str, link: Mapping[str, Any], event: Mapping[str, Any]) -> bool:
        def run(cur):
            cur.execute("INSERT INTO brain_ticket_links (ticket_id, kind, ref, relation, meta, created_by) "
                        "VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT (ticket_id, kind, ref) DO UPDATE "
                        "SET relation=EXCLUDED.relation, meta=EXCLUDED.meta RETURNING (xmax = 0)",
                        (ticket_id, link["kind"], link["ref"], link.get("relation"),
                         json.dumps(dict(link.get("meta") or {})), event["actor"]))
            new = bool(cur.fetchone()[0])
            cur.execute("UPDATE brain_tickets SET updated_at=now() WHERE id=%s", (ticket_id,))
            self._event(cur, event)
            return new
        return bool(self._tx(run))

    def remove_link(self, ticket_id: str, kind: str, ref: str, event: Mapping[str, Any]) -> bool:
        def run(cur):
            cur.execute("DELETE FROM brain_ticket_links WHERE ticket_id=%s AND kind=%s AND ref=%s",
                        (ticket_id, kind, ref))
            if not cur.rowcount:
                return False
            cur.execute("UPDATE brain_tickets SET updated_at=now() WHERE id=%s", (ticket_id,))
            self._event(cur, event)
            return True
        return bool(self._tx(run))

    # -- events ------------------------------------------------------------------------
    def events(self, ticket_id: str, after: int = 0, limit: int = 200) -> List[Dict[str, Any]]:
        return [{"seq": r[0], "actor": r[1], "via": r[2], "kind": r[3], "diff": r[4] or {},
                 "at": _iso(r[5])}
                for r in self._q("SELECT seq, actor, via, kind, diff, at FROM brain_ticket_events "
                                 "WHERE ticket_id=%s AND seq > %s ORDER BY seq LIMIT %s",
                                 (ticket_id, int(after), int(limit)))]

    # -- attachments (SPEC §61: metadata here, bytes in brain-assist) ---------------------
    _ATT = "a.id, a.ticket_id, a.comment_id, a.name, a.mime, a.size, a.sha256, a.uploaded_by, a.created_at"

    @staticmethod
    def _att_live() -> str:
        """SPEC §74: the file of a trashed comment is hidden with it (kept on
        disk: `known_attachments` still lists it until the purge)."""
        return (" AND (a.comment_id IS NULL OR NOT EXISTS (SELECT 1 FROM brain_ticket_comments ac "
                "WHERE ac.id = a.comment_id AND ac.deleted_at IS NOT NULL))") if TRASH["on"] else ""

    @staticmethod
    def _att(r) -> Dict[str, Any]:
        return {"id": r[0], "ticket_id": r[1], "comment_id": r[2], "name": r[3], "mime": r[4],
                "size": int(r[5]), "sha256": r[6], "uploaded_by": r[7], "created_at": _iso(r[8])}

    def attachments(self, ticket_id: str) -> List[Dict[str, Any]]:
        try:
            rows = self._q(f"SELECT {self._ATT} FROM brain_ticket_attachments a WHERE a.ticket_id=%s "
                           + self._att_live() + " ORDER BY a.created_at, a.id", (ticket_id,))
        except Exception:  # noqa: BLE001 — 0008 not applied yet: none
            return []
        return [self._att(r) for r in rows]

    def get_attachment(self, space_id: str, att_id: str) -> Optional[Dict[str, Any]]:
        r = self._q(f"SELECT {self._ATT}, t.project_id FROM brain_ticket_attachments a "
                    "JOIN brain_tickets t ON t.id = a.ticket_id "
                    "JOIN brain_projects p ON p.id = t.project_id "
                    "WHERE p.space_id=%s AND a.id=%s" + _live() + _visible() + self._att_live(),
                    (space_id, att_id), one=True)
        if not r:
            return None
        return {**self._att(r), "project_id": r[9]}

    def add_attachment(self, row: Mapping[str, Any], event: Mapping[str, Any]) -> None:
        def run(cur):
            cur.execute("INSERT INTO brain_ticket_attachments (id, ticket_id, comment_id, name, mime, "
                        "size, sha256, uploaded_by) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
                        (row["id"], row["ticket_id"], row.get("comment_id"), row["name"],
                         row["mime"], int(row["size"]), row["sha256"], row["uploaded_by"]))
            cur.execute("UPDATE brain_tickets SET updated_at=now() WHERE id=%s", (row["ticket_id"],))
            self._event(cur, event)
        self._tx(run)

    def delete_attachment(self, att_id: str, event: Mapping[str, Any]) -> bool:
        def run(cur):
            cur.execute("DELETE FROM brain_ticket_attachments WHERE id=%s", (att_id,))
            if not cur.rowcount:
                return False
            cur.execute("UPDATE brain_tickets SET updated_at=now() WHERE id=%s", (event["ticket_id"],))
            self._event(cur, event)
            return True
        return bool(self._tx(run))

    def known_attachments(self, ids: Sequence[str]) -> List[str]:
        """The ids among `ids` that still have a metadata row (raises when the
        table is missing: the caller must not take that for «none»)."""
        return [r[0] for r in self._q("SELECT id FROM brain_ticket_attachments WHERE id = ANY(%s)",
                                      (list(ids),))]

    def max_seq(self) -> int:
        r = self._q("SELECT COALESCE(max(seq), 0) FROM brain_ticket_events", one=True)
        return int(r[0]) if r else 0
