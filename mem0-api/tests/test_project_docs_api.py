# SPDX-License-Identifier: AGPL-3.0-only
"""Decisions, documents, attachments' metadata and the hub's reads (SPEC §61).

The scenarios live in ``docs_harness.py`` (the same ones run on real Postgres
in ``pg_tickets_check.py``); here on the in-memory stores, plus the flag, the
real server's wiring and the schema mirror of 0008."""
from __future__ import annotations

import pytest

import docs_harness as dh
import project_docs as api
import spaces_harness as shx
import tickets_harness as hx
from conftest import CALLERS, FAKE_DB


def _world(env=None):
    reg = shx.base_registry()
    reg["users"]["erin"] = shx.U(name="Erin")
    store = shx.MemorySpaceStore(reg)
    for u in ("alice", "bob", "carol", "erin"):
        store.ensure_personal(u)
    tickets = hx.MemoryTicketStore(store)
    docs = dh.MemoryDocStore(store)
    mems: dict = {}
    c = hx.build_client(store, tickets, lambda: reg, env=env, doc_store=docs, memories=mems)
    return store, tickets, docs, mems, c


def test_docs_scenario():
    _s, _t, _d, _m, c = _world()
    w = hx.setup_world(c)
    dh.scenario_docs(c, w)


def test_docs_project_scoped_member():
    _s, _t, _d, _m, c = _world()
    w = hx.setup_world(c)
    dh.scenario_docs_project_scoped(c, w)


def test_attachments_scenario():
    _s, _t, _d, _m, c = _world()
    w = hx.setup_world(c)
    dh.scenario_attachments(c, w)


def test_hub_reads():
    store, _t, _d, mems, c = _world()
    w = hx.setup_world(c)
    scope = store.get_space(w["ws"])["scope_id"]
    mems.update(dh.project_memories(scope))
    dh.scenario_hub_reads(c, w, scope)


def test_project_memories_need_memory_read_in_the_project():
    store, _t, _d, mems, c = _world()
    w = hx.setup_world(c)
    mems.update(dh.project_memories(store.get_space(w["ws"])["scope_id"]))
    c.post(f"/v1/spaces/{w['ws']}/members", headers=hx.H("bob"),
           json={"user_id": "erin", "project_scope": "selected", "projects": [w["Beta Shop"]]})
    r = c.get(f"/v1/internal/spaces/{w['ws']}/projects/{w['Acme Care']}/memories",
              headers=hx.SVC, params={"as_user": "erin"})
    assert r.status_code == 404                     # not her project
    r = c.get(f"/v1/internal/spaces/{w['ws']}/projects/{w['Beta Shop']}/memories",
              headers=hx.SVC, params={"as_user": "erin"})
    assert r.status_code == 200 and r.json()["memories"] == []


def test_flag_off():
    store, tickets, docs, _m, c = _world()
    w = hx.setup_world(c)
    off = hx.build_client(store, tickets, lambda: store.reg, env={}, doc_store=docs)
    for url in (f"/v1/spaces/{w['ws']}/projects/{w['Acme Care']}/docs",
                f"/v1/spaces/{w['ws']}/projects/{w['Acme Care']}/memories",
                f"/v1/spaces/{w['ws']}/attachments/{dh.ta_id(1)}"):
        r = off.get(url, headers=hx.H("bob"))
        assert r.status_code == 404 and r.headers.get("X-Error-Code") == "spaces.disabled", url


def test_memory_store_matches_pg_store_interface():
    pg = {n for n in dir(api.PgDocStore) if not n.startswith("_")}
    mem = {n for n in dir(dh.MemoryDocStore) if not n.startswith("_")}
    assert pg <= mem, sorted(pg - mem)


@pytest.mark.parametrize("who", ["bob-token", "oidc-bob", "service-all"])
def test_server_flag_off(client, monkeypatch, who):
    monkeypatch.delenv("SPACES_ENABLED", raising=False)
    r = client.get("/v1/spaces/ws_01JABCDEFGHJKMNPQRSTVWXYZ0/projects/pr_x/docs", headers=CALLERS[who])
    assert r.status_code == 404 and r.headers.get("X-Error-Code") == "spaces.disabled"
    assert not [s for s, _ in FAKE_DB.executed if "brain_project_docs" in s]


def test_server_internal_docs_need_the_service(client, monkeypatch):
    monkeypatch.setenv("SPACES_ENABLED", "1")
    r = client.get("/v1/internal/spaces/ws_01JABCDEFGHJKMNPQRSTVWXYZ0/projects/pr_x/docs",
                   params={"as_user": "bob"}, headers=CALLERS["bob-token"])
    assert r.status_code in (401, 403)


def test_schema_mirror_and_file():
    assert api.migration_path().name == "0008_project_docs.sql" and api.migration_path().exists()
    sql = api.migration_path().read_text(encoding="utf-8")
    for t in api.TABLES:
        assert f"CREATE TABLE IF NOT EXISTS {t} (" in sql

