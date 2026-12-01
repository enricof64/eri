# SPDX-License-Identifier: AGPL-3.0-only
"""Hand-off records on tickets (SPEC §427): the routes on the in-memory stores.

The flag AGENT_HANDOFF_RECORD is OFF by default: every new route is 404 and the ticket answers are exactly
today's. With it on: tree integrity, the restart rule (once, then failed, never thrice), append-only events,
authorization (an agent updates only its own hand-off; a person cancels; nothing here closes a ticket).
The SQL of PgTicketStore is not run here (no Postgres in this suite).
"""
from __future__ import annotations

import copy
from typing import Any, Dict, List, Optional

import pytest
from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient

from brain_core.auth.actor import Actor
from brain_core.scopes import assignments as asg

import projects as projects_api
import spaces as spaces_api
import spaces_harness as shx
import tickets as api
import tickets_harness as hx

ON = {"SPACES_ENABLED": "1", "AGENT_HANDOFF_RECORD": "1"}


def build(env: Optional[Dict[str, str]]):
    reg = shx.base_registry()
    store = shx.MemorySpaceStore(reg)
    for u in ("alice", "bob", "carol"):
        store.ensure_personal(u)
    tickets = hx.MemoryTicketStore(store)
    env = {"SPACES_ENABLED": "1"} if env is None else env
    api.TRASH["on"], api.GOALS["on"] = True, True

    def any_actor(request: Request) -> Actor:
        uid = (request.headers.get("X-Test-User") or "").strip().lower()
        d = (reg.get("users") or {}).get(uid)
        if not d or not d.get("active"):
            raise HTTPException(401, "unknown test user")
        return Actor(user_id=uid, is_admin=bool(d.get("is_admin")), via="oidc", scopes=[uid])

    def admin_only(request: Request) -> Actor:
        return any_actor(request)

    def require_service(request: Request) -> Actor:
        if request.headers.get("X-Test-Service") != "1":
            raise HTTPException(403, "service credential required")
        return Actor(user_id="svc", is_admin=True, via="service", scopes=["all"], service=True)

    app = FastAPI()
    sr = spaces_api.make_router(get_store=lambda: store, any_actor=any_actor, admin_only=admin_only,
                                get_registry=lambda: reg, refresh=lambda: None,
                                list_memories=lambda s, n: [], env=env)
    app.include_router(sr)
    app.include_router(projects_api.make_router(get_store=lambda: store, any_actor=any_actor,
                                                get_registry=lambda: reg, spaces_router=sr,
                                                ticket_count=lambda pid: tickets.ticket_count(pid)))
    app.include_router(api.make_router(get_store=lambda: tickets, get_space_store=lambda: store,
                                       any_actor=any_actor, spaces_router=sr, env=env))
    app.include_router(api.make_router(get_store=lambda: tickets, get_space_store=lambda: store,
                                       any_actor=api.internal_actor(require_service, lambda: reg),
                                       spaces_router=sr, env=env, internal=True))
    app.include_router(api.make_events_router(get_store=lambda: tickets, require_service=require_service,
                                              env=env))
    return TestClient(app), tickets


SVC = {"X-Test-Service": "1"}


def call(c, method, path, who: str, person: str = "bob", **kw):
    """`who`: 'system' (eri), an agent name (mcp:<name>), or 'person' on the internal door."""
    via = {"system": "eri"}.get(who, f"mcp:{who}")
    sep = "&" if "?" in path else "?"
    return c.request(method, f"/v1/internal{path}{sep}as_user={person}&via={via}", headers=SVC, **kw)


@pytest.fixture()
def world():
    c, tickets = build(ON)
    w = hx.setup_world(c)
    t = hx._new(c, w["ws"], w["Acme Care"], title="Review the draft titles")
    return c, tickets, w, t


def sid(w):
    return f"/spaces/{w['ws']}"


def handoff(c, w, t, who="seo", to="writer", **body):
    return call(c, "POST", f"{sid(w)}/tickets/{t['key']}/assignments", who, json={"to": to, **body})


# ── flag off ──────────────────────────────────────────────────────────────────

def test_flag_off_routes_404_and_ticket_unchanged():
    c_off, _ = build(None)
    w = hx.setup_world(c_off)
    t = hx._new(c_off, w["ws"], w["Acme Care"])
    for r in (call(c_off, "POST", f"{sid(w)}/tickets/{t['key']}/assignments", "seo", json={"to": "writer"}),
              call(c_off, "GET", f"{sid(w)}/tickets/{t['key']}/assignments", "seo"),
              call(c_off, "GET", f"{sid(w)}/assignments", "seo"),
              call(c_off, "GET", f"{sid(w)}/agents/seo/board", "seo"),
              c_off.get("/v1/internal/assignments/running", headers=SVC)):
        assert r.status_code == 404 and r.headers.get("X-Error-Code") == "tickets.handoff_off"
    # the ticket answer is the same as with the feature code absent: no `assignments` key
    d = c_off.get(f"/v1/spaces/{w['ws']}/tickets/{t['key']}", headers=hx.H("bob")).json()
    assert "assignments" not in d
    c_on, _ = build(ON)
    w2 = hx.setup_world(c_on)
    t2 = hx._new(c_on, w2["ws"], w2["Acme Care"])
    d2 = c_on.get(f"/v1/spaces/{w2['ws']}/tickets/{t2['key']}", headers=hx.H("bob")).json()
    assert d2.pop("assignments") == []
    assert set(d2) == set(d)


# ── create, tree, caps ──────────────────────────────────────────────────────────

def test_create_tree_and_ticket_untouched(world):
    c, store, w, t = world
    before = copy.deepcopy(store.tickets[t["id"]])
    r = handoff(c, w, t, done_when="3 titles proposed")
    assert r.status_code == 201, r.text
    a = r.json()["assignment"]
    assert a["status"] == "queued" and a["depth"] == 1 and a["root_id"] == a["id"] and a["parent_id"] is None
    assert a["requester"] == "seo" and a["assignee"] == "writer" and a["origin"] == "routine"
    assert a["ticket"] == t["key"]
    r2 = handoff(c, w, t, who="writer", to="editor", parent_assignment=a["id"])
    b = r2.json()["assignment"]
    assert b["depth"] == 2 and b["root_id"] == a["id"] and b["parent_id"] == a["id"]
    tree = call(c, "GET", f"{sid(w)}/tickets/{t['key']}/assignments", "seo").json()
    assert tree["tree"][0]["children"][0]["id"] == b["id"]
    assert asg.validate_tree(store.ticket_assignments(t["id"])) == []
    # the ticket row is byte-for-byte what it was
    assert store.tickets[t["id"]] == before
    # and the detail lists the tree
    d = c.get(f"/v1/spaces/{w['ws']}/tickets/{t['key']}", headers=hx.H("bob")).json()
    assert d["assignments"][0]["children"][0]["id"] == b["id"]


def test_caps_cycles_and_origin(world):
    c, _store, w, t = world
    a = handoff(c, w, t).json()["assignment"]                                   # seo -> writer, depth 1
    b = handoff(c, w, t, who="writer", to="editor", parent_assignment=a["id"]).json()["assignment"]
    r = handoff(c, w, t, who="editor", to="proof", parent_assignment=b["id"])
    assert r.status_code == 201 and r.json()["assignment"]["depth"] == 3
    deep = r.json()["assignment"]
    r = handoff(c, w, t, who="proof", to="x", parent_assignment=deep["id"])
    assert r.status_code == 422 and r.headers["X-Error-Code"] == "handoff.too_deep"
    # back to an agent already in the chain (the root's requester too)
    r = handoff(c, w, t, who="writer", to="seo", parent_assignment=a["id"])
    assert r.headers["X-Error-Code"] == "handoff.cycle"
    r = handoff(c, w, t, who="seo", to="seo")
    assert r.headers["X-Error-Code"] == "handoff.cycle"
    # only the assignee extends its own hand-off
    r = handoff(c, w, t, who="intruder", to="x", parent_assignment=a["id"])
    assert r.status_code == 403 and r.headers["X-Error-Code"] == "handoff.not_yours"
    # an agent cannot claim that a person asked
    r = handoff(c, w, t, to="z", origin="person")
    assert r.status_code == 403 and r.headers["X-Error-Code"] == "handoff.origin_forbidden"
    # a bad mode, an unknown parent
    assert handoff(c, w, t, to="z", mode="shout").headers["X-Error-Code"] == "handoff.bad_mode"
    assert handoff(c, w, t, to="z", parent_assignment="as_00000000000000000000000000").status_code == 404


def test_fanout_cap(world):
    c, _store, w, t = world
    a = handoff(c, w, t).json()["assignment"]
    for i in range(asg.MAX_FANOUT):
        assert handoff(c, w, t, who="writer", to=f"a{i}", parent_assignment=a["id"]).status_code == 201
    r = handoff(c, w, t, who="writer", to="onemore", parent_assignment=a["id"])
    assert r.status_code == 422 and r.headers["X-Error-Code"] == "handoff.too_wide"


def test_outside_origin_cannot_start_work_and_children_inherit(world):
    c, _store, w, t = world
    r = handoff(c, w, t, origin="outside", mode="work")
    assert r.status_code == 403 and r.headers["X-Error-Code"] == "handoff.outside_no_work"
    a = handoff(c, w, t, origin="outside", mode="consult").json()["assignment"]
    assert a["origin"] == "outside"
    # a child cannot launder the origin, nor start work under an outside root
    r = handoff(c, w, t, who="writer", to="e", parent_assignment=a["id"], origin="routine", mode="work")
    assert r.headers["X-Error-Code"] == "handoff.outside_no_work"
    b = handoff(c, w, t, who="writer", to="e", parent_assignment=a["id"], origin="routine",
                mode="notify").json()["assignment"]
    assert b["origin"] == "outside"


def test_closed_ticket_refused(world):
    c, store, w, t = world
    store.tickets[t["id"]]["status_category"] = "done"
    r = handoff(c, w, t)
    assert r.status_code == 409 and r.headers["X-Error-Code"] == "handoff.ticket_closed"


# ── authorization and status ────────────────────────────────────────────────────

def test_agent_updates_only_its_own_and_ticket_stays_open(world):
    c, store, w, t = world
    a = handoff(c, w, t).json()["assignment"]
    path = f"{sid(w)}/assignments/{a['id']}"
    r = call(c, "PATCH", path, "intruder", json={"status": "running"})
    assert r.status_code == 403 and r.headers["X-Error-Code"] == "handoff.not_yours"
    r = call(c, "PATCH", path, "seo", json={"status": "running"})                # the requester is not the assignee
    assert r.status_code == 403
    assert call(c, "PATCH", path, "writer", json={"status": "running"}).status_code == 200
    r = call(c, "PATCH", path, "writer", json={"status": "done", "result": "3 titles"})
    assert r.status_code == 200 and r.json()["assignment"]["result"] == "3 titles"
    # a finished assignment does not close its ticket (nor move it)
    assert store.tickets[t["id"]]["status_category"] == "unstarted" and store.tickets[t["id"]]["version"] == 1
    # terminal: no way back
    r = call(c, "PATCH", path, "writer", json={"status": "running"})
    assert r.status_code == 409 and r.headers["X-Error-Code"] == "handoff.bad_move"
    # blocked needs a reason; notify has no result
    b = handoff(c, w, t, to="writer2").json()["assignment"]
    pb = f"{sid(w)}/assignments/{b['id']}"
    call(c, "PATCH", pb, "writer2", json={"status": "running"})
    assert call(c, "PATCH", pb, "writer2", json={"status": "blocked"}).headers["X-Error-Code"] == "handoff.reason_required"
    ok = call(c, "PATCH", pb, "writer2", json={"status": "blocked", "outcome": "needs the brand guide"})
    assert ok.json()["assignment"]["status"] == "blocked"
    n = handoff(c, w, t, to="writer3", mode="notify").json()["assignment"]
    pn = f"{sid(w)}/assignments/{n['id']}"
    call(c, "PATCH", pn, "writer3", json={"status": "running"})
    assert call(c, "PATCH", pn, "writer3", json={"status": "done", "result": "x"}).headers["X-Error-Code"] == "handoff.no_result"


def test_person_cancels_only_as_requester_or_manager_and_cannot_report(world):
    c, _store, w, t = world
    # a person's own hand-off (requester = bob): origin person, mode work
    r = call(c, "POST", f"{sid(w)}/tickets/{t['key']}/assignments", "system", json={"to": "writer"})
    a = r.json()["assignment"]
    assert a["requester"] == "bob" and a["origin"] == "person"
    path = f"{sid(w)}/assignments/{a['id']}"
    # a person cannot report a result in the agent's name
    assert call(c, "PATCH", path, "system", json={"status": "running"}).status_code == 403
    # another agent cannot cancel it
    assert call(c, "PATCH", path, "writer2", json={"status": "cancelled"}).status_code == 403
    r = call(c, "PATCH", path, "system", json={"status": "cancelled"})
    assert r.status_code == 200 and r.json()["assignment"]["status"] == "cancelled"


def test_events_append_only_and_text_free(world):
    c, store, w, t = world
    a = handoff(c, w, t, done_when="secret-ish text").json()["assignment"]
    path = f"{sid(w)}/assignments/{a['id']}"
    call(c, "PATCH", path, "writer", json={"status": "running"})
    call(c, "PATCH", path, "writer", json={"status": "done", "result": "SENSITIVE RESULT TEXT"})
    ev = [e for e in store.events_ if str(e["kind"]).startswith("handoff.")]
    assert [e["kind"] for e in ev] == ["handoff.created", "handoff.started", "handoff.result"]
    snapshot = copy.deepcopy(ev)
    call(c, "PATCH", path, "writer", json={"status": "running"})                  # refused: terminal
    assert [e for e in store.events_ if str(e["kind"]).startswith("handoff.")][:3] == snapshot
    assert len([e for e in store.events_ if str(e["kind"]).startswith("handoff.")]) == 3
    blob = repr(ev)
    assert "SENSITIVE" not in blob and "secret-ish" not in blob            # ids and names only
    assert all(e["diff"]["assignment"] == a["id"] for e in ev)


# ── the restart rule ────────────────────────────────────────────────────────────

def test_restart_once_then_failed_never_thrice(world):
    c, store, w, t = world
    a = handoff(c, w, t).json()["assignment"]
    base = f"{sid(w)}/assignments/{a['id']}"
    call(c, "PATCH", base, "writer", json={"status": "running"})
    # only the server's own recovery may ask
    assert call(c, "POST", base + "/restart", "writer").headers["X-Error-Code"] == "handoff.system_only"
    r = call(c, "POST", base + "/restart", "system").json()
    assert r["decision"] == "rerun" and "check what you already did" in r["note"]
    assert r["assignment"]["status"] == "queued" and r["assignment"]["restarts"] == 1
    call(c, "PATCH", base, "writer", json={"status": "running"})                  # the re-run starts
    r = call(c, "POST", base + "/restart", "system").json()
    assert r["decision"] == "fail" and "some steps may have taken effect" in r["warning"]
    assert r["assignment"]["status"] == "failed" and r["assignment"]["restarts"] == 1
    # a third cut changes nothing
    r = call(c, "POST", base + "/restart", "system").json()
    assert r["decision"] == "ignore" and r["assignment"]["status"] == "failed" and r["assignment"]["restarts"] == 1
    kinds = [e["kind"] for e in store.events_ if str(e["kind"]).startswith("handoff.")]
    assert kinds.count("handoff.restarted") == 1 and kinds.count("handoff.failed") == 1
    # the ticket was never touched
    assert store.tickets[t["id"]]["version"] == 1


def test_recovery_list_is_service_only(world):
    c, _store, w, t = world
    a = handoff(c, w, t).json()["assignment"]
    call(c, "PATCH", f"{sid(w)}/assignments/{a['id']}", "writer", json={"status": "running"})
    assert c.get("/v1/internal/assignments/running").status_code == 403
    got = c.get("/v1/internal/assignments/running", headers=SVC).json()["assignments"]
    assert [x["id"] for x in got] == [a["id"]] and got[0]["person"] == "bob"


# ── board ────────────────────────────────────────────────────────────────────────

def test_board_columns_and_done_only_when_person_closed(world):
    c, store, w, t = world
    t2 = hx._new(c, w["ws"], w["Acme Care"], title="second")
    t3 = hx._new(c, w["ws"], w["Acme Care"], title="third")
    ids = {}
    for name, tk_ in (("todo", t), ("prog", t), ("fin", t2), ("closed", t3)):
        ids[name] = handoff(c, w, tk_, to="writer", who=f"r-{name}").json()["assignment"]["id"]
    for k in ("prog", "fin", "closed"):
        call(c, "PATCH", f"{sid(w)}/assignments/{ids[k]}", "writer", json={"status": "running"})
    for k in ("fin", "closed"):
        call(c, "PATCH", f"{sid(w)}/assignments/{ids[k]}", "writer", json={"status": "done", "result": "ok"})
    blocked = handoff(c, w, t, to="writer", who="r-b").json()["assignment"]["id"]
    call(c, "PATCH", f"{sid(w)}/assignments/{blocked}", "writer", json={"status": "running"})
    call(c, "PATCH", f"{sid(w)}/assignments/{blocked}", "writer", json={"status": "blocked", "outcome": "stuck"})
    store.tickets[t3["id"]]["status_category"] = "done"                         # a person closed it
    b = call(c, "GET", f"{sid(w)}/agents/writer/board", "system").json()
    col = {k: sorted(x["id"] for x in v) for k, v in b["columns"].items()}
    assert col["todo"] == [ids["todo"]] and col["in_progress"] == [ids["prog"]]
    assert col["in_review"] == [ids["fin"]]                                       # finished, ticket still open
    assert col["done"] == [ids["closed"]]                                         # closed by a person
    assert col["blocked"] == [blocked] and b["counts"]["blocked"] == 1
    # the public door shows the same board to a member; a stranger gets nothing
    r = c.get(f"/v1/spaces/{w['ws']}/agents/writer/board", headers=hx.H("bob"))
    assert r.status_code == 200 and r.json()["counts"] == b["counts"]
    assert c.get(f"/v1/spaces/{w['ws']}/agents/writer/board", headers=hx.H("alice")).status_code == 404
    # the public door cannot create a hand-off (the agents' allowlist lives in brain-assist)
    r = c.post(f"/v1/spaces/{w['ws']}/tickets/{t['key']}/assignments", headers=hx.H("bob"), json={"to": "x"})
    assert r.status_code in (404, 405)
