# SPDX-License-Identifier: MPL-2.0
"""Shared harness for the tickets API (SPEC §58): an in-memory store with the
same contract as ``tickets.PgTicketStore``, a minimal app that mounts the real
spaces, projects and tickets routers, and the scenarios.

The SAME scenarios run twice:

  * offline, in ``test_tickets_api.py``, against ``MemoryTicketStore``;
  * against real Postgres (a throwaway copy of the production schema with 0006
    and 0007 applied) by ``pg_tickets_check.py``, through ``PgTicketStore`` and
    ``PgSpaceStore`` — that is what proves the SQL.

Identities: ``X-Test-User`` names the caller (admin from the registry);
``X-Test-Bound`` simulates an MCP token bound to one space (SPEC §50.4).
Every project, person and text here is fictional («Acme Care»).
"""
from __future__ import annotations

import copy
import itertools
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple

from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient

from brain_core.auth.actor import Actor
from brain_core.scopes import tickets as tk

import projects as projects_api
import spaces as spaces_api
import tickets as api
from brain_core.scopes import assignments as asg


def _iso(v):
    return v.isoformat() if hasattr(v, "isoformat") else v


class MemoryTicketStore:
    """In-memory double of PgTicketStore. `space_store` is the
    MemorySpaceStore whose `projects` give each ticket its space."""

    def __init__(self, space_store):
        self.sp = space_store
        self.tickets: Dict[str, Dict[str, Any]] = {}
        self.counters: Dict[str, int] = {}
        self.statuses: Dict[str, List[tk.Status]] = {}
        self.labels_: Dict[str, Dict[str, Optional[str]]] = {}
        self.goals_: Dict[str, Dict[str, Any]] = {}
        self.comments_: Dict[str, Dict[str, Any]] = {}
        self.links_: Dict[str, Dict[Tuple[str, str], Dict[str, Any]]] = {}
        self.events_: List[Dict[str, Any]] = []
        self._seq = itertools.count(1)
        self._clock = itertools.count(1)
        self.atts: Dict[str, Dict[str, Any]] = {}
        self.asg: Dict[str, Dict[str, Any]] = {}
        #: SPEC §74: tests move time forward to expire the trash
        self.shift = timedelta(0)

    def _now(self) -> datetime:
        return datetime(2026, 10, 15, 8, 0, tzinfo=timezone.utc) + self.shift + \
            timedelta(milliseconds=next(self._clock))

    def _event(self, ev):
        # Goal events have project_id but not ticket_id
        if "ticket_id" in ev:
            self.events_.append({"seq": next(self._seq), "ticket_id": ev["ticket_id"],
                                 "project_id": ev["project_id"], "actor": ev["actor"],
                                 "via": ev.get("via") or None, "kind": ev["kind"],
                                 "diff": copy.deepcopy(ev.get("diff") or {}), "at": self._now()})

    def _labels(self, pid, names):
        cat = self.labels_.setdefault(pid, {})
        for n in names or ():
            cat.setdefault(n, None)

    def _out(self, t) -> Optional[Dict[str, Any]]:
        p = self.sp.projects.get(t["project_id"])
        if not p:
            return None
        d = copy.deepcopy(t)
        for k in ("due", "created_at", "updated_at", "closed_at"):
            d[k] = _iso(d.get(k))
        d.pop("idempotency_key", None)
        d["space_id"], d["project_key"], d["project_slug"] = p["space_id"], p.get("key"), p["slug"]
        if api.TRASH["on"]:
            d["deleted_at"] = _iso(d.get("deleted_at"))
        else:
            d.pop("deleted_at", None)
            d.pop("deleted_by", None)
        if not api.GOALS["on"]:
            d.pop("goal_id", None)
        if api.BOARD["on"]:
            d.setdefault("rank", None)
            d.setdefault("agent_prompt", None)
        else:
            d.pop("rank", None)
            d.pop("agent_prompt", None)
        if api.QUARANTINE["on"]:
            d.setdefault("quarantine", None)
        else:
            d.pop("quarantine", None)
        return d

    @staticmethod
    def _gone(x) -> bool:
        return bool(api.TRASH["on"] and x and x.get("deleted_at"))

    # workflow
    def workflow(self, pid):
        return tuple(self.statuses.get(pid) or ()) or tk.DEFAULT_WORKFLOW

    def has_custom_workflow(self, pid):
        return bool(self.statuses.get(pid))

    def status_counts(self, pid):
        out: Dict[str, int] = {}
        for t in self.tickets.values():
            if t["project_id"] == pid:
                out[t["status"]] = out.get(t["status"], 0) + 1
        return out

    def set_workflow(self, pid, statuses):
        self.statuses[pid] = list(statuses)
        for s in statuses:
            for t in self.tickets.values():
                if t["project_id"] == pid and t["status"] == s.id and t["status_category"] != s.category:
                    t["status_category"] = s.category
                    t["closed_at"] = (t["closed_at"] or self._now()) \
                        if s.category in tk.CLOSED_CATEGORIES else None
                    t["updated_at"] = self._now()

    # labels
    def labels(self, pid):
        return [{"name": n, "color": c} for n, c in
                sorted((self.labels_.get(pid) or {}).items(), key=lambda x: x[0].lower())]

    def set_label(self, pid, name, color):
        self.labels_.setdefault(pid, {})[name] = color

    def rename_label(self, pid, old, new):
        cat = self.labels_.get(pid) or {}
        if old not in cat:
            return False
        color = cat.pop(old)
        cat.setdefault(new, color)
        for t in self.tickets.values():
            if t["project_id"] == pid and old in t["labels"]:
                t["labels"] = sorted(set(new if x == old else x for x in t["labels"]))
                t["updated_at"] = self._now()
        return True

    def delete_label(self, pid, name):
        hit = (self.labels_.get(pid) or {}).pop(name, "<none>") != "<none>"
        for t in self.tickets.values():
            if t["project_id"] == pid and name in t["labels"]:
                t["labels"] = [x for x in t["labels"] if x != name]
                t["updated_at"] = self._now()
                hit = True
        return hit

    # goals
    def goals(self, pid):
        """Goals of the project, ordered by position and creation time, with progress."""
        goals = []
        for g in sorted((g for g in self.goals_.values() if g["project_id"] == pid),
                        key=lambda g: (g["position"], g["created_at"])):
            goals.append(self.get_goal(pid, g["id"]))
        return goals

    def get_goal(self, pid, gid):
        """A goal of the project, with progress."""
        g = self.goals_.get(gid)
        if not g or g["project_id"] != pid:
            return None
        # Compute progress
        done = sum(1 for t in self.tickets.values()
                   if t["goal_id"] == gid and t["status_category"] == "done" and not self._gone(t))
        total = sum(1 for t in self.tickets.values()
                    if t["goal_id"] == gid and t["status_category"] != "cancelled" and not self._gone(t))
        return {**g, "progress": {"done": done, "total": total}}

    def goal_count_active(self, pid):
        """Count of non-dropped goals."""
        return sum(1 for g in self.goals_.values()
                   if g["project_id"] == pid and g["status"] != "dropped")

    def create_goal(self, row, event):
        """Create a new goal, return the full goal record."""
        now = self._now()
        g = {k: copy.deepcopy(row.get(k)) for k in ("id", "project_id", "title", "description",
                                                      "target_date", "status")}
        g.update(position=0, created_by=event["actor"], created_at=now, updated_at=now)
        self.goals_[row["id"]] = g
        self._event({**event, "kind": "goal.created"})
        return self.get_goal(row["project_id"], row["id"])

    def update_goal(self, gid, fields):
        """Update a goal's fields, return the full goal record."""
        g = self.goals_.get(gid)
        if not g:
            return None
        for k in ("title", "description", "target_date", "status", "position"):
            if k in fields:
                g[k] = fields[k]
        g["updated_at"] = self._now()
        return self.get_goal(g["project_id"], gid)

    def delete_goal(self, gid):
        """Delete a goal; linked tickets' goal_id → NULL."""
        if gid not in self.goals_:
            return False
        for t in self.tickets.values():
            if t["goal_id"] == gid:
                t["goal_id"] = None
        self.goals_.pop(gid)
        return True

    # tickets
    def ticket_count(self, pid):
        return sum(1 for t in self.tickets.values() if t["project_id"] == pid)

    def create_ticket(self, row, event):
        if row.get("idempotency_key"):
            for t in self.tickets.values():
                if (t["project_id"], t["reporter"], t.get("idempotency_key")) == \
                        (row["project_id"], row["reporter"], row["idempotency_key"]):
                    return t["id"], False
        n = self.counters.get(row["project_id"], 1)
        self.counters[row["project_id"]] = n + 1
        now = self._now()
        t = {k: copy.deepcopy(row.get(k)) for k in api.TICKET_FIELDS}
        t.update(number=n, labels=list(row.get("labels") or []), version=1, created_at=now,
                 updated_at=now, assignee_external=None, reporter_external=None,
                 origin=row.get("origin") or "native", trust=row.get("trust") or "member",
                 closed_at=now if row["status_category"] in tk.CLOSED_CATEGORIES else None,
                 idempotency_key=row.get("idempotency_key"), deleted_at=None, deleted_by=None,
                 goal_id=row.get("goal_id") if api.GOALS["on"] else None)
        self.tickets[row["id"]] = t
        self._labels(row["project_id"], t["labels"])
        self._event({**event, "ticket_id": row["id"], "project_id": row["project_id"],
                     "diff": {**(event.get("diff") or {}), "number": n}})
        return row["id"], True

    def get_ticket(self, sid, tid, trashed=False):
        t = self.tickets.get(tid)
        if not t or (trashed and not api.TRASH["on"]) or self._gone(t) != bool(trashed):
            return None
        out = self._out(t)
        return out if out and out["space_id"] == sid else None

    def get_ticket_by_key(self, sid, key, number):
        for t in self.tickets.values():
            if self._gone(t):
                continue
            o = self._out(t)
            if o and o["space_id"] == sid and (o["project_key"] or "").upper() == key.upper() \
                    and o["number"] == int(number):
                return o
        return None

    def list_tickets(self, sid, project_ids, f, limit, cursor=None):
        if project_ids is not None and not project_ids:
            return []
        rows = []
        for t in self.tickets.values():
            if self._gone(t):
                continue
            o = self._out(t)
            if not o or o["space_id"] != sid:
                continue
            if api.QUARANTINE["on"] and (o.get("quarantine") != "pending" if f.get("quarantine") == "only"
                                         else o.get("quarantine") is not None):
                continue                                  # hidden unless the review asks for the pending ones
            if project_ids is not None and o["project_id"] not in project_ids:
                continue
            if any(f.get(k) and o[k] != f[k] for k in ("project_id", "status", "status_category",
                                                       "type", "reporter")):
                continue
            if f.get("open") and o["status_category"] in tk.CLOSED_CATEGORIES:
                continue
            if "assignee" in f and f["assignee"] == "" and o["assignee"] is not None:
                continue
            if f.get("assignee") and o["assignee"] != f["assignee"]:
                continue
            if f.get("label") and f["label"] not in o["labels"]:
                continue
            if f.get("q"):
                words = set(re.findall(r"\w+", (o["title"] + " " + o["body"]).lower()))
                if not set(re.findall(r"\w+", f["q"].lower())) <= words:
                    continue
            ts = t["updated_at"]
            if f.get("updated_since") and ts < datetime.fromisoformat(
                    f["updated_since"].replace("Z", "+00:00")):
                continue
            if cursor and (ts, t["id"]) >= (datetime.fromisoformat(cursor[0]), cursor[1]):
                continue
            rows.append((ts, t["id"], o))
        rows.sort(key=lambda x: (x[0], x[1]), reverse=True)
        return [o for _, _, o in rows[:limit]]

    def update_ticket(self, tid, version, fields, event):
        t = self.tickets.get(tid)
        if not t or (version is not None and t["version"] != int(version)):
            return False
        for k, v in fields.items():
            t[k] = list(v) if k == "labels" else copy.deepcopy(v)
        if api.BOARD["on"] and "status" in fields and "rank" not in fields:
            t["rank"] = None
        t["version"] += 1
        t["updated_at"] = self._now()
        if "labels" in fields:
            self._labels(t["project_id"], fields["labels"])
        self._event({**event, "ticket_id": tid, "project_id": t["project_id"]})
        return True

    # SPEC §778: the board
    def project_links(self, pid):
        return [{"ticket_id": tid, "kind": k, "ref": r, "relation": v.get("relation")}
                for tid, bucket in self.links_.items()
                if tid in self.tickets and self.tickets[tid]["project_id"] == pid
                and not self._gone(self.tickets[tid])
                for (k, r), v in bucket.items() if k in ("ticket", "pr", "code_session")]

    def blocking_me(self, tid):
        return [o for o, bucket in self.links_.items()
                for (k, r), v in bucket.items()
                if k == "ticket" and r == tid and v.get("relation") == "blocks"]

    def trashed_since(self, pid, since):
        lim = datetime.fromisoformat(since.replace("Z", "+00:00"))
        return [t["id"] for t in self.tickets.values() if t["project_id"] == pid
                and self._gone(t) and t["deleted_at"] and t["deleted_at"] > lim]

    def move_ticket(self, tid, version, fields, rank, rewrites, event):
        t = self.tickets.get(tid)
        if not t or (fields and version is not None and t["version"] != int(version)):
            return False
        for k, v in fields.items():
            t[k] = copy.deepcopy(v)
        if fields:
            t["version"] += 1
        t["rank"] = rank
        t["updated_at"] = self._now()
        for oid, rk in rewrites.items():
            o = self.tickets.get(oid)
            if o and o["project_id"] == t["project_id"]:
                o["rank"], o["updated_at"] = rk, self._now()
        if event is not None:
            self._event({**event, "ticket_id": tid, "project_id": t["project_id"]})
        return True

    # SPEC §427: hand-off records (the double of PgTicketStore's assignment methods)
    def _asg_row(self, a) -> Dict[str, Any]:
        t = self.tickets[a["ticket_id"]]
        p = self.sp.projects[t["project_id"]]
        d = copy.deepcopy(a)
        d.update(ticket=f"{p.get('key')}-{t['number']}", project_id=t["project_id"], space_id=p["space_id"],
                 ticket_category=t["status_category"],
                 proposed_done=asg.PROPOSED_LABEL in (t.get("labels") or []))
        return d

    def _asg_hidden(self, a) -> bool:
        return bool(api.QUARANTINE["on"] and (self.tickets.get(a["ticket_id"]) or {}).get("quarantine"))

    def get_assignment(self, space_id, aid):
        a = self.asg.get(aid)
        r = self._asg_row(a) if a and not self._asg_hidden(a) else None
        return r if r and r["space_id"] == space_id else None

    def ticket_assignments(self, ticket_id):
        return [self._asg_row(a) for a in self.asg.values() if a["ticket_id"] == ticket_id]

    def list_assignments(self, space_id, project_ids, assignee, status, limit):
        rows = [self._asg_row(a) for a in self.asg.values() if not self._asg_hidden(a)]
        return [r for r in rows if r["space_id"] == space_id
                and (project_ids is None or r["project_id"] in project_ids)
                and (not assignee or r["assignee"] == assignee) and (not status or r["status"] == status)][:limit]

    def _asg_ev(self, ev):
        self.events_.append({"seq": next(self._seq), "ticket_id": ev["ticket_id"], "project_id": ev["project_id"],
                             "actor": ev["actor"], "via": ev.get("via"), "kind": ev["kind"],
                             "diff": copy.deepcopy(ev.get("diff") or {}), "at": self._now()})

    def create_assignment(self, row, event):
        if row.get("parent_id"):
            if sum(1 for a in self.asg.values() if a.get("parent_id") == row["parent_id"]) >= asg.MAX_FANOUT:
                raise asg.AssignmentError("too wide", "handoff.too_wide")
        self.asg[row["id"]] = {**row, "status": "queued", "outcome": None, "result": None, "restarts": 0,
                               "created_at": "t0", "updated_at": "t0"}
        self._asg_ev(event)
        return self._asg_row(self.asg[row["id"]])

    def update_assignment(self, aid, expect_status, fields, event):
        a = self.asg.get(aid)
        if not a or a["status"] != expect_status:
            return None
        a.update(fields)
        self._asg_ev(event)
        return self._asg_row(a)

    def restart_assignment(self, aid, ev_rerun, ev_fail):
        a = self.asg.get(aid)
        if not a:
            return "ignore", None
        d = asg.restart_decision(a["status"], a["restarts"])
        if d == "rerun":
            a.update(status="queued", restarts=a["restarts"] + 1)
            self._asg_ev(ev_rerun)
        elif d == "fail":
            a.update(status="failed", outcome=asg.FAIL_WARNING)
            self._asg_ev(ev_fail)
        return d, self._asg_row(a)

    def running_assignments(self, limit):
        return [{**self._asg_row(a), "person": "bob"} for a in self.asg.values()
                if a["status"] == "running" and not self._asg_hidden(a)][:limit]

    def delete_ticket(self, tid):
        t = self.tickets.pop(tid, None)
        if not t:
            return False
        for c in [c for c in self.comments_.values() if c["ticket_id"] == tid]:
            self.comments_.pop(c["id"])
        self.links_.pop(tid, None)
        self.atts = {k: a for k, a in self.atts.items() if a["ticket_id"] != tid}
        self.events_ = [e for e in self.events_ if e["ticket_id"] != tid]
        for o in self.tickets.values():
            if o.get("parent_id") == tid:
                o["parent_id"] = None
        return True

    # the trash (SPEC §74)
    def trash_ticket(self, tid, actor, event):
        t = self.tickets.get(tid)
        if not t or t.get("deleted_at"):
            return None
        t["deleted_at"], t["deleted_by"] = self._now(), actor
        self._event({**event, "ticket_id": tid, "project_id": t["project_id"]})
        return _iso(t["deleted_at"])

    def restore_ticket(self, tid, event):
        t = self.tickets.get(tid)
        if not t or not t.get("deleted_at"):
            return False
        t["deleted_at"] = t["deleted_by"] = None
        self._event({**event, "ticket_id": tid, "project_id": t["project_id"]})
        return True

    def purge_ticket(self, tid):
        t = self.tickets.get(tid)
        return bool(t and t.get("deleted_at")) and self.delete_ticket(tid)

    def trash_comment(self, cid, actor, event):
        c = self.comments_.get(cid)
        if not c or c.get("deleted_at"):
            return None
        c["deleted_at"], c["deleted_by"] = self._now(), actor
        self.tickets[event["ticket_id"]]["updated_at"] = self._now()
        self._event(event)
        return _iso(c["deleted_at"])

    def restore_comment(self, cid, event):
        c = self.comments_.get(cid)
        if not c or not c.get("deleted_at"):
            return False
        c["deleted_at"] = c["deleted_by"] = None
        self.tickets[event["ticket_id"]]["updated_at"] = self._now()
        self._event(event)
        return True

    def purge_comment(self, cid, event):
        c = self.comments_.get(cid)
        if not c or not c.get("deleted_at"):
            return False
        self.delete_comment(cid, event)
        return True

    def _trash_rows(self, sid, project_ids):
        for t in self.tickets.values():
            o = self._out(t)
            if o and o["space_id"] == sid and (project_ids is None or o["project_id"] in project_ids):
                yield t, o

    def trash(self, sid, project_ids):
        if not api.TRASH["on"] or (project_ids is not None and not project_ids):
            return {"tickets": [], "comments": []}
        tickets, comments = [], []
        for t, o in self._trash_rows(sid, project_ids):
            key = tk.ticket_key(o["project_key"], o["number"])
            if t.get("deleted_at"):
                tickets.append({"id": t["id"], "project_id": t["project_id"], "number": t["number"],
                                "title": t["title"], "deleted_at": _iso(t["deleted_at"]),
                                "deleted_by": t["deleted_by"], "reporter": t["reporter"], "key": key})
                continue
            for c in self.comments_.values():
                if c["ticket_id"] == t["id"] and c.get("deleted_at"):
                    comments.append({"id": c["id"], "ticket_id": t["id"], "project_id": t["project_id"],
                                     "ticket_title": t["title"], "author": c["author"], "body": c["body"],
                                     "deleted_at": _iso(c["deleted_at"]), "deleted_by": c["deleted_by"],
                                     "ticket_key": key})
        tickets.sort(key=lambda x: (x["deleted_at"], x["id"]), reverse=True)
        comments.sort(key=lambda x: (x["deleted_at"], x["id"]), reverse=True)
        return {"tickets": tickets, "comments": comments}

    def trashed_comment(self, sid, cid):
        for c in self.trash(sid, None)["comments"]:
            if c["id"] == cid:
                return {k: v for k, v in c.items() if k != "body"}
        return None

    def purge_expired(self, days):
        if not api.TRASH["on"]:
            return {"tickets": 0, "comments": 0}
        cutoff = self._now() - timedelta(days=int(days))
        n_c = 0
        for c in list(self.comments_.values()):
            t = self.tickets.get(c["ticket_id"])
            if c.get("deleted_at") and c["deleted_at"] < cutoff and t and not t.get("deleted_at"):
                n_c += self.purge_comment(c["id"], {"ticket_id": t["id"], "project_id": t["project_id"],
                                                    "actor": "system:trash", "via": "trash",
                                                    "kind": "comment_delete",
                                                    "diff": {"comment_id": c["id"], "purged": True}})
        old = [t["id"] for t in self.tickets.values() if t.get("deleted_at") and t["deleted_at"] < cutoff]
        return {"tickets": sum(1 for tid in old if self.delete_ticket(tid)), "comments": n_c}

    # comments
    def _c(self, c):
        d = {k: v for k, v in c.items() if k not in ("deleted_at", "deleted_by")}
        d["created_at"], d["edited_at"] = _iso(d["created_at"]), _iso(d["edited_at"])
        return d

    def comments(self, tid, quarantined="hide"):
        ok = ((None, "pending") if quarantined == "show" else (None,)) if api.QUARANTINE["on"] \
            else (None, "pending", "dismissed")
        return [self._c(c) for c in sorted(self.comments_.values(),
                                           key=lambda c: (c["created_at"], c["id"]))
                if c["ticket_id"] == tid and not self._gone(c) and c.get("quarantine") in ok]

    # quarantine (0043)
    def quarantine_pending(self, sid, project_ids, comment_id=None):
        if not api.QUARANTINE["on"] or (project_ids is not None and not project_ids):
            return {"tickets": [], "comments": []}
        ts = [] if comment_id else [o for t in self.tickets.values() if not self._gone(t) and (o := self._out(t))
              and o["space_id"] == sid and o.get("quarantine") == "pending"
              and (project_ids is None or o["project_id"] in project_ids)]
        cs = []
        for c in self.comments_.values():
            t = self.tickets.get(c["ticket_id"])
            o = self._out(t) if t and not self._gone(t) else None
            if o and not self._gone(c) and c.get("quarantine") == "pending" and not o.get("quarantine") \
                    and (not comment_id or c["id"] == comment_id) \
                    and o["space_id"] == sid and (project_ids is None or o["project_id"] in project_ids):
                cs.append({"id": c["id"], "ticket_id": t["id"], "project_id": t["project_id"],
                           "author": c["author"], "author_external": c.get("author_external"),
                           "body": c["body"], "created_at": _iso(c["created_at"]),
                           "ticket_key": tk.ticket_key(o["project_key"], o["number"]),
                           "ticket_title": o["title"]})
        return {"tickets": ts, "comments": cs}

    def quarantine_count(self, sid, project_ids):
        got = self.quarantine_pending(sid, project_ids)
        return len(got["tickets"]) + len(got["comments"])

    def set_quarantine(self, kind, item_id, state, event):
        if not api.QUARANTINE["on"] or state not in (None, "dismissed"):
            return False
        row = (self.tickets if kind == "ticket" else self.comments_).get(item_id)
        if not row or row.get("quarantine") != "pending":
            return False
        row["quarantine"] = state
        if kind == "ticket" and state is None:
            for c in self.comments_.values():
                if c["ticket_id"] == item_id and c.get("quarantine") == "pending":
                    c["quarantine"] = None
        self._event(event)
        return True

    def get_comment(self, tid, cid):
        c = self.comments_.get(cid)
        return self._c(c) if c and c["ticket_id"] == tid and not self._gone(c) else None

    def add_comment(self, row, event):
        self.comments_[row["id"]] = {"id": row["id"], "ticket_id": row["ticket_id"],
                                     "author": row["author"], "author_external": None,
                                     "body": row["body"], "origin": row.get("origin") or "native",
                                     "trust": row.get("trust") or "member",
                                     "created_at": self._now(), "edited_at": None,
                                     "deleted_at": None, "deleted_by": None}
        self.tickets[row["ticket_id"]]["updated_at"] = self._now()
        self._event(event)

    def update_comment(self, cid, body, event):
        self.comments_[cid].update(body=body, edited_at=self._now())
        self.tickets[event["ticket_id"]]["updated_at"] = self._now()
        self._event(event)

    def delete_comment(self, cid, event):
        self.comments_.pop(cid, None)
        self.atts = {k: a for k, a in self.atts.items() if a.get("comment_id") != cid}
        self.tickets[event["ticket_id"]]["updated_at"] = self._now()
        self._event(event)

    # links
    def links(self, tid):
        return [dict(x, created_at=_iso(x["created_at"])) for x in
                sorted((self.links_.get(tid) or {}).values(),
                       key=lambda x: (x["created_at"], x["kind"], x["ref"]))]

    def add_link(self, tid, link, event):
        bucket = self.links_.setdefault(tid, {})
        key = (link["kind"], link["ref"])
        new = key not in bucket
        prev = bucket.get(key) or {"created_by": event["actor"], "created_at": self._now()}
        bucket[key] = {"kind": link["kind"], "ref": link["ref"], "relation": link.get("relation"),
                       "meta": dict(link.get("meta") or {}), "created_by": prev["created_by"],
                       "created_at": prev["created_at"]}
        self.tickets[tid]["updated_at"] = self._now()
        self._event(event)
        return new

    def remove_link(self, tid, kind, ref, event):
        if (self.links_.get(tid) or {}).pop((kind, ref), None) is None:
            return False
        self.tickets[tid]["updated_at"] = self._now()
        self._event(event)
        return True

    # feeds
    def _ev_rows(self):
        for e in self.events_:
            t = self.tickets.get(e["ticket_id"])
            o = self._out(t) if t and not self._gone(t) else None
            if o:
                yield e, o

    def feed(self, sid, project_ids, after, limit):
        if project_ids is not None and not project_ids:
            return []
        out = []
        for e, o in self._ev_rows():
            if o["space_id"] != sid or e["seq"] <= after or o.get("quarantine"):
                continue
            if project_ids is not None and o["project_id"] not in project_ids:
                continue
            out.append({"seq": e["seq"], "ticket_id": e["ticket_id"], "project_id": o["project_id"],
                        "actor": e["actor"], "via": e["via"], "kind": e["kind"],
                        "diff": copy.deepcopy(e["diff"]), "at": _iso(e["at"]),
                        "key": tk.ticket_key(o["project_key"], o["number"])})
        return out[:limit]

    def events_since(self, after, limit):
        out = []
        for e, o in self._ev_rows():
            s = self.sp.spaces.get(o["space_id"]) or {}
            if e["seq"] <= after or s.get("kind") != "work" or o.get("quarantine"):
                continue
            p = self.sp.projects[o["project_id"]]
            out.append({"seq": e["seq"], "ticket_id": e["ticket_id"], "project_id": o["project_id"],
                        "space_id": o["space_id"], "space_name": s.get("name"), "actor": e["actor"],
                        "via": e["via"], "kind": e["kind"], "diff": copy.deepcopy(e["diff"]),
                        "at": _iso(e["at"]), "key": tk.ticket_key(o["project_key"], o["number"]),
                        "title": o["title"], "reporter": o["reporter"], "assignee": o["assignee"],
                        "status_category": o["status_category"], "trust": o["trust"],
                        "project_name": p.get("name")})
        return out[:limit]

    def max_seq(self):
        return max((e["seq"] for e in self.events_), default=0)

    def known_attachments(self, ids):
        return [i for i in ids if i in self.atts]

    def feed_latest(self, sid, project_ids, n):
        rows = self.feed(sid, project_ids, 0, 10 ** 9)
        return rows[-n:] if n else []

    # attachments (SPEC §61)
    def _att_gone(self, a) -> bool:
        return self._gone(self.comments_.get(a.get("comment_id") or ""))

    def attachments(self, tid):
        return [dict(a, created_at=_iso(a["created_at"])) for a in
                sorted(self.atts.values(), key=lambda a: (a["created_at"], a["id"]))
                if a["ticket_id"] == tid and not self._att_gone(a)]

    def get_attachment(self, sid, aid):
        a = self.atts.get(aid)
        if a and self._att_gone(a):
            return None
        t = self.tickets.get(a["ticket_id"]) if a else None
        o = self._out(t) if t and not self._gone(t) else None
        if not o or o["space_id"] != sid or o.get("quarantine"):
            return None
        return {**dict(a, created_at=_iso(a["created_at"])), "project_id": o["project_id"]}

    def add_attachment(self, row, event):
        self.atts[row["id"]] = {**row, "created_at": self._now()}
        self.tickets[row["ticket_id"]]["updated_at"] = self._now()
        self._event(event)

    def delete_attachment(self, aid, event):
        if self.atts.pop(aid, None) is None:
            return False
        self.tickets[event["ticket_id"]]["updated_at"] = self._now()
        self._event(event)
        return True

    # events
    def events(self, tid, after=0, limit=200):
        rows = [e for e in self.events_ if e["ticket_id"] == tid and e["seq"] > after]
        return [{"seq": e["seq"], "actor": e["actor"], "via": e["via"], "kind": e["kind"],
                 "diff": copy.deepcopy(e["diff"]), "at": _iso(e["at"])} for e in rows[:limit]]


# ── A minimal app with the real routers ──────────────────────────────────────

def _faces_kwargs(faces_store) -> Dict[str, Any]:
    import project_faces as faces_api
    faces_api.FACES["on"] = faces_store is not None
    if faces_store is None:
        return {}
    return {"get_faces": lambda: faces_store, "new_doc_id": faces_store.new_doc_id,
            "new_goal_id": faces_store.new_goal_id}


def build_client(space_store, ticket_store, get_registry: Callable[[], Mapping[str, Any]],
                 env: Optional[Dict[str, str]] = None, doc_store=None,
                 memories: Optional[Dict[str, List[Dict[str, Any]]]] = None,
                 sync_store=None, trash: bool = True, goals: bool = True,
                 board: bool = True, faces_store=None, quarantine: bool = False) -> TestClient:
    env = {"SPACES_ENABLED": "1"} if env is None else env
    api.TRASH["on"] = trash          # SPEC §74: 0011 applied (the default since)
    api.GOALS["on"] = goals          # SPEC §106.1: 0013 applied (the default since)
    api.BOARD["on"] = board          # SPEC §778: 0022 applied
    api.QUARANTINE["on"] = quarantine  # 0043 applied

    def any_actor(request: Request) -> Actor:
        uid = (request.headers.get("X-Test-User") or "").strip().lower()
        d = (get_registry().get("users") or {}).get(uid)
        if not d or not d.get("active"):
            raise HTTPException(401, "unknown test user")
        return Actor(user_id=uid, is_admin=bool(d.get("is_admin")),
                     via=(request.headers.get("X-Test-Via") or "oidc"), scopes=[uid],
                     bound_space=(request.headers.get("X-Test-Bound") or "").strip())

    def admin_only(request: Request) -> Actor:
        act = any_actor(request)
        if not act.is_admin:
            raise HTTPException(403, "administrator privileges required")
        return act

    def require_service(request: Request) -> Actor:
        if request.headers.get("X-Test-Service") != "1":
            raise HTTPException(403, "service credential required")
        return Actor(user_id="svc", is_admin=True, via="service", scopes=["all"], service=True)

    app = FastAPI()
    spaces_router = spaces_api.make_router(
        get_store=lambda: space_store, any_actor=any_actor, admin_only=admin_only,
        get_registry=get_registry, refresh=lambda: None, list_memories=lambda s, n: [], env=env)
    app.include_router(spaces_router)
    app.include_router(projects_api.make_router(
        get_store=lambda: space_store, any_actor=any_actor, get_registry=get_registry,
        spaces_router=spaces_router, ticket_count=lambda pid: ticket_store.ticket_count(pid),
        doc_count=(lambda pid: doc_store.doc_count(pid)) if doc_store is not None else None,
        **_faces_kwargs(faces_store)))
    if faces_store is not None:
        # design 2026-12-05-business-projects: faces and templates (0029)
        import project_faces as faces_api
        for internal in (False, True):
            app.include_router(faces_api.make_router(
                get_store=lambda: faces_store, get_space_store=lambda: space_store,
                any_actor=api.internal_actor(require_service, get_registry) if internal else any_actor,
                spaces_router=spaces_router, internal=internal, env=env,
                new_doc_id=faces_store.new_doc_id, new_goal_id=faces_store.new_goal_id))
    app.include_router(api.make_router(
        get_store=lambda: ticket_store, get_space_store=lambda: space_store, any_actor=any_actor,
        spaces_router=spaces_router, env=env))
    # SPEC §59: brain-assist's door (as a person) and the service-wide events
    app.include_router(api.make_router(
        get_store=lambda: ticket_store, get_space_store=lambda: space_store,
        any_actor=api.internal_actor(require_service, get_registry),
        spaces_router=spaces_router, env=env, internal=True))
    app.include_router(api.make_events_router(get_store=lambda: ticket_store,
                                              require_service=require_service, env=env))
    if doc_store is not None:
        # SPEC §61: decisions, documents and the project's memories
        import project_docs as docs_api
        mem = lambda scope, n: list((memories or {}).get(scope, []))[:n]  # noqa: E731
        for internal in (False, True):
            app.include_router(docs_api.make_router(
                get_store=lambda: doc_store, get_space_store=lambda: space_store,
                any_actor=api.internal_actor(require_service, get_registry) if internal else any_actor,
                spaces_router=spaces_router, list_memories=mem, env=env, internal=internal))
    if sync_store is not None:
        # SPEC §68: tracker sync (service routes, identities)
        import ticket_sync as sync_api
        app.include_router(sync_api.make_router(
            get_store=lambda: sync_store, get_space_store=lambda: space_store,
            get_ticket_store=lambda: ticket_store, spaces_router=spaces_router,
            any_actor=any_actor, require_service=require_service, env=env))
    return TestClient(app, raise_server_exceptions=True)


SVC = {"X-Test-Service": "1"}


def H(uid: str, bound: str = "") -> Dict[str, str]:
    h = {"X-Test-User": uid}
    if bound:
        h["X-Test-Bound"] = bound
    return h


def code(r) -> str:
    return r.headers.get("X-Error-Code", "")


# ── Scenarios ────────────────────────────────────────────────────────────────

def setup_world(c: TestClient) -> Dict[str, Any]:
    """bob owns «Lavoro» with Acme Care (ACME), Beta Shop (BETA), Gamma (no
    key); carol owns «Cliente» with one project; bob is a member there too.
    alice (server admin) is a member of neither."""
    ws = c.post("/v1/spaces", json={"name": "Lavoro"}, headers=H("bob")).json()
    w = {"ws": ws["id"]}
    for name, key in (("Acme Care", "ACME"), ("Beta Shop", "BETA"), ("Gamma", None)):
        body = {"name": name, **({"key": key} if key else {})}
        r = c.post(f"/v1/spaces/{ws['id']}/projects", headers=H("bob"), json=body)
        assert r.status_code == 201, r.text
        w[name] = r.json()["id"]
    ws2 = c.post("/v1/spaces", json={"name": "Cliente"}, headers=H("carol")).json()
    w["ws2"] = ws2["id"]
    r = c.post(f"/v1/spaces/{ws2['id']}/projects", headers=H("carol"),
               json={"name": "Delta", "key": "DLT"})
    assert r.status_code == 201, r.text
    w["Delta"] = r.json()["id"]
    assert c.post(f"/v1/spaces/{ws2['id']}/members", headers=H("carol"),
                  json={"user_id": "bob"}).status_code == 201
    return w


def _new(c, sid, pid, who="bob", **body):
    body.setdefault("title", "Login lento su Android")
    r = c.post(f"/v1/spaces/{sid}/projects/{pid}/tickets", headers=H(who), json=body)
    assert r.status_code == 201, r.text
    return r.json()


def scenario_crud(c: TestClient, w: Mapping[str, Any]) -> None:
    sid, acme, beta, gamma = w["ws"], w["Acme Care"], w["Beta Shop"], w["Gamma"]
    base = f"/v1/spaces/{sid}"

    t1 = _new(c, sid, acme, type="bug", priority="high", labels=["android", "perf", "Android"],
              body="Il login impiega 8 secondi.", assignee="me")
    assert t1["key"] == "ACME-1" and t1["number"] == 1 and t1["status"] == "todo"
    assert t1["status_category"] == "unstarted" and t1["assignee"] == "bob"
    assert t1["labels"] == ["android", "perf"] and t1["version"] == 1
    assert t1["reporter"] == "bob" and t1["closed_at"] is None and t1["can"]["delete"] is True
    t2 = _new(c, sid, acme, title="Esportare i referti in PDF", type="feature")
    assert t2["key"] == "ACME-2"
    g1 = _new(c, sid, gamma, title="Ticket senza chiave")
    assert g1["key"] == "#1"
    b1 = _new(c, sid, beta, title="Carrello vuoto", labels=["checkout"])
    assert b1["key"] == "BETA-1"

    # by id, by key (case-insensitive), not by a bare number at space level
    assert c.get(f"{base}/tickets/{t1['id']}", headers=H("bob")).json()["key"] == "ACME-1"
    assert c.get(f"{base}/tickets/acme-2", headers=H("bob")).json()["id"] == t2["id"]
    for ref in ("12", "ACME-99", "tk_00000000000000000000000000", "nope!"):
        r = c.get(f"{base}/tickets/{ref}", headers=H("bob"))
        assert r.status_code == 404 and code(r) == "tickets.not_found", ref

    # validation
    for body, err in (({"title": " "}, "tickets.bad_title"),
                      ({"title": "x", "type": "epic"}, "tickets.bad_type"),
                      ({"title": "x", "priority": "p0"}, "tickets.bad_priority"),
                      ({"title": "x", "status": "nope"}, "tickets.bad_status"),
                      ({"title": "x", "assignee": "alice"}, "tickets.bad_assignee"),
                      ({"title": "x", "labels": ["a,b"]}, "tickets.bad_label"),
                      ({"title": "x", "parent_id": g1["id"]}, "tickets.bad_parent"),
                      ({"title": "x", "estimate": 5000}, "tickets.bad_estimate"),
                      ({"title": "x", "body": "é" * 40000}, "tickets.bad_body")):
        r = c.post(f"{base}/projects/{acme}/tickets", headers=H("bob"), json=body)
        assert r.status_code == 422 and code(r) == err, (body, r.status_code, code(r))

    # idempotent create: a retry returns the first ticket, writes nothing
    h = {**H("bob"), "Idempotency-Key": "outbox-42"}
    r1 = c.post(f"{base}/projects/{acme}/tickets", headers=h, json={"title": "Dal telefono"})
    r2 = c.post(f"{base}/projects/{acme}/tickets", headers=h, json={"title": "Dal telefono"})
    assert r1.status_code == 201 and r2.status_code == 200
    assert r2.json()["id"] == r1.json()["id"]
    assert r2.headers.get("Idempotent-Replayed") == "true"
    assert r1.json()["key"] == "ACME-3"
    sub = _new(c, sid, acme, title="Sotto-attività", parent_id=t1["id"])
    assert sub["parent_id"] == t1["id"] and sub["key"] == "ACME-4"

    # PATCH: version required, stale version → 409 with the current row
    url = f"{base}/tickets/{t1['id']}"
    r = c.patch(url, headers=H("bob"), json={"title": "Login molto lento"})
    assert r.status_code == 428 and code(r) == "tickets.version_required"
    r = c.patch(url, headers={**H("bob"), "If-Match": '"1"'},
                json={"title": "Login molto lento", "labels": ["perf", "auth"], "due": "2026-11-01"})
    assert r.status_code == 200, r.text
    t = r.json()
    assert t["version"] == 2 and t["title"] == "Login molto lento" and t["labels"] == ["perf", "auth"]
    assert t["due"] == "2026-11-01"
    r = c.patch(url, headers={**H("bob"), "If-Match": "1"}, json={"priority": "low"})
    assert r.status_code == 409 and code(r) == "tickets.conflict"
    assert r.json()["detail"]["current"]["version"] == 2
    # a no-op PATCH does not bump the version
    assert c.patch(url, headers=H("bob"), json={"version": 2, "title": "Login molto lento"}
                   ).json()["version"] == 2
    # cycles are refused
    r = c.patch(url, headers=H("bob"), json={"version": 2, "parent_id": sub["id"]})
    assert r.status_code == 422 and code(r) == "tickets.bad_parent"
    # unassign with an explicit null
    r = c.patch(url, headers=H("bob"), json={"version": 2, "assignee": None})
    assert r.status_code == 200 and r.json()["assignee"] is None and r.json()["version"] == 3

    # transition: done sets closed_at, reopening clears it
    r = c.post(f"{url}/transition", headers=H("bob"), json={"status": "done"})
    assert r.status_code == 200 and r.json()["status_category"] == "done" and r.json()["closed_at"]
    r = c.post(f"{url}/transition", headers=H("bob"), json={"status": "in_progress", "version": 1})
    assert r.status_code == 409
    r = c.post(f"{url}/transition", headers=H("bob"), json={"status": "in_progress"})
    assert r.json()["closed_at"] is None and r.json()["status"] == "in_progress"

    # list, filters, cursor
    def keys(**params):
        r = c.get(f"{base}/tickets", headers=H("bob"), params=params)
        assert r.status_code == 200, r.text
        return [x["key"] for x in r.json()["tickets"]]
    assert set(keys()) == {"ACME-1", "ACME-2", "ACME-3", "ACME-4", "#1", "BETA-1"}
    assert set(keys(project=acme)) == {"ACME-1", "ACME-2", "ACME-3", "ACME-4"}
    assert keys(type="bug") == ["ACME-1"]
    assert keys(category="started") == ["ACME-1"]
    assert keys(label="checkout") == ["BETA-1"]
    assert keys(q="referti") == ["ACME-2"]
    assert set(keys(assignee="none")) == {"ACME-1", "ACME-2", "ACME-3", "ACME-4", "#1", "BETA-1"}
    c.patch(f"{base}/tickets/{t2['id']}", headers=H("bob"), json={"version": 1, "assignee": "bob"})
    assert keys(assignee="me") == ["ACME-2"]
    seen, cur = [], None
    for _ in range(10):
        params = {"limit": 2, **({"cursor": cur} if cur else {})}
        page = c.get(f"{base}/tickets", headers=H("bob"), params=params).json()
        seen += [x["key"] for x in page["tickets"]]
        cur = page["next_cursor"]
        if not cur:
            break
    assert sorted(seen) == sorted(keys()) and len(seen) == len(set(seen)) == 6
    assert keys()[0] == "ACME-2"                      # most recently updated first
    assert c.get(f"{base}/tickets", headers=H("bob"), params={"cursor": "zzz"}).status_code == 422

    # comments: author edits, owner/admin may delete any, member only own
    r = c.post(f"{url}/comments", headers=H("bob"), json={"body": "Riproducibile su Pixel."})
    assert r.status_code == 201 and r.json()["mine"] is True
    cid = r.json()["id"]
    assert c.post(f"{url}/comments", headers=H("bob"), json={"body": "  "}).status_code == 422
    r = c.patch(f"{url}/comments/{cid}", headers=H("bob"), json={"body": "Riproducibile su Pixel 8."})
    assert r.status_code == 200 and r.json()["edited_at"]
    full = c.get(url, headers=H("bob")).json()
    assert [x["body"] for x in full["comments"]] == ["Riproducibile su Pixel 8."]

    # links
    r = c.post(f"{url}/links", headers=H("bob"),
               json={"kind": "pr", "ref": "https://github.com/acme/care/pull/7", "meta": {"state": "open"}})
    assert r.status_code == 201 and r.json()["links"][0]["kind"] == "pr"
    r = c.post(f"{url}/links", headers=H("bob"), json={"kind": "ticket", "ref": t2["id"],
                                                         "relation": "blocks"})
    assert r.status_code == 201
    for bad in ({"kind": "pr", "ref": "https://user:tok@github.com/x/y/pull/1"},
                {"kind": "nope", "ref": "x"},
                {"kind": "ticket", "ref": t1["id"]},
                {"kind": "ticket", "ref": "tk_00000000000000000000000000"},
                {"kind": "commit", "ref": "abc", "relation": "blocks"},
                {"kind": "url", "ref": "https://x.example", "meta": {"api_token": "x"}}):
        rr = c.post(f"{url}/links", headers=H("bob"), json=bad)
        assert rr.status_code == 422 and code(rr) == "tickets.bad_link", bad
    r = c.request("DELETE", f"{url}/links", headers=H("bob"),
                  params={"kind": "pr", "ref": "https://github.com/acme/care/pull/7"})
    assert r.status_code == 200 and [x["kind"] for x in r.json()["links"]] == ["ticket"]
    assert c.request("DELETE", f"{url}/links", headers=H("bob"),
                     params={"kind": "pr", "ref": "nope"}).status_code == 404

    # events: the timeline, text fields by name only
    evs = c.get(f"{url}/events", headers=H("bob")).json()["events"]
    kinds = [e["kind"] for e in evs]
    assert kinds[0] == "created" and "status" in kinds and "comment" in kinds and "link" in kinds
    assert all(e["actor"] == "bob" and e["via"] == "oidc" for e in evs)
    blob = repr(evs)
    assert "Login" not in blob and "secondi" not in blob and "Pixel" not in blob
    field = [e for e in evs if e["kind"] == "field"][0]
    assert "title" in field["diff"]["fields"] and "title" not in field["diff"]
    after = c.get(f"{url}/events", headers=H("bob"), params={"after": evs[-2]["seq"]}).json()["events"]
    assert [e["seq"] for e in after] == [evs[-1]["seq"]]

    # labels catalogue
    labels = c.get(f"{base}/projects/{acme}/labels", headers=H("bob")).json()["labels"]
    assert {x["name"] for x in labels} >= {"android", "perf", "auth"}
    r = c.put(f"{base}/projects/{acme}/labels/perf", headers=H("bob"), json={"color": "#FF8800"})
    assert r.status_code == 200 and {"name": "perf", "color": "#ff8800"} in r.json()["labels"]
    r = c.put(f"{base}/projects/{acme}/labels/perf", headers=H("bob"), json={"new_name": "performance"})
    assert r.status_code == 200
    assert "performance" in c.get(url, headers=H("bob")).json()["labels"]
    assert c.delete(f"{base}/projects/{acme}/labels/auth", headers=H("bob")).status_code == 200
    assert "auth" not in c.get(url, headers=H("bob")).json()["labels"]
    assert c.put(f"{base}/projects/{acme}/labels/x", headers=H("bob"),
                 json={"color": "red"}).status_code == 422

    # workflow: default, custom, statuses in use, category changes drag tickets
    wf = c.get(f"{base}/projects/{acme}/workflow", headers=H("bob")).json()
    assert wf["custom"] is False and [x["id"] for x in wf["statuses"]] == \
        ["backlog", "todo", "in_progress", "in_review", "done", "cancelled"]
    custom = [{"id": "todo", "name": "Da fare", "category": "unstarted"},
              {"id": "in_progress", "name": "In lavorazione", "category": "review"},
              {"id": "done", "name": "Fatto", "category": "done"},
              {"id": "cancelled", "name": "Annullato", "category": "cancelled"}]
    r = c.put(f"{base}/projects/{acme}/workflow", headers=H("bob"),
              json={"statuses": custom[:1] + custom[2:3]})
    assert r.status_code == 422 and code(r) == "tickets.bad_workflow"
    r = c.put(f"{base}/projects/{acme}/workflow", headers=H("bob"), json={"statuses": custom[2:]})
    assert r.status_code == 422                               # no unstarted status
    r = c.put(f"{base}/projects/{acme}/workflow", headers=H("bob"), json={"statuses": custom})
    assert r.status_code == 200 and r.json()["custom"] is True
    assert c.get(url, headers=H("bob")).json()["status_category"] == "review"
    r = c.put(f"{base}/projects/{acme}/workflow", headers=H("bob"),
              json={"statuses": [custom[0], custom[2], custom[3]]})
    assert r.status_code == 409 and code(r) == "tickets.status_in_use"
    r = c.post(f"{url}/transition", headers=H("bob"), json={"status": "backlog"})
    assert r.status_code == 422 and code(r) == "tickets.bad_status"

    # delete: the reporter's comment stays theirs; a ticket goes (owner/admin), audited by key
    sub_url = f"{base}/tickets/{sub['id']}"
    r = c.delete(f"{base}/tickets/{t1['id']}", headers=H("bob"))
    assert r.status_code == 200 and r.json()["key"] == "ACME-1"
    assert c.get(url, headers=H("bob")).status_code == 404
    if api.TRASH["on"]:
        # SPEC §74: in the trash — hidden, the child keeps its parent until the purge
        assert r.json()["status"] == "trashed" and r.json()["purge_after"]
        assert c.get(sub_url, headers=H("bob")).json()["parent_id"] == t1["id"]
        assert c.delete(f"{base}/trash/{t1['id']}", headers=H("bob")).status_code == 200
        actions = ("ticket.trash", "ticket.purge")
    else:
        actions = ("ticket.delete",)
    assert c.get(sub_url, headers=H("bob")).json()["parent_id"] is None
    audit = c.get(f"{base}/audit", headers=H("bob")).json()["events"]
    for action in actions:
        row = [e for e in audit if e["action"] == action][0]
        assert row["detail"]["key"] == "ACME-1" and "Login" not in repr(row)
    # numbers are never reused
    assert _new(c, sid, acme, title="Dopo la cancellazione")["key"] == "ACME-5"

    # a project with tickets is not deleted; an archived one takes no new tickets
    r = c.delete(f"{base}/projects/{beta}", headers=H("bob"))
    assert r.status_code == 409 and code(r) == "project.has_tickets"
    assert c.patch(f"{base}/projects/{beta}", headers=H("bob"),
                   json={"status": "archived"}).status_code == 200
    r = c.post(f"{base}/projects/{beta}/tickets", headers=H("bob"), json={"title": "x"})
    assert r.status_code == 422 and code(r) == "tickets.project_archived"


def scenario_isolation(c: TestClient, w: Mapping[str, Any]) -> None:
    """Both directions: nothing of one space through another, nothing of a
    work space for a non-member (administrator included), no tickets in a
    personal space, a bound token stays in its space."""
    sid, sid2 = w["ws"], w["ws2"]
    mine = _new(c, sid, w["Acme Care"], title="Solo in Lavoro")
    theirs = _new(c, sid2, w["Delta"], who="carol", title="Solo in Cliente")
    assert theirs["key"] == "DLT-1"

    # carol is not a member of «Lavoro»: 404 on every URL, no oracle
    for method, url, body in (
            ("get", f"/v1/spaces/{sid}/tickets", None),
            ("get", f"/v1/spaces/{sid}/tickets/{mine['id']}", None),
            ("get", f"/v1/spaces/{sid}/tickets/ACME-1", None),
            ("patch", f"/v1/spaces/{sid}/tickets/{mine['id']}", {"version": 1, "title": "x"}),
            ("delete", f"/v1/spaces/{sid}/tickets/{mine['id']}", None),
            ("post", f"/v1/spaces/{sid}/tickets/{mine['id']}/comments", {"body": "x"}),
            ("get", f"/v1/spaces/{sid}/tickets/{mine['id']}/events", None),
            ("post", f"/v1/spaces/{sid}/projects/{w['Acme Care']}/tickets", {"title": "x"}),
            ("get", f"/v1/spaces/{sid}/projects/{w['Acme Care']}/workflow", None)):
        kw = {"json": body} if body is not None else {}
        for who in ("carol", "alice"):          # alice: server admin, not a member
            r = getattr(c, method)(url, headers=H(who), **kw)
            assert r.status_code == 404 and code(r) == "space.not_found", (who, method, url)

    # bob is in both: a ticket of «Cliente» is not found through «Lavoro», by id or key
    for ref in (theirs["id"], "DLT-1"):
        r = c.get(f"/v1/spaces/{sid}/tickets/{ref}", headers=H("bob"))
        assert r.status_code == 404 and code(r) == "tickets.not_found", ref
        r = c.post(f"/v1/spaces/{sid}/tickets/{ref}/comments", headers=H("bob"), json={"body": "x"})
        assert r.status_code == 404, ref
    r = c.post(f"/v1/spaces/{sid}/projects/{w['Delta']}/tickets", headers=H("bob"), json={"title": "x"})
    assert r.status_code == 404 and code(r) == "project.not_found"
    assert theirs["id"] not in {x["id"] for x in
                                c.get(f"/v1/spaces/{sid}/tickets", headers=H("bob")).json()["tickets"]}
    assert mine["id"] not in {x["id"] for x in
                              c.get(f"/v1/spaces/{sid2}/tickets", headers=H("bob")).json()["tickets"]}
    r = c.post(f"/v1/spaces/{sid}/tickets/{mine['id']}/links", headers=H("bob"),
               json={"kind": "ticket", "ref": theirs["id"]})
    assert r.status_code == 422 and code(r) == "tickets.bad_link"
    r = c.patch(f"/v1/spaces/{sid}/tickets/{mine['id']}", headers=H("bob"),
                json={"version": 1, "parent_id": theirs["id"]})
    assert r.status_code == 422 and code(r) == "tickets.bad_parent"
    # an assignee must be a member of THIS space: carol is not in «Lavoro»
    r = c.patch(f"/v1/spaces/{sid}/tickets/{mine['id']}", headers=H("bob"),
                json={"version": 1, "assignee": "carol"})
    assert r.status_code == 422 and code(r) == "tickets.bad_assignee"

    # personal spaces have tickets too (fence-removal plan): the project's own people only,
    # and a ticket of another space is never found through the personal URL
    pp = c.post("/v1/spaces/personal:bob/projects", headers=H("bob"), json={"name": "Orto"}).json()
    r = c.post(f"/v1/spaces/personal:bob/projects/{pp['id']}/tickets", headers=H("bob"),
               json={"title": "Plant tomatoes"})
    assert r.status_code == 201, r.text
    mine_p = r.json()
    r = c.get("/v1/spaces/personal:bob/tickets", headers=H("bob"))
    assert r.status_code == 200 and [t["id"] for t in r.json()["tickets"]] == [mine_p["id"]], r.text
    assert c.get(f"/v1/spaces/personal:bob/tickets/{mine_p['id']}", headers=H("bob")).status_code == 200
    r = c.get(f"/v1/spaces/personal:bob/tickets/{mine['id']}", headers=H("bob"))
    assert r.status_code == 404, "a work ticket is not found through the personal space"
    r = c.get(f"/v1/spaces/{sid}/tickets/{mine_p['id']}", headers=H("bob"))
    assert r.status_code == 404, "a personal ticket is not found through a work space"
    for who in ("carol", "alice"):          # nobody else, the server admin included
        r = c.get(f"/v1/spaces/personal:bob/tickets/{mine_p['id']}", headers=H(who))
        assert r.status_code == 404, who
    # someone else's personal space: 404 as everywhere
    r = c.get("/v1/spaces/personal:carol/tickets", headers=H("bob"))
    assert r.status_code == 404 and code(r) == "space.not_found"

    # a token bound to «Lavoro» does not reach «Cliente»
    r = c.get(f"/v1/spaces/{sid2}/tickets", headers=H("bob", bound=sid))
    assert r.status_code == 403 and code(r) == "space.token_bound"
    assert c.get(f"/v1/spaces/{sid}/tickets", headers=H("bob", bound=sid)).status_code == 200


def scenario_project_scoped(c: TestClient, w: Mapping[str, Any]) -> None:
    """erin is invited to Acme Care (member) and Beta Shop (read only), not to
    Gamma: he sees and touches exactly that."""
    sid = w["ws"]
    base = f"/v1/spaces/{sid}"
    acme, beta, gamma = w["Acme Care"], w["Beta Shop"], w["Gamma"]
    r = c.post(f"{base}/members", headers=H("bob"),
               json={"user_id": "erin", "project_scope": "selected",
                     "projects": {acme: "member", beta: "guest_readonly"}})
    assert r.status_code == 201, r.text
    a = _new(c, sid, acme, title="Visibile a erin")
    g = _new(c, sid, gamma, title="Invisibile a erin")
    beta_tickets = c.get(f"{base}/tickets", headers=H("bob"), params={"project": beta}).json()["tickets"]

    listed = {x["project_id"] for x in c.get(f"{base}/tickets", headers=H("erin")).json()["tickets"]}
    assert gamma not in listed and acme in listed
    assert c.get(f"{base}/tickets/{a['id']}", headers=H("erin")).status_code == 200
    r = c.get(f"{base}/tickets/{g['id']}", headers=H("erin"))
    assert r.status_code == 404 and code(r) == "tickets.not_found"
    r = c.get(f"{base}/tickets", headers=H("erin"), params={"project": gamma})
    assert r.status_code == 404 and code(r) == "project.not_found"
    r = c.post(f"{base}/projects/{gamma}/tickets", headers=H("erin"), json={"title": "x"})
    assert r.status_code == 404 and code(r) == "project.not_found"
    assert c.get(f"{base}/projects/{gamma}/workflow", headers=H("erin")).status_code == 404

    # read only in Beta: reads yes, writes 403
    if beta_tickets:
        bt = beta_tickets[0]
        assert c.get(f"{base}/tickets/{bt['id']}", headers=H("erin")).status_code == 200
        r = c.post(f"{base}/tickets/{bt['id']}/comments", headers=H("erin"), json={"body": "x"})
        assert r.status_code == 403 and code(r) == "space.forbidden"
    r = c.post(f"{base}/projects/{beta}/tickets", headers=H("erin"), json={"title": "x"})
    assert r.status_code == 403

    # member in Acme: create, comment, close; not delete, not the workflow
    d = _new(c, sid, acme, who="erin", title="Aperto da erin", assignee="me")
    assert d["assignee"] == "erin"
    r = c.post(f"{base}/tickets/{d['id']}/transition", headers=H("erin"), json={"status": "done"})
    assert r.status_code == 200
    assert c.delete(f"{base}/tickets/{d['id']}", headers=H("erin")).status_code == 403
    r = c.put(f"{base}/projects/{acme}/workflow", headers=H("erin"),
              json={"statuses": [{"id": "todo", "name": "x", "category": "unstarted"},
                                 {"id": "done", "name": "y", "category": "done"},
                                 {"id": "cancelled", "name": "z", "category": "cancelled"}]})
    assert r.status_code == 403
    # links only to tickets he can read
    r = c.post(f"{base}/tickets/{d['id']}/links", headers=H("erin"), json={"kind": "ticket", "ref": g["id"]})
    assert r.status_code == 422 and code(r) == "tickets.bad_link"
    # he can be assigned in Acme, not in Gamma
    r = c.patch(f"{base}/tickets/{g['id']}", headers=H("bob"), json={"version": 1, "assignee": "erin"})
    assert r.status_code == 422 and code(r) == "tickets.bad_assignee"
    r = c.patch(f"{base}/tickets/{a['id']}", headers=H("bob"), json={"version": 1, "assignee": "erin"})
    assert r.status_code == 200
    # bob deletes erin's comment as the space owner; erin cannot delete bob's
    cb = c.post(f"{base}/tickets/{a['id']}/comments", headers=H("bob"), json={"body": "di bob"}).json()
    cd = c.post(f"{base}/tickets/{a['id']}/comments", headers=H("erin"), json={"body": "di erin"}).json()
    assert c.patch(f"{base}/tickets/{a['id']}/comments/{cb['id']}", headers=H("erin"),
                   json={"body": "x"}).status_code == 403
    assert c.delete(f"{base}/tickets/{a['id']}/comments/{cb['id']}", headers=H("erin")).status_code == 403
    assert c.delete(f"{base}/tickets/{a['id']}/comments/{cd['id']}", headers=H("bob")).status_code == 200
    assert c.delete(f"{base}/tickets/{a['id']}/comments/{cb['id']}", headers=H("bob")).status_code == 200
    # removed from the space: everything goes 404 at once
    assert c.delete(f"{base}/members/erin", headers=H("bob")).status_code == 200
    r = c.get(f"{base}/tickets/{a['id']}", headers=H("erin"))
    assert r.status_code == 404 and code(r) == "space.not_found"


def scenario_feed_work_internal(c: TestClient, w: Mapping[str, Any]) -> None:
    """SPEC §59: the event feed, «my work», brain-assist's door, the
    service-wide events, and bound tokens on the spaces/projects routes."""
    sid, sid2 = w["ws"], w["ws2"]
    base = f"/v1/spaces/{sid}"
    acme, gamma = w["Acme Care"], w["Gamma"]
    cur = c.get("/v1/internal/tickets/events", headers=SVC).json()["next"]
    start = cur
    assert c.get("/v1/internal/tickets/events", headers=SVC, params={"after": cur}).json()["events"] == []

    # brain-assist creates AS bob: the same rules, the events say `via`
    r = c.post(f"/v1/internal/spaces/{sid}/projects/{acme}/tickets", headers=SVC,
               params={"as_user": "bob", "via": "eri"},
               json={"title": "Dalla chat", "assignee": "bob", "priority": "urgent", "due": "2020-01-01"})
    assert r.status_code == 201, r.text
    t = r.json()
    g = _new(c, sid, gamma, title="Solo Gamma", assignee="bob")
    for params, err in (({"as_user": "carol"}, "space.not_found"),     # not a member of «Lavoro»
                        ({"as_user": "assistant"}, "tickets.bad_person"),
                        ({"as_user": "bob", "via": "root; drop"}, "tickets.bad_via")):
        rr = c.get(f"/v1/internal/spaces/{sid}/tickets", headers=SVC, params=params)
        assert code(rr) == err, (params, rr.status_code, code(rr))
    assert c.get(f"/v1/internal/spaces/{sid}/tickets", params={"as_user": "bob"},
                 headers=H("bob")).status_code == 403                     # not a service credential

    # the feed: in order, filtered by project for a project-scoped member
    feed = c.get(f"{base}/tickets/feed", headers=H("bob"), params={"after": start}).json()
    kinds = [(e["key"], e["kind"]) for e in feed["events"]]
    assert kinds[:2] == [(t["key"], "created"), (g["key"], "created")]
    assert feed["events"][0]["via"] == "eri" and feed["next"] == feed["events"][-1]["seq"]
    assert "Dalla chat" not in repr(feed)                                 # no text in the feed
    r = c.post(f"{base}/members", headers=H("bob"), json={"user_id": "erin", "project_scope": "selected",
                                                         "projects": {acme: "member"}})
    assert r.status_code == 201, r.text
    keys = {e["key"] for e in c.get(f"{base}/tickets/feed", headers=H("erin"),
                                    params={"after": start}).json()["events"]}
    assert t["key"] in keys and g["key"] not in keys
    r = c.get(f"{base}/tickets/feed", headers=H("bob"), params={"after": feed["next"], "wait": 1})
    assert r.json() == {"space_id": sid, "events": [], "next": feed["next"]}
    assert code(c.get(f"{base}/tickets/feed", headers=H("carol"))) == "space.not_found"

    # «my work»: across spaces, a bound token only its own
    _new(c, sid2, w["Delta"], who="carol", title="Per bob in Cliente", assignee="bob")
    rep = _new(c, sid, acme, title="In revisione da bob")
    wf = c.get(f"{base}/projects/{acme}/workflow", headers=H("bob")).json()["statuses"]
    rv = next(x["id"] for x in wf if x["category"] == "review")         # custom workflows too
    assert c.post(f"{base}/tickets/{rep['id']}/transition", headers=H("bob"),
                  json={"status": rv}).status_code == 200
    mw = c.get("/v1/me/work", headers=H("bob")).json()
    by = {s["space"]["id"]: s for s in mw["spaces"]}
    assert set(by) == {sid, sid2}
    mine = by[sid]
    assert {x["key"] for x in mine["assigned"]} >= {t["key"], g["key"]}
    assert mine["counts"]["urgent"] >= 1 and t["key"] in {x["key"] for x in mine["due_soon"]}
    assert rep["key"] in {x["key"] for x in mine["in_review"]}
    assert "body" not in repr(mine["assigned"][0])
    c.post(f"{base}/tickets/{t['id']}/transition", headers=H("bob"), json={"status": "done"})
    mine = {s["space"]["id"]: s for s in c.get("/v1/me/work", headers=H("bob")).json()["spaces"]}[sid]
    assert t["key"] not in {x["key"] for x in mine["assigned"]}             # closed: not work any more

    def listed(**params):
        return {x["key"] for x in c.get(f"{base}/tickets", headers=H("bob"),
                                        params={"limit": 200, **params}).json()["tickets"]}
    assert t["key"] in listed() and t["key"] not in listed(open="true")
    assert g["key"] in listed(open="true")
    bound = c.get("/v1/me/work", headers=H("bob", bound=sid2)).json()
    assert [s["space"]["id"] for s in bound["spaces"]] == [sid2]
    erin = c.get("/v1/me/work", headers=H("erin")).json()["spaces"]
    assert [s["space"]["id"] for s in erin] == [sid]
    assert c.get("/v1/internal/me/work", headers=SVC, params={"as_user": "bob"}).json()["spaces"]

    # the service-wide events: every work space, with what a notifier needs
    ev = c.get("/v1/internal/tickets/events", headers=SVC, params={"after": cur}).json()["events"]
    hit = [e for e in ev if e["ticket_id"] == t["id"] and e["kind"] == "created"][0]
    assert hit["space_id"] == sid and hit["assignee"] == "bob" and hit["title"] == "Dalla chat"
    assert {e["space_id"] for e in ev} == {sid, sid2}
    assert c.get("/v1/internal/tickets/events", headers=H("bob")).status_code == 403

    # a token bound to «Lavoro» is refused on «Cliente»'s space and project URLs
    for url in (f"/v1/spaces/{sid2}", f"/v1/spaces/{sid2}/members", f"/v1/spaces/{sid2}/projects",
                f"/v1/spaces/{sid2}/projects/{w['Delta']}", "/v1/spaces/personal:bob/projects"):
        r = c.get(url, headers=H("bob", bound=sid))
        assert r.status_code == 403 and code(r) == "space.token_bound", url
    assert c.get(f"/v1/spaces/{sid}/projects", headers=H("bob", bound=sid)).status_code == 200
    assert c.get(f"/v1/spaces/{sid2}/projects", headers=H("bob")).status_code == 200


def scenario_flag_off(c_off: TestClient, w: Mapping[str, Any]) -> None:
    """SPACES_ENABLED off: every ticket route answers 404 spaces.disabled,
    for every caller, whatever the space."""
    sid = w["ws"]
    for method, url, body in (
            ("get", f"/v1/spaces/{sid}/tickets", None),
            ("get", "/v1/spaces/personal:bob/tickets", None),
            ("post", f"/v1/spaces/{sid}/projects/{w['Acme Care']}/tickets", {"title": "x"}),
            ("get", f"/v1/spaces/{sid}/tickets/ACME-1", None),
            ("get", f"/v1/spaces/{sid}/projects/{w['Acme Care']}/workflow", None),
            ("put", f"/v1/spaces/{sid}/projects/{w['Acme Care']}/labels/x", {}),
            ("get", f"/v1/spaces/{sid}/tickets/feed", None),
            ("get", "/v1/me/work", None)):
        kw = {"json": body} if body is not None else {}
        for who in ("bob", "alice", "carol"):
            r = getattr(c_off, method)(url, headers=H(who), **kw)
            assert r.status_code == 404 and code(r) == "spaces.disabled", (who, method, url)
    r = c_off.get("/v1/internal/tickets/events", headers=SVC)
    assert r.status_code == 404 and code(r) == "spaces.disabled"


def scenario_trash(c: TestClient, w: Mapping[str, Any], age: Callable[[str, int], None]) -> None:
    """SPEC §74: the 30-day trash of tickets and comments. `age(id, days)` moves
    a trashed item's deletion `days` into the past (the store's clock or SQL).

    frank joins «Lavoro» as a plain member: he comments and trashes his own
    comment, never a ticket; bob (owner) trashes, restores and purges; carol
    (another space) and alice (server admin, not a member) reach nothing."""
    sid, sid2, acme = w["ws"], w["ws2"], w["Acme Care"]
    base = f"/v1/spaces/{sid}"
    r = c.post(f"{base}/members", headers=H("bob"), json={"user_id": "frank"})
    assert r.status_code in (201, 409), r.text
    t = _new(c, sid, acme, title="Cestino di prova", body="parolaunica nel cestino", assignee="me")
    url = f"{base}/tickets/{t['id']}"
    cm = c.post(f"{url}/comments", headers=H("frank"), json={"body": "Il commento di frank"}).json()
    start = c.get(f"{base}/tickets/feed", headers=H("bob"), params={"latest": 1}).json()["next"] - 10
    svc_cur = c.get("/v1/internal/tickets/events", headers=SVC, params={"after": -1}).json()["next"]

    # a member trashes his own comment (not bob's, not a ticket)
    assert c.delete(url, headers=H("frank")).status_code == 403
    r = c.delete(f"{url}/comments/{cm['id']}", headers=H("frank"))
    assert r.status_code == 200 and r.json()["status"] == "trashed" and r.json()["purge_after"]
    assert cm["id"] not in {x["id"] for x in c.get(url, headers=H("bob")).json()["comments"]}
    assert c.get(f"{url}/comments", headers=H("bob")).json()["comments"] == []
    r = c.patch(f"{url}/comments/{cm['id']}", headers=H("frank"), json={"body": "x"})
    assert r.status_code == 404
    mine = {t["id"], cm["id"]}         # other scenarios may have left things in bob's trash

    def trash_of(who, **params):
        return [i for i in c.get(f"{base}/trash", headers=H(who), params=params).json()["items"]
                if i["id"] in mine]
    for who in ("frank", "bob"):                          # the deleter, and the owner
        items = trash_of(who)
        assert [(i["kind"], i["id"]) for i in items] == [("comment", cm["id"])], who
        assert items[0]["ticket_key"] == t["key"] and items[0]["excerpt"] == "Il commento di frank"

    # bob trashes the ticket: hidden from every listing, search, feed, «my work»
    r = c.delete(url, headers=H("bob"))
    assert r.status_code == 200 and r.json()["status"] == "trashed", r.text
    assert r.json()["purge_after"] > r.json()["deleted_at"]
    assert c.get(url, headers=H("bob")).status_code == 404
    assert c.get(f"{base}/tickets/{t['key']}", headers=H("bob")).status_code == 404
    assert c.post(f"{url}/comments", headers=H("bob"), json={"body": "x"}).status_code == 404
    listed = {x["id"] for x in c.get(f"{base}/tickets", headers=H("bob")).json()["tickets"]}
    assert t["id"] not in listed
    assert c.get(f"{base}/tickets", headers=H("bob"), params={"q": "parolaunica"}).json()["tickets"] == []
    feed = c.get(f"{base}/tickets/feed", headers=H("bob"), params={"after": start}).json()["events"]
    assert t["id"] not in {e["ticket_id"] for e in feed}
    latest = c.get(f"{base}/tickets/feed", headers=H("bob"), params={"latest": 50}).json()["events"]
    assert t["id"] not in {e["ticket_id"] for e in latest}
    evs = c.get("/v1/internal/tickets/events", headers=SVC, params={"after": svc_cur}).json()["events"]
    assert t["id"] not in {e["ticket_id"] for e in evs}            # no notification about it
    for sp_ in c.get("/v1/me/work", headers=H("bob")).json()["spaces"]:
        assert t["id"] not in {x["id"] for x in sp_["assigned"]}
    other = _new(c, sid, acme, title="Vivo")
    r = c.post(f"{base}/tickets/{other['id']}/links", headers=H("bob"), json={"kind": "ticket", "ref": t["id"]})
    assert r.status_code == 422
    r = c.patch(f"{base}/tickets/{other['id']}", headers=H("bob"), json={"version": 1, "parent_id": t["id"]})
    assert r.status_code == 422
    # the internal door (ERI, agents) sees exactly what the person sees
    r = c.get(f"/v1/internal/spaces/{sid}/tickets/{t['id']}", headers=SVC, params={"as_user": "bob"})
    assert r.status_code == 404

    # the trash: bob sees the ticket (its comment goes and comes back with it)
    whole = c.get(f"{base}/trash", headers=H("bob")).json()
    assert whole["retention_days"] == 30 and "parolaunica" not in repr(whole)  # titles, never bodies
    assert [(i["kind"], i["id"], i["key"]) for i in trash_of("bob")] == [("ticket", t["id"], t["key"])]
    assert trash_of("bob", project=w["Gamma"]) == []
    # frank did not trash it and may not delete tickets: nothing to see, nothing to do
    assert c.get(f"{base}/trash", headers=H("frank")).json()["items"] == []
    for method, path in (("post", f"{base}/trash/{t['id']}/restore"), ("delete", f"{base}/trash/{t['id']}")):
        r = getattr(c, method)(path, headers=H("frank"))
        assert r.status_code == 404 and code(r) == "trash.not_found", (method, path)
    # leaks: another space's URL, a non-member, the server admin, a bound token
    assert t["id"] not in repr(c.get(f"/v1/spaces/{sid2}/trash", headers=H("bob")).json())
    r = c.post(f"/v1/spaces/{sid2}/trash/{t['id']}/restore", headers=H("bob"))
    assert r.status_code == 404 and code(r) == "trash.not_found"
    for who in ("carol", "alice"):
        for method, path in (("get", f"{base}/trash"), ("post", f"{base}/trash/{t['id']}/restore"),
                             ("delete", f"{base}/trash/{t['id']}"), ("delete", f"{base}/trash")):
            r = getattr(c, method)(path, headers=H(who))
            assert r.status_code == 404 and code(r) == "space.not_found", (who, method, path)
    r = c.get(f"{base}/trash", headers=H("bob", bound=sid2))
    assert r.status_code == 403 and code(r) == "space.token_bound"
    r = c.get("/v1/spaces/personal:bob/trash", headers=H("bob"))
    assert r.status_code == 200 and not r.json().get("items"), r.text
    # a live ticket is not «in the trash»
    r = c.delete(f"{base}/trash/{other['id']}", headers=H("bob"))
    assert r.status_code == 404 and code(r) == "trash.not_found"
    assert c.get(f"{base}/tickets/{other['id']}", headers=H("bob")).status_code == 200

    # restore: back everywhere, with its history; frank's comment is still in the trash
    r = c.post(f"{base}/trash/{t['id']}/restore", headers=H("bob"))
    assert r.status_code == 200 and r.json()["ticket"]["id"] == t["id"], r.text
    got = c.get(url, headers=H("bob")).json()
    assert got["title"] == "Cestino di prova" and got["comments"] == []
    kinds = [e["kind"] for e in c.get(f"{url}/events", headers=H("bob")).json()["events"]]
    assert kinds[-2:] == ["trash", "restore"] and "comment_trash" in kinds
    assert t["id"] in {x["id"] for x in c.get(f"{base}/tickets", headers=H("bob"),
                                               params={"q": "parolaunica"}).json()["tickets"]}
    assert [i["id"] for i in trash_of("frank")] == [cm["id"]]
    r = c.post(f"{base}/trash/{cm['id']}/restore", headers=H("frank"))
    assert r.status_code == 200 and r.json()["comment"]["body"] == "Il commento di frank"
    assert [x["id"] for x in c.get(url, headers=H("bob")).json()["comments"]] == [cm["id"]]
    audit = [e["action"] for e in c.get(f"{base}/audit", headers=H("bob")).json()["events"]]
    assert "ticket.trash" in audit and "ticket.restore" in audit

    # delete forever: the comment, by its author; then gone for everybody
    assert c.delete(f"{url}/comments/{cm['id']}", headers=H("frank")).status_code == 200
    r = c.delete(f"{base}/trash/{cm['id']}", headers=H("frank"))
    assert r.status_code == 200 and r.json()["status"] == "purged"
    assert c.post(f"{base}/trash/{cm['id']}/restore", headers=H("bob")).status_code == 404
    assert trash_of("bob") == []

    # «Svuota cestino»: what the caller may purge, nothing else
    t2 = _new(c, sid, acme, title="Secondo nel cestino")
    assert c.delete(f"{base}/tickets/{t2['id']}", headers=H("bob")).status_code == 200
    assert c.delete(f"{base}/trash", headers=H("frank")).json() == {"status": "purged", "tickets": 0,
                                                                   "comments": 0}
    assert c.delete(f"{base}/trash", headers=H("bob")).json()["tickets"] >= 1
    assert c.get(f"{base}/trash", headers=H("bob")).json()["items"] == []
    assert c.post(f"{base}/trash/{t2['id']}/restore", headers=H("bob")).status_code == 404

    # the daily purge: only what is older than the retention, service only
    t3 = _new(c, sid, acme, title="Scade")
    t4 = _new(c, sid, acme, title="Resta")
    c4 = c.post(f"{base}/tickets/{t4['id']}/comments", headers=H("bob"), json={"body": "vecchio"}).json()
    for x in (t3["id"],):
        assert c.delete(f"{base}/tickets/{x}", headers=H("bob")).status_code == 200
    assert c.delete(f"{base}/tickets/{t4['id']}/comments/{c4['id']}", headers=H("bob")).status_code == 200
    assert c.delete(f"{base}/tickets/{t['id']}", headers=H("bob")).status_code == 200    # fresh
    age(t3["id"], 31)
    age(c4["id"], 31)
    assert c.post("/v1/internal/trash/purge", headers=H("bob"), json={}).status_code == 403
    r = c.post("/v1/internal/trash/purge", headers=SVC, json={})
    assert r.status_code == 200 and r.json()["days"] == 30, r.text
    assert r.json()["tickets"] == 1 and r.json()["comments"] == 1
    left = [i["id"] for i in c.get(f"{base}/trash", headers=H("bob")).json()["items"]]
    assert left == [t["id"]], left
    assert c.get(f"{base}/tickets/{t4['id']}", headers=H("bob")).json()["comments"] == []
    assert c.post("/v1/internal/trash/purge", headers=SVC, json={"days": 0}).status_code == 422
    # the restored-then-trashed ticket comes back once more, for the next scenarios
    assert c.post(f"{base}/trash/{t['id']}/restore", headers=H("bob")).status_code == 200


def scenario_trash_flag_off(c_off: TestClient, w: Mapping[str, Any]) -> None:
    sid = w["ws"]
    for method, url in (("get", f"/v1/spaces/{sid}/trash"), ("delete", f"/v1/spaces/{sid}/trash"),
                        ("post", f"/v1/spaces/{sid}/trash/tk_01JZZZZZZZZZZZZZZZZZZZZZZZ/restore")):
        r = getattr(c_off, method)(url, headers=H("bob"))
        assert r.status_code == 404 and code(r) == "spaces.disabled", (method, url)
    r = c_off.post("/v1/internal/trash/purge", headers=SVC, json={})
    assert r.status_code == 404 and code(r) == "spaces.disabled"


def scenario_eri(c: TestClient, w: Mapping[str, Any]) -> None:
    """SPEC §85: ERI as the assignee and as the author of its replies — only
    through brain-assist's internal door (`via` eri…), always with the rights
    of the person it works for, who stays the actor of the events."""
    sid, eri = w["ws"], tk.ERI_ACTOR
    t = _new(c, sid, w["Acme Care"], title="ERI ci lavora")
    url, iurl = f"/v1/spaces/{sid}/tickets/{t['id']}", f"/v1/internal/spaces/{sid}/tickets/{t['id']}"
    as_bob = {"as_user": "bob", "via": "eri:code"}

    # a plain edit never assigns ERI (it would start nothing), nor an MCP token
    r = c.patch(url, headers=H("bob"), json={"assignee": eri, "version": t["version"]})
    assert r.status_code == 422 and code(r) == "tickets.eri_by_action"
    r = c.patch(iurl, headers=SVC, params={"as_user": "bob", "via": "mcp:tok1"},
                json={"assignee": eri, "version": t["version"]})
    assert code(r) == "tickets.eri_by_action"
    r = c.post(f"/v1/spaces/{sid}/projects/{w['Acme Care']}/tickets", headers=H("bob"),
               json={"title": "x", "assignee": eri})
    assert code(r) == "tickets.eri_by_action"

    # SPEC §854.5: a crew is an agent assignee on the same terms as ERI: internal door only, kept by an editor
    crew = "agent:crew:cr_0123456789ab"
    r = c.patch(url, headers=H("bob"), json={"assignee": crew, "version": t["version"]})
    assert r.status_code == 422 and code(r) == "tickets.crew_by_action"
    r = c.patch(iurl, headers=SVC, params={"as_user": "bob", "via": "mcp:tok1"},
                json={"assignee": crew, "version": t["version"]})
    assert code(r) == "tickets.crew_by_action"
    r = c.patch(iurl, headers=SVC, params={"as_user": "bob", "via": "eri:crew"},
                json={"assignee": "agent:crew:nope", "version": t["version"]})
    assert r.status_code == 422 and code(r) == "tickets.bad_assignee"
    r = c.patch(iurl, headers=SVC, params={"as_user": "bob", "via": "eri:crew"},
                json={"assignee": crew, "version": t["version"]})
    assert r.status_code == 200 and r.json()["assignee"] == crew
    r2 = c.patch(url, headers=H("bob"), json={"assignee": crew, "title": "renamed", "version": r.json()["version"]})
    assert r2.status_code == 200 and r2.json()["assignee"] == crew
    r3 = c.patch(iurl, headers=SVC, params={"as_user": "bob", "via": "eri:crew"},
                 json={"assignee": "", "version": r2.json()["version"]})
    assert r3.status_code == 200 and not r3.json()["assignee"]
    t = c.get(url, headers=H("bob")).json()

    # brain-assist, for bob: ERI assigned, «In corso»
    r = c.patch(iurl, headers=SVC, params=as_bob,
                json={"assignee": eri, "status": "in_progress", "version": t["version"]})
    assert r.status_code == 200, r.text
    t2 = r.json()
    assert t2["assignee"] == eri and t2["status_category"] == "started"
    # an editor that sends every field back keeps ERI
    r = c.patch(url, headers=H("bob"), json={"assignee": eri, "title": "ERI ci lavora ancora",
                                             "version": t2["version"]})
    assert r.status_code == 200 and r.json()["assignee"] == eri, r.text
    # a person is not notified as «ERI»: no «my work» for it, nobody's list changes
    mine = c.get("/v1/me/work", headers=H("bob")).json()["spaces"]
    assert t["key"] not in {x["key"] for s in mine for x in s["assigned"]}
    assert t["key"] in {x["key"] for x in c.get(f"/v1/spaces/{sid}/tickets", headers=H("bob"),
                                                 params={"assignee": eri}).json()["tickets"]}

    # ERI's reply: written by ERI, with bob's right, bob in the event
    r = c.post(f"{iurl}/comments", headers=SVC, params=as_bob, json={"body": "Ho iniziato", "as_eri": True})
    assert r.status_code == 201, r.text
    cm = r.json()
    assert cm["author"] == eri and cm["mine"] is False
    evs = c.get(f"{url}/events", headers=H("bob")).json()["events"]
    last = [e for e in evs if e["kind"] == "comment"][-1]
    assert last["actor"] == "bob" and last["via"] == "eri:code"
    # nobody else writes as ERI: the public door, an MCP token
    r = c.post(f"{url}/comments", headers=H("bob"), json={"body": "finto", "as_eri": True})
    assert r.status_code == 422 and code(r) == "tickets.bad_author"
    r = c.post(f"{iurl}/comments", headers=SVC, params={"as_user": "bob", "via": "mcp:tok1"},
               json={"body": "finto", "as_eri": True})
    assert code(r) == "tickets.bad_author"
    # and ERI's words stay ERI's: the person who drove the session cannot edit them
    r = c.patch(f"{url}/comments/{cm['id']}", headers=H("bob"), json={"body": "riscritto"})
    assert r.status_code == 403 and code(r) == "tickets.not_author"
    # the person's rules: a non-member cannot have ERI write for them, nor see the ticket
    r = c.post(f"{iurl}/comments", headers=SVC, params={"as_user": "carol", "via": "eri:code"},
               json={"body": "da fuori", "as_eri": True})
    assert code(r) == "space.not_found"
    # the session ↔ ticket link is an ordinary `code_session` link
    r = c.post(f"{iurl}/links", headers=SVC, params=as_bob,
               json={"kind": "code_session", "ref": "0123456789abcdef0123456789abcdef"})
    assert r.status_code == 201, r.text
    assert any(x["kind"] == "code_session" for x in c.get(url, headers=H("bob")).json()["links"])


def scenario_board(c: TestClient, w: Mapping[str, Any]) -> None:
    """SPEC §778: the project board. Run offline and on real Postgres (0022 applied)."""
    from brain_core.scopes import board as bd
    sid, pid = w["ws"], w["Gamma"]
    base = f"/v1/spaces/{sid}"

    def board(**params):
        r = c.get(f"{base}/projects/{pid}/board", headers=H("bob"), params=params)
        assert r.status_code == 200, r.text
        return r.json()

    def move(ref, status, **body):
        return c.post(f"{base}/tickets/{ref}/move", headers=H("bob"), json={"status": status, **body})

    def order(b, col):
        cards = [{"id": x["id"], "rank": x["rank"], "updated": x["updated"]} for x in b["cards"]
                 if x["column"] == col]
        return [i for i in (x["id"] for x in bd.display_order(cards)) if i in mine]

    before = len(board()["cards"])           # the project may already hold tickets of earlier scenarios
    t = [_new(c, sid, pid, title=f"Scheda {i}") for i in range(3)]
    mine = {x["id"] for x in t}
    b0 = board()
    assert [x["key"] for x in b0["columns"]][0] == "backlog" and len(b0["cards"]) == before + 3
    # lazy ranks on the first move into a column (new ranks, none lost)
    assert move(t[0]["id"], "todo").status_code == 200
    b1 = board()
    assert all(x["rank"] for x in b1["cards"] if x["column"] == "todo")
    assert order(b1, "todo")[-1] == t[0]["id"]
    # across columns with a neighbour: one call, status + rank, event, version
    r = move(t[1]["id"], "in_progress", version=1)
    assert r.status_code == 200 and r.json()["ticket"]["version"] == 2, r.text
    r = move(t[2]["id"], "in_progress", before=t[1]["id"], version=1)
    assert r.status_code == 200, r.text
    assert order(board(), "in_progress") == [t[2]["id"], t[1]["id"]]
    # a stale version loses, nothing written
    r = move(t[2]["id"], "todo", version=1)
    assert r.status_code == 409 and r.headers.get("X-Error-Code") == "tickets.conflict"
    assert order(board(), "in_progress") == [t[2]["id"], t[1]["id"]]
    # neighbour outside the target column
    r = move(t[2]["id"], "todo", before=t[1]["id"])
    assert r.status_code == 422 and r.headers.get("X-Error-Code") == "board.rank"
    # delta: only what changed since, plus the live ids
    from datetime import datetime, timedelta
    rev = board()["rev"]
    # `since` is served with a 2 s overlap (late commits), so «nothing new» is asked from the future
    assert board(since=(datetime.fromisoformat(rev) + timedelta(seconds=10)).isoformat())["cards"] == []
    assert move(t[0]["id"], "in_progress", before=t[2]["id"]).status_code == 200
    d = board(since=rev)
    assert t[0]["id"] in [x["id"] for x in d["cards"]] and mine <= set(d["order"])
    # agent prompt: stored, never in the card, never in events
    r = c.patch(f"{base}/tickets/{t[0]['id']}", headers=H("bob"),
                json={"agent_prompt": "Solo dati sintetici.", "version": 2})
    assert r.status_code == 200 and r.json()["agent_prompt"] == "Solo dati sintetici.", r.text
    assert "Solo dati" not in str(board()["cards"])
    assert board()["cards"] and any(x["has_prompt"] for x in board()["cards"] if x["id"] == t[0]["id"])
    evs = c.get(f"{base}/tickets/{t[0]['id']}/events", headers=H("bob")).json()["events"]
    assert "Solo dati" not in str(evs)
