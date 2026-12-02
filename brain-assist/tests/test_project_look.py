# SPDX-License-Identifier: AGPL-3.0-only
"""A project's icon and colour: set at creation or by an edit, listed back, and cleared with ""."""
import pytest

from conftest import bearer

A = bearer("sbmcp_alice")


@pytest.fixture
def users(fake):
    fake.add_token("sbmcp_alice", "alice", ["alice"], name="app-alice")
    return fake


def _listed(client, pid):
    rows = client.get("/v1/history/projects", headers=A).json()["results"]
    return next(p for p in rows if p["id"] == pid)


def test_create_with_icon_and_colour_roundtrips(client, users):
    p = client.post("/v1/history/projects", json={"name": "Casa", "icon": "🏠", "color": "#7fd6c8"}, headers=A).json()
    assert (p["icon"], p["color"]) == ("🏠", "#7fd6c8")
    got = _listed(client, p["id"])
    assert (got["icon"], got["color"]) == ("🏠", "#7fd6c8")


def test_edit_sets_changes_and_keeps_icon_and_colour(client, users):
    p = client.post("/v1/history/projects", json={"name": "Lavoro"}, headers=A).json()
    assert p["icon"] is None and p["color"] is None
    r = client.patch(f"/v1/history/projects/{p['id']}", json={"icon": "💼", "color": "#8ab4f8"}, headers=A)
    assert r.status_code == 200 and (r.json()["icon"], r.json()["color"]) == ("💼", "#8ab4f8")
    # an edit that does not mention them leaves them alone
    r = client.patch(f"/v1/history/projects/{p['id']}", json={"name": "Lavoro 2"}, headers=A).json()
    assert (r["icon"], r["color"], r["name"]) == ("💼", "#8ab4f8", "Lavoro 2")
    r = client.patch(f"/v1/history/projects/{p['id']}", json={"icon": "🎯"}, headers=A).json()
    assert (r["icon"], r["color"]) == ("🎯", "#8ab4f8")
    got = _listed(client, p["id"])
    assert (got["icon"], got["color"]) == ("🎯", "#8ab4f8")


def test_empty_string_clears_icon_and_colour(client, users):
    p = client.post("/v1/history/projects", json={"name": "X", "icon": "🧪", "color": "#a5d6a7"}, headers=A).json()
    r = client.patch(f"/v1/history/projects/{p['id']}", json={"icon": "", "color": ""}, headers=A)
    assert r.status_code == 200 and r.json()["icon"] is None and r.json()["color"] is None
    got = _listed(client, p["id"])
    assert got["icon"] is None and got["color"] is None


def test_bad_colour_is_refused(client, users):
    p = client.post("/v1/history/projects", json={"name": "Y"}, headers=A).json()
    assert client.patch(f"/v1/history/projects/{p['id']}", json={"color": "red"}, headers=A).status_code == 422
