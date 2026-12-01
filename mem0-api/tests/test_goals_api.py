# SPDX-License-Identifier: AGPL-3.0-only
"""Project goals (SPEC §106.1): CRUD, progress tracking, limits, ticket linking, and availability."""
from __future__ import annotations

import pytest

import spaces_harness as shx
import tickets as api
import tickets_harness as hx


def H(user: str) -> dict:
    return {"X-Test-User": user}


def _world(goals: bool = True):
    reg = shx.base_registry()
    reg["users"]["erin"] = shx.U(name="Erin")
    store = shx.MemorySpaceStore(reg)
    for u in ("alice", "bob", "carol", "erin"):
        store.ensure_personal(u)
    tickets = hx.MemoryTicketStore(store)
    c = hx.build_client(store, tickets, lambda: reg, goals=goals)
    return reg, store, tickets, c


def test_goals_crud():
    """Create, read, update, delete goals."""
    _reg, _store, _t, c = _world()
    w = hx.setup_world(c)
    sid, acme = w["ws"], w["Acme Care"]

    # Create a goal
    resp = c.post(f"/v1/spaces/{sid}/projects/{acme}/goals",
                  json={"title": "Complete Phase 1", "description": "Finish the core features",
                        "status": "active"},
                  headers=H("bob"))
    assert resp.status_code == 201
    g = resp.json()
    assert g["title"] == "Complete Phase 1"
    assert g["status"] == "active"
    assert g["progress"]["done"] == 0
    assert g["progress"]["total"] == 0
    gid = g["id"]

    # List goals
    resp = c.get(f"/v1/spaces/{sid}/projects/{acme}/goals", headers=H("bob"))
    assert resp.status_code == 200
    goals = resp.json()["goals"]
    assert len(goals) == 1
    assert goals[0]["id"] == gid

    # Update goal
    resp = c.patch(f"/v1/spaces/{sid}/projects/{acme}/goals/{gid}",
                   json={"title": "Complete Phase 1 (Updated)", "status": "done"},
                   headers=H("bob"))
    assert resp.status_code == 200
    g = resp.json()
    assert g["title"] == "Complete Phase 1 (Updated)"
    assert g["status"] == "done"

    # Delete goal
    resp = c.delete(f"/v1/spaces/{sid}/projects/{acme}/goals/{gid}", headers=H("bob"))
    assert resp.status_code == 200
    assert resp.json()["status"] == "deleted"

    # List goals (should be empty)
    resp = c.get(f"/v1/spaces/{sid}/projects/{acme}/goals", headers=H("bob"))
    assert len(resp.json()["goals"]) == 0


def test_goals_with_tickets():
    """Link tickets to goals and track progress."""
    _reg, _store, _t, c = _world()
    w = hx.setup_world(c)
    sid, acme = w["ws"], w["Acme Care"]

    # Create two goals
    g1_resp = c.post(f"/v1/spaces/{sid}/projects/{acme}/goals",
                     json={"title": "Goal 1", "status": "active"},
                     headers=H("bob"))
    g1_id = g1_resp.json()["id"]

    g2_resp = c.post(f"/v1/spaces/{sid}/projects/{acme}/goals",
                     json={"title": "Goal 2", "status": "active"},
                     headers=H("bob"))
    g2_id = g2_resp.json()["id"]

    # Create tickets linked to goals (one unstarted, one done)
    t1_resp = c.post(f"/v1/spaces/{sid}/projects/{acme}/tickets",
                     json={"title": "Task 1", "goal_id": g1_id},
                     headers=H("bob"))
    t1_id = t1_resp.json()["id"]
    assert t1_resp.json()["goal_id"] == g1_id

    t2_resp = c.post(f"/v1/spaces/{sid}/projects/{acme}/tickets",
                     json={"title": "Task 2", "goal_id": g1_id, "status": "Done"},
                     headers=H("bob"))

    # Check goal progress
    resp = c.get(f"/v1/spaces/{sid}/projects/{acme}/goals", headers=H("bob"))
    goals = {g["id"]: g for g in resp.json()["goals"]}
    g1 = goals[g1_id]
    assert g1["progress"]["total"] == 2
    assert g1["progress"]["done"] == 1  # One ticket in "Done" status

    # Delete goal clears ticket's goal_id
    c.delete(f"/v1/spaces/{sid}/projects/{acme}/goals/{g1_id}", headers=H("bob"))

    resp = c.get(f"/v1/spaces/{sid}/tickets/{t1_id}", headers=H("bob"))
    assert resp.json().get("goal_id") is None


def test_goals_limit():
    """Enforce the 5-goal limit per project."""
    _reg, _store, _t, c = _world()
    w = hx.setup_world(c)
    sid, acme = w["ws"], w["Acme Care"]

    # Create 5 goals (max)
    for i in range(5):
        resp = c.post(f"/v1/spaces/{sid}/projects/{acme}/goals",
                      json={"title": f"Goal {i+1}", "status": "active"},
                      headers=H("bob"))
        assert resp.status_code == 201

    # 6th goal should fail
    resp = c.post(f"/v1/spaces/{sid}/projects/{acme}/goals",
                  json={"title": "Goal 6", "status": "active"},
                  headers=H("bob"))
    assert resp.status_code == 409
    assert resp.headers.get("X-Error-Code") == "goals.limit"

    # But a dropped goal doesn't count, so we can drop one and add another
    goals_resp = c.get(f"/v1/spaces/{sid}/projects/{acme}/goals", headers=H("bob"))
    g1_id = goals_resp.json()["goals"][0]["id"]

    c.patch(f"/v1/spaces/{sid}/projects/{acme}/goals/{g1_id}",
            json={"status": "dropped"},
            headers=H("bob"))

    # Now creating a 6th goal should work
    resp = c.post(f"/v1/spaces/{sid}/projects/{acme}/goals",
                  json={"title": "Goal 6", "status": "active"},
                  headers=H("bob"))
    assert resp.status_code == 201


def test_goals_unavailable_when_disabled():
    """When GOALS["on"] is False, goal routes return 404."""
    _reg, _store, _t, c = _world(goals=False)
    w = hx.setup_world(c)
    sid, acme = w["ws"], w["Acme Care"]

    # GET goals → 404
    resp = c.get(f"/v1/spaces/{sid}/projects/{acme}/goals", headers=H("bob"))
    assert resp.status_code == 404
    assert resp.headers.get("X-Error-Code") == "goals.unavailable"

    # POST goal → 404
    resp = c.post(f"/v1/spaces/{sid}/projects/{acme}/goals",
                  json={"title": "Goal 1"},
                  headers=H("bob"))
    assert resp.status_code == 404

    # Creating ticket with goal_id → 422
    resp = c.post(f"/v1/spaces/{sid}/projects/{acme}/tickets",
                  json={"title": "Task", "goal_id": "tg_123"},
                  headers=H("bob"))
    assert resp.status_code == 422
    assert resp.headers.get("X-Error-Code") == "goals.unavailable"

    # Ticket JSON should not have goal_id
    resp = c.post(f"/v1/spaces/{sid}/projects/{acme}/tickets",
                  json={"title": "Task 1"},
                  headers=H("bob"))
    assert "goal_id" not in resp.json()
    assert "goal" not in resp.json()


def test_goals_bad_ticket_goal_id():
    """Ticket with non-existent goal_id → 422."""
    _reg, _store, _t, c = _world()
    w = hx.setup_world(c)
    sid, acme = w["ws"], w["Acme Care"]

    # POST ticket with non-existent goal_id
    resp = c.post(f"/v1/spaces/{sid}/projects/{acme}/tickets",
                  json={"title": "Task 1", "goal_id": "tg_nonexistent"},
                  headers=H("bob"))
    assert resp.status_code == 422
    assert resp.headers.get("X-Error-Code") == "tickets.bad_goal"


def test_goals_internal_door():
    """Goal routes work through the internal door (/v1/internal/...)."""
    _reg, _store, _t, c = _world()
    w = hx.setup_world(c)
    sid, acme = w["ws"], w["Acme Care"]

    # Create via internal door
    resp = c.post(f"/v1/internal/spaces/{sid}/projects/{acme}/goals",
                  json={"title": "Internal Goal"},
                  headers={"X-Test-Service": "1"},
                  params={"as_user": "bob", "via": "eri:test"})
    assert resp.status_code == 201
    assert resp.json()["title"] == "Internal Goal"

    # List via internal door
    resp = c.get(f"/v1/internal/spaces/{sid}/projects/{acme}/goals",
                 headers={"X-Test-Service": "1"},
                 params={"as_user": "bob"})
    assert resp.status_code == 200
    assert len(resp.json()["goals"]) == 1
