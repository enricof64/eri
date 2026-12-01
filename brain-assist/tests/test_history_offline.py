# SPDX-License-Identifier: AGPL-3.0-only
"""Offline turns synced from the phone (SPEC §16.9): appended as they are,
flagged `offline`, idempotent, never re-run. Fictional users only."""
import pytest

from conftest import bearer

A, B = bearer("sbmcp_alice"), bearer("sbmcp_bob")


@pytest.fixture
def users(fake):
    fake.add_token("sbmcp_alice", "alice", ["alice"], name="app-alice")
    fake.add_token("sbmcp_bob", "bob", ["bob"], name="app-bob")
    return fake


def offline(cid, *msgs, h=A, client=None):
    return client.post(f"/v1/history/conversations/{cid}/offline-turns", headers=h,
                       json={"messages": list(msgs)})


def m(cid, role, text, ts=1_800_000_000.0):
    return {"client_id": cid, "role": role, "content": text, "created_at": ts, "model": "local"}


def test_offline_turns_append_to_a_new_chat_and_are_flagged(client, users):
    cid = client.post("/v1/history/conversations", headers=A, json={}).json()["id"]
    n = len(users.llm_requests)
    r = offline(cid, m("t1-u", "user", "when is the dentist?"),
                m("t1-a", "assistant", "Tomorrow at 10 (from the cache)."), client=client)
    assert r.status_code == 200, r.text
    assert r.json()["added"] == 2 and r.json()["skipped"] == 0
    assert len(users.llm_requests) == n                   # nothing re-run on the server
    page = client.get(f"/v1/history/conversations/{cid}", headers=A).json()
    msgs = page["messages"]
    assert [x["role"] for x in msgs] == ["user", "assistant"]
    assert all(x["offline"] is True for x in msgs)
    assert msgs[1]["parent_id"] == msgs[0]["id"]
    assert msgs[0]["created_at"] == 1_800_000_000.0
    assert page["conversation"]["current_message_id"] == msgs[1]["id"]


def test_offline_turns_follow_the_active_branch_and_retry_is_idempotent(client, users):
    users.llm_reply("Hi.")
    d = client.post("/v1/assist", json={"text": "hello"}, headers=A).json()
    cid = d["conversation_id"]
    batch = [m("u1", "user", "offline question"), m("a1", "assistant", "offline answer")]
    assert offline(cid, *batch, client=client).json()["added"] == 2
    again = offline(cid, *batch, m("u2", "user", "second"), client=client).json()
    assert again["added"] == 1 and again["skipped"] == 2
    msgs = client.get(f"/v1/history/conversations/{cid}", headers=A).json()["messages"]
    assert [x["content"] for x in msgs] == ["hello", "Hi.", "offline question", "offline answer", "second"]
    assert "offline" not in msgs[0] and msgs[2]["parent_id"] == msgs[1]["id"]
    assert msgs[4]["parent_id"] == msgs[3]["id"]


def test_offline_turns_respect_visibility_and_validation(client, users):
    cid = client.post("/v1/history/conversations", headers=A, json={}).json()["id"]
    assert offline(cid, m("x", "user", "hi"), h=B, client=client).status_code == 404
    assert offline(cid, {"client_id": "x", "role": "system", "content": "no"}, client=client).status_code == 422
    assert client.post(f"/v1/history/conversations/{cid}/offline-turns", headers=A,
                       json={"messages": []}).status_code == 422
