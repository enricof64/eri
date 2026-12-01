# SPDX-License-Identifier: AGPL-3.0-only
"""Project board (SPEC §778): board shape, lazy rank, atomic move, rights, delta, isolation."""
from __future__ import annotations

import pytest

import spaces_harness as shx
import tickets as api
import tickets_harness as hx
from tickets_harness import H, code


def _world(board=True):
    reg = shx.base_registry()
    reg["users"]["erin"] = shx.U(name="Erin")
    store = shx.MemorySpaceStore(reg)
    for u in ("alice", "bob", "carol", "erin"):
        store.ensure_personal(u)
    tickets = hx.MemoryTicketStore(store)
    c = hx.build_client(store, tickets, lambda: reg, board=board)
    w = hx.setup_world(c)
    return c, w, store


def _board(c, w, who="bob", pid=None, **params):
    r = c.get(f"/v1/spaces/{w['ws']}/projects/{pid or w['Acme Care']}/board", headers=H(who), params=params)
    assert r.status_code == 200, r.text
    return r.json()


def _move(c, w, ref, status, who="bob", **body):
    return c.post(f"/v1/spaces/{w['ws']}/tickets/{ref}/move", headers=H(who),
                  json={"status": status, **body})


def _ids(b, col):
    from brain_core.scopes import board as bd
    cards = [{"id": x["id"], "rank": x["rank"], "updated": x["updated"]} for x in b["cards"] if x["column"] == col]
    return [x["id"] for x in bd.display_order(cards)]


def test_board_shape_and_columns():
    c, w, _ = _world()
    a = hx._new(c, w["ws"], w["Acme Care"], title="Pagina prezzi", priority="high", labels=["web"],
                body="x" * 500, assignee="bob")
    b = _board(c, w)
    assert b["scope"] == "project" and b["id"] == w["Acme Care"] and b["rev"]
    keys = [x["key"] for x in b["columns"]]
    assert keys[0] == "backlog" and "done" in keys and "cancelled" in keys
    assert [x["archived"] for x in b["columns"] if x["key"] == "cancelled"] == [True]
    (card,) = b["cards"]
    assert card["ref"] == "ACME-1" and card["column"] == "todo" and card["rank"] is None
    assert len(card["body"]) == 280 and card["assignee"]["id"] == "bob" and card["labels"] == ["web"]
    assert card["children"] == {"done": 0, "total": 0} and card["blocked_by"] == [] and card["executor"] is None
    assert b["can"] == {"edit": True, "move": True, "create": True, "close": True, "assign": True, "run": True}
    assert b["progress"] == {"done": 0, "total": 1}
    assert card["id"] == a["id"]


def test_lazy_rank_move_between_and_reorder():
    c, w, _ = _world()
    sid, acme = w["ws"], w["Acme Care"]
    t = [hx._new(c, sid, acme, title=f"Scheda {i}") for i in range(4)]
    assert all(x["rank"] is None for x in t)
    # move the first card to the end of the same column: whole column gets ranks lazily
    r = _move(c, w, t[0]["id"], "todo")
    assert r.status_code == 200, r.text
    b = _board(c, w)
    assert all(x["rank"] for x in b["cards"])
    assert _ids(b, "todo")[-1] == t[0]["id"]
    # between two cards
    order = _ids(b, "todo")
    r = _move(c, w, t[0]["id"], "todo", before=order[1], after=order[0])
    assert r.status_code == 200
    new = _ids(_board(c, w), "todo")
    assert new.index(t[0]["id"]) == 1
    # a reorder does not bump the version nor write an event
    assert c.get(f"/v1/spaces/{sid}/tickets/{t[0]['id']}", headers=H("bob")).json()["version"] == 1
    evs = c.get(f"/v1/spaces/{sid}/tickets/{t[0]['id']}/events", headers=H("bob")).json()
    assert [e["kind"] for e in evs["events"]] == ["created"]


def test_move_across_columns_is_one_call_with_event_via_board():
    c, w, _ = _world()
    sid, acme = w["ws"], w["Acme Care"]
    a = hx._new(c, sid, acme, title="A")
    b_ = hx._new(c, sid, acme, title="B")
    assert _move(c, w, a["id"], "in_progress").status_code == 200
    r = _move(c, w, b_["id"], "in_progress", before=a["id"], version=1)
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["ticket"]["status"] == "in_progress" and out["ticket"]["version"] == 2
    assert out["ticket"]["rank"] == out["rank"]
    assert _ids(_board(c, w), "in_progress") == [b_["id"], a["id"]]
    evs = c.get(f"/v1/spaces/{sid}/tickets/{b_['id']}/events", headers=H("bob")).json()["events"]
    assert evs[-1]["kind"] == "status" and evs[-1]["via"] == "board"
    # moving never starts anything: no assignee change, no link
    assert out["ticket"]["assignee"] is None
    assert c.get(f"/v1/spaces/{sid}/tickets/{b_['id']}/links", headers=H("bob")).json()["links"] == []


def test_move_conflict_and_neighbour_errors():
    c, w, _ = _world()
    sid, acme = w["ws"], w["Acme Care"]
    a = hx._new(c, sid, acme, title="A")
    b_ = hx._new(c, sid, acme, title="B")
    r = _move(c, w, a["id"], "in_progress", version=7)
    assert r.status_code == 409 and code(r) == "tickets.conflict" and r.json()["detail"]["current"]["id"] == a["id"]
    # neighbour in another column
    r = _move(c, w, a["id"], "in_progress", before=b_["id"])
    assert r.status_code == 422 and code(r) == "board.rank"
    # neighbour in another project
    g = hx._new(c, sid, w["Beta Shop"], title="Altro progetto")
    assert _move(c, w, a["id"], "todo", before=g["id"]).status_code == 422
    # unknown status, unknown ref
    assert _move(c, w, a["id"], "nope").status_code == 422
    assert _move(c, w, "ACME-99", "todo").status_code == 404


def test_close_needs_tickets_close_and_stamps_closed_at():
    c, w, _ = _world()
    sid, acme = w["ws"], w["Acme Care"]
    t = hx._new(c, sid, acme, title="Chiudi")
    r = _move(c, w, t["id"], "done")
    assert r.status_code == 200 and r.json()["ticket"]["closed_at"]
    assert _move(c, w, t["id"], "todo").json()["ticket"]["closed_at"] is None
    b = _board(c, w)
    assert b["progress"] == {"done": 0, "total": 1}


def test_blockers_children_executor_and_pr_chip():
    c, w, _ = _world()
    sid, acme = w["ws"], w["Acme Care"]
    a = hx._new(c, sid, acme, title="A")
    b_ = hx._new(c, sid, acme, title="B")
    p = hx._new(c, sid, acme, title="Padre")
    kid = hx._new(c, sid, acme, title="Figlio", parent_id=p["id"])
    assert c.post(f"/v1/spaces/{sid}/tickets/{b_['id']}/links", headers=H("bob"),
                  json={"kind": "ticket", "ref": a["id"], "relation": "blocked_by"}).status_code == 201
    assert c.post(f"/v1/spaces/{sid}/tickets/{a['id']}/links", headers=H("bob"),
                  json={"kind": "pr", "ref": "https://example.test/pr/12"}).status_code == 201
    assert c.post(f"/v1/spaces/{sid}/tickets/{kid['id']}/links", headers=H("bob"),
                  json={"kind": "code_session", "ref": "cs_demo"}).status_code == 201
    _move(c, w, kid["id"], "done")
    cards = {x["id"]: x for x in _board(c, w)["cards"]}
    assert cards[b_["id"]]["blocked_by"] == [{"ref": "ACME-1", "open": True}]
    assert cards[a["id"]]["links"] == [{"kind": "pr", "ref": "https://example.test/pr/12"}]
    assert cards[p["id"]]["children"] == {"done": 1, "total": 1}
    # the child was moved to done above: a finished card keeps no «ERI» chip
    assert cards[kid["id"]]["executor"] is None
    _move(c, w, kid["id"], "todo")
    cards = {x["id"]: x for x in _board(c, w)["cards"]}
    assert cards[kid["id"]]["executor"] == {"kind": "eri", "label": "ERI", "state": "linked"}


def test_delta_since_changed_only_and_removed():
    c, w, _ = _world()
    sid, acme = w["ws"], w["Acme Care"]
    a = hx._new(c, sid, acme, title="A")
    b_ = hx._new(c, sid, acme, title="B")
    full = _board(c, w)
    rev = full["rev"]
    assert full["delta"] is False
    from datetime import datetime, timedelta
    later = (datetime.fromisoformat(rev) + timedelta(seconds=10)).isoformat()
    assert _board(c, w, since=later)["cards"] == []
    _move(c, w, a["id"], "in_progress")
    d = _board(c, w, since=rev)
    assert d["delta"] is True and a["id"] in [x["id"] for x in d["cards"]]
    assert sorted(d["order"]) == sorted([a["id"], b_["id"]])
    assert c.delete(f"/v1/spaces/{sid}/tickets/{b_['id']}", headers=H("bob")).status_code in (200, 204)
    d = _board(c, w, since=rev)
    assert d["removed"] == [b_["id"]] and d["order"] == [a["id"]]
    assert b_["id"] not in [x["id"] for x in d["cards"]]
    assert c.get(f"/v1/spaces/{sid}/projects/{acme}/board", headers=H("bob"),
                 params={"since": "not a date"}).status_code == 422


def test_delta_order_follows_the_filter_so_a_poll_never_forces_a_resync():
    from brain_core.scopes import board as bd
    c, w, _ = _world()
    sid, acme = w["ws"], w["Acme Care"]
    mine = hx._new(c, sid, acme, title="Mia", assignee="me")
    other = hx._new(c, sid, acme, title="Altra")
    first = _board(c, w, assignee="me")
    held = {x["id"]: x for x in first["cards"]}
    assert list(held) == [mine["id"]]
    d = _board(c, w, assignee="me", since=first["rev"])
    assert d["order"] == [mine["id"]] and other["id"] not in d["order"]
    _res, resync = bd.reduce_delta(held, d)
    assert resync is False
    # a card that stops matching the filter is pruned by `order`
    r = c.patch(f"/v1/spaces/{sid}/tickets/{mine['id']}", headers=H("bob"), json={"assignee": "", "version": 1})
    assert r.status_code == 200, r.text
    d = _board(c, w, assignee="me", since=first["rev"])
    res, resync = bd.reduce_delta(held, d)
    assert res == {} and resync is False


def test_a_write_just_before_rev_still_arrives_in_the_delta():
    c, w, store = _world()
    sid, acme = w["ws"], w["Acme Care"]
    a = hx._new(c, sid, acme, title="A")
    rev = _board(c, w)["rev"]
    # a card stamped 1 s before `rev` (a transaction that began earlier and committed later)
    from datetime import datetime, timedelta
    d = _board(c, w, since=(datetime.fromisoformat(rev) + timedelta(seconds=1)).isoformat())
    assert [x["id"] for x in d["cards"]] == [a["id"]]
    d = _board(c, w, since=(datetime.fromisoformat(rev) + timedelta(seconds=3)).isoformat())
    assert d["cards"] == []


def test_blockers_both_directions_on_the_ticket_and_no_prompt_in_lists():
    c, w, _ = _world()
    sid, acme = w["ws"], w["Acme Care"]
    a = hx._new(c, sid, acme, title="A")
    b_ = hx._new(c, sid, acme, title="B")
    # stored on the BLOCKER's side only: «A blocks B»
    assert c.post(f"/v1/spaces/{sid}/tickets/{a['id']}/links", headers=H("bob"),
                  json={"kind": "ticket", "ref": b_["id"], "relation": "blocks"}).status_code == 201
    got = c.get(f"/v1/spaces/{sid}/tickets/{b_['id']}", headers=H("bob")).json()
    assert got["blocked_by"] == [{"id": a["id"], "ref": "ACME-1", "open": True}]
    cards = {x["id"]: x for x in _board(c, w)["cards"]}
    assert cards[b_["id"]]["blocked_by"] == [{"ref": "ACME-1", "open": True}]
    _move(c, w, a["id"], "done")
    assert c.get(f"/v1/spaces/{sid}/tickets/{b_['id']}", headers=H("bob")).json()["blocked_by"][0]["open"] is False
    # the prompt travels with the single ticket only, never in a list
    c.patch(f"/v1/spaces/{sid}/tickets/{b_['id']}", headers=H("bob"),
            json={"agent_prompt": "riservato", "version": 1})
    assert "riservato" not in str(c.get(f"/v1/spaces/{sid}/tickets", headers=H("bob")).json())
    assert "riservato" in str(c.get(f"/v1/spaces/{sid}/tickets/{b_['id']}", headers=H("bob")).json())


def test_filters_mine_label_query():
    c, w, _ = _world()
    sid, acme = w["ws"], w["Acme Care"]
    hx._new(c, sid, acme, title="Mia", assignee="me", labels=["x"])
    hx._new(c, sid, acme, title="Altra")
    assert [x["title"] for x in _board(c, w, assignee="me")["cards"]] == ["Mia"]
    assert [x["title"] for x in _board(c, w, label="x")["cards"]] == ["Mia"]
    assert [x["title"] for x in _board(c, w, q="altra")["cards"]] == ["Altra"]


def test_agent_prompt_roundtrip_limit_and_not_in_events():
    c, w, _ = _world()
    sid, acme = w["ws"], w["Acme Care"]
    t = hx._new(c, sid, acme, title="P")
    r = c.patch(f"/v1/spaces/{sid}/tickets/{t['id']}", headers=H("bob"),
                json={"agent_prompt": "Usa solo dati sintetici.", "version": 1})
    assert r.status_code == 200 and r.json()["agent_prompt"] == "Usa solo dati sintetici."
    evs = c.get(f"/v1/spaces/{sid}/tickets/{t['id']}/events", headers=H("bob")).json()["events"]
    assert "Usa solo" not in str(evs)
    r = c.patch(f"/v1/spaces/{sid}/tickets/{t['id']}", headers=H("bob"),
                json={"agent_prompt": "x" * 9000, "version": 2})
    assert r.status_code == 422 and code(r) == "board.prompt_too_long"
    r = c.patch(f"/v1/spaces/{sid}/tickets/{t['id']}", headers=H("bob"),
                json={"agent_prompt": "", "version": 2})
    assert r.json()["agent_prompt"] is None
    # the card only says that a prompt exists, never its text
    c.patch(f"/v1/spaces/{sid}/tickets/{t['id']}", headers=H("bob"),
            json={"agent_prompt": "segreto", "version": 3})
    assert "segreto" not in str(_board(c, w)) and _board(c, w)["cards"][0]["has_prompt"] is True


def test_rights_and_isolation():
    c, w, _ = _world()
    sid, acme, gamma = w["ws"], w["Acme Care"], w["Gamma"]
    t = hx._new(c, sid, acme, title="A")
    # not a member of the space (alice is server admin only) / personal space / other space
    r = c.get(f"/v1/spaces/{sid}/projects/{acme}/board", headers=H("alice"))
    assert r.status_code == 404
    assert _move(c, w, t["id"], "in_progress", who="alice").status_code == 404
    r = c.get(f"/v1/spaces/{w['ws2']}/projects/{acme}/board", headers=H("bob"))
    assert r.status_code == 404 and code(r) == "project.not_found"
    # project-scoped member: own projects only; read-only guest cannot move
    assert c.post(f"/v1/spaces/{sid}/members", headers=H("bob"),
                  json={"user_id": "erin", "project_scope": "selected",
                        "projects": {acme: "member", w["Beta Shop"]: "guest_readonly"}}).status_code == 201
    assert c.get(f"/v1/spaces/{sid}/projects/{gamma}/board", headers=H("erin")).status_code == 404
    assert _move(c, w, t["id"], "in_progress", who="erin").status_code == 200
    bt = hx._new(c, sid, w["Beta Shop"], title="Beta")
    rb = c.get(f"/v1/spaces/{sid}/projects/{w['Beta Shop']}/board", headers=H("erin"))
    assert rb.status_code == 200 and rb.json()["can"]["move"] is False
    r = _move(c, w, bt["id"], "in_progress", who="erin")
    assert r.status_code == 403
    # a personal space has no tickets, so no board
    r = c.get("/v1/spaces/sp_nope/projects/x/board", headers=H("bob"))
    assert r.status_code in (403, 404)


def test_board_unavailable_without_migration():
    c, w, _ = _world(board=False)
    t = hx._new(c, w["ws"], w["Acme Care"], title="A")
    r = c.get(f"/v1/spaces/{w['ws']}/projects/{w['Acme Care']}/board", headers=H("bob"))
    assert r.status_code == 503 and code(r) == "board.unavailable"
    assert _move(c, w, t["id"], "done").status_code == 503
    assert "rank" not in t and "agent_prompt" not in t
    r = c.patch(f"/v1/spaces/{w['ws']}/tickets/{t['id']}", headers=H("bob"),
                json={"agent_prompt": "x", "version": 1})
    assert r.status_code == 503


def test_shared_scenario_offline():
    c, w, _ = _world()
    hx.scenario_board(c, w)


def test_status_change_from_the_list_drops_the_rank():
    c, w, _ = _world()
    sid, acme = w["ws"], w["Acme Care"]
    t = hx._new(c, sid, acme, title="A")
    _move(c, w, t["id"], "todo")
    assert _board(c, w)["cards"][0]["rank"]
    r = c.post(f"/v1/spaces/{sid}/tickets/{t['id']}/transition", headers=H("bob"),
               json={"status": "in_progress"})
    assert r.status_code == 200
    assert _board(c, w)["cards"][0]["rank"] is None
