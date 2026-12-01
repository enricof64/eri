# SPDX-License-Identifier: AGPL-3.0-only
"""Conversation history: shared accounts and categories (SPEC §16.5, §16.6).

Fictional users only: `alice` (admin) and `bob` are members of the shared
account `family`; `carol` is not (even though her token lists `family`, the
registry decides).
"""
import time

import pytest

from conftest import bearer

from assist.history import service as svc

A, B, C, F = (bearer("sbmcp_alice"), bearer("sbmcp_bob"), bearer("sbmcp_carol"),
              bearer("sbmcp_family"))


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
    fake.add_token("sbmcp_family", "family", ["family"], name="wa-group")
    return fake


def turn(tc, fake, text, h, reply="Ok.", **body):
    fake.llm_reply(reply)
    r = tc.post("/v1/assist", json={"text": text, **body}, headers=h)
    assert r.status_code == 200, r.text
    return r.json()


def ids(r):
    assert r.status_code == 200, r.text
    return [x["id"] for x in r.json()["results"]]


def family_chat(client, fam):
    return turn(client, fam, "groceries for the weekend: eggs, flour", F)["conversation_id"]


# ── shared accounts ─────────────────────────────────────────────────────────

def test_members_see_the_family_chat_once_with_owner_and_flag(client, fam):
    cid = family_chat(client, fam)
    mine = turn(client, fam, "my own note", A)["conversation_id"]
    for h in (A, B):
        c = client.get(f"/v1/history/conversations/{cid}", headers=h).json()
        assert c["conversation"]["owner"] == "family" and c["conversation"]["shared"] is True
        assert c["messages"][0]["content"].startswith("groceries")
    lst = client.get("/v1/history/conversations", headers=A).json()["results"]
    assert {x["id"]: x["shared"] for x in lst} == {cid: True, mine: False}
    assert ids(client.get("/v1/history/conversations?scope=mine", headers=A)) == [mine]
    assert ids(client.get("/v1/history/conversations?scope=shared", headers=A)) == [cid]
    # the shared account itself sees it as its own
    own = client.get(f"/v1/history/conversations/{cid}", headers=F).json()["conversation"]
    assert own["shared"] is False
    # stored once
    assert svc.store().execute("SELECT COUNT(*) AS n FROM conversations WHERE owner='family'")[0]["n"] == 1


def test_non_member_gets_404_everywhere(client, fam):
    cid = family_chat(client, fam)
    pid = client.post("/v1/history/projects", json={"name": "House", "owner": "family"},
                      headers=A).json()["id"]
    for method, path, body in [
            ("GET", f"/v1/history/conversations/{cid}", None),
            ("PATCH", f"/v1/history/conversations/{cid}", {"pinned": True}),
            ("DELETE", f"/v1/history/conversations/{cid}", None),
            ("GET", f"/v1/history/conversations/{cid}/export", None),
            ("POST", f"/v1/history/conversations/{cid}/promote", {}),
            ("GET", f"/v1/history/projects/{pid}", None)]:
        r = client.request(method, path, json=body, headers=C)
        assert r.status_code == 404, (method, path, r.text)
    fam.llm_reply("no")
    r = client.post("/v1/assist", json={"text": "hi", "conversation_id": cid}, headers=C)
    assert r.status_code == 404
    assert client.get("/v1/history/conversations", headers=C).json()["results"] == []
    assert client.get("/v1/history/conversations?q=groceries", headers=C).json()["results"] == []
    assert client.get("/v1/history/projects", headers=C).json()["results"] == []
    r = client.post("/v1/history/projects", json={"name": "x", "owner": "family"}, headers=C)
    assert r.status_code == 403


def test_member_continues_and_no_end_of_session_memory(client, fam):
    cid = family_chat(client, fam)
    d = turn(client, fam, "add milk too", A, conversation_id=cid)
    assert d["conversation_id"] == cid
    c = client.get(f"/v1/history/conversations/{cid}", headers=B).json()
    assert [m["content"] for m in c["messages"]][-2:] == ["add milk too", "Ok."]
    # audit 2026-10-11 finding 14: a shared conversation feeds no memory at all
    # (neither the member's nor the shared account's)
    eps = svc.store().execute("SELECT user_id FROM memory_episodes WHERE conversation_id=?", (cid,))
    assert eps == []
    # the next turn of alice's session stays in the family conversation
    d2 = turn(client, fam, "and bread", A, session_id=d["session_id"])
    assert d2["conversation_id"] == cid
    assert svc.store().execute("SELECT COUNT(*) AS n FROM memory_episodes WHERE user_id='alice'")[0]["n"] == 0
    # members regenerate and rename too
    fam.llm_reply("Ok, bread.")
    r = client.post(f"/v1/history/conversations/{cid}/regenerate", json={}, headers=B)
    assert r.status_code == 200 and r.json()["text"] == "Ok, bread."
    r = client.patch(f"/v1/history/conversations/{cid}", json={"title": "Shopping"}, headers=B)
    assert r.json()["title"] == "Shopping"
    assert client.get(f"/v1/history/conversations/{cid}", headers=A).json()["conversation"]["title"] == "Shopping"


def test_pin_and_archive_are_per_member(client, fam):
    cid = family_chat(client, fam)
    r = client.patch(f"/v1/history/conversations/{cid}", json={"pinned": True}, headers=A)
    assert r.json()["pinned"] is True
    assert client.get(f"/v1/history/conversations/{cid}", headers=B).json()["conversation"]["pinned"] is False
    assert client.get(f"/v1/history/conversations/{cid}", headers=F).json()["conversation"]["pinned"] is False
    assert ids(client.get("/v1/history/conversations?pinned=true", headers=A)) == [cid]
    assert ids(client.get("/v1/history/conversations?pinned=true", headers=B)) == []
    client.patch(f"/v1/history/conversations/{cid}", json={"archived": True}, headers=B)
    assert ids(client.get("/v1/history/conversations", headers=B)) == []
    assert ids(client.get("/v1/history/conversations?archived=true", headers=B)) == [cid]
    assert ids(client.get("/v1/history/conversations", headers=A)) == [cid]
    # a member's pin also protects the shared conversation from retention
    client.put("/v1/history/settings", json={"retention_days": 1}, headers=F)
    svc.store().execute("UPDATE conversations SET updated_at=? WHERE id=?", (time.time() - 5 * 86400, cid))
    assert svc.purge() == 0
    client.patch(f"/v1/history/conversations/{cid}", json={"pinned": False}, headers=A)
    assert svc.purge() == 1


def test_delete_rules_for_members(client, fam, monkeypatch):
    c1, c2, c3 = family_chat(client, fam), family_chat(client, fam), family_chat(client, fam)
    r = client.delete(f"/v1/history/conversations/{c1}", headers=B)        # member, not admin
    assert r.status_code == 403 and r.json()["error"]["code"] == "history.forbidden"
    assert client.delete(f"/v1/history/conversations/{c1}", headers=A).status_code == 200   # admin
    monkeypatch.setenv("CHAT_HISTORY_SHARED_DELETE", "members")
    assert client.delete(f"/v1/history/conversations/{c2}", headers=B).status_code == 200
    monkeypatch.setenv("CHAT_HISTORY_SHARED_DELETE", "none")
    assert client.delete(f"/v1/history/conversations/{c3}", headers=A).status_code == 403
    assert client.delete(f"/v1/history/conversations/{c3}", headers=F).status_code == 200  # the owner


def test_search_returns_shared_results_with_flag(client, fam):
    cid = family_chat(client, fam)
    mine = turn(client, fam, "flour types for bread", A)["conversation_id"]
    res = client.get("/v1/history/conversations?q=flour", headers=A).json()["results"]
    assert {r["id"]: r["shared"] for r in res} == {cid: True, mine: False}
    assert all("<mark>" in (r["match"]["snippet"] or "") for r in res)
    res = client.get("/v1/history/conversations?q=flour&scope=shared", headers=B).json()["results"]
    assert [r["id"] for r in res] == [cid]


def test_shared_projects_visible_to_members(client, fam):
    pid = client.post("/v1/history/projects", json={"name": "House", "owner": "family",
                                                     "instructions": "Keep it short."},
                      headers=A).json()["id"]
    pr = client.get(f"/v1/history/projects/{pid}", headers=B).json()
    assert pr["owner"] == "family" and pr["shared"] is True
    assert [p["id"] for p in client.get("/v1/history/projects?scope=shared", headers=B)
            .json()["results"]] == [pid]
    # a new chat in a shared project belongs to the shared account
    c = client.post("/v1/history/conversations", json={"project_id": pid}, headers=B).json()
    assert c["owner"] == "family" and c["shared"] is True
    # a personal chat cannot be filed in the shared project
    mine = turn(client, fam, "private", B)["conversation_id"]
    r = client.patch(f"/v1/history/conversations/{mine}", json={"project_id": pid}, headers=B)
    assert r.status_code == 404
    assert client.delete(f"/v1/history/projects/{pid}", headers=B).status_code == 403


# ── categories ──────────────────────────────────────────────────────────────

def test_category_from_channel_and_filter(client, fam):
    chat = turn(client, fam, "a real thread", A)["conversation_id"]               # REST: app -> chat
    quick = turn(client, fam, "timer 5 minutes", A, client="assist")["conversation_id"]
    got = {x["id"]: x["category"] for x in client.get("/v1/history/conversations", headers=A)
           .json()["results"]}
    assert got == {chat: "chat", quick: "assistant"}
    assert ids(client.get("/v1/history/conversations?category=chat", headers=A)) == [chat]
    assert set(ids(client.get("/v1/history/conversations?category=chat,assistant", headers=A))) == {chat, quick}
    assert set(ids(client.get("/v1/history/conversations?category=chat&category=api", headers=A))) == {chat}
    r = client.get("/v1/history/conversations?category=bogus", headers=A)
    assert r.status_code == 422
    counts = client.get("/v1/history/categories", headers=A).json()["counts"]
    assert counts == {"chat": 1, "assistant": 1, "whatsapp": 0, "secretary": 0, "api": 0, "imported": 0,
                      "code": 0}


def test_assistant_requests_share_one_conversation_per_day(client, fam):
    d1 = turn(client, fam, "timer 5 minutes", A, client="assist")
    d2 = turn(client, fam, "weather tomorrow?", A, client="voice")      # another invocation
    assert d1["session_id"] != d2["session_id"]
    assert d1["conversation_id"] == d2["conversation_id"]
    c = client.get(f"/v1/history/conversations/{d1['conversation_id']}", headers=A).json()
    from datetime import datetime
    from zoneinfo import ZoneInfo
    from assist.config import settings
    today = datetime.now(ZoneInfo(settings().timezone))
    assert c["conversation"]["title"] == svc.daily_title("assistant", today, "en")
    assert c["conversation"]["title"].startswith("Assistant — ")
    assert c["conversation"]["daily"] is True and c["conversation"]["message_count"] == 4
    # the second invocation did not get the first as context
    assert {"role": "user", "content": "timer 5 minutes"} not in fam.llm_requests[-1]["messages"]
    # an explicit thread is not grouped
    other = client.post("/v1/history/conversations", json={"title": "Trip"}, headers=A).json()["id"]
    d3 = turn(client, fam, "plan it", A, client="assist", conversation_id=other)
    assert d3["conversation_id"] == other
    # a new day opens a new daily conversation
    svc.store().execute("UPDATE conversations SET meta=? WHERE id=?",
                        ('{"daily": "2000-01-01"}', d1["conversation_id"]))
    d4 = turn(client, fam, "lights off", A, client="assist")
    assert d4["conversation_id"] not in (d1["conversation_id"], other)


def test_promote_moves_a_quick_request_into_a_chat(client, fam):
    d1 = turn(client, fam, "recipe idea with leeks", A, client="assist", reply="Leek soup.")
    d2 = turn(client, fam, "timer 3 minutes", A, client="assist", reply="Done.")
    src = d1["conversation_id"]
    assert d2["conversation_id"] == src
    first_q = client.get(f"/v1/history/conversations/{src}", headers=A).json()["messages"][0]["id"]
    r = client.post(f"/v1/history/conversations/{src}/promote", json={"message_id": first_q},
                    headers=A)
    assert r.status_code == 201, r.text
    new = r.json()
    assert new["conversation"]["category"] == "chat" and new["conversation"]["owner"] == "alice"
    assert [m["content"] for m in new["messages"]] == ["recipe idea with leeks", "Leek soup."]
    assert new["messages"][0]["parent_id"] is None
    left = client.get(f"/v1/history/conversations/{src}", headers=A).json()
    assert [m["content"] for m in left["messages"]] == ["timer 3 minutes", "Done."]
    assert left["messages"][0]["parent_id"] is None and left["conversation"]["message_count"] == 2
    # moved, not copied
    n = svc.store().execute("SELECT COUNT(*) AS n FROM messages WHERE content='Leek soup.'")[0]["n"]
    assert n == 1
    assert ids(client.get("/v1/history/conversations?category=chat", headers=A)) == [new["conversation"]["id"]]
    # the promoted chat continues like any chat
    d3 = turn(client, fam, "for 4 people", A, conversation_id=new["conversation"]["id"])
    assert d3["conversation_id"] == new["conversation"]["id"]
    # only quick requests can be promoted
    r = client.post(f"/v1/history/conversations/{new['conversation']['id']}/promote", json={},
                    headers=A)
    assert r.status_code == 409
