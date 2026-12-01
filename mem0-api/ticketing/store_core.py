# SPDX-License-Identifier: AGPL-3.0-only
"""Ticket store plumbing: connection, transactions, events, workflow, labels and goals."""
from __future__ import annotations

import json
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple


from brain_core.scopes import tickets as tk
from .common import GOALS, OUTBOX, TRASH, _iso


class _StoreCore:
    """Shared plumbing (connection, transaction, events) plus the workflow, label and goal catalogue."""

    def __init__(self, get_pg_conn: Callable[[], Any]):
        self._conn = get_pg_conn

    def _q(self, sql: str, args: Tuple = (), one: bool = False):
        conn = self._conn()
        try:
            with conn.cursor() as cur:
                cur.execute(sql, args)
                rows = cur.fetchall()
            conn.rollback()
        finally:
            conn.close()
        return (rows[0] if rows else None) if one else rows

    def _tx(self, fn):
        conn = self._conn()
        try:
            with conn.cursor() as cur:
                out = fn(cur)
            conn.commit()
            return out
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    @staticmethod
    def _event(cur, ev: Mapping[str, Any]) -> None:
        cur.execute("INSERT INTO brain_ticket_events (ticket_id, project_id, actor, via, kind, diff) "
                    "VALUES (%s,%s,%s,%s,%s,%s)",
                    (ev["ticket_id"], ev["project_id"], ev["actor"], ev.get("via") or None,
                     ev["kind"], json.dumps(ev.get("diff") or {}, default=str)))
        if OUTBOX["on"]:
            import ticket_sync
            ticket_sync.enqueue(cur, ev)

    @staticmethod
    def _labels(cur, project_id: str, names: Sequence[str]) -> None:
        for n in names or ():
            cur.execute("INSERT INTO brain_ticket_labels (project_id, name) VALUES (%s,%s) "
                        "ON CONFLICT DO NOTHING", (project_id, n))

    # -- workflow -----------------------------------------------------------------
    def workflow(self, project_id: str) -> Tuple[tk.Status, ...]:
        rows = self._q("SELECT id, name, category FROM brain_ticket_statuses WHERE project_id=%s "
                       "ORDER BY position, id", (project_id,))
        return tuple(tk.Status(*r) for r in rows) or tk.DEFAULT_WORKFLOW

    def has_custom_workflow(self, project_id: str) -> bool:
        return bool(self._q("SELECT 1 FROM brain_ticket_statuses WHERE project_id=%s LIMIT 1",
                            (project_id,), one=True))

    def status_counts(self, project_id: str) -> Dict[str, int]:
        return {r[0]: int(r[1]) for r in self._q(
            "SELECT status, count(*) FROM brain_tickets WHERE project_id=%s GROUP BY status",
            (project_id,))}

    def set_workflow(self, project_id: str, statuses: Sequence[tk.Status]) -> None:
        def run(cur):
            cur.execute("DELETE FROM brain_ticket_statuses WHERE project_id=%s", (project_id,))
            for i, s in enumerate(statuses):
                cur.execute("INSERT INTO brain_ticket_statuses (project_id, id, name, category, "
                            "position) VALUES (%s,%s,%s,%s,%s)",
                            (project_id, s.id, s.name, s.category, i))
                # A status that changed category drags its tickets along.
                cur.execute("UPDATE brain_tickets SET status_category=%s, "
                            "closed_at = CASE WHEN %s IN ('done','cancelled') "
                            "THEN COALESCE(closed_at, now()) ELSE NULL END, updated_at=now() "
                            "WHERE project_id=%s AND status=%s AND status_category<>%s",
                            (s.category, s.category, project_id, s.id, s.category))
        self._tx(run)

    # -- labels ---------------------------------------------------------------------
    def labels(self, project_id: str) -> List[Dict[str, Any]]:
        return [{"name": r[0], "color": r[1]} for r in self._q(
            "SELECT name, color FROM brain_ticket_labels WHERE project_id=%s ORDER BY lower(name)",
            (project_id,))]

    def set_label(self, project_id: str, name: str, color: Optional[str]) -> None:
        self._tx(lambda cur: cur.execute(
            "INSERT INTO brain_ticket_labels (project_id, name, color) VALUES (%s,%s,%s) "
            "ON CONFLICT (project_id, name) DO UPDATE SET color=EXCLUDED.color",
            (project_id, name, color)))

    def rename_label(self, project_id: str, old: str, new: str) -> bool:
        def run(cur):
            cur.execute("SELECT color FROM brain_ticket_labels WHERE project_id=%s AND name=%s",
                        (project_id, old))
            r = cur.fetchone()
            if not r:
                return False
            cur.execute("DELETE FROM brain_ticket_labels WHERE project_id=%s AND name=%s",
                        (project_id, old))
            cur.execute("INSERT INTO brain_ticket_labels (project_id, name, color) VALUES (%s,%s,%s) "
                        "ON CONFLICT (project_id, name) DO NOTHING", (project_id, new, r[0]))
            # Replace in place, drop a duplicate if the ticket already had `new`.
            cur.execute("UPDATE brain_tickets SET labels = (SELECT array_agg(DISTINCT x) FROM "
                        "unnest(array_replace(labels, %s, %s)) AS x), updated_at=now() "
                        "WHERE project_id=%s AND %s = ANY(labels)", (old, new, project_id, old))
            return True
        return bool(self._tx(run))

    def delete_label(self, project_id: str, name: str) -> bool:
        def run(cur):
            cur.execute("DELETE FROM brain_ticket_labels WHERE project_id=%s AND name=%s",
                        (project_id, name))
            n = cur.rowcount
            cur.execute("UPDATE brain_tickets SET labels = array_remove(labels, %s), updated_at=now() "
                        "WHERE project_id=%s AND %s = ANY(labels)", (name, project_id, name))
            return n or cur.rowcount
        return bool(self._tx(run))

    # -- goals (SPEC §106.1) -----------------------------------------------------------
    @staticmethod
    def _goal_sql(where: str) -> str:
        """Goals with their progress: live tickets linked to each (trashed ones
        left out when the trash exists); `cancelled` does not count in the total."""
        live = " AND t.deleted_at IS NULL" if TRASH["on"] else ""
        return ("SELECT g.id, g.project_id, g.title, g.description, g.target_date, g.status, "
                "g.position, g.created_by, g.created_at, g.updated_at, "
                f"count(t.id) FILTER (WHERE t.status_category = 'done'{live}), "
                f"count(t.id) FILTER (WHERE t.status_category <> 'cancelled'{live}) "
                "FROM brain_project_goals g LEFT JOIN brain_tickets t ON t.goal_id = g.id "
                f"WHERE {where} GROUP BY g.id ORDER BY g.position, g.created_at")

    @staticmethod
    def _goal(r) -> Dict[str, Any]:
        return {"id": r[0], "project_id": r[1], "title": r[2], "description": r[3],
                "target_date": _iso(r[4]), "status": r[5], "position": int(r[6]),
                "created_by": r[7], "created_at": _iso(r[8]), "updated_at": _iso(r[9]),
                "progress": {"done": int(r[10]), "total": int(r[11])}}

    def goals(self, project_id: str) -> List[Dict[str, Any]]:
        """Goals of the project, ordered by position and creation time."""
        if not GOALS["on"]:
            return []
        return [self._goal(r) for r in self._q(self._goal_sql("g.project_id = %s"), (project_id,))]

    def get_goal(self, project_id: str, goal_id: str) -> Optional[Dict[str, Any]]:
        """A goal of the project, with progress."""
        if not GOALS["on"]:
            return None
        r = self._q(self._goal_sql("g.project_id = %s AND g.id = %s"), (project_id, goal_id), one=True)
        return self._goal(r) if r else None

    def goal_count_active(self, project_id: str) -> int:
        """Count of non-dropped goals."""
        if not GOALS["on"]:
            return 0
        r = self._q("SELECT count(*) FROM brain_project_goals WHERE project_id=%s AND status<>'dropped'",
                    (project_id,), one=True)
        return int(r[0]) if r else 0

    def create_goal(self, row: Mapping[str, Any], event: Mapping[str, Any]) -> Dict[str, Any]:
        """Create a new goal, return the full goal record."""
        def run(cur):
            cur.execute(
                "INSERT INTO brain_project_goals (id, project_id, title, description, target_date, "
                "status, created_by) VALUES (%s,%s,%s,%s,%s,%s,%s)",
                (row["id"], row["project_id"], row["title"], row.get("description") or "",
                 row.get("target_date"), row.get("status") or "active", event["actor"]))
        self._tx(run)
        return self.get_goal(row["project_id"], row["id"])

    def update_goal(self, goal_id: str, fields: Mapping[str, Any]) -> Optional[Dict[str, Any]]:
        """Update a goal's fields, return the full goal record."""
        if not GOALS["on"]:
            return None
        allowed = ("title", "description", "target_date", "status", "position")
        sets = [f"{k}=%s" for k in fields if k in allowed]
        vals = [v for k, v in fields.items() if k in allowed]

        def run(cur):
            cur.execute(f"UPDATE brain_project_goals SET {', '.join(sets + ['updated_at=now()'])} "
                        "WHERE id=%s RETURNING project_id", (*vals, goal_id))
            r = cur.fetchone()
            return r[0] if r else None
        pid = self._tx(run)
        return self.get_goal(pid, goal_id) if pid else None

    def delete_goal(self, goal_id: str) -> bool:
        """Delete a goal; linked tickets' goal_id → NULL."""
        if not GOALS["on"]:
            return False
        def run(cur):
            cur.execute("UPDATE brain_tickets SET goal_id=NULL WHERE goal_id=%s", (goal_id,))
            cur.execute("DELETE FROM brain_project_goals WHERE id=%s", (goal_id,))
            return cur.rowcount
        return bool(self._tx(run))
