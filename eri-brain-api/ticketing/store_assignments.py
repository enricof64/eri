# SPDX-License-Identifier: MPL-2.0
"""Ticket store: hand-off records and event feeds."""
from __future__ import annotations

import json
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple


from brain_core.scopes import assignments as asg
from brain_core.scopes import tickets as tk
from .common import _iso, _live, _visible


class _Assignments:
    """Hand-off records (SPEC §427) and the event feeds (SPEC §59)."""

    # -- hand-off records (SPEC §427): brain_ticket_assignments, migration 0019 ------------------
    # The trail is rows of brain_ticket_events (kind handoff.*), written here with a plain INSERT: the
    # tracker outbox never sees them, and an event is never updated or deleted.
    _ASG = ("a.id, a.ticket_id, a.root_id, a.parent_id, a.depth, a.origin, a.requester, a.assignee, a.mode, "
            "a.status, a.outcome, a.result, a.restarts, a.done_when, a.created_at, a.updated_at, "
            "p.key, t.number, p.id, p.space_id, t.status_category, t.labels")

    _ASG_FROM = (" FROM brain_ticket_assignments a JOIN brain_tickets t ON t.id = a.ticket_id "
                 "JOIN brain_projects p ON p.id = t.project_id ")

    @staticmethod
    def _asg(r) -> Dict[str, Any]:
        return {"id": r[0], "ticket_id": r[1], "root_id": r[2], "parent_id": r[3], "depth": r[4],
                "origin": r[5], "requester": r[6], "assignee": r[7], "mode": r[8], "status": r[9],
                "outcome": r[10], "result": r[11], "restarts": r[12], "done_when": r[13],
                "created_at": _iso(r[14]), "updated_at": _iso(r[15]),
                "ticket": tk.ticket_key(r[16], r[17]), "project_id": r[18], "space_id": r[19],
                "ticket_category": r[20],
                "proposed_done": asg.PROPOSED_LABEL in (r[21] or [])}

    @staticmethod
    def _asg_event(cur, ev: Mapping[str, Any]) -> None:
        cur.execute("INSERT INTO brain_ticket_events (ticket_id, project_id, actor, via, kind, diff) "
                    "VALUES (%s,%s,%s,%s,%s,%s)",
                    (ev["ticket_id"], ev["project_id"], ev["actor"], ev.get("via") or None, ev["kind"],
                     json.dumps(ev.get("diff") or {}, default=str)))

    def get_assignment(self, space_id: str, aid: str) -> Optional[Dict[str, Any]]:
        r = self._q("SELECT " + self._ASG + self._ASG_FROM + "WHERE p.space_id=%s AND a.id=%s" + _live() + _visible(),
                    (space_id, aid), one=True)
        return self._asg(r) if r else None

    def ticket_assignments(self, ticket_id: str) -> List[Dict[str, Any]]:
        return [self._asg(r) for r in self._q(
            "SELECT " + self._ASG + self._ASG_FROM + "WHERE a.ticket_id=%s ORDER BY a.created_at, a.id",
            (ticket_id,))]

    def list_assignments(self, space_id: str, project_ids: Optional[Sequence[str]], assignee: Optional[str],
                         status: Optional[str], limit: int) -> List[Dict[str, Any]]:
        if project_ids is not None and not project_ids:
            return []
        where, args = ["p.space_id=%s" + _live() + _visible()], [space_id]
        if project_ids is not None:
            where.append("t.project_id = ANY(%s)")
            args.append(list(project_ids))
        if assignee:
            where.append("a.assignee=%s")
            args.append(assignee)
        if status:
            where.append("a.status=%s")
            args.append(status)
        return [self._asg(r) for r in self._q(
            "SELECT " + self._ASG + self._ASG_FROM + "WHERE " + " AND ".join(where) +
            " ORDER BY a.updated_at DESC, a.id LIMIT %s", (*args, int(limit)))]

    def create_assignment(self, row: Mapping[str, Any], event: Mapping[str, Any]) -> Dict[str, Any]:
        """Insert one assignment and its event. The parent is locked while its children are counted, so two
        concurrent hand-offs cannot both take the last slot (fan-out cap)."""
        def run(cur):
            if row.get("parent_id"):
                cur.execute("SELECT id FROM brain_ticket_assignments WHERE id=%s FOR UPDATE", (row["parent_id"],))
                if cur.fetchone() is None:
                    raise asg.AssignmentError("the parent hand-off does not exist", "handoff.not_found", 404)
                cur.execute("SELECT count(*) FROM brain_ticket_assignments WHERE parent_id=%s", (row["parent_id"],))
                if int(cur.fetchone()[0]) >= asg.MAX_FANOUT:
                    raise asg.AssignmentError(f"a hand-off has at most {asg.MAX_FANOUT} children",
                                              "handoff.too_wide")
            cur.execute("INSERT INTO brain_ticket_assignments (id, ticket_id, root_id, parent_id, depth, origin, "
                        "requester, assignee, mode, status, done_when) "
                        "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,'queued',%s)",
                        (row["id"], row["ticket_id"], row["root_id"], row.get("parent_id"), row["depth"],
                         row["origin"], row["requester"], row["assignee"], row["mode"], row.get("done_when")))
            self._asg_event(cur, event)
        self._tx(run)
        return self._asg(self._q("SELECT " + self._ASG + self._ASG_FROM + "WHERE a.id=%s", (row["id"],), one=True))

    def update_assignment(self, aid: str, expect_status: str, fields: Mapping[str, Any],
                          event: Mapping[str, Any]) -> Optional[Dict[str, Any]]:
        """Compare-and-set on the status: None when the assignment is no longer in `expect_status`."""
        sets = ["updated_at=now()"]
        args: List[Any] = []
        for k in ("status", "outcome", "result"):
            if k in fields:
                sets.append(f"{k}=%s")
                args.append(fields[k])

        def run(cur):
            cur.execute("UPDATE brain_ticket_assignments SET " + ", ".join(sets) + " WHERE id=%s AND status=%s",
                        (*args, aid, expect_status))
            if cur.rowcount != 1:
                return False
            self._asg_event(cur, event)
            return True
        if not self._tx(run):
            return None
        return self._asg(self._q("SELECT " + self._ASG + self._ASG_FROM + "WHERE a.id=%s", (aid,), one=True))

    def restart_assignment(self, aid: str, ev_rerun: Mapping[str, Any], ev_fail: Mapping[str, Any]
                           ) -> Tuple[str, Optional[Dict[str, Any]]]:
        """SPEC §427 restart rule, atomic: a `running` assignment cut by a restart goes back to `queued` ONCE
        (restarts 0 -> 1); cut again, it is `failed` with the warning. Never a third try. `ignore` when it was
        not running (someone else already decided)."""
        def run(cur):
            cur.execute("SELECT status, restarts FROM brain_ticket_assignments WHERE id=%s FOR UPDATE", (aid,))
            r = cur.fetchone()
            if r is None:
                return "ignore"
            d = asg.restart_decision(r[0], r[1])
            if d == "rerun":
                cur.execute("UPDATE brain_ticket_assignments SET status='queued', restarts=restarts+1, "
                            "updated_at=now() WHERE id=%s", (aid,))
                self._asg_event(cur, ev_rerun)
            elif d == "fail":
                cur.execute("UPDATE brain_ticket_assignments SET status='failed', outcome=%s, updated_at=now() "
                            "WHERE id=%s", (asg.FAIL_WARNING, aid))
                self._asg_event(cur, ev_fail)
            return d
        d = self._tx(run)
        row = self._q("SELECT " + self._ASG + self._ASG_FROM + "WHERE a.id=%s", (aid,), one=True)
        return d, (self._asg(row) if row else None)

    def running_assignments(self, limit: int) -> List[Dict[str, Any]]:
        """Every `running` assignment of every work space (service only: the recovery after a restart)."""
        out = []
        for r in self._q(
                "SELECT " + self._ASG + ", (SELECT e.actor FROM brain_ticket_events e WHERE e.ticket_id = a.ticket_id "
                "AND e.kind = 'handoff.created' AND e.diff->>'assignment' = a.id ORDER BY e.seq LIMIT 1)" +
                self._ASG_FROM + "WHERE a.status='running'" + _live() + _visible() + " ORDER BY a.updated_at LIMIT %s",
                (int(limit),)):
            d = self._asg(r)
            d["person"] = r[22]
            out.append(d)
        return out

    # -- feeds (SPEC §59) ----------------------------------------------------------------
    def feed(self, space_id: str, project_ids: Optional[Sequence[str]], after: int,
             limit: int) -> List[Dict[str, Any]]:
        """Events of the space's tickets after `seq`, oldest first (the space is
        the ticket's project's NOW: a moved project's history moves with it)."""
        if project_ids is not None and not project_ids:
            return []
        where, args = ["p.space_id=%s" + _live() + _visible(), "e.seq > %s"], [space_id, int(after)]
        if project_ids is not None:
            where.append("t.project_id = ANY(%s)")
            args.append(list(project_ids))
        rows = self._q("SELECT e.seq, e.ticket_id, t.project_id, e.actor, e.via, e.kind, e.diff, "
                       "e.at, t.number, p.key FROM brain_ticket_events e "
                       "JOIN brain_tickets t ON t.id = e.ticket_id "
                       "JOIN brain_projects p ON p.id = t.project_id WHERE " + " AND ".join(where) +
                       " ORDER BY e.seq LIMIT %s", (*args, int(limit)))
        return [{"seq": r[0], "ticket_id": r[1], "project_id": r[2], "actor": r[3], "via": r[4],
                 "kind": r[5], "diff": r[6] or {}, "at": _iso(r[7]),
                 "key": tk.ticket_key(r[9], r[8])} for r in rows]

    def events_since(self, after: int, limit: int) -> List[Dict[str, Any]]:
        """Every work space's events after `seq`, with what a notifier needs
        (service only: brain-assist's notifications, SPEC §59)."""
        rows = self._q(
            "SELECT e.seq, e.ticket_id, t.project_id, p.space_id, s.name, e.actor, e.via, e.kind, "
            "e.diff, e.at, t.number, p.key, t.title, t.reporter, t.assignee, t.status_category, "
            "t.trust, p.name FROM brain_ticket_events e "
            "JOIN brain_tickets t ON t.id = e.ticket_id "
            "JOIN brain_projects p ON p.id = t.project_id "
            "JOIN brain_spaces s ON s.id = p.space_id "
            "WHERE e.seq > %s AND s.kind = 'work'" + _live() + _visible() + " ORDER BY e.seq LIMIT %s",
            (int(after), int(limit)))
        return [{"seq": r[0], "ticket_id": r[1], "project_id": r[2], "space_id": r[3],
                 "space_name": r[4], "actor": r[5], "via": r[6], "kind": r[7], "diff": r[8] or {},
                 "at": _iso(r[9]), "key": tk.ticket_key(r[11], r[10]), "title": r[12],
                 "reporter": r[13], "assignee": r[14], "status_category": r[15], "trust": r[16],
                 "project_name": r[17]} for r in rows]

    def feed_latest(self, space_id: str, project_ids: Optional[Sequence[str]],
                    n: int) -> List[Dict[str, Any]]:
        """The last `n` events (oldest first) — the hub's «recent activity»."""
        if project_ids is not None and not project_ids:
            return []
        where, args = ["p.space_id=%s" + _live() + _visible()], [space_id]
        if project_ids is not None:
            where.append("t.project_id = ANY(%s)")
            args.append(list(project_ids))
        rows = self._q("SELECT e.seq, e.ticket_id, t.project_id, e.actor, e.via, e.kind, e.diff, "
                       "e.at, t.number, p.key FROM brain_ticket_events e "
                       "JOIN brain_tickets t ON t.id = e.ticket_id "
                       "JOIN brain_projects p ON p.id = t.project_id WHERE " + " AND ".join(where) +
                       " ORDER BY e.seq DESC LIMIT %s", (*args, int(n)))
        return [{"seq": r[0], "ticket_id": r[1], "project_id": r[2], "actor": r[3], "via": r[4],
                 "kind": r[5], "diff": r[6] or {}, "at": _iso(r[7]),
                 "key": tk.ticket_key(r[9], r[8])} for r in reversed(rows)]
