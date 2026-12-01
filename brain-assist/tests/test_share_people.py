# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §447: sharing an agent with chosen people, and the state of each tool server it uses."""
import pytest

from conftest import bearer

from assist import brain
from assist.agents import catalog
from assist.agents import service as agents
from assist.auth import Principal
from assist.mcp_client import store as mcp_store

A, C, D = bearer("sbmcp_alice"), bearer("sbmcp_carol"), bearer("sbmcp_dora")


@pytest.fixture
def fam(fake, monkeypatch, tmp_path):
    fake.users = [
        {"user_id": "alice", "display_name": "Alice", "kind": "human", "is_admin": True, "memberships": ["family"]},
        {"user_id": "carol", "display_name": "Carol", "kind": "human", "memberships": []},   # scoped registry: no memberships
        {"user_id": "dora", "display_name": "Dora", "kind": "human", "memberships": []},
        {"user_id": "gone", "display_name": "Gone", "kind": "human", "active": False},
        {"user_id": "family", "display_name": "Family", "kind": "shared"},
    ]
    fake.group_members = {"family": ["alice", "carol"]}      # the service-only group route is the proof
    fake.add_token("sbmcp_alice", "alice", ["alice", "family"], name="app-alice")
    fake.add_token("sbmcp_carol", "carol", ["carol", "family"], name="app-carol")
    fake.add_token("sbmcp_dora", "dora", ["dora"], name="app-dora")
    monkeypatch.setenv("MCP_STORE", str(tmp_path / "mcp.sqlite"))
    monkeypatch.setenv("MCP_OWNERS", "alice")
    monkeypatch.setenv("AGENT_CATALOG", "1")
    brain.reset_cache()
    brain._REG["users"] = {u["user_id"]: u for u in fake.users}
    brain._REG["exp"] = 1e18
    st = agents.store()
    for t in ("agents", "agent_versions", "agent_prefs"):
        st._rows(f"DELETE FROM {t}")
    return fake


def P(uid, *scopes):
    return Principal(uid, tuple(scopes), "t", "+".join(scopes))


def server(slug, owner="alice", template=None, **kw):
    return mcp_store.insert({"owner": owner, "slug": slug, "name": slug, "kind": "openapi", "enabled": 1,
                             "url": f"http://{slug}-agent:8000", "template": template, **kw})


def mk(client, h, **kw):
    body = {"name": "Shared", "instructions": "Help.", "visibility": "people", "shared_with": ["carol"], **kw}
    return client.post("/v1/agents", json=body, headers=h)


def ids(client, h, path="/v1/agents"):
    return {a["id"] for a in client.get(path, headers=h).json()["results"]}


def test_people_visible_only_to_chosen(fam, client):
    r = mk(client, A)
    assert r.status_code == 201, r.text
    aid = r.json()["id"]
    assert r.json()["visibility"] == "people" and r.json()["shared_with"] == ["carol"]
    assert client.get(f"/v1/agents/{aid}", headers=C).status_code == 200
    assert client.get(f"/v1/agents/{aid}", headers=D).status_code == 404       # not 403
    assert aid in ids(client, C, "/v1/agents/catalog")
    assert aid not in ids(client, D, "/v1/agents/catalog")
    assert client.post(f"/v1/agents/{aid}/add", headers=D).status_code == 404
    assert client.post(f"/v1/agents/{aid}/add", headers=C).status_code == 200
    assert aid in ids(client, C) and aid not in ids(client, D)
    assert "shared_with" not in client.get(f"/v1/agents/{aid}", headers=C).json()


def test_patch_changes_audience_and_withdraw(fam, client):
    aid = mk(client, A).json()["id"]
    client.post(f"/v1/agents/{aid}/add", headers=C)
    client.patch(f"/v1/agents/{aid}", json={"shared_with": ["dora"]}, headers=A)
    assert client.get(f"/v1/agents/{aid}", headers=C).status_code == 404
    assert client.get(f"/v1/agents/{aid}", headers=D).status_code == 200
    client.patch(f"/v1/agents/{aid}", json={"visibility": "private"}, headers=A)
    assert client.get(f"/v1/agents/{aid}", headers=D).status_code == 404
    assert "shared_with" not in (agents.store().get(aid)["meta"])


def test_validation_and_admin_only(fam, client):
    assert mk(client, A, shared_with=[]).status_code == 422
    assert mk(client, A, shared_with=["gone"]).status_code == 422             # inactive
    assert mk(client, A, shared_with=["family"]).status_code == 422           # not a human
    assert mk(client, A, shared_with=["nobody"]).status_code == 422
    assert mk(client, C, shared_with=["dora"]).status_code == 403             # not an admin
    assert mk(client, A, knowledge=[{"id": "x", "source": "paperless"}]).status_code in (422,)


def test_flag_off_refuses_people(fam, client, monkeypatch):
    monkeypatch.setenv("AGENT_CATALOG", "0")
    assert mk(client, A).status_code == 422


def test_old_rows_and_everyone_unchanged(fam, client):
    r = client.post("/v1/agents", json={"name": "Pub", "instructions": "x", "visibility": "everyone"}, headers=A)
    aid = r.json()["id"]
    assert client.get(f"/v1/agents/{aid}", headers=D).status_code == 200
    assert "shared_with" not in r.json()


def test_plan_and_states(fam, client):
    server("chef", template="eri-chef")
    server("media", template="custom-mcp")
    server("unraid", template="custom-mcp")
    server("ops", template="custom-mcp", share_mode="admin_only")
    tools = ["oapi__chef__*", "oapi__media__*", "oapi__unraid__*", "oapi__ops__*"]
    r = client.post("/v1/agents/share-plan", json={"tools": tools, "shared_with": ["carol"]}, headers=A).json()
    st = {s["slug"]: s["state"] for s in r["plan"]["servers"]}
    assert st == {"chef": "per_person", "media": "household_unmarked", "unraid": "admin_only", "ops": "admin_only"}
    assert {p["id"] for p in r["people"]} == {"carol", "dora"}
    assert client.post("/v1/agents/share-plan", json={"tools": tools}, headers=C).status_code == 403
    assert mcp_store.by_slug("chef")["owner"] == "alice"                      # a plan moves nothing


def test_household_needs_explicit_confirmation(fam, client):
    server("media", template="custom-mcp")
    tools = ["oapi__media__*"]
    r = mk(client, A, tools=tools).json()["publish"]
    assert r["household_pending"] == ["media"] and r["shared"] == []
    assert mcp_store.by_slug("media")["owner"] == "alice"
    r = mk(client, A, tools=tools, name="S2", share_household=["media"]).json()["publish"]
    assert r["shared"] == ["media"] and r["group"] == "family"
    s = mcp_store.by_slug("media")
    assert s["owner"] == "family" and s["share_mode"] == "household"


def test_household_marked_follows_share_servers_flag(fam, client):
    server("media", template="custom-mcp", share_mode="household")
    r = mk(client, A, tools=["oapi__media__*"], share_servers=False).json()["publish"]
    assert r["pending"] == ["media"] and mcp_store.by_slug("media")["owner"] == "alice"
    r = mk(client, A, tools=["oapi__media__*"], name="S3").json()["publish"]
    assert r["shared"] == ["media"]


def test_never_shareable_refused_even_if_asked(fam, client):
    server("unraid", template="custom-mcp")
    server("ops", template="custom-mcp", share_mode="admin_only")
    r = mk(client, A, tools=["oapi__unraid__*", "oapi__ops__*"], share_household=["unraid", "ops"]).json()["publish"]
    assert r["shared"] == [] and sorted(r["refused"]) == ["ops", "unraid"] and sorted(r["admin_only"]) == ["ops", "unraid"]
    assert mcp_store.by_slug("unraid")["owner"] == "alice" and mcp_store.by_slug("unraid")["share_mode"] is None
    assert mcp_store.by_slug("ops")["owner"] == "alice"


def test_people_all_members_moves_servers(fam, client):
    server("chef", template="eri-chef")
    r = mk(client, A, tools=["oapi__chef__*"]).json()["publish"]            # carol is in family
    assert r["shared"] == ["chef"] and r["group"] == "family" and r["not_members"] == []
    assert mcp_store.by_slug("chef")["owner"] == "family"


def test_people_not_all_members_keeps_servers(fam, client):
    server("chef", template="eri-chef")
    r = mk(client, A, tools=["oapi__chef__*"], shared_with=["carol", "dora"]).json()["publish"]
    assert r["shared"] == [] and r["held"] == ["chef"] and r["not_members"] == ["dora"] and r["group"] is None
    assert mcp_store.by_slug("chef")["owner"] == "alice"


def test_mcp_patch_share_mode(fam, client):
    s = server("media", template="custom-mcp")
    r = client.patch(f"/v1/mcp/servers/{s['id']}", json={"share_mode": "admin_only"}, headers=A)
    assert r.status_code == 200 and r.json()["share_mode"] == "admin_only"
    assert client.patch(f"/v1/mcp/servers/{s['id']}", json={"share_mode": "household"}, headers=A).status_code == 422
    r = client.patch(f"/v1/mcp/servers/{s['id']}", json={"share_mode": "none"}, headers=A)
    assert r.json()["share_mode"] is None


def test_store_list_viewer_exact(fam):
    st = agents.store()
    a = st.create("alice", {"name": "X", "instructions": "x", "visibility": "people",
                            "meta": {"shared_with": ["carol_x"]}})
    assert st.list([], include_public=True, viewer="carol") == []
    assert [r["id"] for r in st.list([], include_public=True, viewer="carol_x")] == [a["id"]]
    assert st.list([], include_public=True) == []


def test_membership_proof_comes_from_the_group_route_not_the_scoped_registry(fam, client):
    server("chef", template="eri-chef")
    assert fam.users[1]["memberships"] == []                                  # the registry knows nothing of carol
    r = mk(client, A, tools=["oapi__chef__*"]).json()["publish"]
    assert r["shared"] == ["chef"] and r["not_members"] == []


def test_group_route_unavailable_fails_closed(fam, client):
    server("chef", template="eri-chef")
    fam.group_members = None                                                  # 404 / refused
    r = mk(client, A, tools=["oapi__chef__*"]).json()["publish"]
    assert r["shared"] == [] and r["held"] == ["chef"] and r["not_members"] == ["carol"]
    assert mcp_store.by_slug("chef")["owner"] == "alice"


def test_group_route_wins_over_stale_registry(fam, client):
    server("chef", template="eri-chef")
    fam.users[2]["memberships"] = ["family"]                                  # registry says dora is in...
    fam.group_members = {"family": ["alice", "carol"]}                        # ...the authority says no
    r = mk(client, A, tools=["oapi__chef__*"], shared_with=["carol", "dora"]).json()["publish"]
    assert r["shared"] == [] and r["not_members"] == ["dora"]
