# SPDX-License-Identifier: AGPL-3.0-only
"""Active-space resolution (SPEC §50, design spaces-and-work §2.7, Phase 1 PR 3).

    cd packages && python -m pytest brain_core/auth/test_active_space.py -q

The pure rule (``spaces.resolve_active_space``) and its use by the actor
resolver: X-Brain-Space is a selector checked against memberships, a bound
token can only repeat its space, the flag off ignores everything, and a work
scope is unreachable from outside its space — by a person, an administrator,
a legacy 'all' token or the service token.
"""
import copy
import os
import sys
from datetime import datetime, timedelta, timezone

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))))

from fastapi import HTTPException  # noqa: E402

from brain_core.auth.actor import Actor, ActorResolver, AuthConfig  # noqa: E402
from brain_core.scopes import spaces as sp  # noqa: E402

WS = "ws_01JABCDEFGHJKMNPQRSTVWXYZ0"
WS2 = "ws_01JZZZZZZZZZZZZZZZZZZZZZZ0"
SC, SC2 = "w-7k2m9q4z", "w-aaaaaaaa"
AG, AG2 = SC + "-agents", SC2 + "-agents"
PA, PB = "pr_01JAAAAAAAAAAAAAAAAAAAAAAA", "pr_01JBBBBBBBBBBBBBBBBBBBBBBB"


def U(kind="human", admin=False, primary=False, owner=None, emails=()):
    return {"kind": kind, "active": True, "is_admin": admin, "is_primary": primary,
            "owner_id": owner, "emails": list(emails)}


BASE = {
    "primary": "alice",
    "users": {"alice": U(admin=True, primary=True, emails=["alice@x.test"]),
              "bob": U(emails=["bob@x.test"]), "carol": U(emails=["carol@x.test"]),
              "family": U("shared"), "assistant": U("agent", owner="alice")},
    "groups": {"alice": ["family"], "bob": ["family"]},
    "grants": [("alice", "family", "member", "t"), ("bob", "family", "member", "t")],
}


def world():
    r = copy.deepcopy(BASE)
    r["users"].update({SC: U("work"), AG: U("agent", owner=SC),
                       SC2: U("work"), AG2: U("agent", owner=SC2)})
    r["spaces"] = {WS: {"id": WS, "kind": "work", "scope_id": SC, "status": "active"},
                   WS2: {"id": WS2, "kind": "work", "scope_id": SC2, "status": "active"}}
    r["space_members"] = {
        WS: {"bob": {"role": "owner", "project_scope": "all", "projects": {}},
             "carol": {"role": "member", "project_scope": "selected",
                       "projects": {PA: "member"}}},
        WS2: {"alice": {"role": "owner", "project_scope": "all", "projects": {}}}}
    r["projects"] = {PA: {"space_id": WS, "slug": "acme"}, PB: {"space_id": WS, "slug": "beta"}}
    return r


# ── the pure rule ─────────────────────────────────────────────────────────────

def test_flag_off_ignores_the_header_and_kills_bound_tokens():
    assert sp.resolve_active_space(world(), person="bob", requested=WS, enabled=False) is None
    with pytest.raises(sp.SpaceError) as e:
        sp.resolve_active_space(world(), person="bob", bound=WS, enabled=False)
    assert e.value.code == "space.disabled"


def test_personal_and_unknown():
    reg = world()
    assert sp.resolve_active_space(reg, person="bob", enabled=True) is None
    assert sp.resolve_active_space(reg, person="bob", requested="personal:bob", enabled=True) is None
    for bad in ("personal:alice", "ws_01JNOPENOPENOPENOPENOPENOP", "nonsense"):
        with pytest.raises(sp.SpaceError) as e:
            sp.resolve_active_space(reg, person="bob", requested=bad, enabled=True)
        assert (e.value.status, e.value.code) == (404, "space.not_found"), bad


def test_member_gets_only_the_space_scopes():
    a = sp.resolve_active_space(world(), person="bob", requested=WS, enabled=True)
    assert a.readable == (SC, AG) and a.writable == (SC, AG)
    assert a.context.id == WS and a.context.role == "owner" and a.context.project_filter is None


def test_non_member_admin_and_second_person_get_404():
    for who in ("alice", "family", "nobody"):
        with pytest.raises(sp.SpaceError) as e:
            sp.resolve_active_space(world(), person=who, requested=WS, enabled=True)
        assert e.value.status == 404


def test_expired_membership():
    reg = world()
    reg["space_members"][WS]["bob"]["expires_at"] = datetime.now(timezone.utc) - timedelta(1)
    with pytest.raises(sp.SpaceError):
        sp.resolve_active_space(reg, person="bob", requested=WS, enabled=True)


def test_bound_token_can_only_repeat_its_space():
    reg = world()
    a = sp.resolve_active_space(reg, person="bob", bound=WS, enabled=True)
    assert a.context.bound and a.readable == (SC, AG)
    assert sp.resolve_active_space(reg, person="bob", requested=WS, bound=WS, enabled=True)
    for other in (WS2, "personal:bob"):
        with pytest.raises(sp.SpaceError) as e:
            sp.resolve_active_space(reg, person="bob", requested=other, bound=WS, enabled=True)
        assert e.value.code == "space.token_bound"
    # the owner left the space: the token is dead
    del reg["space_members"][WS]["bob"]
    with pytest.raises(sp.SpaceError):
        sp.resolve_active_space(reg, person="bob", bound=WS, enabled=True)


def test_service_narrows_without_membership():
    a = sp.resolve_active_space(world(), person="alice", requested=WS, service=True, enabled=True)
    assert a.readable == (SC, AG)


def test_selected_member_gets_a_project_filter():
    a = sp.resolve_active_space(world(), person="carol", requested=WS, enabled=True)
    assert a.readable == (SC,) and a.context.project_filter == {PA}
    assert a.context.project_slugs == {"acme"}
    ctx = a.context
    assert sp.project_visible({"project": "acme"}, ctx)
    assert sp.project_visible({"metadata": {"project": "acme"}}, ctx)
    assert not sp.project_visible({"project": "beta"}, ctx)
    assert not sp.project_visible({}, ctx)           # untagged space memory: invisible
    assert sp.project_visible({}, None)


def test_space_scope_ids():
    assert sp.space_scope_ids(world()) == {SC, AG, SC2, AG2}
    assert sp.space_scope_ids(BASE) == frozenset()


def test_load_snapshot_reads_the_three_tables():
    rows = {sp.SNAPSHOT_SPACES_SQL: [(WS, "work", SC, "Lavoro", "active")],
            sp.SNAPSHOT_MEMBERS_SQL: [(WS, "carol", "member", "selected", None)],
            sp.SNAPSHOT_PROJECTS_SQL: [(PA, WS, "acme")],
            sp.SNAPSHOT_PROJECT_MEMBERS_SQL: [(WS, PA, "carol", "member"), (WS, PA, "zed", "x")]}

    class Cur:
        def execute(self, sql, params=None):
            self.rows = rows[sql]

        def fetchall(self):
            return self.rows
    snap = sp.load_snapshot(Cur())
    assert snap["spaces"][WS]["scope_id"] == SC
    assert snap["space_members"][WS]["carol"]["projects"] == {PA: "member"}
    assert snap["projects"] == {PA: {"space_id": WS, "slug": "acme"}}


# ── the actor resolver ────────────────────────────────────────────────────────

TOKENS = {
    "sbmcp_all": {"valid": True, "name": "claude-code-laptop", "user_scope": "all",
                  "allowed_scopes": ["all"], "primary": "alice"},
    "sbmcp_svc": {"valid": True, "name": "internal-services", "user_scope": "all",
                  "allowed_scopes": ["all"], "primary": "alice"},
    "sbmcp_bob": {"valid": True, "name": "app-bob", "user_scope": "bob+family",
                  "allowed_scopes": ["bob", "family"], "writable_scopes": ["bob", "family"],
                  "primary": "alice"},
    "sbmcp_bound": {"valid": True, "name": "bob-work", "user_scope": f"{SC}+{AG}",
                    "space_id": WS, "created_by": "bob", "allowed_scopes": [SC, AG],
                    "writable_scopes": [SC, AG], "primary": "alice"},
}


def R(reg=None, enabled=True):
    reg = world() if reg is None else reg
    return ActorResolver(lambda: reg, AuthConfig(admin_token="adm", rest_token="rest",
                                                 trust_identity_header=True,
                                                 spaces_enabled=enabled),
                         mcp_verifier=lambda t: TOKENS.get(t))


def oidc(mail, **h):
    return {"x-forwarded-email": mail, **h}


def test_no_work_rows_means_an_identical_actor():
    """Golden: without work spaces the actor is exactly what main built."""
    for enabled in (False, True):
        r = R(copy.deepcopy(BASE), enabled)
        a = r.resolve_headers(oidc("bob@x.test", **{"x-brain-space": "personal:bob"}))
        assert a == Actor(user_id="bob", is_admin=False, via="oidc", email="bob@x.test",
                          scopes=["bob", "family"], write_scopes=["bob", "family"])
        assert r.resolve_headers({"authorization": "Bearer sbmcp_all"}) == Actor(
            user_id="alice", via="mcp-token", scopes=["all"], write_scopes=None)


def test_person_in_a_work_space():
    a = R().resolve_headers(oidc("bob@x.test", **{"x-brain-space": WS}))
    assert a.user_id == "bob" and a.data_user == SC and not a.is_admin
    assert a.scopes == [SC, AG] and a.write_scopes == [SC, AG]
    assert not a.allows("bob") and not a.allows("family") and a.allows(SC)
    with pytest.raises(HTTPException):
        a.ensure_scope("bob")
    assert SC2 in a.deny and SC not in a.deny
    assert a.as_dict()["space"]["id"] == WS


def test_flag_off_header_ignored():
    a = R(enabled=False).resolve_headers(oidc("bob@x.test", **{"x-brain-space": WS}))
    assert a.space is None and a.data_user == "bob" and a.scopes == ["bob", "family"]
    assert not a.allows(SC)


@pytest.mark.parametrize("headers", [
    oidc("alice@x.test"),                                   # administrator
    {"authorization": "Bearer sbmcp_all"},                  # legacy 'all' token
    {"x-admin-token": "adm"},                               # admin token
    {"authorization": "Bearer rest"},                       # service token
    {"authorization": "Bearer sbmcp_svc"},                  # service MCP token
    {"authorization": "Bearer sbmcp_bob"},
])
def test_work_scopes_unreachable_from_outside(headers):
    a = R().resolve_headers(headers)
    for s in (SC, AG, SC2, AG2):
        assert not a.allows(s) and not a.can_write(s)
        with pytest.raises(HTTPException):
            a.ensure_scope(s)


def test_admin_cannot_enter_a_space_she_is_not_in():
    with pytest.raises(HTTPException) as e:
        R().resolve_headers(oidc("alice@x.test", **{"x-brain-space": WS}))
    assert e.value.status_code == 404 and e.value.headers["X-Error-Code"] == "space.not_found"
    with pytest.raises(HTTPException):
        R().resolve_headers({"authorization": "Bearer sbmcp_all", "x-brain-space": WS})
    # in her own space she is a member, not an administrator
    a = R().resolve_headers(oidc("alice@x.test", **{"x-brain-space": WS2}))
    assert not a.is_admin and a.scopes == [SC2, AG2]
    with pytest.raises(HTTPException):
        a.ensure_scope("alice")
    with pytest.raises(HTTPException):
        a.ensure_admin()


def test_service_credentials_narrow():
    for h in ({"authorization": "Bearer rest"}, {"authorization": "Bearer sbmcp_svc"}):
        a = R().resolve_headers({**h, "x-brain-space": WS})
        assert a.scopes == [SC, AG] and not a.unrestricted and not a.allows("alice")


def test_bound_token():
    a = R().resolve_headers({"authorization": "Bearer sbmcp_bound"})
    assert a.user_id == "bob" and a.bound_space == WS and a.scopes == [SC, AG]
    assert a.data_user == SC and not a.allows("bob")
    with pytest.raises(HTTPException) as e:
        R().resolve_headers({"authorization": "Bearer sbmcp_bound", "x-brain-space": WS2})
    assert e.value.headers["X-Error-Code"] == "space.token_bound"
    with pytest.raises(HTTPException) as e:
        R(enabled=False).resolve_headers({"authorization": "Bearer sbmcp_bound"})
    assert e.value.headers["X-Error-Code"] == "space.disabled"
    reg = world()
    del reg["space_members"][WS]["bob"]
    with pytest.raises(HTTPException) as e:
        R(reg).resolve_headers({"authorization": "Bearer sbmcp_bound"})
    assert e.value.status_code == 404


def test_second_person_refused():
    with pytest.raises(HTTPException) as e:
        R().resolve_headers(oidc("carol@x.test", **{"x-brain-space": WS2}))
    assert e.value.status_code == 404
