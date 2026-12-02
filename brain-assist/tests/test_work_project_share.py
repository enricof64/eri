# SPDX-License-Identifier: AGPL-3.0-only
# ruff: noqa: F811
"""Sharing ONE work project with a person (chat, ERI Work, web): the shared-folder routes of
`/v1/history/projects/{id}/shares` delegate to mem0-api's project members (`brain_project_members`),
the single source of truth of the ERI Work «Membri». The invitee joins the space as a project-scoped
member and sees that project's folder and chats, and nothing else of the space. Fictional people:
alice (owner of the space), dave (the person invited), bob (a whole-space member), carol (P1 only)."""
import json

import httpx
import pytest

from test_spaces_stores import (MEMBERS, P1, P2, WS, H, _folder, _ok, _project_chat,  # noqa: F401
                                world)

pytestmark = pytest.mark.usefixtures("world")


@pytest.fixture
def mem(world, fake, monkeypatch):
    monkeypatch.setenv("SHARED_FOLDERS", "1")
    fake.users = fake.users + []
    calls = []
    roles = {}                                            # pid -> {uid: role}

    def listing(pid):
        def f(req):
            who = req.url.params.get("as_user")
            if who not in MEMBERS or (MEMBERS[who][1] == "selected" and pid not in MEMBERS[who][2]):
                return httpx.Response(404, json={"detail": "project not found"})
            rows = [{"user_id": "alice", "role": "owner", "via": "space", "project_role": None},
                    {"user_id": "bob", "role": "member", "via": "space", "project_role": None}]
            rows += [{"user_id": u, "role": "member", "via": "project", "project_role": r}
                     for u, r in roles.get(pid, {}).items()]
            return httpx.Response(200, json={"project_id": pid, "members": rows,
                                             "can_manage": MEMBERS[who][0] in ("owner", "admin")})
        return f

    def put(pid):
        def f(req):
            who, uid = req.url.params.get("as_user"), req.url.path.rsplit("/", 1)[1]
            if MEMBERS[who][0] != "owner":
                return httpx.Response(403, json={"detail": "no"})
            body = json.loads(req.content)
            calls.append(("PUT", pid, uid, body))
            roles.setdefault(pid, {})[uid] = body["role"]
            MEMBERS[uid] = ("member", "selected", [pid])  # what mem0-api does with join=true
            return httpx.Response(200, json={"status": "set", "joined": True})
        return f

    def delete(pid):
        def f(req):
            uid = req.url.path.rsplit("/", 1)[1]
            calls.append(("DELETE", pid, uid))
            roles.get(pid, {}).pop(uid, None)
            MEMBERS.pop(uid, None)
            return httpx.Response(200, json={"status": "removed", "left_space": True})
        return f

    for pid in (P1, P2):
        base = f"mem0/v1/internal/spaces/{WS}/projects/{pid}/members"
        fake.routes[f"GET {base}"] = listing(pid)
        fake.routes[f"PUT {base}/dave"] = put(pid)
        fake.routes[f"DELETE {base}/dave"] = delete(pid)
    fake.routes["GET mem0/v1/internal/space-scopes"] = lambda req: httpx.Response(200, json={"scopes": [
        {"space_id": WS, "scope_id": "w-7k2m9q4z", "name": "Lavoro"}]})
    saved = dict(MEMBERS)
    yield calls
    MEMBERS.clear()
    MEMBERS.update(saved)


def personal(who):
    return H(who, False)


def test_owner_sees_share_sheet_data_and_dave_gets_only_that_project(client, fake, world, mem):
    f1, f2 = _folder(client), _folder(client, pid=P2, name="Beta")
    c1, c2 = _project_chat(client, f1), _project_chat(client, f2)
    # before: dave sees nothing of the space
    assert [f for f in _ok(client.get("/v1/history/spaces/projects", headers=personal("dave")))["results"]
            if f.get("space")] == []
    # the owner (the reconciled identity: the work scope owns the folder, isOwner comes from mem0-api)
    d = _ok(client.get(f"/v1/history/projects/{f1['id']}/shares", headers=personal("alice")))
    assert d["role"] == "owner" and d["owner"]["user_id"] == "alice" and d["members"] == []
    # a whole-space member who cannot manage is not owner
    assert _ok(client.get(f"/v1/history/projects/{f1['id']}/shares", headers=personal("carol")))["role"] == "viewer"
    # share P1 (read-only) with dave
    r = client.post(f"/v1/history/projects/{f1['id']}/shares", headers=personal("alice"),
                    json={"user_id": "dave", "role": "viewer"})
    assert r.status_code == 201, r.text
    assert mem[0] == ("PUT", P1, "dave", {"role": "guest_readonly", "join": True})
    assert [s["user_id"] for s in world["notify"].sent] == ["dave"]
    d = _ok(client.get(f"/v1/history/projects/{f1['id']}/shares", headers=personal("alice")))
    assert [(m["user_id"], m["role"]) for m in d["members"]] == [("dave", "viewer")]
    # after: dave sees 'Acme' and its chats only
    folders = [f for f in _ok(client.get("/v1/history/spaces/projects", headers=personal("dave")))["results"]
               if f.get("space")]
    assert [f["id"] for f in folders] == [f1["id"]]
    seen = {r["id"] for r in _ok(client.get("/v1/history/spaces/conversations", headers=personal("dave")))["results"]}
    assert c1["id"] in seen and c2["id"] not in seen
    assert client.get(f"/v1/history/conversations/{c1['id']}", headers=H("dave")).status_code == 200
    assert client.get(f"/v1/history/conversations/{c2['id']}", headers=H("dave")).status_code == 404
    # revoke: gone again
    assert client.delete(f"/v1/history/projects/{f1['id']}/shares/dave", headers=personal("alice")).status_code == 200
    assert mem[-1] == ("DELETE", P1, "dave")
    assert [f for f in _ok(client.get("/v1/history/spaces/projects", headers=personal("dave")))["results"]
            if f.get("space")] == []


def test_only_a_manager_shares_and_strangers_see_nothing(client, fake, world, mem):
    f1 = _folder(client)
    r = client.post(f"/v1/history/projects/{f1['id']}/shares", headers=personal("carol"),
                    json={"user_id": "dave", "role": "viewer"})
    assert r.status_code == 403                       # a member of the project cannot share onwards
    assert client.get(f"/v1/history/projects/{f1['id']}/shares", headers=personal("dave")).status_code == 404
    bad = client.post(f"/v1/history/projects/{f1['id']}/shares", headers=personal("alice"),
                      json={"user_id": "alice", "role": "viewer"})
    assert bad.status_code == 422


def test_share_routes_accept_the_brain_project_id(client, fake, world, mem):
    """ERI Work (and the web Work UI) knows projects, not chat folders: `pr_…` resolves to the folder."""
    _folder(client)
    d = _ok(client.get(f"/v1/history/projects/{P1}/shares", headers=personal("alice")))
    assert d["role"] == "owner"
    assert client.get(f"/v1/history/projects/{P1}/shares", headers=personal("dave")).status_code == 404
    assert client.get("/v1/history/projects/pr_01JZZZZZZZZZZZZZZZZZZZZZZZ/shares",
                      headers=personal("alice")).status_code == 404


def test_candidates_of_a_work_project_exclude_owner_and_members(client, fake, world, mem):
    """The invitee picker: registered humans only, no owner, no whole-space member, no one already shared in;
    just `user_id` + `name` per person; only a manager may ask."""
    f1 = _folder(client)
    url = f"/v1/history/projects/{f1['id']}/share-candidates"
    d = _ok(client.get(url, headers=personal("alice")))
    ids = [p["user_id"] for p in d["people"]]
    assert "alice" not in ids and "bob" not in ids and "dave" in ids
    assert all(set(p) == {"user_id", "name"} for p in d["people"])
    assert client.post(f"/v1/history/projects/{f1['id']}/shares", headers=personal("alice"),
                       json={"user_id": "dave", "role": "viewer"}).status_code == 201
    assert "dave" not in [p["user_id"] for p in _ok(client.get(url, headers=personal("alice")))["people"]]
    assert client.get(url, headers=personal("carol")).status_code == 403   # a member cannot invite
    assert client.get(url, headers=personal("dave")).status_code == 403    # shared in as a viewer: still no inviting
    assert client.delete(f"/v1/history/projects/{f1['id']}/shares/dave", headers=personal("alice")).status_code == 200
    assert client.get(url, headers=personal("dave")).status_code == 404    # a stranger sees nothing
    assert "dave" in [p["user_id"] for p in _ok(client.get(f"/v1/history/projects/{P1}/share-candidates",
                                                           headers=personal("alice")))["people"]]  # by pr_ id too
