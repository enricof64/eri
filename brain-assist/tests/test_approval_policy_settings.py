# SPDX-License-Identifier: MPL-2.0
"""The person's approval policy: stored per person, validated server side (the floor and the administrator-only categories hold),
from the person's own client only, audited without content, sent to the runner with a new session, and the rate cap per category."""
import asyncio
import json

import pytest

from conftest import bearer
from assist import approval_policy_settings as S
from assist.auth import Principal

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
    # the floor binds the defaults too: what the system default would let through in Full-auto asks, for a member
    assert v["effective"]["full_auto"]["push_default"] == "ask" and v["effective"]["full_auto"]["host_service"] == "ask"
    assert v["defaults"]["full_auto"]["push_default"] == "allow" and v["effective"]["full_auto"]["dependency"] == "deny"
    assert v["effective"]["semi_auto"]["mcp_write"] == "ask" and v["effective"]["semi_auto"]["net_read"] == "allow"
    assert v["effective"]["semi_auto"]["host_service"] == "ask" and v["effective"]["semi_auto"]["host_exec"] == "ask"   # a member: not on the positive allowlist (SPEC 998.4)
    assert v["effective"]["semi_auto"]["host_own"] == "allow" and v["effective"]["full_auto"]["host_exec"] == "ask"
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
        assert r.status_code == 403 and ("approvals.floor" in r.text or "approvals.admin_only" in r.text)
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


def test_full_auto_is_open_by_default_and_only_an_administrator_closes_it(client, world):
    assert client.get("/v1/app/settings/approvals", headers=B).json()["full_auto_allowed"] is True
    assert S.full_auto_allowed("bob") and S.full_auto_allowed("nobody-yet")
    # a member cannot change it, for himself or for anyone
    for body in ({"full_auto_allowed": False}, {"full_auto_allowed": False, "user": "bob"}, {"full_auto_allowed": True, "user": "alice"}):
        r = client.put("/v1/app/settings/approvals", json=body, headers=B)
        assert r.status_code == 403 and "approvals.admin_only" in r.text, body
    # the administrator closes it for bob, then reopens it
    r = client.put("/v1/app/settings/approvals", json={"full_auto_allowed": False, "user": "bob"}, headers=A)
    assert r.status_code == 200 and r.json()["full_auto_allowed"] is False
    assert not S.full_auto_allowed("bob") and S.full_auto_allowed("alice")
    assert client.get("/v1/app/settings/approvals", headers=B).json()["full_auto_allowed"] is False
    assert client.put("/v1/app/settings/approvals", json={"full_auto_allowed": True, "user": "bob"}, headers=A).json()["full_auto_allowed"] is True
    for bad, code in (({"full_auto_allowed": "no"}, "approvals.full_auto_allowed"), ({"user": "bob"}, "approvals.full_auto_allowed"),
                      ({"full_auto_allowed": False, "user": "../x"}, "approvals.user"), ({"full_auto_allowed": False, "rate": {}}, "approvals.unknown")):
        r = client.put("/v1/app/settings/approvals", json=bad, headers=A)
        assert r.status_code == 422 and code in r.text, bad
    # the audit names the change, content-free
    assert S.view("bob", False)["audit"][-1]["changes"][0] == {"mode": "full_auto", "category": "*", "level": "open"}


def test_opening_full_auto_does_not_open_anything_else(client, world):
    """Full-auto for everyone leaves the floor and the administrator-only server categories where they are."""
    for who in (A, B):
        r = client.put("/v1/app/settings/approvals", json={"overrides": {"semi_auto": {"host_destructive": "allow"}}}, headers=who)
        assert r.status_code == 403 and ("approvals.floor" in r.text or "approvals.admin_only" in r.text)
    r = client.put("/v1/app/settings/approvals", json={"overrides": {"full_auto": {"host_exec": "deny"}}}, headers=B)
    assert r.status_code == 200 and r.json()["effective"]["full_auto"]["dependency"] == "deny"      # still blocked


def test_the_session_is_refused_full_auto_when_it_is_closed_for_the_person(world):
    from assist.code import session_requests as R
    from assist.errors import ApiError
    asyncio.run(S.put("bob", {"full_auto_allowed": False}, True, "web"))
    p = Principal(user_id="bob", scopes=("bob",), token_name="app-bob", declared_scope="bob")
    with pytest.raises(ApiError) as e:
        asyncio.run(R.request_full_auto(p, {"id": "s1", "title": "t"}))
    assert e.value.status_code == 403 and e.value.code == "code.full_auto_not_allowed"


# ── code review 2026-12-22: an unreadable store never means «no restrictions» ──

def test_a_first_time_store_is_the_defaults_and_a_broken_one_is_an_error(client, world):
    assert client.get("/v1/app/settings/approvals", headers=B).status_code == 200            # absent: the first time
    path = world / "policy.json"
    for broken in ("{not json", "[1, 2]", '"x"'):
        path.write_text(broken)
        assert client.get("/v1/app/settings/approvals", headers=B).status_code == 503
        r = client.put("/v1/app/settings/approvals", json={"overrides": {"classic": {"mcp_write": "allow"}}}, headers=B)
        assert r.status_code == 503 and "approvals.unavailable" in r.text
        assert path.read_text() == broken                       # the PUT did not replace what it could not read
        with pytest.raises(Exception) as e:
            S.runner_policy("bob", False)                       # a new session is not started on a guess
        assert getattr(e.value, "status_code", 0) == 503


def test_an_unreadable_store_closes_full_auto_and_keeps_the_default_cap(world):
    (world / "policy.json").write_text("{broken")
    assert S.full_auto_allowed("bob") is False
    assert S.rate_cap("bob", "mcp_write") == S.RATE_DEFAULT[0]


# ── third review round: a stored record is validated whole; invalid is not absent ──

BAD_RECORDS = [None, 5, "x", [], {"overrides": None}, {"overrides": []}, {"overrides": "x"}, {"overrides": {"classic": None}},
               {"overrides": {"classic": []}}, {"overrides": {"yolo": {"mcp_write": "allow"}}}, {"overrides": {"classic": {"nope": "allow"}}},
               {"overrides": {"classic": {"mcp_write": "maybe"}}}, {"rate": []}, {"rate": {"mcp_write": 7}}, {"rate": {"nope": 12}},
               {"full_auto_allowed": "no"}, {"full_auto_allowed": 0}, {"audit": "x"}, {"audit": [1]}, {"surprise": 1}]


@pytest.mark.parametrize("rec", BAD_RECORDS)
def test_an_invalid_record_is_an_error_never_the_defaults(client, world, rec):
    path = world / "policy.json"
    raw = json.dumps({"bob": rec, "alice": {"overrides": {"classic": {"mcp_write": "allow"}}}})
    path.write_text(raw)
    assert client.get("/v1/app/settings/approvals", headers=B).status_code == 503
    r = client.put("/v1/app/settings/approvals", json={"overrides": {"classic": {"mcp_write": "allow"}}}, headers=B)
    assert r.status_code == 503 and path.read_text() == raw                       # nothing replaced
    with pytest.raises(Exception) as e:
        S.runner_policy("bob", False)                                             # no session is started on it
    assert getattr(e.value, "status_code", 0) == 503
    assert S.full_auto_allowed("bob") is False                                    # a closed Full-auto stays closed
    assert S.rate_cap("bob", "mcp_write") == S.RATE_DEFAULT[0]
    r = client.put("/v1/app/settings/approvals", json={"user": "bob", "full_auto_allowed": True}, headers=A)
    assert r.status_code == 503 and path.read_text() == raw                       # the administrator's PUT cannot replace it either
    assert client.get("/v1/app/settings/approvals", headers=A).status_code == 200  # someone else's record is not affected


def test_a_missing_record_is_the_defaults_and_a_role_drop_is_not_an_error(client, world):
    (world / "policy.json").write_text(json.dumps({"alice": {"overrides": {"classic": {"mcp_write": "allow"}}}}))
    assert client.get("/v1/app/settings/approvals", headers=B).status_code == 200            # absent for bob: the first time
    # a stored override the role no longer allows (host_exec lowered by someone who is not an administrator) is dropped, stricter
    (world / "policy.json").write_text(json.dumps({"bob": {"overrides": {"classic": {"host_exec": "allow", "mcp_write": "allow"}}}}))
    assert S.runner_policy("bob", False)["overrides"] == {"classic": {"mcp_write": "allow"}}


def test_the_non_admin_floor_is_in_both_clamps():
    assert S.effective_level("full_auto", "host_unchecked", {}, False) == "ask"
    assert S.effective_level("full_auto", "host_unchecked", {}, True) == "allow"
    assert S.effective_level("semi_auto", "host_unchecked", {"semi_auto": {"host_unchecked": "allow"}}, False) == "ask"


# ── presets (SPEC §998.5) ────────────────────────────────────────────────────
def test_quiet_is_the_default_preset_and_only_an_administrator_notices(client, world):
    a = client.get("/v1/app/settings/approvals", headers=A).json()
    b = client.get("/v1/app/settings/approvals", headers=B).json()
    assert a["preset"] == b["preset"] == "quiet" == a["preset_default"] and set(a["presets"]) == {"quiet", "strict"}
    assert a["effective"]["semi_auto"]["host_file_write"] == "ask" and a["effective"]["semi_auto"]["host_move"] == "ask"     # the owner's call, not a default
    assert a["effective"]["semi_auto"]["host_exec"] == "ask" and a["effective"]["semi_auto"]["host_unchecked"] == "ask"      # the unclassified
    assert a["effective"]["semi_auto"]["push_default"] == "ask" and a["effective"]["semi_auto"]["host_net_write"] == "ask"   # the floor
    assert S.runner_policy("alice", True)["overrides"] == {} == S.runner_policy("bob", False)["overrides"]


def test_strict_asks_like_classic_and_a_choice_over_a_preset_is_kept(client, world):
    r = client.put("/v1/app/settings/approvals", json={"preset": "strict"}, headers=A)
    assert r.status_code == 200 and r.json()["preset"] == "strict"
    e = r.json()["effective"]["semi_auto"]
    assert e["sandbox_risky"] == "ask" and e["push_branch"] == "ask" and e["host_write"] == "ask" and e["host_own"] == "allow"
    assert r.json()["effective"]["full_auto"]["mcp_write"] == "ask" and r.json()["audit"][-1]["changes"][0]["level"] == "preset:strict"
    # a choice that differs from the preset's cell is stored and wins: Strict says «ask», the administrator keeps «allow» for one cell
    r = client.put("/v1/app/settings/approvals", json={"overrides": {"semi_auto": {"push_branch": "allow"}}}, headers=A)
    assert r.json()["overrides"] == {"semi_auto": {"push_branch": "allow"}} and r.json()["effective"]["semi_auto"]["push_branch"] == "allow"
    assert S.runner_policy("alice", True)["overrides"]["semi_auto"]["push_branch"] == "allow"
    assert S.runner_policy("alice", True)["overrides"]["semi_auto"]["host_write"] == "ask"
    # back to quiet: the cell equals the default again, nothing is left over of Strict
    r = client.put("/v1/app/settings/approvals", json={"preset": "quiet"}, headers=A)
    assert r.json()["preset"] == "quiet" and S.runner_policy("alice", True)["overrides"] == {}


def test_a_bad_preset_is_refused_and_a_corrupt_one_is_an_error(client, world):
    assert client.put("/v1/app/settings/approvals", json={"preset": "loud"}, headers=B).status_code == 422
    assert client.put("/v1/app/settings/approvals", json={"preset": 3}, headers=B).status_code == 422
    (world / "policy.json").write_text(json.dumps({"bob": {"preset": "loud"}}))
    assert client.get("/v1/app/settings/approvals", headers=B).status_code == 503
