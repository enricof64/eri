# SPDX-License-Identifier: MPL-2.0
"""SPEC §446: shared tool servers reach the members of a group; per-person servers are shared on publishing."""
import pytest

from conftest import bearer

from assist import brain
from assist.agents import catalog
from assist.agents import service as agents
from assist.auth import Principal
from assist.mcp_client import registry, store as mcp_store, templates

A, C = bearer("sbmcp_alice"), bearer("sbmcp_carol")


@pytest.fixture
def fam(fake, monkeypatch, tmp_path):
    fake.users = [
        {"user_id": "alice", "display_name": "Alice", "kind": "human", "is_admin": True, "memberships": ["family"]},
        {"user_id": "carol", "display_name": "Carol", "kind": "human", "memberships": []},
        {"user_id": "family", "display_name": "Family", "kind": "shared"},
        {"user_id": "club", "display_name": "Club", "kind": "human"},
    ]
    fake.add_token("sbmcp_alice", "alice", ["alice", "family"], name="app-alice")
    fake.add_token("sbmcp_carol", "carol", ["carol", "family"], name="app-carol")
    monkeypatch.setenv("MCP_STORE", str(tmp_path / "mcp.sqlite"))
    monkeypatch.setenv("MCP_OWNERS", "alice")
    monkeypatch.setenv("AGENT_CATALOG", "1")
    monkeypatch.setenv("MCP_USER_CONNECTORS", "mealie=http://chef-agent:8000")
    brain.reset_cache()
    brain._REG["users"] = {u["user_id"]: u for u in fake.users}
    brain._REG["exp"] = 1e18
    st = agents.store()
    for t in ("agents", "agent_versions", "agent_prefs"):
        st._rows(f"DELETE FROM {t}")
    return fake


def P(uid, *scopes):
    return Principal(uid, tuple(scopes), "t", "+".join(scopes))


def server(slug, owner="alice", template=None, url=None):
    return mcp_store.insert({"owner": owner, "slug": slug, "name": slug, "kind": "openapi", "enabled": 1,
                             "url": url or f"http://{slug}-agent:8000", "template": template})


def test_owners_for_adds_shared_scopes(fam):
    assert registry.owners_for(P("carol", "carol", "family")) == ["carol", "family"]
    assert registry.owners_for(P("carol", "carol")) == ["carol"]
    assert registry.owners_for(P("alice", "alice", "family")) == ["alice", "family"]


def test_owners_for_ignores_non_shared_and_unknown_scopes(fam):
    assert registry.owners_for(P("carol", "carol", "club", "ghost")) == ["carol"]


def test_per_person_flag_only_on_the_eri_templates(tarot_bundle):
    on = {t["id"] for t in templates.TEMPLATES if t.get("per_person")}
    assert on == {"eri-chef", "eri-finance", "eri-health", "eri-tarot"}
    assert templates.per_person({"slug": "chef", "kind": "openapi"}) is True        # legacy row, no template
    assert templates.per_person({"slug": "unraid", "kind": "mcp", "template": "custom-mcp"}) is False
    assert templates.per_person({"slug": "x", "kind": "mcp"}) is False


def test_studio_requirements_for_a_group_member(fam):
    server("chef", owner="family", template="eri-chef")
    a = {"tools": ["oapi__chef__menu"]}
    need = catalog.needs_for(a, P("carol", "carol", "family"))
    assert need == [{"id": "chef", "kind": "server", "label": "chef", "ok": True, "link": "tool_sources",
                     "connector": "mealie"}]
    assert catalog.needs_for(a, P("carol", "carol"))[0]["ok"] is False


def mk(client, h, tools, **kw):
    return client.post("/v1/agents", json={"name": "Cuoco", "instructions": "Help.", "tools": tools,
                                           "visibility": "everyone", **kw}, headers=h)


def test_publish_lists_then_shares_per_person_servers(fam, client):
    server("chef", template="eri-chef")
    server("unraid", template="custom-mcp", url="http://unraid-mcp:1")
    tools = ["oapi__chef__*", "oapi__unraid__*"]
    r = mk(client, A, tools, share_servers=False).json()["publish"]
    assert r["pending"] == ["chef"] and r["shared"] == [] and r["admin_only"] == ["unraid"] and r["group"] == "family"
    assert mcp_store.by_slug("chef")["owner"] == "alice"
    r = mk(client, A, tools, name="Cuoco2").json()["publish"]   # default: shared automatically
    assert r["shared"] == ["chef"] and r["admin_only"] == ["unraid"]
    assert mcp_store.by_slug("chef")["owner"] == "family"
    assert mcp_store.by_slug("unraid")["owner"] == "alice"


def test_patch_publish_shares(fam, client):
    server("health", template="eri-health")
    a = client.post("/v1/agents", json={"name": "H", "instructions": "x", "tools": ["oapi__health__*"]},
                    headers=A).json()
    r = client.patch(f"/v1/agents/{a['id']}", json={"visibility": "everyone", "share_servers": True}, headers=A)
    assert r.json()["publish"]["shared"] == ["health"]
    assert mcp_store.by_slug("health")["owner"] == "family"


def test_non_per_person_never_shared_even_if_confirmed(fam):
    server("unraid", template="custom-mcp")
    out = catalog.share_servers(None, P("alice", "alice", "family"), ["mcp__unraid__x"], True)
    assert out["admin_only"] == ["unraid"] and out["shared"] == []
    assert mcp_store.by_slug("unraid")["owner"] == "alice"


def test_no_group_keeps_server_with_admin(fam):
    server("chef", template="eri-chef")
    out = catalog.share_servers(None, P("alice", "alice"), ["oapi__chef__m"], True)
    assert out["shared"] == [] and out["admin_only"] == ["chef"]
    assert mcp_store.by_slug("chef")["owner"] == "alice"


def test_non_admin_install_never_shares(fam, client):
    server("chef", owner="carol", template="eri-chef")
    r = client.post("/v1/agents", json={"name": "C", "instructions": "x", "tools": ["oapi__chef__*"],
                                        "visibility": "everyone", "share_servers": True}, headers=C)
    assert r.status_code == 403
    assert mcp_store.by_slug("chef")["owner"] == "carol"
