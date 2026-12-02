# SPDX-License-Identifier: AGPL-3.0-only
"""Unit tests for brain_core.scopes.ownership and the write side of Actor."""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))))

from brain_core.auth.actor import Actor, ActorResolver, AuthConfig  # noqa: E402
from brain_core.scopes import ownership as own  # noqa: E402
from brain_core.scopes.resolver import REL_OWNER, ScopeResolver  # noqa: E402


def U(kind="human", active=True, owner=None, admin=False, emails=()):
    return {"kind": kind, "active": active, "owner_id": owner, "is_admin": admin,
            "emails": list(emails)}


REG = {
    "users": {
        "ann": U(emails=["ann@x.test"]),
        "bob": U(emails=["bob@x.test"]),
        "home": U("shared"),
        "ann-agents": U("agent", owner="ann"),
        "bob-agents": U("agent", owner="bob"),
        "orphan": U("agent"),
        "old-agents": U("agent", active=False, owner="ann"),
    },
    "grants": [("ann", "home", "member", "t"), ("bob", "home", "member", "t"),
               ("bob", "ann-agents", "reader", "t"),
               ("ann-agents", "home", "member", "legacy")],
    "primary": "ann",
}


def test_owned_agents_and_owner():
    assert own.owned_agents(REG, "ann") == ["ann-agents"]      # inactive one skipped
    assert own.owner_of(REG, "bob-agents") == "bob"
    assert own.owner_of(REG, "ann") == "" and own.owner_of(REG, "orphan") == ""


def test_read_and_write_sets():
    assert own.writable_scopes(REG, "ann") == ["ann", "home", "ann-agents"]
    assert own.readable_scopes(REG, "bob") == ["bob", "home", "bob-agents", "ann-agents"]
    assert "ann-agents" not in own.writable_scopes(REG, "bob")   # reader ≠ writer
    # an agent scope reads and writes only itself (no group, no owner data)
    assert own.readable_scopes(REG, "ann-agents") == ["ann-agents"]
    assert own.writable_scopes(REG, "ann-agents") == ["ann-agents"]
    assert own.readable_scopes(REG, "ghost") == []


def test_readers_of():
    assert own.readers_of(REG, "ann-agents") == [
        {"user_id": "ann", "via": "owner"}, {"user_id": "bob", "via": "reader"}]


@pytest.mark.parametrize("owner,req,expect", [
    ("ann", None, ("ann-agents", False)),
    ("ann", "ann-pi", ("ann-pi", True)),
    ("bob", "ann-agents", "agent.not_owner"),
    ("ann", "home", "agent.not_agent_scope"),
    ("ann", "old-agents", "agent.inactive"),
    ("home", None, "agent.owner_not_human"),
    ("ann", "Bad Name!", "agent.bad_scope_id"),
    ("ghost", None, "agent.owner_unknown"),
])
def test_plan_agent_scope(owner, req, expect):
    if isinstance(expect, tuple):
        assert own.plan_agent_scope(REG, owner, req) == expect
    else:
        with pytest.raises(own.AgentScopeError) as e:
            own.plan_agent_scope(REG, owner, req)
        assert e.value.code == expect


def test_default_agent_scope_fits_registry_limit():
    sid = own.default_agent_scope("a" * 40)
    assert sid.endswith("-agents") and len(sid) <= 31 and own.valid_scope_id(sid)


def test_resolver_owner_reads_without_grant():
    r = ScopeResolver(lambda: REG, lambda: REG["grants"])
    assert r.can_read("ann", "ann-agents")
    assert r.relation("ann", "ann-agents") == REL_OWNER
    assert r.writable_of("bob") == ["bob", "home", "bob-agents"]
    assert not r.can_read("ann", "bob-agents")


def test_actor_write_scopes():
    a = Actor(user_id="bob", scopes=["bob", "ann-agents"], write_scopes=["bob"])
    assert a.allows("ann-agents") and not a.can_write("ann-agents")
    with pytest.raises(Exception) as e:
        a.ensure_write("ann-agents")
    assert e.value.status_code == 403
    assert Actor(user_id="x", scopes=["all"]).can_write("anyone")
    assert Actor(user_id="x", scopes=["x"]).can_write("x")          # legacy: None = scopes


def test_oidc_actor_gets_read_and_write_sets():
    res = ActorResolver(lambda: REG, AuthConfig(trust_identity_header=True))
    a = res.resolve_headers({"X-Forwarded-Email": "bob@x.test"})
    assert set(a.scopes) == {"bob", "home", "bob-agents", "ann-agents"}
    assert a.can_write("bob-agents") and not a.can_write("ann-agents")


def test_mcp_actor_uses_writable_from_verifier():
    res = ActorResolver(lambda: REG, AuthConfig(), mcp_verifier=lambda t: {
        "valid": True, "user_scope": "bob", "allowed_scopes": ["bob", "ann-agents"],
        "writable_scopes": ["bob", "ann-agents-not-allowed"]})
    a = res.resolve_headers({"Authorization": "Bearer sbmcp_x"})
    assert a.write_scopes == ["bob"]


def test_token_person():
    assert own.token_person(REG, "ann") == "ann"
    assert own.token_person(REG, " BOB ") == "bob"
    assert own.token_person(REG, "ann-agents") == "ann"      # an agent scope acts as its owner
    assert own.token_person(REG, "orphan") == "orphan"       # no owner: itself
    assert own.token_person(REG, "old-agents") == ""         # deactivated agent
    assert own.token_person(REG, "nobody") == "" and own.token_person(REG, "") == ""
    gone = {**REG, "users": {**REG["users"], "bob": U(active=False)}}
    assert own.token_person(gone, "bob") == "" and own.token_person(gone, "bob-agents") == ""
    work = {"users": {"w-x": U("work"), "w-x-agents": U("agent", owner="w-x")}}
    assert own.token_person(work, "w-x-agents") == "w-x-agents"
