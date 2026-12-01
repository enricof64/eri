# SPDX-License-Identifier: AGPL-3.0-only
"""Agent gallery (SPEC §17.6): per-person «hidden» and «recent», duplicate,
who may delete.

Fictional users only: `alice` (admin) and `bob` are members of the shared
account `family`; `carol` is not.
"""
import pytest

from conftest import bearer

from assist.agents import service as agents

A, B, C = bearer("sbmcp_alice"), bearer("sbmcp_bob"), bearer("sbmcp_carol")


@pytest.fixture
def fam(fake):
    fake.users = [
        {"user_id": "alice", "display_name": "Alice", "kind": "human", "is_admin": True,
         "memberships": ["family"]},
        {"user_id": "bob", "display_name": "Bob", "kind": "human", "memberships": ["family"]},
        {"user_id": "carol", "display_name": "Carol", "kind": "human", "memberships": []},
        {"user_id": "family", "display_name": "Family", "kind": "shared", "memberships": []},
    ]
    fake.add_token("sbmcp_alice", "alice", ["alice", "family"], name="app-alice")
    fake.add_token("sbmcp_bob", "bob", ["bob", "family"], name="app-bob")
    fake.add_token("sbmcp_carol", "carol", ["carol", "family"], name="app-carol")
    agents.store()._rows("DELETE FROM agents")
    agents.store()._rows("DELETE FROM agent_prefs")
    return fake


def mk(client, h=A, **kw):
    body = {"name": "Cook", "instructions": "Answer like a chef.", **kw}
    r = client.post("/v1/agents", json=body, headers=h)
    assert r.status_code == 201, r.text
    return r.json()


def listed(client, h):
    r = client.get("/v1/agents", headers=h)
    assert r.status_code == 200, r.text
    return {x["name"]: x for x in r.json()["results"]}


# ── hidden ──────────────────────────────────────────────────────────────────

def test_hidden_is_per_person(client, fam):
    a = mk(client, owner="family", name="Groceries")
    assert listed(client, A)["Groceries"]["hidden"] is False
    r = client.put(f"/v1/agents/{a['id']}/prefs", json={"hidden": True}, headers=B)
    assert r.status_code == 200 and r.json()["hidden"] is True
    assert listed(client, B)["Groceries"]["hidden"] is True
    assert listed(client, A)["Groceries"]["hidden"] is False      # alice is untouched
    r = client.put(f"/v1/agents/{a['id']}/prefs", json={"hidden": False}, headers=B)
    assert r.json()["hidden"] is False


def test_public_agent_can_be_hidden_by_a_non_editor(client, fam):
    a = mk(client, visibility="everyone", name="Translator")
    r = client.put(f"/v1/agents/{a['id']}/prefs", json={"hidden": True}, headers=C)
    assert r.status_code == 200 and r.json()["hidden"] is True and r.json()["editable"] is False
    assert listed(client, A)["Translator"]["hidden"] is False


def test_prefs_of_an_invisible_agent_are_404(client, fam):
    a = mk(client)                                   # alice's private agent
    for h in (B, C):
        assert client.put(f"/v1/agents/{a['id']}/prefs", json={"hidden": True},
                          headers=h).status_code == 404
        assert client.post(f"/v1/agents/{a['id']}/used", headers=h).status_code == 404
        assert client.post(f"/v1/agents/{a['id']}/duplicate", json={}, headers=h).status_code == 404
    assert client.put("/v1/agents/nope/prefs", json={"hidden": True}, headers=A).status_code == 404


def test_prefs_need_auth(client, fam):
    a = mk(client)
    assert client.put(f"/v1/agents/{a['id']}/prefs", json={"hidden": True}).status_code == 401
    assert client.post(f"/v1/agents/{a['id']}/used").status_code == 401
    assert client.post(f"/v1/agents/{a['id']}/duplicate", json={}).status_code == 401


# ── recent ──────────────────────────────────────────────────────────────────

def test_used_marks_recent_per_person(client, fam):
    a = mk(client, owner="family", name="Groceries")
    assert listed(client, A)["Groceries"]["last_used_at"] is None
    r = client.post(f"/v1/agents/{a['id']}/used", headers=A)
    assert r.status_code == 200 and r.json()["last_used_at"]
    assert listed(client, A)["Groceries"]["last_used_at"]
    assert listed(client, B)["Groceries"]["last_used_at"] is None


def test_a_turn_records_use_and_last_conversation(client, fam):
    a = mk(client)
    r = client.post("/v1/history/conversations", json={"agent_id": a["id"]}, headers=A)
    cid = r.json()["id"]
    fam.llm_reply("ciao")
    r = client.post("/v1/assist", json={"text": "hello", "conversation_id": cid}, headers=A)
    assert r.status_code == 200, r.text
    got = listed(client, A)["Cook"]
    assert got["last_used_at"] and got["last_conversation_id"] == cid
    # hiding does not forget the recent use, and vice versa
    client.put(f"/v1/agents/{a['id']}/prefs", json={"hidden": True}, headers=A)
    got = listed(client, A)["Cook"]
    assert got["hidden"] is True and got["last_conversation_id"] == cid


def test_deleting_an_agent_drops_its_prefs(client, fam):
    a = mk(client)
    client.post(f"/v1/agents/{a['id']}/used", headers=A)
    client.delete(f"/v1/agents/{a['id']}", headers=A)
    assert agents.store().prefs("alice") == {}


# ── duplicate ───────────────────────────────────────────────────────────────

def test_duplicate_a_public_agent_gives_a_private_editable_copy(client, fam):
    a = mk(client, visibility="everyone", name="Translator", emoji="🌍", color="#336699",
           starters=["Translate this"], tools=["web_search"])
    r = client.post(f"/v1/agents/{a['id']}/duplicate", json={"name": "Copia di Translator"}, headers=C)
    assert r.status_code == 201, r.text
    d = r.json()
    assert d["id"] != a["id"] and d["owner"] == "carol" and d["editable"] is True
    assert d["visibility"] == "private" and d["name"] == "Copia di Translator"
    assert d["emoji"] == "🌍" and d["starters"] == ["Translate this"] and d["tools"] == ["web_search"]
    assert d["instructions"] == a["instructions"]
    assert "Copia di Translator" not in listed(client, A)          # private to carol


def test_duplicate_drops_tools_the_caller_does_not_have(client, fam, monkeypatch):
    from assist.tools import REGISTRY, ServerTool

    async def h(ctx, args):
        return "ok"
    monkeypatch.setitem(REGISTRY, "zz_owner_tool", ServerTool("zz_owner_tool", "Owner thing.", {
        "type": "object", "properties": {}}, h, owner_only=True))
    monkeypatch.setenv("MAIL_OWNERS", "alice")
    a = mk(client, visibility="everyone", tools=["zz_owner_tool", "web_search"])
    d = client.post(f"/v1/agents/{a['id']}/duplicate", json={}, headers=B).json()
    assert d["tools"] == ["web_search"] and d["unmapped_tools"] == ["zz_owner_tool"]
    assert d["name"] == "Cook"


def test_duplicate_into_a_shared_account_needs_membership(client, fam):
    a = mk(client, visibility="everyone")
    r = client.post(f"/v1/agents/{a['id']}/duplicate", json={"owner": "family"}, headers=B)
    assert r.status_code == 201 and r.json()["owner"] == "family"
    other = mk(client, h=C, visibility="everyone", name="X")
    assert client.post(f"/v1/agents/{other['id']}/duplicate", json={"owner": "alice"},
                       headers=B).status_code == 403


# ── delete ──────────────────────────────────────────────────────────────────

def test_admin_may_delete_public_agents_only(client, fam):
    pub = mk(client, h=C, visibility="everyone", name="Spam")
    priv = mk(client, h=C, name="Diary")
    assert listed(client, A)["Spam"]["deletable"] is True
    assert listed(client, A)["Spam"]["editable"] is False
    assert listed(client, B)["Spam"]["deletable"] is False
    assert client.delete(f"/v1/agents/{pub['id']}", headers=B).status_code == 403
    assert client.patch(f"/v1/agents/{pub['id']}", json={"name": "x"}, headers=A).status_code == 403
    assert client.delete(f"/v1/agents/{pub['id']}", headers=A).status_code == 200
    # carol's private agent stays invisible to the admin
    assert client.delete(f"/v1/agents/{priv['id']}", headers=A).status_code == 404
