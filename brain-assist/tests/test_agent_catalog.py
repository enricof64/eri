# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §444: publishing by the administrator, the catalogue, add/remove, services needed per person.

Fictional users: alice (admin), bob and carol (members); `family` is a shared group of alice and bob.
"""
import pytest

from conftest import bearer

from assist.agents import catalog
from assist.agents import service as agents

A, B, C = bearer("sbmcp_alice"), bearer("sbmcp_bob"), bearer("sbmcp_carol")


@pytest.fixture
def fam(fake, monkeypatch, tmp_path):
    fake.users = [
        {"user_id": "alice", "display_name": "Alice", "kind": "human", "is_admin": True, "memberships": []},
        {"user_id": "bob", "display_name": "Bob", "kind": "human", "memberships": []},
        {"user_id": "carol", "display_name": "Carol", "kind": "human", "memberships": []},
    ]
    fake.add_token("sbmcp_alice", "alice", ["alice"], name="app-alice")
    fake.add_token("sbmcp_bob", "bob", ["bob"], name="app-bob")
    fake.add_token("sbmcp_carol", "carol", ["carol"], name="app-carol")
    monkeypatch.setenv("MCP_STORE", str(tmp_path / "mcp.sqlite"))
    monkeypatch.setenv("MCP_OWNERS", "alice")
    monkeypatch.setenv("AGENT_CATALOG", "1")
    from assist import brain
    brain.reset_cache()
    st = agents.store()
    for t in ("agents", "agent_versions", "agent_prefs"):
        st._rows(f"DELETE FROM {t}")
    return fake


def mk(client, h, **kw):
    r = client.post("/v1/agents", json={"name": "Posta", "instructions": "Help.", "tools": ["mail_search*",
                    "oapi__chef__menu*", "ask_user"], **kw}, headers=h)
    return r


def ids(client, h, path="/v1/agents"):
    return {a["name"]: a for a in client.get(path, headers=h).json()["results"]}


def test_default_private_and_only_admin_publishes(client, fam):
    a = mk(client, A).json()
    assert a["visibility"] == "private"
    assert mk(client, B, visibility="everyone").status_code == 403
    r = mk(client, A, name="Pub", visibility="everyone")
    assert r.status_code == 201 and r.json()["published"]["by"] == "alice"
    b = mk(client, B, name="Mine").json()
    assert client.patch(f"/v1/agents/{b['id']}", json={"visibility": "everyone"}, headers=B).status_code == 403


def test_nothing_appears_by_itself_catalogue_add_remove(client, fam):
    pub = mk(client, A, name="Pub", visibility="everyone").json()
    assert "Pub" not in ids(client, B)
    cat = ids(client, B, "/v1/agents/catalog")
    assert "Pub" in cat and cat["Pub"]["origin"] == "published" and cat["Pub"]["added"] is False
    assert "Pub" not in ids(client, A, "/v1/agents/catalog")          # own agent is not offered to its author
    r = client.post(f"/v1/agents/{pub['id']}/add", headers=B)
    assert r.status_code == 200
    assert "Pub" in ids(client, B) and ids(client, B)["Pub"]["origin"] == "published"
    assert "Pub" not in ids(client, C)                                # per person
    assert client.delete(f"/v1/agents/{pub['id']}/add", headers=B).status_code == 200
    assert "Pub" not in ids(client, B)


def test_withdraw_removes_it_for_everyone(client, fam):
    pub = mk(client, A, name="Pub", visibility="everyone").json()
    client.post(f"/v1/agents/{pub['id']}/add", headers=B)
    assert client.patch(f"/v1/agents/{pub['id']}", json={"visibility": "private"}, headers=A).status_code == 200
    assert "Pub" not in ids(client, B) and "Pub" not in ids(client, B, "/v1/agents/catalog")
    assert client.post(f"/v1/agents/{pub['id']}/add", headers=B).status_code == 404


def test_cannot_add_private_or_own(client, fam):
    own = mk(client, A, name="Own").json()
    assert client.post(f"/v1/agents/{own['id']}/add", headers=B).status_code == 404
    pub = mk(client, A, name="Pub", visibility="everyone").json()
    assert client.post(f"/v1/agents/{pub['id']}/add", headers=A).status_code == 422


def test_services_needed_are_checked_on_the_caller_not_the_owner(client, fam, monkeypatch):
    # alice has a chef server; bob has none and no mailbox: both listed as missing for BOB
    monkeypatch.setattr(catalog, "servers_of", lambda p: {"chef"} if p.user_id == "alice" else set())
    monkeypatch.setattr(agents, "known_tools", lambda p: ({"mail_search"} if p.user_id == "carol" else set()) | agents.ALWAYS)
    mk(client, A, name="Pub", visibility="everyone")
    need = {n["id"]: n for n in ids(client, B, "/v1/agents/catalog")["Pub"]["requires"]}
    assert need["mail"]["ok"] is False and need["chef"]["ok"] is False and need["chef"]["link"] == "tool_sources"
    needc = {n["id"]: n for n in ids(client, C, "/v1/agents/catalog")["Pub"]["requires"]}
    assert needc["mail"]["ok"] is True and needc["chef"]["ok"] is False


def test_publish_refuses_personal_data(client, fam):
    r = mk(client, A, name="K", visibility="everyone", knowledge=[{"type": "document", "id": "d1"}])
    assert r.status_code == 422 and r.json()["error"]["code"] == "agents.publish_has_knowledge"
    a = mk(client, A, name="Pub", visibility="everyone").json()
    r = client.patch(f"/v1/agents/{a['id']}", json={"knowledge": [{"type": "document", "id": "d1"}]}, headers=A)
    assert r.status_code == 422


def test_flag_off_is_as_before(client, fam, monkeypatch):
    monkeypatch.delenv("AGENT_CATALOG")
    agents.store().create("alice", {"name": "Pub", "instructions": "x", "visibility": "everyone",
                                    "tools": None, "knowledge": [], "starters": []})
    assert "Pub" in ids(client, B)
    assert client.get("/v1/agents/catalog", headers=B).status_code == 404


def test_used_published_agent_stays_in_roster(client, fam):
    pub = mk(client, A, name="Pub", visibility="everyone").json()
    agents.store().touch("bob", pub["id"])
    assert "Pub" in ids(client, B)


def test_origin_hub_and_local(client, fam):
    a = mk(client, A, name="Loc").json()
    assert ids(client, A)["Loc"]["origin"] == "local"
    agents.store().set_hub(a["id"], "owner/repo/x@abc", "1", "s", None)
    assert ids(client, A)["Loc"]["origin"] == "hub"
