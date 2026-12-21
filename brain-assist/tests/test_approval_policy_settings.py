# SPDX-License-Identifier: MPL-2.0
"""The person's approval policy: stored per person, validated server side (the floor and the administrator-only categories hold),
from the person's own client only, audited without content, sent to the runner with a new session, and the rate cap per category."""
import asyncio
import json

import pytest

from conftest import bearer
from assist import approval_policy_settings as S

A, B = bearer("sbmcp_alice"), bearer("sbmcp_bob")


@pytest.fixture
def world(fake, tmp_path, monkeypatch):
    fake.users = [{"user_id": "alice", "display_name": "Alice", "kind": "human", "is_admin": True, "memberships": []},
                  {"user_id": "bob", "display_name": "Bob", "kind": "human", "memberships": []}]
    fake.add_token("sbmcp_alice", "alice", ["alice"], name="app-alice")
    fake.add_token("sbmcp_bob", "bob", ["bob"], name="app-bob")
    fake.add_token("sbmcp_lan", "alice", ["alice"], name="lan:alice")
    fake.add_token("sbmcp_cli", "alice", ["alice"], name="eri-cli-alice-mac")
    monkeypatch.setenv("APPROVAL_POLICY_STORE", str(tmp_path / "policy.json"))
    return tmp_path


def test_defaults_come_from_the_system_and_show_the_locks(client, world):
    v = client.get("/v1/app/settings/approvals", headers=B).json()
    assert v["overrides"] == {} and v["admin"] is False
    assert v["effective"] == v["defaults"]
    assert v["effective"]["semi_auto"]["host_service"] == "ask" and v["effective"]["semi_auto"]["host_exec"] == "allow"
    assert "push_default" in v["floor"] and "host_exec" in v["admin_only"] and "net_read" in v["never_ask_in_auto"]


def test_a_person_can_relax_what_is_not_locked_and_tighten_anything(client, world):
    r = client.put("/v1/app/settings/approvals", json={"overrides": {"classic": {"mcp_write": "allow", "host_exec": "ask"},
                                                                     "semi_auto": {"sandbox_risky": "ask"}}}, headers=B)
    assert r.status_code == 200, r.text
    e = r.json()["effective"]
    assert e["classic"]["mcp_write"] == "allow" and e["semi_auto"]["sandbox_risky"] == "ask"
    assert r.json()["audit"][-1]["changes"] and "args" not in json.dumps(r.json()["audit"])
    assert client.get("/v1/app/settings/approvals", headers=A).json()["overrides"] == {}          # another person: untouched


@pytest.mark.parametrize("body,status,code", [
    ({"overrides": {"semi_auto": {"push_default": "allow"}}}, 403, "approvals.floor"),
    ({"overrides": {"classic": {"force_push": "allow"}}}, 403, "approvals.floor"),
    ({"overrides": {"semi_auto": {"host_service": "allow"}}}, 403, "approvals.admin_only"),         # a member and the server's tools
    ({"overrides": {"classic": {"host_exec": "allow"}}}, 403, "approvals.admin_only"),
    ({"overrides": {"semi_auto": {"net_read": "ask"}}}, 422, "approvals.reads_never_ask"),
    ({"overrides": {"yolo": {}}}, 422, "approvals.mode"), ({"overrides": {"classic": {"x": "allow"}}}, 422, "approvals.category"),
    ({"overrides": {"classic": {"mcp_write": "maybe"}}}, 422, "approvals.level"), ({"nope": 1}, 422, "approvals.unknown"),
    ({"rate": {"host_exec": 7}}, 422, "approvals.rate"), ({"rate": {"push_default": 12}}, 403, "approvals.floor"),
])
def test_what_nobody_may_unlock(client, world, body, status, code):
    r = client.put("/v1/app/settings/approvals", json=body, headers=B)
    assert r.status_code == status, r.text
    assert code in r.text


def test_the_floor_holds_for_an_administrator_too(client, world):
    for body in ({"semi_auto": {"push_default": "allow"}}, {"classic": {"host_destructive": "allow"}}, {"classic": {"exfil_unknown": "allow"}}):
        r = client.put("/v1/app/settings/approvals", json={"overrides": body}, headers=A)
        assert r.status_code == 403 and "approvals.floor" in r.text
    ok = client.put("/v1/app/settings/approvals", json={"overrides": {"classic": {"host_exec": "allow"}}}, headers=A)
    assert ok.status_code == 200 and ok.json()["effective"]["classic"]["host_exec"] == "allow" and ok.json()["admin"] is True


def test_an_administrator_who_loses_the_role_loses_the_unlock(client, world, fake):
    client.put("/v1/app/settings/approvals", json={"overrides": {"classic": {"host_exec": "allow"}}}, headers=A)
    fake.users[0]["is_admin"] = False
    assert S.stored("alice", False)["overrides"] == {} and S.stored("alice", True)["overrides"] == {"classic": {"host_exec": "allow"}}


def test_only_the_persons_own_client_may_change_it(client, world):
    body = {"overrides": {"classic": {"mcp_write": "allow"}}}
    assert client.put("/v1/app/settings/approvals", json=body, headers=bearer("sbmcp_lan")).status_code == 403
    assert client.put("/v1/app/settings/approvals", json=body, headers=bearer("sbmcp_cli")).status_code == 403
    assert client.get("/v1/app/settings/approvals", headers=bearer("sbmcp_cli")).status_code == 200


def test_the_runner_gets_the_validated_policy(world):
    asyncio.run(S.put("bob", {"overrides": {"classic": {"mcp_write": "allow"}}, "rate": {"mcp_write": 24}}, False, "app"))
    assert S.runner_policy("bob", False) == {"overrides": {"classic": {"mcp_write": "allow"}}, "admin": False}
    assert S.rate_cap("bob", "mcp_write") == 24 and S.rate_cap("bob", "host_exec") == 6 and S.rate_cap("bob", "push_default") == 6


def test_the_cap_counts_one_category(world, monkeypatch):
    """A loop of one kind of request pauses that kind, not the others (it used to be one global brake)."""
    from assist.approvals_pkg import creation, store as _st
    rows = [{"created": 1000.0 + i, "status": "denied", "decided_at": None, "group_id": None} for i in range(6)]
    calls = []

    def fake_rows(sql, args=()):
        calls.append((sql, args))
        return rows if "payload LIKE" in sql and '"cat": "host_exec"' in args[-1] else []
    monkeypatch.setattr(creation._ap, "_rows", fake_rows)
    assert creation.window_limit("owner=?", ("bob",), 1100.0, "host_exec", 6)["max"] == 6
    assert creation.window_limit("owner=?", ("bob",), 1100.0, "mcp_write", 6) is None
    assert creation.window_limit("owner=?", ("bob",), 1100.0, "host_exec", 12) is None          # the person's own step


def test_the_hard_cap_stays_global(world, monkeypatch):
    from assist.approvals_pkg import creation
    rows = [{"created": 1000.0 + i, "status": "denied", "decided_at": None, "group_id": None} for i in range(20)]
    monkeypatch.setattr(creation._ap, "_rows", lambda sql, args=(): rows)
    assert creation.window_limit("owner=?", ("bob",), 1100.0, "", None, hard_only=True)["max"] == 6      # tripped by the hard count
    assert creation.window_limit("owner=?", ("bob",), 1100.0, "", None, hard_only=True)["retry_after_s"] > 0
    assert creation.window_limit("owner=?", ("bob",), 1100.0, "", None, hard_only=True) is not None
    monkeypatch.setattr(creation._ap, "_rows", lambda sql, args=(): rows[:10])
    assert creation.window_limit("owner=?", ("bob",), 1100.0, "", None, hard_only=True) is None           # 10 < 20: not tripped
