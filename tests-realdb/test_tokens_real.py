# SPDX-License-Identifier: MPL-2.0
"""Token revocation, expiry and deactivation on a real Postgres.

A token is a row of `mcp_tokens`; "revoked" must mean the next verdict is a refusal, through
the middleware (`rest_auth`, bearer -> hash -> row) and through the actor resolver
(`_verify_token`, the verdict of brain_core.auth.tokens), once the 60 s caches are out of the way. The
statements eri-brain-api uses to verify and revoke (spaces.TOKEN_*_SQL, tokens.revoke_mcp_token)
run here against the real schema as well."""
from __future__ import annotations

import sys

import pytest
from fastapi.testclient import TestClient

import rag_harness as h
from conftest import ROOT
from rag_harness import T_ALICE, T_BOB, T_SERVICE, bearer, th


@pytest.fixture
def world(migrated_db, monkeypatch):
    srv = h.load_server()
    h.point_at(srv, monkeypatch, migrated_db)
    h.seed_world(migrated_db)
    with TestClient(srv.app, raise_server_exceptions=False) as client:
        h.forget_caches(srv)
        yield client, migrated_db, srv


def _whoami(client, tok):
    return client.get("/v1/sources", headers=bearer(tok)).status_code


def test_unknown_and_missing_tokens_are_refused(world):
    client, *_ = world
    assert _whoami(client, "sbmcp_realdb_never_issued") == 401  # gitleaks:allow
    assert client.get("/v1/sources").status_code == 401


def test_revoking_a_token_refuses_it_on_the_next_verdict(world):
    client, dsn, srv = world
    assert _whoami(client, T_ALICE) == 200
    gone = h.run(dsn, "DELETE FROM mcp_tokens WHERE id=(SELECT id FROM mcp_tokens WHERE name='app-alice') "
                      "RETURNING name", fetch=True)
    assert gone == [("app-alice",)]
    h.forget_caches(srv)
    assert _whoami(client, T_ALICE) == 401
    assert _whoami(client, T_BOB) == 200, "revoking one token leaves the others alone"


def test_expired_token_is_refused_and_a_future_expiry_is_not(world):
    client, dsn, srv = world
    h.run(dsn, "UPDATE mcp_tokens SET expires_at = now() - interval '1 minute' WHERE name='app-bob'")
    h.forget_caches(srv)
    assert _whoami(client, T_BOB) == 401
    h.run(dsn, "UPDATE mcp_tokens SET expires_at = now() + interval '1 day' WHERE name='app-bob'")
    h.forget_caches(srv)
    assert _whoami(client, T_BOB) == 200


def test_token_of_a_deactivated_person_is_dead(world):
    client, dsn, srv = world
    assert _whoami(client, T_BOB) == 200
    h.run(dsn, "UPDATE brain_users SET active=false WHERE user_id='bob'")
    h.forget_caches(srv)
    assert _whoami(client, T_BOB) in (401, 403)
    assert _whoami(client, T_ALICE) == 200


def test_removed_group_membership_shrinks_the_token_at_once(world):
    """A token that names only the person (`bob`) reaches `family` through the registry's membership;
    take the membership away and the very next verdict no longer includes it."""
    client, dsn, srv = world
    tok = "sbmcp_realdb_bob_only"  # gitleaks:allow
    h.run(dsn, "INSERT INTO mcp_tokens(name, token_hash, token_prefix, user_scope, created_by) "
               "VALUES ('bob-only',%s,'sbmcp_realdb','bob','bob')", (th(tok),))
    h.forget_caches(srv)
    assert client.post("/v1/documents/query", json={"user_id": "family"}, headers=bearer(tok)).status_code == 200
    h.run(dsn, "DELETE FROM brain_scope_grants WHERE subject='bob' AND object='family'")
    h.run(dsn, "DELETE FROM brain_user_groups WHERE user_id='bob' AND shared_id='family'")
    h.forget_caches(srv)
    r = client.post("/v1/documents/query", json={"user_id": "family"}, headers=bearer(tok))
    assert r.status_code == 403, "a token's scopes follow the registry now, not the day it was issued"
    assert client.post("/v1/documents/query", json={"user_id": "bob"}, headers=bearer(tok)).status_code == 200


def test_a_verdict_is_cached_but_only_for_the_ttl(world):
    """Documented behaviour (60 s): until the cache entry goes, a revoked token is still believed.
    The test pins that the cache is what keeps it alive, not the row."""
    client, dsn, srv = world
    assert _whoami(client, T_ALICE) == 200
    h.run(dsn, "DELETE FROM mcp_tokens WHERE name='app-alice'")
    assert _whoami(client, T_ALICE) == 200
    srv.rest_auth._cache.clear()
    srv._TOKEN_VERDICTS.clear()
    assert _whoami(client, T_ALICE) == 401


def test_last_used_at_is_stamped_by_the_brain_api_verify_statement(world):
    """The statements of eri-brain-api, on the real schema (0001 + 0006 + 0009 columns)."""
    _client, dsn, _ = world
    sys.path.insert(0, str(ROOT / "eri-brain-api"))
    import spaces as api
    h.run(dsn, "UPDATE mcp_tokens SET project_id='atlas', capabilities='{docs.read}' WHERE name='app-bob'")
    row = h.run(dsn, api.TOKEN_VERIFY_BOUND_SQL, (th(T_BOB),), fetch=True)
    assert row and row[0][0] == "app-bob" and row[0][1] == "bob+family"
    assert row[0][4] == "atlas" and list(row[0][5]) == ["docs.read"]
    stamped = h.run(dsn, "SELECT last_used_at IS NOT NULL FROM mcp_tokens WHERE name='app-bob'", fetch=True)
    assert stamped == [(True,)]
    # the older shapes (schema without 0009 / without 0006) still run on the full schema
    assert h.run(dsn, api.TOKEN_VERIFY_SQL, (th(T_BOB),), fetch=True)
    assert h.run(dsn, api.TOKEN_VERIFY_LEGACY_SQL, (th(T_BOB),), fetch=True)
    # expired: none of the three statements returns it
    h.run(dsn, "UPDATE mcp_tokens SET expires_at = now() - interval '1 second' WHERE name='app-bob'")
    for sql in (api.TOKEN_VERIFY_BOUND_SQL, api.TOKEN_VERIFY_SQL, api.TOKEN_VERIFY_LEGACY_SQL):
        assert h.run(dsn, sql, (th(T_BOB),), fetch=True) == []


def test_token_name_and_hash_are_unique(world):
    _client, dsn, _ = world
    import psycopg2
    with pytest.raises(psycopg2.errors.UniqueViolation):
        h.run(dsn, "INSERT INTO mcp_tokens(name, token_hash, token_prefix) VALUES ('app-bob','x','x')")
    with pytest.raises(psycopg2.errors.UniqueViolation):
        h.run(dsn, "INSERT INTO mcp_tokens(name, token_hash, token_prefix) VALUES ('other',%s,'x')", (th(T_BOB),))


def test_service_only_routes_refuse_every_person_token(world):
    client, *_ = world
    for tok in (T_ALICE, T_BOB):
        assert client.post("/v1/jobs/claim", json={"worker_id": "w"}, headers=bearer(tok)).status_code == 403
        assert client.get("/v1/jobs/stats", headers=bearer(tok)).status_code == 403
    assert client.get("/v1/jobs/stats", headers=bearer(T_SERVICE)).status_code == 200


def test_eri_rag_api_reads_the_token_without_stamping_it(world):
    """One verdict, two lookups: eri-brain-api (the table's owner) stamps last_used_at, a reader does not."""
    from brain_core.auth import tokens as t
    _client, dsn, _ = world
    import psycopg2
    c = psycopg2.connect(dsn)
    try:
        row = t.fetch_row(c, th(T_BOB), touch=False)
        c.commit()
    finally:
        c.close()
    assert row[0] == "app-bob" and row[1] == "bob+family" and len(row) == 6
    assert h.run(dsn, "SELECT last_used_at IS NULL FROM mcp_tokens WHERE name='app-bob'", fetch=True) == [(True,)]
