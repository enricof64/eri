# SPDX-License-Identifier: MPL-2.0
"""Deactivating a person through eri-brain-api, on a real Postgres.

`PATCH /v1/users/{id} {"active": false}` must end the person's access exactly like
`DELETE /v1/users/{id}`: their tokens, the `all`-scope tokens they issued, and the cached
verdicts. The unit suite cannot see the DELETE of `_revoke_access_of` (its psycopg2 is a double),
so a token that stays alive would not fail there."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

import brainapi_harness as b
import rag_harness as h
from rag_harness import T_ALICE, T_BOB, T_PERSONAL_ALL, T_SERVICE, bearer, th

ADMIN = {**bearer(T_SERVICE), "X-Admin-Token": b.ADMIN_TOKEN}
BOB_ALL = "sbmcp_realdb_bob_all"  # gitleaks:allow


@pytest.fixture
def api(migrated_db, monkeypatch):
    from conftest import dsn_env
    for k, v in dsn_env(migrated_db).items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv("BRAIN_REST_TOKEN", T_SERVICE)
    # people first: the first import of server.py seeds an EMPTY registry (owner, shared, agent)
    h.seed_world(migrated_db)
    srv = b.load_api()
    # bob also holds a personal `all` token, issued by him
    h.run(migrated_db, "INSERT INTO mcp_tokens(name, token_hash, token_prefix, user_scope, created_by) "
                       "VALUES ('bob-all',%s,'sbmcp_realdb','all','bob')", (th(BOB_ALL),))
    with TestClient(srv.app, raise_server_exceptions=False) as client:
        _forget(srv)
        yield client, migrated_db, srv


def _forget(srv):
    import rest_auth
    rest_auth._cache.clear()
    rest_auth._neg_cache.clear()
    rest_auth._fail_window._d.clear()
    srv._REG_CACHE["exp"] = 0.0
    srv._scope_resolver.invalidate()
    from brain_api.identity import _MCP_VERDICTS
    _MCP_VERDICTS.clear()


def _status(client, tok):
    return client.get("/v1/users/", headers=bearer(tok)).status_code


def _names(dsn):
    return {r[0] for r in h.run(dsn, "SELECT name FROM mcp_tokens", fetch=True)}


def test_patch_active_false_deletes_the_persons_tokens(api):
    client, dsn, srv = api
    assert {"app-bob", "bob-all"} <= _names(dsn)
    r = client.patch("/v1/users/bob", headers=ADMIN, json={"active": False})
    assert r.status_code == 200, r.text
    left = _names(dsn)
    assert "app-bob" not in left and "bob-all" not in left, left
    # others are untouched
    assert {"app-alice", "claude-code-laptop", "internal-services"} <= left
    _forget(srv)
    assert _status(client, BOB_ALL) in (401, 403)
    assert _status(client, T_BOB) in (401, 403)


def test_patch_active_false_removes_all_scope_tokens_the_person_issued(api):
    """A scope-`all` token that bob issued for someone else's use goes with him (created_by)."""
    client, dsn, srv = api
    h.run(dsn, "INSERT INTO mcp_tokens(name, token_hash, token_prefix, user_scope, created_by) "
               "VALUES ('issued-by-bob',%s,'sbmcp_realdb','all','bob')", (th("sbmcp_realdb_issued"),))  # gitleaks:allow
    assert client.patch("/v1/users/bob", headers=ADMIN, json={"active": False}).status_code == 200
    assert "issued-by-bob" not in _names(dsn)


def test_delete_and_patch_end_access_the_same_way(api):
    client, dsn, srv = api
    assert client.delete("/v1/users/bob", headers=ADMIN).status_code == 200
    after_delete = _names(dsn)
    assert "bob-all" not in after_delete and "app-bob" not in after_delete


def test_primary_cannot_be_deactivated_by_patch(api):
    client, dsn, srv = api
    r = client.patch("/v1/users/alice", headers=ADMIN, json={"active": False})
    assert r.status_code == 422, r.text
    assert h.run(dsn, "SELECT active FROM brain_users WHERE user_id='alice'", fetch=True) == [(True,)]
    assert "app-alice" in _names(dsn)


def test_a_cached_verdict_does_not_outlive_the_deactivation(api):
    client, dsn, srv = api
    assert _status(client, BOB_ALL) == 200          # warms rest_auth's cache
    assert client.patch("/v1/users/bob", headers=ADMIN, json={"active": False}).status_code == 200
    assert _status(client, BOB_ALL) in (401, 403), "no 60 s window: the caches are cleared by the PATCH"


# ── POST /v1/mcp-tokens/ on the real schema ───────────────────────────────────────────────────

def test_absurd_expiry_is_a_422_not_an_interval_overflow(api):
    client, dsn, srv = api
    r = client.post("/v1/mcp-tokens/", headers=ADMIN, json={"name": "far", "expires_days": 10**12})
    assert r.status_code == 422, r.text
    assert client.post("/v1/mcp-tokens/", headers=ADMIN,
                       json={"name": "century", "expires_days": 36500}).status_code == 200


def test_the_unique_name_constraint_answers_409(api):
    client, dsn, srv = api
    assert client.post("/v1/mcp-tokens/", headers=ADMIN, json={"name": "dup", "user_scope": "alice"}).status_code == 200
    r = client.post("/v1/mcp-tokens/", headers=ADMIN, json={"name": "dup", "user_scope": "alice"})
    assert r.status_code == 409, r.text
