# SPDX-License-Identifier: AGPL-3.0-only
"""mem0-api's side of the nightly jobs in work spaces (SPEC §60).

* ``GET /v1/internal/space-scopes``: the active work spaces' scopes, service
  credential only, 404 with the flag off;
* ``GET /v1/insights`` in a work space: the space's insights, shown to a member
  only when ALL their evidence is visible to them (a project-scoped member:
  memories tagged with their projects), dismissed per person; the personal
  path unchanged.
Fictional people only.
"""
from __future__ import annotations

import pytest
from fastapi import HTTPException, Request

import spaces_harness as hx
from brain_core.auth.actor import Actor
from conftest import FAKE_DB, patch_server, srv
from test_spaces_resolution import H, PA, SC, SC2, WS, WS2, spaces_world  # noqa: F401


# ── /v1/internal/space-scopes ────────────────────────────────────────────────

def _svc(request: Request) -> Actor:
    if request.headers.get("X-Test-Service") != "1":
        raise HTTPException(403, "service credential required")
    return Actor(user_id="svc", is_admin=True, via="service", scopes=["all"], service=True)


def _client(env=None):
    reg = hx.base_registry()
    store = hx.MemorySpaceStore(reg)
    for u in ("alice", "bob"):
        store.ensure_personal(u)
    return reg, store, hx.build_client(store, lambda: reg, env=env, require_service=_svc)


def test_space_scopes_for_the_service_only():
    reg, store, c = _client()
    ws = c.post("/v1/spaces", headers=hx.H("bob"), json={"name": "Lavoro"}).json()
    ws2 = c.post("/v1/spaces", headers=hx.H("alice"), json={"name": "Archivio"}).json()
    c.patch(f"/v1/spaces/{ws2['id']}", headers=hx.H("alice"), json={"status": "archived"})
    r = c.get("/v1/internal/space-scopes", headers={"X-Test-Service": "1"})
    assert r.status_code == 200
    scope = store.get_space(ws["id"])["scope_id"]
    assert r.json()["scopes"] == [{"space_id": ws["id"], "scope_id": scope,
                                   "agent_scope": scope + "-agents", "name": "Lavoro"}]
    assert c.get("/v1/internal/space-scopes", headers=hx.H("bob")).status_code == 403
    _r, _s, off = _client(env={})
    r = off.get("/v1/internal/space-scopes", headers={"X-Test-Service": "1"})
    assert r.status_code == 404 and r.headers["X-Error-Code"] == "spaces.disabled"


# ── /v1/insights in a work space ─────────────────────────────────────────────

INSIGHT = ("ins-1", None, "suggestion", "merge_facts", "unisci due fatti", None, {},
           ["m-1", "m-2"], None, "test")


@pytest.fixture
def insights_db(monkeypatch):
    patch_server(monkeypatch, "INSIGHTS_ENABLED", True)
    srv._SUPPORT_CACHE.clear()
    box = {"evidence": {"m-1": ("acme", None), "m-2": (None, "acme")}, "sql": []}

    def handler(sql, params):
        s = " ".join(sql.split())
        box["sql"].append((s, params))
        if s.startswith("SELECT i.id, i.user_id"):
            scope = params[0][0]
            return [(INSIGHT[0], scope) + INSIGHT[2:]]
        if s.startswith("SELECT id::text, payload->>'project'"):
            return [(mid, *box["evidence"][mid]) for mid in params[0] if mid in box["evidence"]]
        if s.startswith("SELECT id::text FROM mem0_memories"):
            return [(mid,) for mid in params[0] if mid in box["evidence"]]
        if s.startswith("SELECT 1 FROM brain_insights"):
            return [(1,)]
        return None
    FAKE_DB.handler = handler
    yield box
    srv._SUPPORT_CACHE.clear()


def _list(client, who, space=None, user=None):
    user = user or {WS: SC, WS2: SC2}.get(space) or ("bob" if "bob" in who else "alice")
    return client.get(f"/v1/insights?user_id={user}", headers=H(who, space))


def _query(box):
    return [p for s, p in box["sql"] if s.startswith("SELECT i.id, i.user_id")][-1]


def test_whole_space_member_sees_the_spaces_insights_dismissed_per_person(client, insights_db):
    r = _list(client, "oidc-bob", WS)
    assert r.status_code == 200, r.text
    assert [i["id"] for i in r.json()["insights"]] == ["ins-1"]
    scopes, viewer, _lim = _query(insights_db)
    assert scopes == [SC] and viewer == "bob"            # the space's, dismissed by the PERSON
    r = client.post(f"/v1/insights/ins-1/dismiss?user_id={SC}", headers=H("oidc-bob", WS), json={"user_id": SC})
    assert r.status_code == 200
    ins = [p for s, p in insights_db["sql"] if s.startswith("INSERT INTO insight_dismissals")][-1]
    assert ins[0] == "ins-1" and ins[1] == "bob"


def test_project_scoped_member_needs_every_piece_of_evidence(client, insights_db):
    # bob is project-scoped in WS2 (project acme): both pieces tagged acme → shown
    r = _list(client, "oidc-bob", WS2)
    assert r.status_code == 200 and [i["id"] for i in r.json()["insights"]] == ["ins-1"]
    assert _query(insights_db)[0] == [SC2]
    # one piece untagged → the insight is not his to see
    srv._SUPPORT_CACHE.clear()
    insights_db["evidence"]["m-2"] = (None, None)
    r = _list(client, "oidc-bob", WS2)
    assert r.status_code == 200 and r.json()["insights"] == [] and r.json()["unresolved"] == 1
    # a whole-space member of WS2 still sees it
    srv._SUPPORT_CACHE.clear()
    r = _list(client, "oidc-alice", WS2)
    assert [i["id"] for i in r.json()["insights"]] == ["ins-1"]


def test_personal_insights_path_unchanged(client, insights_db):
    r = _list(client, "oidc-alice")
    assert r.status_code == 200
    scopes, viewer, _lim = _query(insights_db)
    assert "alice" in scopes and SC not in scopes and SC2 not in scopes and viewer == "alice"
    assert not [s for s, _p in insights_db["sql"] if s.startswith("SELECT id::text, payload->>'project'")]


def test_no_work_insight_outside_its_space(client, insights_db):
    for who in ("oidc-bob", "oidc-alice", "service-all"):
        r = client.get(f"/v1/insights?user_id={SC}", headers=H(who))
        assert r.status_code == 403, who
    assert _list(client, "oidc-alice", WS).status_code == 404                          # not a member
