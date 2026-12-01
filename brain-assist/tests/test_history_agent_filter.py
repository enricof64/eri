# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §432: `agent` filter on the chat lists (`meta.agent_id`; `none`/`eri` = the assistant itself).
Fictional users only."""
import pytest

from conftest import bearer

from assist.history import service as svc

A = bearer("sbmcp_alice")


@pytest.fixture
def users(fake):
    fake.add_token("sbmcp_alice", "alice", ["alice"], name="app-alice")
    return fake


def _mk(owner, title, agent=None, **kw):
    meta = {"agent_id": agent} if agent else None
    return svc.store().create_conversation(owner, "app", title=title, title_source="user",
                                           category="chat", meta=meta, **kw)["id"]


def _ids(client, path="/v1/history/conversations", **params):
    r = client.get(path, headers=A, params=params)
    assert r.status_code == 200, r.text
    return {c["id"] for c in r.json()["results"]}


def test_agent_filter_one_many_and_assistant(client, users):
    plain, chef, post = _mk("alice", "plain"), _mk("alice", "c", "ag_chef"), _mk("alice", "p", "ag_posta")
    assert _ids(client) == {plain, chef, post}                       # no param: unchanged
    assert _ids(client, agent="ag_chef") == {chef}
    assert _ids(client, agent=["ag_chef", "ag_posta"]) == {chef, post}
    assert _ids(client, agent="ag_chef,ag_posta") == {chef, post}
    assert _ids(client, agent="none") == {plain}
    assert _ids(client, agent="eri") == {plain}
    assert _ids(client, agent=["none", "ag_chef"]) == {plain, chef}
    assert _ids(client, agent="ag_missing") == set()


def test_agent_filter_combines_with_archive_and_search_and_everywhere(client, users):
    a, b = _mk("alice", "ricetta pasta", "ag_chef"), _mk("alice", "ricetta riso", "ag_chef")
    other = _mk("alice", "ricetta pizza")
    r = client.patch(f"/v1/history/conversations/{b}", headers=A, json={"archived": True})
    assert r.status_code == 200
    assert _ids(client, agent="ag_chef") == {a}
    assert _ids(client, agent="ag_chef", archived="true") == {b}
    assert _ids(client, "/v1/history/spaces/conversations", agent="ag_chef") == {a}
    assert _ids(client, "/v1/history/spaces/conversations", agent="none") == {other}
    # search path: the filter applies to the hits
    assert other not in {h["id"] for h in client.get(
        "/v1/history/conversations", headers=A, params={"q": "ricetta", "agent": "ag_chef"}).json()["results"]}


def test_agent_filter_other_users_never_leak(client, users):
    users.add_token("sbmcp_bob", "bob", ["bob"], name="app-bob")
    _mk("bob", "bob's", "ag_chef")
    mine = _mk("alice", "mine", "ag_chef")
    assert _ids(client, agent="ag_chef") == {mine}


def test_agent_filter_rejects_a_huge_id(client, users):
    r = client.get("/v1/history/conversations", headers=A, params={"agent": "x" * 70})
    assert r.status_code == 422
