# SPDX-License-Identifier: MPL-2.0
"""Seen cursor of a conversation, shared by a person's devices (SPEC §16.10). Fictional users only."""
import time

import pytest

from conftest import bearer

from assist.history import service as svc

A, B = bearer("sbmcp_alice"), bearer("sbmcp_bob")


@pytest.fixture
def users(fake):
    fake.add_token("sbmcp_alice", "alice", ["alice"], name="app-alice")
    fake.add_token("sbmcp_bob", "bob", ["bob"], name="app-bob")
    return fake


def chat(client, fake, h=A):
    fake.llm_reply("Ok.")
    r = client.post("/v1/assist", json={"text": "hello there"}, headers=h)
    assert r.status_code == 200, r.text
    return r.json()["conversation_id"]


def row(client, cid, h=A):
    rows = client.get("/v1/history/conversations", headers=h).json()["results"]
    return next(r for r in rows if r["id"] == cid)


def test_store_cursor_is_monotonic_and_idempotent(users):
    st = svc.store()
    cid = st.create_conversation("alice", "app")["id"]
    assert st.get_seen(cid, "alice") is None
    assert st.mark_seen(cid, "alice", 100.0) == 100.0
    assert st.mark_seen(cid, "alice", 50.0) == 100.0       # never back
    assert st.mark_seen(cid, "alice", 100.0) == 100.0      # idempotent
    assert st.mark_seen(cid, "alice", 150.0) == 150.0
    assert st.get_seen(cid, "bob") is None                  # per person
    assert st.seen_map("alice", [cid, "nope"]) == {cid: 150.0}
    st.delete_conversation(cid)
    assert st.get_seen(cid, "alice") is None                # cascades


def test_route_sets_cursor_and_list_returns_it(client, users):
    cid = chat(client, users)
    assert "seen_at" not in row(client, cid)                # no cursor yet: absent
    ts = time.time() + 5
    r = client.post(f"/v1/history/conversations/{cid}/seen", json={"ts": ts}, headers=A)
    assert r.status_code == 200 and r.json()["seen_at"] == pytest.approx(ts)
    assert row(client, cid)["seen_at"] == pytest.approx(ts)
    one = client.get(f"/v1/history/conversations/{cid}", headers=A).json()["conversation"]
    assert one["seen_at"] == pytest.approx(ts)
    # older ts: unchanged, still 200
    r = client.post(f"/v1/history/conversations/{cid}/seen", json={"ts": ts - 100}, headers=A)
    assert r.status_code == 200 and r.json()["seen_at"] == pytest.approx(ts)
    assert row(client, cid)["seen_at"] == pytest.approx(ts)


def test_future_ts_is_clamped(client, users):
    cid = chat(client, users)
    r = client.post(f"/v1/history/conversations/{cid}/seen", json={"ts": time.time() + 10 ** 6}, headers=A)
    assert r.json()["seen_at"] < time.time() + svc.SEEN_SLACK + 5


def test_ownership_404_and_no_leak(client, users):
    cid = chat(client, users)
    r = client.post(f"/v1/history/conversations/{cid}/seen", json={"ts": 1}, headers=B)
    assert r.status_code == 404
    assert client.post("/v1/history/conversations/nope/seen", json={"ts": 1}, headers=A).status_code == 404
    assert svc.store().get_seen(cid, "bob") is None
    assert client.post(f"/v1/history/conversations/{cid}/seen", json={"ts": -1}, headers=A).status_code == 422
    assert client.post(f"/v1/history/conversations/{cid}/seen", json={"ts": 1}).status_code in (401, 403)


def test_cursor_does_not_touch_conversation(client, users):
    cid = chat(client, users)
    before = row(client, cid)["updated_at"]
    client.post(f"/v1/history/conversations/{cid}/seen", json={"ts": time.time()}, headers=A)
    assert row(client, cid)["updated_at"] == before
