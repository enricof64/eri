# SPDX-License-Identifier: AGPL-3.0-only
"""Connector-level tool selection (SPEC §245): `tool_spec` is compiled into the
flat `tools` allowlist and derived back; `tools` stays the single truth."""
import pytest

from conftest import bearer

from assist.agents import service as agents
from assist.mcp_client import store as mcp_store

A = bearer("sbmcp_alice")


@pytest.fixture
def fam(fake):
    fake.users = [{"user_id": "alice", "display_name": "Alice", "kind": "human", "is_admin": True,
                   "memberships": []}]
    fake.add_token("sbmcp_alice", "alice", ["alice"], name="app-alice")
    agents.store()._rows("DELETE FROM agents")
    return fake


@pytest.fixture
def servers(monkeypatch):
    rows = [{"slug": "cms", "kind": "mcp", "enabled": 1, "name": "A headless CMS", "id": "s1"},
            {"slug": "stats", "kind": "openapi", "enabled": 1, "name": "Web analytics", "id": "s2"}]
    monkeypatch.setattr(mcp_store, "for_owners", lambda owners, space_id="*": rows)
    return rows


def _mk(client, **kw):
    r = client.post("/v1/agents", json={"name": "Reporter", **kw}, headers=A)
    return r


def test_compile_all_some_none(client, fam, servers):
    r = _mk(client, tool_spec={"builtin": ["web_search"],
                               "servers": {"cms": {"mode": "all"},
                                           "stats": {"mode": "some", "tools": ["getReport", "list sites"]}},
                               "device": ["set_timer"]})
    assert r.status_code == 201, r.text
    a = r.json()
    assert a["tools"] == ["mcp__cms__*", "oapi__stats__getReport", "oapi__stats__list_sites",
                          "web_search", "device:set_timer"]
    spec = a["tool_spec"]
    assert spec["servers"]["cms"] == {"kind": "mcp", "mode": "all"}
    assert spec["servers"]["stats"]["mode"] == "some"
    assert spec["builtin"] == ["web_search"] and spec["device"] == ["set_timer"]


def test_none_mode_adds_nothing(client, fam, servers):
    a = _mk(client, tool_spec={"servers": {"cms": {"mode": "none"}}}).json()
    assert a["tools"] == [] and a["tool_spec"]["servers"] == {}


def test_both_fields_is_422(client, fam, servers):
    r = _mk(client, tools=["web_search"], tool_spec={"builtin": ["web_search"]})
    assert r.status_code == 422 and r.json()["error"]["code"] == "agents.tools_conflict"


def test_unknown_connector_and_tool_and_mode(client, fam, servers):
    assert _mk(client, tool_spec={"servers": {"Bad Slug!": {"mode": "all"}}}).status_code == 422
    ghost = _mk(client, tool_spec={"servers": {"ghost": {"mode": "all", "kind": "openapi"}}})
    assert ghost.status_code == 201 and ghost.json()["tools"] == ["oapi__ghost__*"]
    assert _mk(client, tool_spec={"servers": {"cms": {"mode": "most"}}}).status_code == 422
    assert _mk(client, tool_spec={"builtin": ["no_such_tool"]}).status_code == 422
    assert _mk(client, tool_spec={"device": ["rm_rf"]}).status_code == 422
    assert _mk(client, tool_spec="x").status_code == 422


def test_other_entries_survive_a_round_trip(client, fam, servers):
    a = _mk(client, tools=["mcp__gone__*", "web_search", "device:*"]).json()
    spec = a["tool_spec"]
    assert spec["other"] == [] and "gone" in spec["servers"]      # a pattern of a server not connected now
    r = client.patch(f"/v1/agents/{a['id']}", json={"tool_spec": spec}, headers=A)
    assert r.status_code == 200 and r.json()["tools"] == ["mcp__gone__*", "web_search", "device:*"]


def test_patch_with_tool_spec_and_old_tools_still_work(client, fam, servers):
    a = _mk(client, tools=["web_search"]).json()
    r = client.patch(f"/v1/agents/{a['id']}", json={"tool_spec": {"servers": {"cms": {"mode": "all"}}}},
                     headers=A)
    assert r.json()["tools"] == ["mcp__cms__*"]
    r = client.patch(f"/v1/agents/{a['id']}", json={"tools": ["read_url"]}, headers=A)
    assert r.json()["tools"] == ["read_url"]
    assert r.json()["tool_spec"]["builtin"] == ["read_url"]


def test_null_tools_means_every_tool_and_spec_null(client, fam, servers):
    a = _mk(client).json()
    assert a["tools"] is None and a["tool_spec"] is None
    b = _mk(client, tools=[]).json()
    assert b["tools"] == [] and b["tool_spec"] == {"builtin": [], "servers": {}, "device": [], "other": []}


def test_derive_is_the_inverse_of_compile():
    tools = ["mcp__cms__*", "oapi__stats__getReport", "web_search", "device:set_timer", "weird*"]
    spec = agents.derive_tool_spec(tools)
    assert spec["other"] == ["weird*"]
    assert agents.derive_tool_spec(None) is None


def test_allows_follows_the_compiled_allowlist():
    t = agents.AgentTurn("a", "A", tools=["mcp__cms__*", "oapi__stats__getReport"])
    assert t.allows("mcp__cms__publish") and t.allows("oapi__stats__getReport")
    assert not t.allows("oapi__stats__deleteSite") and not t.allows("web_search")


def test_catalogue_unchanged_for_personal_principal(client, fam, servers):
    r = client.get("/v1/agents/tools", headers=A)
    assert r.status_code == 200
    names = {t["name"] for t in r.json()["tools"]}
    assert "web_search" in names and "device:*" in names


def test_remote_site_templates_build_with_a_bearer_token_and_no_secret_leaks():
    from assist.mcp_client import templates
    for tid, url in (("sanity", "https://mcp.sanity.io"), ("cloudflare-api", "https://mcp.cloudflare.com/mcp")):
        tp = templates.get(tid)
        assert tp["group"] == "remote" and tp["offer_to_eri"] is False
        body = templates.build(tp, {"token": "t0k"})
        assert body["url"] == url and body["auth"] == {"header": "Authorization", "value": "Bearer t0k"}
        assert "t0k" not in str(templates.public(tp, "en"))
        with pytest.raises(Exception):
            templates.build(tp, {})                              # the token is required


@pytest.mark.parametrize("name", ["leave_message", "check_availability", "no_such_tool_at_all"])
def test_other_cannot_smuggle_a_channel_only_or_unknown_tool(client, fam, servers, name):
    """V2-M4: `other` was checked with the name regex only: a literal tool name skipped `known_tools`."""
    r = _mk(client, tool_spec={"other": [name]})
    assert r.status_code == 422 and r.json()["error"]["code"] == "agents.tool_unknown", r.text
    # the same names through the other doors were already refused
    assert _mk(client, tool_spec={"builtin": [name]}).status_code == 422
    assert _mk(client, tools=[name]).status_code == 422


def test_other_still_takes_patterns_and_a_known_literal(client, fam, servers):
    r = _mk(client, tool_spec={"other": ["weird*", "web_search"]})
    assert r.status_code == 201, r.text
    assert set(r.json()["tools"]) == {"weird*", "web_search"}

