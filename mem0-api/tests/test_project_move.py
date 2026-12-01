# SPDX-License-Identifier: AGPL-3.0-only
"""Moving a project between spaces — mem0-api half (SPEC §57, design §3.7).

The scenarios live in ``move_harness.py``; here they run on the in-memory
doubles. ``pg_move_check.py`` runs the same ones on real Postgres (a throwaway
copy of the production schema). Fictional people only (alice, bob, carol).
"""
from __future__ import annotations

import itertools

import pytest

import move_harness as mh
import project_move as mv_api
import spaces_harness as hx


@pytest.fixture
def world():
    reg = hx.base_registry()
    store = hx.MemorySpaceStore(reg)
    for u in ("alice", "bob", "carol"):
        store.ensure_personal(u)
    memories, graph = {}, {}
    mstore = mh.MemoryMoveStore(store, memories, graph)

    def registry():
        return {**reg, **store.snapshot()}

    c = mh.build_move_client(store, mstore, registry)
    r = c.post("/v1/spaces", headers=hx.H("alice"), json={"name": "Lavoro"})
    assert r.status_code == 201, r.text
    ws = r.json()["id"]
    ws_scope = store.get_space(ws)["scope_id"]
    store.upsert_member(ws, "bob", "member", "all", "alice")
    r = c.post("/v1/spaces/personal:alice/projects", headers=hx.H("alice"),
               json={"name": "Acme Care", "slug": "acme-care", "key": "ACME",
                     "links": [{"kind": "repo", "ref": "https://git.example/alice/acme-care"}]})
    assert r.status_code == 201, r.text
    pid = r.json()["id"]
    n = itertools.count(1)

    def add(hint, payload):
        i = f"m{next(n)}-{hint}"
        memories[i] = dict(payload)
        graph[i] = payload["user_id"]
        return i

    mem = mh.Mem(add, lambda: {i: p["user_id"] for i, p in memories.items()})

    def add_project(sid, p, slug):
        store.add_project(sid, p, slug)

    return {"c": c, "store": store, "mstore": mstore, "ws": ws, "ws_scope": ws_scope, "pid": pid,
            "mem": mem, "registry": registry, "graph": graph, "memories": memories,
            "add_project": add_project}


def test_permissions(world):
    w = world
    mh.scenario_permissions(w["c"], w["store"], w["ws"], w["pid"], "acme-care")


def test_move_and_back(world):
    w = world
    mh.scenario_move_and_back(w["c"], w["store"], w["mstore"], w["mem"], w["ws"], w["ws_scope"],
                              w["pid"], "acme-care", w["registry"])
    # the derived graph cache followed the memories there and back
    assert all(w["graph"][i] == p["user_id"] for i, p in w["memories"].items())


def test_resume_after_a_crash(world):
    w = world
    mh.scenario_resume(w["c"], w["store"], w["mstore"], w["mem"], w["ws"], w["ws_scope"],
                       w["pid"], "acme-care")


def test_conflicts_and_project_members(world):
    w = world
    mh.scenario_conflicts_and_members(w["c"], w["store"], w["ws"], w["ws_scope"], w["pid"],
                                      "acme-care", w["add_project"])


def test_legacy_registry_paused_outside_personal(world):
    w = world
    mh.scenario_legacy_paused(w["c"], w["store"], w["ws"], w["pid"], "acme-care")


def test_flag_off_no_work_space(world):
    """With SPACES_ENABLED off a work space is unreachable, so is a move."""
    w = world
    c = mh.build_move_client(w["store"], w["mstore"], w["registry"], env={})
    r = mh.move(c, "personal:alice", w["pid"], "alice", target_space_id=w["ws"], phase="plan")
    assert r.status_code == 404 and mh.code(r) == "spaces.disabled", r.text


def test_counts_and_audit_carry_numbers_only():
    assert mv_api._clip_counts({"chats": 3, "names": "secret", "nested": {"a": 1, "b": "x"},
                                "flag": True}) == {"chats": 3, "nested": {"a": 1}, "flag": True}
    assert mv_api.kind_of("coding_session") == "coding_journal"
    assert mv_api.kind_of("journal") == "journal"
    assert mv_api.kind_of("label") == "labels"
    assert mv_api.kind_of("l2-scenario") == "memories"


def test_sql_selects_by_source_scope_and_slug():
    """The statements that run on Postgres (proved there by pg_move_check):
    only `user_id` is rewritten, only rows of the SOURCE scope."""
    s = mv_api.MOVE_MEMORIES_SQL
    assert "jsonb_set(payload, '{user_id}'" in s and "payload->>'user_id' = %(src)s" in s
    assert "payload->'tags' ? %(slug)s" in s and "jsonb_typeof(payload->'tags') = 'array'" in s
    assert "vector" not in s and "'{project}'" not in s


def test_plan_counts_the_tickets(world):
    """SPEC §59: the preview says how many tickets ride with the project."""
    w = world
    c = mh.build_move_client(w["store"], w["mstore"], w["registry"],
                             ticket_count=lambda pid: 3 if pid == w["pid"] else 0)
    r = mh.move(c, "personal:alice", w["pid"], "alice", target_space_id=w["ws"], phase="plan")
    assert r.status_code == 200, r.text
    body = r.json()
    counts = body.get("counts") or (body.get("plan") or {}).get("counts")
    assert counts["tickets"] == 3
    # without a counter (an older wiring) the key is there, at zero
    r = mh.move(w["c"], "personal:alice", w["pid"], "alice", target_space_id=w["ws"], phase="plan")
    body = r.json()
    assert (body.get("counts") or (body.get("plan") or {}).get("counts"))["tickets"] == 0
