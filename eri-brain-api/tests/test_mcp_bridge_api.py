# SPDX-License-Identifier: MPL-2.0
"""The bridge between eri-brain-api's token verdict and the services that trust it (audit of Vertical 1, 2026-12).

* C1: /v1/mcp-tokens/verify answered `primary` = the installation owner on EVERY token; the MCP servers took it
  for the caller's identity (owner gates, personal tasks).
* C2: `writable_scopes` is the verdict's word for where a token may write (never a `reader` grant).
* H1: a person deactivated after a token was issued kept it: valid:true with the family group still in it.
* H3: /v1/users/by-email expanded agents by co-membership of a group, not by the grants.

Fictional people only: alice (owner, admin), bob (member), family (group), helper (agent)."""
from __future__ import annotations

import copy
import hashlib

import pytest

import conftest
from brain_api import identity
from conftest import CALLERS, FAKE_DB, REGISTRY, T_ALICE, T_ALL_PERSONAL, T_BOB, srv


def _h(tok):
    return hashlib.sha256(tok.encode()).hexdigest()


def verify(tok):
    return srv.verify_mcp_token(srv.TokenVerifyRequest(token_hash=_h(tok)))


def world(mutate):
    """Replace the registry snapshot by a mutated deep copy (the autouse fixture restores it per test)."""
    reg = copy.deepcopy(REGISTRY)
    mutate(reg)
    srv._REG_CACHE.clear()
    srv._REG_CACHE.update(reg)
    srv._scope_resolver.invalidate()
    identity._MCP_VERDICTS.clear()


def bob_reads_alice(reg):
    reg["grants"].append(("bob", "alice", "reader", "test"))


# ── C1 ───────────────────────────────────────────────────────────────────────

def test_a_personal_token_is_its_own_person_not_the_owner():
    assert verify(T_BOB)["primary"] == "bob"        # on main: "alice", the installation owner
    assert verify(T_BOB)["person"] == "bob"
    assert verify(T_ALICE)["primary"] == "alice"


def test_the_all_token_keeps_the_registry_primary():
    v = verify(T_ALL_PERSONAL)
    assert v["allowed_scopes"] == ["all"] and v["primary"] == "alice"


def test_an_agent_token_acts_as_its_owner():
    def agent_owned(reg):
        reg["users"]["helper"]["owner_id"] = "bob"
    world(agent_owned)
    tok = "sbmcp_test_bob_agent"
    conftest.TOKENS[tok] = ("agent-bob", "helper")
    conftest.HASHES[_h(tok)] = ("agent-bob", "helper")
    try:
        v = verify(tok)
        assert v["valid"] and v["person"] == "bob" and v["primary"] == "bob"
    finally:
        conftest.TOKENS.pop(tok, None)
        conftest.HASHES.pop(_h(tok), None)


# ── C2 ───────────────────────────────────────────────────────────────────────

def test_a_reader_grant_is_readable_never_writable():
    world(bob_reads_alice)
    v = verify(T_BOB)
    assert "alice" in v["allowed_scopes"]
    assert v["writable_scopes"] == ["bob", "family"]


# ── H1 ───────────────────────────────────────────────────────────────────────

def _deactivate_bob(reg):
    reg["users"]["bob"]["active"] = False


def test_a_deactivated_person_has_no_valid_token():
    world(_deactivate_bob)
    v = verify(T_BOB)
    assert v["valid"] is False, v        # on main: valid, allowed_scopes ["family"]
    assert verify(T_ALICE)["valid"] is True


def test_a_deactivated_person_cannot_reach_the_group_through_the_api(client):
    r = client.get("/v1/memories/", params={"user_id": "family"}, headers=CALLERS["bob-token"])
    assert r.status_code == 200, r.text
    world(_deactivate_bob)
    r = client.get("/v1/memories/", params={"user_id": "family"}, headers=CALLERS["bob-token"])
    assert r.status_code in (401, 403), r.text


def test_deactivating_a_person_revokes_their_tokens_and_sessions(client):
    identity._MCP_VERDICTS["x"] = (1e12, {"valid": True})
    FAKE_DB.executed.clear()
    r = client.delete("/v1/users/bob", headers=CALLERS["admin-token"])
    assert r.status_code == 200, r.text
    sql = [(" ".join(s.split()), p) for s, p in FAKE_DB.executed]
    dels = [(s, p) for s, p in sql if s.startswith("DELETE FROM mcp_tokens")]
    assert dels and "bob" in dels[0][1], sql
    ends = [(s, p) for s, p in sql if s.startswith("UPDATE brain_impersonation SET ended_at")]
    assert ends and "bob" in ends[0][1], sql
    assert "x" not in identity._MCP_VERDICTS             # an in-process verdict does not outlive the revocation


# ── H3 ───────────────────────────────────────────────────────────────────────

def _by_email(client, mail):
    r = client.get(f"/v1/users/by-email/{mail}", headers=CALLERS["admin-token"])
    assert r.status_code == 200, r.text
    return r.json()


def test_by_email_expands_agents_through_grants_not_co_membership(client):
    def helper_in_family(reg):
        reg["groups"]["helper"] = ["family"]           # the legacy table: an agent in the same group as bob
    world(helper_in_family)
    bob, alice = _by_email(client, conftest.BOB_MAIL), _by_email(client, conftest.ALICE_MAIL)
    assert "helper" not in bob["scopes"]               # on main: co-membership leaked it (no reader grant)
    assert "helper" in alice["scopes"]                 # alice has the reader grant
    assert bob["scopes"][0] == "bob" and "family" in bob["scopes"]


def test_by_email_follows_a_revoked_grant_and_says_where_one_can_write(client):
    world(bob_reads_alice)
    bob = _by_email(client, conftest.BOB_MAIL)
    assert "alice" in bob["scopes"] and "alice" not in bob["writable_scopes"]
    assert bob["writable_scopes"] == ["bob", "family"]
    world(lambda reg: None)                            # grant revoked
    assert "alice" not in _by_email(client, conftest.BOB_MAIL)["scopes"]
