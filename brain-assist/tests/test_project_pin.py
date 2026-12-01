# SPDX-License-Identifier: AGPL-3.0-only
"""A person pins the projects they use often (per user, additive `pinned`)."""
import pytest

from conftest import bearer

A, B = bearer("sbmcp_alice"), bearer("sbmcp_bob")


@pytest.fixture
def users(fake):
    fake.add_token("sbmcp_alice", "alice", ["alice"], name="app-alice")
    fake.add_token("sbmcp_bob", "bob", ["bob"], name="app-bob")
    return fake


def test_pin_is_per_user_and_shows_in_list_and_single(client, users):
    p1 = client.post("/v1/history/projects", json={"name": "One"}, headers=A).json()
    p2 = client.post("/v1/history/projects", json={"name": "Two"}, headers=A).json()
    assert "pinned" not in p1
    r = client.patch(f"/v1/history/projects/{p1['id']}", json={"pinned": True}, headers=A).json()
    assert r["pinned"] is True and r["name"] == "One"
    listed = {p["id"]: p.get("pinned", False) for p in client.get("/v1/history/projects", headers=A).json()["results"]}
    assert listed == {p1["id"]: True, p2["id"]: False}
    assert client.get(f"/v1/history/projects/{p1['id']}", headers=A).json()["pinned"] is True
    # unpin
    assert client.patch(f"/v1/history/projects/{p1['id']}", json={"pinned": False}, headers=A).json().get("pinned", False) is False
    # someone else's project cannot be pinned by another person
    assert client.patch(f"/v1/history/projects/{p1['id']}", json={"pinned": True}, headers=B).status_code == 404
