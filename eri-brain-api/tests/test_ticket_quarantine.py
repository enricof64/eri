# SPDX-License-Identifier: MPL-2.0
"""Quarantine of external tracker text (0043) at the HTTP layer, on the in-memory stores.

The sync's SQL (the gate, the hide predicates) runs against real Postgres in
tests-realdb/test_ticket_quarantine_real.py. Here: who may see and review what.

* the internal router (brain-assist acting AS the owner: ERI, the chat tools, the coding MCP, ERI work)
  never sees a quarantined ticket or comment, even though `as_user` is the owner;
* a space-bound token and an MCP-style `via` never see them or review them on the public router either;
* only a person at the web door lists, approves or dismisses; approve/dismiss do not exist internally;
* approve clears the flag, dismiss hides for good, nothing is deleted;
* the trust gate (`classify`) and the policy switch (`external_policy`).
"""
from __future__ import annotations

import pytest

import spaces_harness as shx
import ticket_sync as sync
import tickets as api
import tickets_harness as hx

STUB_MSG = "quarantined external ticket, approve it in the dashboard"
AS_BOB = {"as_user": "bob", "via": "eri"}


@pytest.fixture
def world():
    reg = shx.base_registry()
    store = shx.MemorySpaceStore(reg)
    for u in ("alice", "bob", "carol"):
        store.ensure_personal(u)
    tickets = hx.MemoryTicketStore(store)
    c = hx.build_client(store, tickets, lambda: reg, quarantine=True)
    w = hx.setup_world(c)
    yield c, tickets, w
    api.QUARANTINE["on"] = False


def _held(c, tickets, w, title="Una segnalazione esterna"):
    """A ticket as the sync leaves it for a stranger: trust external, quarantine pending."""
    t = hx._new(c, w["ws"], w["Acme Care"], title=title)
    row = tickets.tickets[t["id"]]
    row.update(origin="github", trust="external", quarantine="pending")
    return t


def test_internal_router_never_sees_it_even_as_the_owner(world):
    c, tickets, w = world
    sid = w["ws"]
    ok = hx._new(c, sid, w["Acme Care"], title="Normale")
    t = _held(c, tickets, w)
    listed = c.get(f"/v1/internal/spaces/{sid}/tickets", headers=hx.SVC, params=AS_BOB).json()["tickets"]
    assert [x["id"] for x in listed] == [ok["id"]]
    got = c.get(f"/v1/internal/spaces/{sid}/tickets/{t['key']}", headers=hx.SVC, params=AS_BOB)
    assert got.status_code == 200 and got.json() == {"quarantined": True, "ref": t["key"], "message": STUB_MSG}
    for method, path, body in (("patch", f"/tickets/{t['key']}", {"title": "x"}),
                               ("post", f"/tickets/{t['key']}/comments", {"body": "x"}),
                               ("post", f"/tickets/{t['key']}/transition", {"status": "done"}),
                               ("get", f"/tickets/{t['key']}/comments", None),
                               ("post", f"/tickets/{t['key']}/links", {"kind": "pr", "ref": "x"})):
        r = getattr(c, method)(f"/v1/internal/spaces/{sid}{path}", headers=hx.SVC, params=AS_BOB,
                               **({"json": body} if body is not None else {}))
        assert r.status_code == 403 and hx.code(r) == "tickets.quarantined", (method, path, r.status_code)
    # the by-id form too, and the feed / events carry nothing of it
    assert c.get(f"/v1/internal/spaces/{sid}/tickets/{t['id']}", headers=hx.SVC,
                 params=AS_BOB).json().get("quarantined") is True
    feed = c.get(f"/v1/internal/spaces/{sid}/tickets/feed", headers=hx.SVC, params=AS_BOB).json()
    assert t["key"] not in {e["key"] for e in feed["events"]}
    evs = c.get("/v1/internal/tickets/events", headers=hx.SVC).json()["events"]
    assert t["id"] not in {e["ticket_id"] for e in evs}
    # «my work»: a count only, no title
    me = c.get("/v1/internal/me/work", headers=hx.SVC, params=AS_BOB)
    assert "Una segnalazione esterna" not in me.text
    assert me.json()["spaces"][0]["quarantined"] == 1


def test_internal_router_has_no_review_routes(world):
    c, tickets, w = world
    t = _held(c, tickets, w)
    sid = w["ws"]
    for verb in ("approve", "dismiss"):
        r = c.post(f"/v1/internal/spaces/{sid}/quarantine/{t['id']}/{verb}", headers=hx.SVC, params=AS_BOB)
        assert r.status_code == 404
    assert c.get(f"/v1/internal/spaces/{sid}/quarantine", headers=hx.SVC, params=AS_BOB).status_code == 404
    assert tickets.tickets[t["id"]]["quarantine"] == "pending"
    r = c.get(f"/v1/internal/spaces/{sid}/tickets", headers=hx.SVC, params={**AS_BOB, "quarantine": "only"})
    assert t["id"] not in r.text                        # the filter is ignored there, never honoured


def test_bound_and_mcp_style_actors_cannot_review(world):
    c, tickets, w = world
    sid = w["ws"]
    t = _held(c, tickets, w)
    for h in (hx.H("bob", bound=sid), {**hx.H("bob"), "X-Test-Via": "mcp-token"},
              {**hx.H("bob"), "X-Test-Via": "admin-token"}):
        assert hx.code(c.get(f"/v1/spaces/{sid}/quarantine", headers=h)) == "tickets.quarantine_review"
        assert hx.code(c.post(f"/v1/spaces/{sid}/quarantine/{t['id']}/approve", headers=h)) \
            == "tickets.quarantine_review"
        assert hx.code(c.get(f"/v1/spaces/{sid}/tickets", headers=h, params={"quarantine": "only"})) \
            == "tickets.quarantine_review"
        assert t["id"] not in c.get(f"/v1/spaces/{sid}/tickets", headers=h).text
        assert c.get(f"/v1/spaces/{sid}/tickets/{t['key']}", headers=h).json()["quarantined"] is True
    assert tickets.tickets[t["id"]]["quarantine"] == "pending"


def test_owner_reviews_approves_and_dismisses(world):
    c, tickets, w = world
    sid = w["ws"]
    t1, t2 = _held(c, tickets, w, "Prima"), _held(c, tickets, w, "Seconda")
    # the board hides them by default, the owner's view lists them
    assert c.get(f"/v1/spaces/{sid}/tickets", headers=hx.H("bob")).json()["tickets"] == []
    only = c.get(f"/v1/spaces/{sid}/tickets", headers=hx.H("bob"), params={"quarantine": "only"}).json()
    assert {x["id"] for x in only["tickets"]} == {t1["id"], t2["id"]}
    q = c.get(f"/v1/spaces/{sid}/quarantine", headers=hx.H("bob")).json()
    assert q["count"] == 2 and {x["title"] for x in q["tickets"]} == {"Prima", "Seconda"}
    one = c.get(f"/v1/spaces/{sid}/tickets/{t1['key']}", headers=hx.H("bob")).json()
    assert one["quarantine"] == "pending" and one["title"] == "Prima"      # the owner reads it, flagged

    r = c.post(f"/v1/spaces/{sid}/quarantine/{t1['id']}/approve", headers=hx.H("bob"))
    assert r.status_code == 200 and r.json()["status"] == "approved"
    assert tickets.tickets[t1["id"]]["quarantine"] is None
    assert tickets.tickets[t1["id"]]["trust"] == "external"              # approved, still data
    r = c.post(f"/v1/spaces/{sid}/quarantine/{t2['id']}/dismiss", headers=hx.H("bob"))
    assert r.json()["status"] == "dismissed" and t2["id"] in tickets.tickets   # nothing deleted
    # approved: visible to the agents (internal) as an external ticket; dismissed: still hidden
    listed = c.get(f"/v1/internal/spaces/{sid}/tickets", headers=hx.SVC, params=AS_BOB).json()["tickets"]
    assert [x["id"] for x in listed] == [t1["id"]] and listed[0]["trust"] == "external"
    assert c.get(f"/v1/internal/spaces/{sid}/tickets/{t2['key']}", headers=hx.SVC,
                 params=AS_BOB).json()["quarantined"] is True
    # neither comes back for review, and a second decision finds nothing pending
    assert c.get(f"/v1/spaces/{sid}/quarantine", headers=hx.H("bob")).json()["count"] == 0
    for verb in ("approve", "dismiss"):
        assert c.post(f"/v1/spaces/{sid}/quarantine/{t2['id']}/{verb}", headers=hx.H("bob")).status_code == 404
    assert tickets.tickets[t2["id"]]["quarantine"] == "dismissed"
    # a stranger to the space finds nothing
    assert c.get(f"/v1/spaces/{sid}/quarantine", headers=hx.H("carol")).status_code == 404


def test_a_strangers_comment_on_a_trusted_ticket(world):
    c, tickets, w = world
    sid = w["ws"]
    t = hx._new(c, sid, w["Acme Care"], title="Ticket del team")
    r = c.post(f"/v1/spaces/{sid}/tickets/{t['key']}/comments", headers=hx.H("bob"), json={"body": "Ok, ci penso"})
    assert r.status_code == 201
    tickets.add_comment({"id": "tc_01HZZZZZZZZZZZZZZZZZZZZZZZ", "ticket_id": t["id"], "author": "sync:github",
                         "body": "Testo scritto da uno sconosciuto", "origin": "github", "trust": "external"},
                        {"ticket_id": t["id"], "project_id": t["project_id"], "actor": "sync:github",
                         "via": "sync:github", "kind": "comment", "diff": {}})
    cid = "tc_01HZZZZZZZZZZZZZZZZZZZZZZZ"
    tickets.comments_[cid]["quarantine"] = "pending"
    # the ticket stays visible to the agents; the comment does not
    got = c.get(f"/v1/internal/spaces/{sid}/tickets/{t['key']}", headers=hx.SVC, params=AS_BOB).json()
    assert [x["body"] for x in got["comments"]] == ["Ok, ci penso"]
    assert "sconosciuto" not in c.get(f"/v1/internal/spaces/{sid}/tickets/{t['key']}/comments",
                                 headers=hx.SVC, params=AS_BOB).text
    # the owner sees it flagged, in the review list, and approves it
    mine = c.get(f"/v1/spaces/{sid}/tickets/{t['key']}", headers=hx.H("bob")).json()["comments"]
    assert {x["id"]: x.get("quarantine") for x in mine}[cid] == "pending"
    q = c.get(f"/v1/spaces/{sid}/quarantine", headers=hx.H("bob")).json()
    assert q["count"] == 1 and q["comments"][0]["id"] == cid and q["tickets"] == []
    assert c.post(f"/v1/spaces/{sid}/quarantine/{cid}/approve", headers=hx.H("bob")).json()["status"] == "approved"
    got = c.get(f"/v1/internal/spaces/{sid}/tickets/{t['key']}", headers=hx.SVC, params=AS_BOB).json()
    shown = {x["id"]: x for x in got["comments"]}
    assert cid in shown and shown[cid]["trust"] == "external"            # visible, still marked as external data


def test_approving_a_ticket_clears_its_pending_comments(world):
    c, tickets, w = world
    sid = w["ws"]
    t = _held(c, tickets, w)
    tickets.add_comment({"id": "tc_01HYYYYYYYYYYYYYYYYYYYYYYY", "ticket_id": t["id"], "author": "sync:github",
                         "body": "altro", "origin": "github", "trust": "external"},
                        {"ticket_id": t["id"], "project_id": t["project_id"], "actor": "sync:github",
                         "via": "sync:github", "kind": "comment", "diff": {}})
    tickets.comments_["tc_01HYYYYYYYYYYYYYYYYYYYYYYY"]["quarantine"] = "pending"
    assert c.post(f"/v1/spaces/{sid}/quarantine/{t['id']}/approve", headers=hx.H("bob")).status_code == 200
    assert tickets.comments_["tc_01HYYYYYYYYYYYYYYYYYYYYYYY"]["quarantine"] is None


def test_without_the_column_nothing_is_hidden_and_review_answers_503():
    reg = shx.base_registry()
    store = shx.MemorySpaceStore(reg)
    store.ensure_personal("bob")
    tickets = hx.MemoryTicketStore(store)
    c = hx.build_client(store, tickets, lambda: reg, quarantine=False)
    try:
        w = hx.setup_world(c)
        t = hx._new(c, w["ws"], w["Acme Care"])
        assert c.get(f"/v1/spaces/{w['ws']}/tickets", headers=hx.H("bob")).json()["tickets"][0]["id"] == t["id"]
        r = c.get(f"/v1/spaces/{w['ws']}/quarantine", headers=hx.H("bob"))
        assert r.status_code == 503 and hx.code(r) == "quarantine.unavailable"
    finally:
        api.QUARANTINE["on"] = False


# ── the gate ────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("assoc,typ,mapped,want", [
    ("OWNER", "User", None, "trusted"), ("MEMBER", "User", None, "trusted"),
    ("COLLABORATOR", "User", None, "trusted"), ("collaborator", "User", None, "trusted"),
    ("CONTRIBUTOR", "User", None, "external"), ("FIRST_TIME_CONTRIBUTOR", "User", None, "external"),
    ("FIRST_TIMER", "User", None, "external"), ("MANNEQUIN", "User", None, "external"),
    ("NONE", "User", None, "external"), (None, None, None, "external"), ("", "", None, "external"),
    ("OWNER", "Bot", None, "external"), ("COLLABORATOR", "bot", None, "external"),
    ("NONE", "User", "bob", "trusted"), ("NONE", "Bot", "bob", "trusted"), (None, None, "bob", "trusted"),
])
def test_classify(assoc, typ, mapped, want):
    assert sync.classify(assoc, typ, mapped) == want


def test_external_policy_values_and_fallbacks():
    api.QUARANTINE["on"] = True
    try:
        assert sync.external_policy({}) == "quarantine"                       # the default
        assert sync.external_policy({"TICKETS_SYNC_EXTERNAL": "Accept "}) == "accept"
        assert sync.external_policy({"TICKETS_SYNC_EXTERNAL": "drop"}) == "drop"
        assert sync.external_policy({"TICKETS_SYNC_EXTERNAL": "yolo"}) == "quarantine"   # garbage = safe
        api.QUARANTINE["on"] = False                                           # no 0043: never «accept»
        assert sync.external_policy({}) == "drop"
        assert sync.external_policy({"TICKETS_SYNC_EXTERNAL": "accept"}) == "accept"
    finally:
        api.QUARANTINE["on"] = False


def test_a_requarantined_ticket_leaves_the_agents_board_and_assignment_lists():
    """An approved ticket is handed to an agent; its author then edits it and it is held again (0043): the
    hand-off must not keep it on the board, in the lists, by id, or in the recovery list."""
    reg = shx.base_registry()
    store = shx.MemorySpaceStore(reg)
    for u in ("alice", "bob"):
        store.ensure_personal(u)
    tickets = hx.MemoryTicketStore(store)
    c = hx.build_client(store, tickets, lambda: reg, quarantine=True,
                        env={"SPACES_ENABLED": "1", "AGENT_HANDOFF_RECORD": "1"})
    try:
        w = hx.setup_world(c)
        sid = w["ws"]
        t = hx._new(c, sid, w["Acme Care"], title="Titolo da approvare")
        tickets.tickets[t["id"]].update(origin="github", trust="external")
        agent = {"as_user": "bob", "via": "mcp:seo"}
        r = c.post(f"/v1/internal/spaces/{sid}/tickets/{t['key']}/assignments", headers=hx.SVC,
                   params=agent, json={"to": "writer"})
        assert r.status_code == 201, r.text
        aid = r.json()["assignment"]["id"]
        board = lambda: c.get(f"/v1/internal/spaces/{sid}/agents/writer/board", headers=hx.SVC, params=agent)  # noqa: E731
        assert t["key"] in board().text
        tickets.tickets[t["id"]]["quarantine"] = "pending"               # the author edited it: held again
        assert t["key"] not in board().text
        lst = c.get(f"/v1/internal/spaces/{sid}/assignments", headers=hx.SVC, params=agent)
        assert t["key"] not in lst.text
        assert c.get(f"/v1/internal/spaces/{sid}/assignments/{aid}", headers=hx.SVC, params=agent).status_code == 404
        running = c.get("/v1/internal/assignments/running", headers=hx.SVC).json()
        assert aid not in {a["id"] for a in running.get("assignments", [])}
        r = c.get(f"/v1/internal/spaces/{sid}/tickets/{t['key']}/assignments", headers=hx.SVC, params=agent)
        assert r.status_code == 403 and hx.code(r) == "tickets.quarantined"
    finally:
        api.QUARANTINE["on"] = False
