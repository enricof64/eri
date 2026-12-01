# SPDX-License-Identifier: AGPL-3.0-only
"""Soft archive of memories (monthly hygiene decay pass): hidden like a
superseded memory, never deleted, recoverable. Fictional data only."""
from __future__ import annotations

import json

from conftest import CALLERS, FAKE_DB, srv

H = CALLERS["oidc-alice"]


def _seed(mid, tags):
    srv.memory.seed(mid, "alice", "fatto di prova " + mid)
    srv.memory.store[mid]["metadata"] = {"tags": tags}


def test_archived_is_invisible_to_search_and_list_but_not_to_get_by_id(client):
    _seed("live1", [])
    _seed("arch1", ["archived"])
    _seed("sup1", ["superseded"])
    r = client.post("/v1/memories/search/", json={"query": "prova", "user_id": "alice"}, headers=H)
    assert r.status_code == 200, r.text
    assert {m["id"] for m in r.json()["results"]} == {"live1"}
    r = client.get("/v1/memories/?user_id=alice", headers=H)
    assert {m["id"] for m in r.json()["results"]} == {"live1"}
    # recoverable: the row is still there and readable by id
    assert client.get("/v1/memories/arch1", headers=H).status_code == 200
    assert "arch1" in srv.memory.store


def test_archive_marks_and_never_deletes(client):
    _seed("m1", ["onboarding"])
    FAKE_DB.executed.clear()
    r = client.post("/v1/memories/m1/archive", json={"reason": "decay-6m"}, headers=H)
    assert r.status_code == 200, r.text
    sql, params = [(s, p) for s, p in FAKE_DB.executed if "UPDATE mem0_memories" in s][-1]
    assert "DELETE" not in sql.upper()
    assert "COALESCE(payload->'tags','[]'::jsonb) ||" in sql          # appended, not overwritten
    patch = json.loads(params[0])
    assert patch["archived_reason"] == "decay-6m" and patch["archived_at"]
    assert json.loads(params[1]) == ["archived"]
    assert "m1" in srv.memory.store and ("delete", "m1") not in srv.memory.calls


def test_archive_without_body_uses_default_reason(client):
    _seed("m2", [])
    FAKE_DB.executed.clear()
    assert client.post("/v1/memories/m2/archive", headers=H).status_code == 200
    _, params = [(s, p) for s, p in FAKE_DB.executed if "UPDATE mem0_memories" in s][-1]
    assert json.loads(params[0])["archived_reason"] == "decay"


def test_unarchive_removes_tag_and_stamps(client):
    _seed("m3", ["archived"])
    FAKE_DB.executed.clear()
    r = client.post("/v1/memories/m3/unarchive", headers=H)
    assert r.status_code == 200, r.text
    sql, params = [(s, p) for s, p in FAKE_DB.executed if "UPDATE mem0_memories" in s][-1]
    assert "- 'archived_at'" in sql and "- 'archived_reason'" in sql
    assert "t <> '\"archived\"'::jsonb" in sql
    assert json.loads(params[0])["unarchived_at"]            # the decay pass skips it afterwards


def test_archive_and_unarchive_need_write_on_the_owner(client):
    _seed("a1", [])
    FAKE_DB.executed.clear()
    for path in ("archive", "unarchive"):
        assert client.post(f"/v1/memories/a1/{path}", headers=CALLERS["oidc-bob"]).status_code in (403, 404)
    assert not [1 for s, _ in FAKE_DB.executed if "UPDATE mem0_memories" in s]


def test_archived_list_route_is_not_shadowed_by_the_id_route(client):
    FAKE_DB.executed.clear()
    r = client.get("/v1/memories/archived?user_id=alice", headers=H)
    assert r.status_code == 200, r.text
    assert r.json()["results"] == []
    assert any("array['archived']" in s and "SELECT id, payload" in s for s, _ in FAKE_DB.executed)
