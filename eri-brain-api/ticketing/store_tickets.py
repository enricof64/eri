# SPDX-License-Identifier: MPL-2.0
"""Ticket store: ticket rows and the 30-day trash."""
from __future__ import annotations

from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple


from brain_core.scopes import tickets as tk
from .common import BOARD, GOALS, OUTBOX, QUARANTINE, TRASH, _iso, _live
from .rows import BOARD_WRITABLE, WRITABLE, _select, _ticket


class _TicketRows:
    """Tickets and the 30-day trash (SPEC §74)."""

    # -- tickets --------------------------------------------------------------------
    def ticket_count(self, project_id: str) -> int:
        try:
            r = self._q("SELECT count(*) FROM brain_tickets WHERE project_id=%s", (project_id,),
                        one=True)
        except Exception:  # noqa: BLE001 — table missing (0007 not applied): no tickets
            return 0
        return int(r[0]) if r else 0

    def _by_idempotency(self, row: Mapping[str, Any]) -> Optional[str]:
        r = self._q("SELECT id FROM brain_tickets WHERE project_id=%s AND reporter=%s "
                    "AND idempotency_key=%s", (row["project_id"], row["reporter"],
                                               row["idempotency_key"]), one=True)
        return r[0] if r else None

    def create_ticket(self, row: Mapping[str, Any], event: Mapping[str, Any]) -> Tuple[str, bool]:
        """(ticket id, created). A replay with the same idempotency key returns
        the first ticket and writes nothing."""
        def run(cur):
            if row.get("idempotency_key"):
                cur.execute("SELECT id FROM brain_tickets WHERE project_id=%s AND reporter=%s "
                            "AND idempotency_key=%s",
                            (row["project_id"], row["reporter"], row["idempotency_key"]))
                hit = cur.fetchone()
                if hit:
                    return hit[0], False
            cur.execute("INSERT INTO brain_ticket_counters (project_id, next_number) VALUES (%s, 2) "
                        "ON CONFLICT (project_id) DO UPDATE SET "
                        "next_number = brain_ticket_counters.next_number + 1 "
                        "RETURNING next_number - 1", (row["project_id"],))
            number = cur.fetchone()[0]
            cur.execute(
                "INSERT INTO brain_tickets (id, project_id, number, type, title, body, status, "
                "status_category, priority, assignee, reporter, labels, parent_id, due, estimate, "
                "origin, trust, idempotency_key, closed_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,"
                "%s,%s,%s,%s,%s,%s,%s,%s, CASE WHEN %s THEN now() ELSE NULL END)",
                (row["id"], row["project_id"], number, row["type"], row["title"], row["body"],
                 row["status"], row["status_category"], row["priority"], row.get("assignee"),
                 row["reporter"], list(row.get("labels") or []), row.get("parent_id"),
                 row.get("due"), row.get("estimate"), row.get("origin") or "native",
                 row.get("trust") or "member", row.get("idempotency_key"),
                 row["status_category"] in tk.CLOSED_CATEGORIES))
            self._labels(cur, row["project_id"], row.get("labels") or ())
            diff = {**(event.get("diff") or {}), "number": number}
            if GOALS["on"] and row.get("goal_id"):
                cur.execute("UPDATE brain_tickets SET goal_id=%s WHERE id=%s",
                            (row["goal_id"], row["id"]))
                diff["goal_id"] = row["goal_id"]
            self._event(cur, {**event, "ticket_id": row["id"], "project_id": row["project_id"],
                              "diff": diff})
            return row["id"], True
        try:
            return self._tx(run)
        except Exception as e:
            # Two retries racing on the same key: the unique index decides.
            if row.get("idempotency_key") and getattr(e, "pgcode", "") == "23505":
                tid = self._by_idempotency(row)
                if tid:
                    return tid, False
            raise

    def get_ticket(self, space_id: str, ticket_id: str,
                   trashed: bool = False) -> Optional[Dict[str, Any]]:
        """A live ticket of the space; `trashed=True`: one in the trash instead."""
        cond = " AND t.deleted_at IS NOT NULL" if trashed else _live()
        if trashed and not TRASH["on"]:
            return None
        r = self._q(_select() + "WHERE p.space_id=%s AND t.id=%s" + cond, (space_id, ticket_id), one=True)
        return _ticket(r) if r else None

    def get_ticket_by_key(self, space_id: str, project_key: str, number: int
                          ) -> Optional[Dict[str, Any]]:
        r = self._q(_select() + "WHERE p.space_id=%s AND upper(p.key)=%s AND t.number=%s" + _live(),
                    (space_id, project_key.upper(), int(number)), one=True)
        return _ticket(r) if r else None

    def list_tickets(self, space_id: str, project_ids: Optional[Sequence[str]],
                     f: Mapping[str, Any], limit: int,
                     cursor: Optional[Tuple[str, str]] = None) -> List[Dict[str, Any]]:
        if project_ids is not None and not project_ids:
            return []
        where, args = ["p.space_id=%s" + _live()], [space_id]
        # quarantine: hidden unless the owner's review asks for the pending ones
        if QUARANTINE["on"]:
            where.append("t.quarantine = 'pending'" if f.get("quarantine") == "only"
                         else "t.quarantine IS NULL")
        if project_ids is not None:
            where.append("t.project_id = ANY(%s)")
            args.append(list(project_ids))
        for col in ("project_id", "status", "status_category", "type", "reporter"):
            if f.get(col):
                where.append(f"t.{col}=%s")
                args.append(f[col])
        if f.get("open"):
            where.append("t.status_category NOT IN ('done','cancelled')")
        if f.get("assignee") == "":
            where.append("t.assignee IS NULL")
        elif f.get("assignee"):
            where.append("t.assignee=%s")
            args.append(f["assignee"])
        if f.get("label"):
            where.append("%s = ANY(t.labels)")
            args.append(f["label"])
        if f.get("q"):
            where.append("t.search @@ plainto_tsquery('simple', %s)")
            args.append(f["q"])
        if f.get("updated_since"):
            where.append("t.updated_at >= %s::timestamptz")
            args.append(f["updated_since"])
        if cursor:
            where.append("(t.updated_at, t.id) < (%s::timestamptz, %s)")
            args.extend(cursor)
        sql = (_select() + "WHERE " + " AND ".join(where) +
               " ORDER BY t.updated_at DESC, t.id DESC LIMIT %s")
        return [_ticket(r) for r in self._q(sql, (*args, int(limit)))]

    def update_ticket(self, ticket_id: str, version: Optional[int], fields: Mapping[str, Any],
                      event: Mapping[str, Any]) -> bool:
        """False when `version` is given and is not the current one."""
        bad = set(fields) - set(WRITABLE) - set(BOARD_WRITABLE)
        if bad:   # an explicit check: `python -O` strips asserts, and these names reach the SQL text
            raise ValueError(f"update_ticket: not writable: {sorted(bad)}")

        def run(cur):
            sets = [f"{k}=%s" for k in fields]
            vals = [list(v) if k == "labels" else v for k, v in fields.items()]
            if BOARD["on"] and "status" in fields and "rank" not in fields:
                sets.append("rank=NULL")      # SPEC §778.3: a status change from elsewhere lands at the column's end
            sql = (f"UPDATE brain_tickets SET {', '.join(sets + ['version=version+1', 'updated_at=now()'])} "
                   "WHERE id=%s" + (" AND version=%s" if version is not None else "") +
                   " RETURNING project_id")
            cur.execute(sql, (*vals, ticket_id, *([int(version)] if version is not None else [])))
            r = cur.fetchone()
            if not r:
                return False
            if "labels" in fields:
                self._labels(cur, r[0], fields["labels"])
            self._event(cur, {**event, "ticket_id": ticket_id, "project_id": r[0]})
            return True
        return bool(self._tx(run))

    def delete_ticket(self, ticket_id: str) -> bool:
        """Permanent: the row and, by cascade, its comments, links, events,
        attachments' metadata and tracker mapping (never the remote issue)."""
        def run(cur):
            cur.execute("DELETE FROM brain_tickets WHERE id=%s", (ticket_id,))
            return cur.rowcount
        return bool(self._tx(run))

    # -- the trash (SPEC §74) ---------------------------------------------------------
    def trash_ticket(self, ticket_id: str, actor: str, event: Mapping[str, Any]) -> Optional[str]:
        """Into the trash; the deletion time (ISO), or None when it was not live."""
        def run(cur):
            cur.execute("UPDATE brain_tickets SET deleted_at=now(), deleted_by=%s "
                        "WHERE id=%s AND deleted_at IS NULL RETURNING project_id, deleted_at",
                        (actor, ticket_id))
            r = cur.fetchone()
            if not r:
                return None
            self._event(cur, {**event, "ticket_id": ticket_id, "project_id": r[0]})
            return _iso(r[1])
        return self._tx(run)

    def restore_ticket(self, ticket_id: str, event: Mapping[str, Any]) -> bool:
        def run(cur):
            cur.execute("UPDATE brain_tickets SET deleted_at=NULL, deleted_by=NULL "
                        "WHERE id=%s AND deleted_at IS NOT NULL RETURNING project_id", (ticket_id,))
            r = cur.fetchone()
            if not r:
                return False
            self._event(cur, {**event, "ticket_id": ticket_id, "project_id": r[0]})
            return True
        return bool(self._tx(run))

    def purge_ticket(self, ticket_id: str) -> bool:
        """Delete forever a ticket that is in the trash (never a live one)."""
        def run(cur):
            cur.execute("DELETE FROM brain_tickets WHERE id=%s AND deleted_at IS NOT NULL", (ticket_id,))
            return cur.rowcount
        return bool(self._tx(run))

    def trash_comment(self, comment_id: str, actor: str, event: Mapping[str, Any]) -> Optional[str]:
        def run(cur):
            cur.execute("UPDATE brain_ticket_comments SET deleted_at=now(), deleted_by=%s "
                        "WHERE id=%s AND deleted_at IS NULL RETURNING deleted_at", (actor, comment_id))
            r = cur.fetchone()
            if not r:
                return None
            cur.execute("UPDATE brain_tickets SET updated_at=now() WHERE id=%s", (event["ticket_id"],))
            self._event(cur, event)
            return _iso(r[0])
        return self._tx(run)

    def restore_comment(self, comment_id: str, event: Mapping[str, Any]) -> bool:
        def run(cur):
            cur.execute("UPDATE brain_ticket_comments SET deleted_at=NULL, deleted_by=NULL "
                        "WHERE id=%s AND deleted_at IS NOT NULL", (comment_id,))
            if not cur.rowcount:
                return False
            cur.execute("UPDATE brain_tickets SET updated_at=now() WHERE id=%s", (event["ticket_id"],))
            self._event(cur, event)
            return True
        return bool(self._tx(run))

    def purge_comment(self, comment_id: str, event: Mapping[str, Any]) -> bool:
        """Delete forever a comment in the trash. A comment WE published on the
        tracker is deleted there too, as a delete always did (SPEC §69)."""
        def run(cur):
            cur.execute("SELECT 1 FROM brain_ticket_comments WHERE id=%s AND deleted_at IS NOT NULL "
                        "FOR UPDATE", (comment_id,))
            if not cur.fetchone():
                return False
            if OUTBOX["on"]:
                import ticket_sync
                ticket_sync.before_comment_delete(cur, event["ticket_id"], comment_id)
            cur.execute("DELETE FROM brain_ticket_comments WHERE id=%s", (comment_id,))
            self._event(cur, event)
            return True
        return bool(self._tx(run))

    _TRASH_T = ("SELECT t.id, t.project_id, t.number, t.title, t.deleted_at, t.deleted_by, t.reporter, "
                "p.key FROM brain_tickets t JOIN brain_projects p ON p.id = t.project_id "
                "WHERE p.space_id=%s AND t.deleted_at IS NOT NULL")

    _TRASH_C = ("SELECT c.id, c.ticket_id, t.project_id, t.number, t.title, c.author, c.body, "
                "c.deleted_at, c.deleted_by, p.key FROM brain_ticket_comments c "
                "JOIN brain_tickets t ON t.id = c.ticket_id JOIN brain_projects p ON p.id = t.project_id "
                "WHERE p.space_id=%s AND c.deleted_at IS NOT NULL AND t.deleted_at IS NULL")

    def trash(self, space_id: str, project_ids: Optional[Sequence[str]]) -> Dict[str, List[Dict[str, Any]]]:
        """The space's trashed tickets, and the trashed comments of its live
        tickets (a trashed ticket's comments go and come back with it); newest
        deletion first. Callers filter by right."""
        if not TRASH["on"] or (project_ids is not None and not project_ids):
            return {"tickets": [], "comments": []}
        extra, args = "", [space_id]
        if project_ids is not None:
            extra, args = " AND t.project_id = ANY(%s)", [space_id, list(project_ids)]
        tickets = [{"id": r[0], "project_id": r[1], "number": r[2], "title": r[3],
                    "deleted_at": _iso(r[4]), "deleted_by": r[5], "reporter": r[6],
                    "key": tk.ticket_key(r[7], r[2])}
                   for r in self._q(self._TRASH_T + extra + " ORDER BY t.deleted_at DESC, t.id", tuple(args))]
        comments = [{"id": r[0], "ticket_id": r[1], "project_id": r[2], "ticket_title": r[4],
                     "author": r[5], "body": r[6], "deleted_at": _iso(r[7]), "deleted_by": r[8],
                     "ticket_key": tk.ticket_key(r[9], r[3])}
                    for r in self._q(self._TRASH_C + extra + " ORDER BY c.deleted_at DESC, c.id", tuple(args))]
        return {"tickets": tickets, "comments": comments}

    def trashed_comment(self, space_id: str, comment_id: str) -> Optional[Dict[str, Any]]:
        if not TRASH["on"]:
            return None
        r = self._q(self._TRASH_C + " AND c.id=%s", (space_id, comment_id), one=True)
        if not r:
            return None
        return {"id": r[0], "ticket_id": r[1], "project_id": r[2], "ticket_title": r[4],
                "author": r[5], "deleted_at": _iso(r[7]), "deleted_by": r[8],
                "ticket_key": tk.ticket_key(r[9], r[3])}

    def purge_expired(self, days: int) -> Dict[str, int]:
        """The daily purge: what has been in the trash longer than `days`.
        Comments one by one (a published one is deleted on the tracker too)."""
        if not TRASH["on"]:
            return {"tickets": 0, "comments": 0}
        old = self._q("SELECT c.id, c.ticket_id, t.project_id FROM brain_ticket_comments c "
                      "JOIN brain_tickets t ON t.id = c.ticket_id WHERE c.deleted_at IS NOT NULL "
                      "AND t.deleted_at IS NULL AND c.deleted_at < now() - make_interval(days => %s)",
                      (int(days),))
        n_c = sum(1 for cid, tid, pid in old if self.purge_comment(
            cid, {"ticket_id": tid, "project_id": pid, "actor": "system:trash", "via": "trash",
                  "kind": "comment_delete", "diff": {"comment_id": cid, "purged": True}}))

        def run(cur):
            cur.execute("DELETE FROM brain_tickets WHERE deleted_at IS NOT NULL "
                        "AND deleted_at < now() - make_interval(days => %s)", (int(days),))
            return cur.rowcount
        return {"tickets": int(self._tx(run) or 0), "comments": n_c}


    # -- quarantine (0043) -----------------------------------------------------------------
    def quarantine_pending(self, space_id: str, project_ids: Optional[Sequence[str]],
                           comment_id: Optional[str] = None) -> Dict[str, List[Dict[str, Any]]]:
        """What waits for the owner: quarantined tickets, and quarantined comments of tickets
        that are themselves visible. Callers filter by right."""
        if not QUARANTINE["on"] or (project_ids is not None and not project_ids):
            return {"tickets": [], "comments": []}
        extra, args = "", [space_id]
        if project_ids is not None:
            extra, args = " AND t.project_id = ANY(%s)", [space_id, list(project_ids)]
        tickets = [] if comment_id else [_ticket(r) for r in self._q(
            _select() + "WHERE p.space_id=%s AND t.quarantine = 'pending'" + _live() + extra +
            " ORDER BY t.updated_at DESC, t.id DESC LIMIT 200", tuple(args))]
        c_extra, c_args = ("", ()) if not comment_id else (" AND c.id=%s", (comment_id,))
        comments = [{"id": r[0], "ticket_id": r[1], "project_id": r[2], "author": r[3],
                     "author_external": r[4], "body": r[5], "created_at": _iso(r[6]),
                     "ticket_key": tk.ticket_key(r[8], r[7]), "ticket_title": r[9]}
                    for r in self._q(
            "SELECT c.id, c.ticket_id, t.project_id, c.author, c.author_external, c.body, "
            "c.created_at, t.number, p.key, t.title FROM brain_ticket_comments c "
            "JOIN brain_tickets t ON t.id = c.ticket_id JOIN brain_projects p ON p.id = t.project_id "
            "WHERE p.space_id=%s AND c.quarantine = 'pending' AND t.quarantine IS NULL" + _live() +
            _live("c") + extra + c_extra + " ORDER BY c.created_at DESC, c.id DESC LIMIT 200",
            (*args, *c_args))]
        return {"tickets": tickets, "comments": comments}

    def quarantine_count(self, space_id: str, project_ids: Optional[Sequence[str]]) -> int:
        """The count only (the digest never carries the text)."""
        got = self.quarantine_pending(space_id, project_ids)
        return len(got["tickets"]) + len(got["comments"])

    def set_quarantine(self, kind: str, item_id: str, state: Optional[str],
                       event: Mapping[str, Any]) -> bool:
        """`state` None = approve, ``dismissed`` = hide for good. Only a PENDING row changes
        (a dismissed one never comes back through here). Approving a ticket also clears its
        pending comments: the owner read them in the same review."""
        if not QUARANTINE["on"] or state not in (None, "dismissed") or kind not in ("ticket", "comment"):
            return False

        def run(cur):
            table = "brain_tickets" if kind == "ticket" else "brain_ticket_comments"
            cur.execute(f"UPDATE {table} SET quarantine=%s WHERE id=%s AND quarantine = 'pending'",
                        (state, item_id))
            if not cur.rowcount:
                return False
            if kind == "ticket" and state is None:
                cur.execute("UPDATE brain_ticket_comments SET quarantine = NULL WHERE ticket_id=%s "
                            "AND quarantine = 'pending'", (item_id,))
            if kind == "ticket":
                cur.execute("UPDATE brain_tickets SET updated_at=now() WHERE id=%s", (item_id,))
            self._event(cur, event)
            return True
        return bool(self._tx(run))
