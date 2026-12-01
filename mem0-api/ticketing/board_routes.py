# SPDX-License-Identifier: AGPL-3.0-only
"""The project board (SPEC §778.3): `GET …/projects/{pid}/board` and `POST …/tickets/{ref}/move`.

A card is a work ticket, a column is a workflow status. Rights are the ticket rights, unchanged.
Moving a card NEVER starts an agent (§778.4 rule 0): this module has no way to."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Mapping, Optional

from fastapi import Depends, Header, HTTPException, Query
from pydantic import BaseModel

from brain_core.scopes import board as bd
from brain_core.scopes import spaces as sp
from brain_core.scopes import tickets as tk
from .common import BOARD, _err, _iso
from .models import _version

#: A card's body in the board payload (the sheet loads the whole ticket).
CARD_BODY_MAX = 280

#: Seconds of overlap when serving `since` (see `get_board`).
OVERLAP_S = 2


class MoveBody(BaseModel):
    status: str
    before: Optional[str] = None      # ticket ref (id or KEY-n) of a card of the target column
    after: Optional[str] = None
    version: Optional[int] = None


def _dt(v: Any) -> datetime:
    d = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def _on() -> None:
    if not BOARD["on"]:
        raise _err(503, "board.unavailable", "the board needs migration 0022_ticket_board")


def register(router, ns) -> None:
    B, any_actor, clean, ensure, ev, get_store, load, project, ticket, view = (
        ns.B, ns.any_actor, ns.clean, ns.ensure, ns.ev, ns.get_store, ns.load, ns.project,
        ns.ticket, ns.view)

    def can_of(ms, pid: str) -> Dict[str, bool]:
        w = sp.can(ms, sp.C_TICKETS_WRITE, pid)
        return {"edit": w, "move": w, "create": w, "close": sp.can(ms, sp.C_TICKETS_CLOSE, pid),
                "assign": w, "run": w}

    def card_of(t: Mapping[str, Any], links: List[Mapping[str, Any]], by_id: Mapping[str, Mapping[str, Any]],
                children: Mapping[str, List[int]]) -> Dict[str, Any]:
        body = str(t.get("body") or "")
        blocked: Dict[str, Dict[str, Any]] = {}
        out_links, session = [], False
        for l in links:
            if l["kind"] == "ticket" and l.get("relation") in ("blocked_by", "blocks"):
                # «t blocked_by o» on t, or «o blocks t» on o (seen from o's side below)
                if l["ticket_id"] == t["id"] and l["relation"] == "blocked_by":
                    blocked[l["ref"]] = {"id": l["ref"]}
            elif l["kind"] == "code_session":
                session = True
            elif l["kind"] == "pr":
                out_links.append({"kind": "pr", "ref": l["ref"]})
        for l in (x for x in links if x["kind"] == "ticket" and x["relation"] == "blocks" and x["ref"] == t["id"]):
            blocked[l["ticket_id"]] = {"id": l["ticket_id"]}
        bl = []
        for oid in sorted(blocked):
            o = by_id.get(oid)
            if o is None:
                continue
            bl.append({"ref": tk.ticket_key(o.get("project_key"), o["number"]),
                       "open": o["status_category"] not in tk.CLOSED_CATEGORIES})
        a = t.get("assignee")
        executor = None
        if a == tk.ERI_ACTOR:
            executor = {"kind": "eri", "label": "ERI", "state": "assigned"}
        elif session and t["status_category"] not in tk.CLOSED_CATEGORIES:   # a finished card keeps no «ERI» chip
            executor = {"kind": "eri", "label": "ERI", "state": "linked"}
        done_total = children.get(t["id"])
        return {"id": t["id"], "ref": tk.ticket_key(t.get("project_key"), t["number"]),
                "title": t["title"], "body": body[:CARD_BODY_MAX], "column": t["status"],
                "rank": t.get("rank"), "priority": t["priority"], "labels": list(t.get("labels") or []),
                "due": t.get("due"), "assignee": {"id": a, "name": a} if a and a != tk.ERI_ACTOR else None,
                "executor": executor, "blocked_by": bl,
                "children": {"done": done_total[0], "total": done_total[1]} if done_total else {"done": 0, "total": 0},
                "links": out_links, "version": t["version"], "updated": t["updated_at"],
                "has_prompt": bool(t.get("agent_prompt"))}

    @router.get(B + "/spaces/{space_id}/projects/{project_id}/board")
    def get_board(space_id: str, project_id: str, since: Optional[str] = None,
                  assignee: Optional[str] = None, label: Optional[str] = None,
                  q: Optional[str] = Query(default=None, max_length=200), act=Depends(any_actor)):
        _on()
        s, ms = load(space_id, act)
        p = project(s, ms, project_id)
        pid = p["id"]
        if since:
            try:
                datetime.fromisoformat(since.replace("Z", "+00:00"))
            except ValueError:
                raise _err(422, "tickets.bad_since", "since: the `rev` of a previous answer")
        st = get_store()
        wf = st.workflow(pid)
        f: Dict[str, Any] = {"project_id": pid}
        rows = [t for t in st.list_tickets(s["id"], [pid], f, 5000)
                if t.get("space_id") == s["id"]]
        by_id = {t["id"]: t for t in rows}
        links = st.project_links(pid)
        by_t: Dict[str, List[Mapping[str, Any]]] = {}
        for l in links:
            by_t.setdefault(l["ticket_id"], []).append(l)
            if l["kind"] == "ticket" and l.get("relation") == "blocks":
                by_t.setdefault(l["ref"], []).append(l)
        children: Dict[str, List[int]] = {}
        for t in rows:
            if t.get("parent_id"):
                c = children.setdefault(t["parent_id"], [0, 0])
                c[1] += 1
                c[0] += 1 if t["status_category"] in tk.CLOSED_CATEGORIES else 0
        shown = rows
        me = act.user_id
        if assignee:
            a = str(assignee).strip().lower()
            shown = [t for t in shown if (t.get("assignee") or "") == (me if a == "me" else a)]
        if label:
            shown = [t for t in shown if label in (t.get("labels") or [])]
        if q and q.strip():
            needle = q.strip().lower()
            shown = [t for t in shown if needle in str(t["title"]).lower()
                     or needle in str(t.get("body") or "").lower()
                     or needle in tk.ticket_key(t.get("project_key"), t["number"]).lower()]
        rev = max((_dt(t["updated_at"]) for t in rows), default=None)
        rev = rev.isoformat() if rev else ""
        done = sum(1 for t in rows if t["status_category"] == "done")
        total = sum(1 for t in rows if t["status_category"] != "cancelled")
        out: Dict[str, Any] = {
            "id": pid, "scope": "project", "rev": rev, "project": {"id": pid, "key": p.get("key"), "name": p.get("name")},
            "columns": bd.columns([{"id": x.id, "name": x.name, "category": x.category} for x in wf]),
            "can": can_of(ms, pid), "progress": {"done": done, "total": total}}
        if since:
            # a small overlap: `now()` is the transaction's start, so a write that began before
            # the previous read but committed after it carries an older stamp. The client's
            # reducer is idempotent, so a card seen twice is harmless.
            lo_dt = _dt(since) - timedelta(seconds=OVERLAP_S)
            lo = lo_dt.isoformat()
            changed = [t for t in shown if _dt(t["updated_at"]) > lo_dt]
            out["cards"] = [card_of(t, by_t.get(t["id"], []), by_id, children) for t in changed]
            out["removed"] = st.trashed_since(pid, lo)
            out["order"] = [t["id"] for t in shown]
            out["delta"] = True
        else:
            out["cards"] = [card_of(t, by_t.get(t["id"], []), by_id, children) for t in shown]
            out["removed"], out["delta"] = [], False
        return out

    @router.post(B + "/spaces/{space_id}/tickets/{ref}/move")
    def move_ticket(space_id: str, ref: str, req: MoveBody,
                    if_match: Optional[str] = Header(default=None, alias="If-Match"),
                    act=Depends(any_actor)):
        _on()
        s, ms = load(space_id, act)
        t = ticket(s, ms, ref)
        pid = t["project_id"]
        ensure(ms, sp.C_TICKETS_WRITE, pid)
        st = get_store()
        stt = clean(tk.find_status, st.workflow(pid), req.status)
        changed = stt.id != t["status"]
        fields: Dict[str, Any] = {}
        if changed:
            was, now = t["status_category"] in tk.CLOSED_CATEGORIES, stt.category in tk.CLOSED_CATEGORIES
            if was or now:
                ensure(ms, sp.C_TICKETS_CLOSE, pid)
            fields = {"status": stt.id, "status_category": stt.category}
            if was != now:
                fields["closed_at"] = datetime.now(timezone.utc) if now else None
        col = [x for x in st.list_tickets(s["id"], [pid], {"project_id": pid, "status": stt.id}, 5000)]

        def ident(r: Optional[str]) -> Optional[str]:
            if not r:
                return None
            o = ticket(s, ms, r)
            if o["project_id"] != pid or o["id"] == t["id"]:
                raise _err(422, "board.rank", "the neighbours must be other cards of the project")
            return o["id"]
        try:
            rank, rewrites = bd.plan_move(
                [{"id": x["id"], "rank": x.get("rank"), "updated": str(x["updated_at"])} for x in col],
                t["id"], ident(req.before), ident(req.after))
        except bd.BoardError as e:
            raise _err(422, "board.rank", str(e))
        version = None
        if changed:
            version = _version(if_match, req.version)
        event = None
        if changed:
            event = ev(act, "status", tk.event_diff({k: v for k, v in fields.items() if k != "closed_at"}))
            v = str(event.get("via") or "")
            if not (v.startswith("eri") or v.startswith("mcp:")):   # who acted for the person stays
                event["via"] = "board"
        if not st.move_ticket(t["id"], version, fields, rank, rewrites, event):
            cur = st.get_ticket(s["id"], t["id"])
            if cur is None:
                raise _err(404, "tickets.not_found", "ticket not found")
            raise HTTPException(409, detail={"message": "the ticket changed meanwhile",
                                             "current": view(cur)},
                                headers={"X-Error-Code": "tickets.conflict"})
        cur = st.get_ticket(s["id"], t["id"]) or t
        return {"ticket": view(cur), "rank": rank, "rewrites": rewrites}
