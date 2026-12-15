# SPDX-License-Identifier: MPL-2.0
# ruff: noqa: F811
"""Sharing ONE work project with a person (chat, ERI Work, web): the shared-folder routes of
`/v1/history/projects/{id}/shares` delegate to eri-brain-api's project members (`brain_project_members`),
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
            MEMBERS[uid] = ("member", "selected", [pid])  # what eri-brain-api does with join=true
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
    # the owner (the reconciled identity: the work scope owns the folder, isOwner comes from eri-brain-api)
    d = _ok(client.get(f"/v1/history/projects/{f1['id']}/shares", headers=personal("alice")))
    assert d["role"] == "owner" and d["owner"]["user_id"] == "alice" and d["members"] == []
    # a whole-space member who cannot manage is not owner
    assert _ok(client.get(f"/v1/history/projects/{f1['id']}/shares", headers=personal("carol")))["role"] == "viewer"
    # share P1 (read-only) with dave
    r = client.post(f"/v1/history/projects/{f1['id']}/shares", headers=personal("alice"),
                    json={"user_id": "dave", "role": "viewer"})
    assert r.status_code == 201, r.text
    assert r.json()["status"] == "invited"
    assert mem == []                                  # pending: nothing written to the project's members
    assert [s["user_id"] for s in world["notify"].sent] == ["dave"]
    # dave sees the invitation, not the project
    inv = _ok(client.get("/v1/history/shared-invitations", headers=personal("dave")))["results"]
    assert [(i["folder_id"], i["role"]) for i in inv] == [(f1["id"], "viewer")]
    assert [f for f in _ok(client.get("/v1/history/spaces/projects", headers=personal("dave")))["results"]
            if f.get("space")] == []
    # the owner sees «invited»
    d = _ok(client.get(f"/v1/history/projects/{f1['id']}/shares", headers=personal("alice")))
    assert [(m["user_id"], m["role"], m["status"]) for m in d["members"]] == [("dave", "viewer", "invited")]
    assert _ok(client.post(f"/v1/history/shared-invitations/{f1['id']}/accept", headers=personal("dave")))["status"] == "active"
    assert mem[0] == ("PUT", P1, "dave", {"role": "guest_readonly", "join": True})
    assert _ok(client.get("/v1/history/shared-invitations", headers=personal("dave")))["results"] == []
    d = _ok(client.get(f"/v1/history/projects/{f1['id']}/shares", headers=personal("alice")))
    assert [(m["user_id"], m["role"], m["status"]) for m in d["members"]] == [("dave", "viewer", "active")]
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
    assert client.get(url, headers=personal("dave")).status_code == 404    # invited, not yet a member (§812.5): sees nothing
    client.post(f"/v1/history/shared-invitations/{f1['id']}/accept", headers=personal("dave"))
    assert client.get(url, headers=personal("dave")).status_code == 403    # joined as a viewer: still no inviting
    assert client.delete(f"/v1/history/projects/{f1['id']}/shares/dave", headers=personal("alice")).status_code == 200
    assert client.get(url, headers=personal("dave")).status_code == 404    # a stranger sees nothing
    assert "dave" in [p["user_id"] for p in _ok(client.get(f"/v1/history/projects/{P1}/share-candidates",
                                                           headers=personal("alice")))["people"]]  # by pr_ id too


def _invite(client, f, who="alice", role="viewer"):
    return client.post(f"/v1/history/projects/{f['id']}/shares", headers=personal(who),
                       json={"user_id": "dave", "role": role})


def _dave_projects(client):
    return [f["id"] for f in _ok(client.get("/v1/history/spaces/projects", headers=personal("dave")))["results"]
            if f.get("space")]


def test_decline_keeps_the_project_hidden_and_can_be_reinvited(client, fake, world, mem):
    f1 = _folder(client)
    assert _invite(client, f1).status_code == 201
    r = client.post(f"/v1/history/shared-invitations/{f1['id']}/decline", headers=personal("dave"))
    assert r.status_code == 200 and r.json()["status"] == "declined"
    assert mem == [] and _dave_projects(client) == []
    assert _ok(client.get("/v1/history/shared-invitations", headers=personal("dave")))["results"] == []
    assert _ok(client.get(f"/v1/history/projects/{f1['id']}/shares", headers=personal("alice")))["members"] == []
    # nothing left to answer
    assert client.post(f"/v1/history/shared-invitations/{f1['id']}/accept", headers=personal("dave")).status_code == 404
    # the owner can ask again, as writer this time
    assert _invite(client, f1, role="writer").status_code == 201
    client.post(f"/v1/history/shared-invitations/{f1['id']}/accept", headers=personal("dave"))
    assert mem[-1] == ("PUT", P1, "dave", {"role": "member", "join": True})
    assert _dave_projects(client) == [f1["id"]]


def test_revoke_works_on_a_pending_invitation(client, fake, world, mem):
    f1 = _folder(client)
    _invite(client, f1)
    assert client.delete(f"/v1/history/projects/{f1['id']}/shares/dave", headers=personal("alice")).status_code == 200
    assert _ok(client.get("/v1/history/shared-invitations", headers=personal("dave")))["results"] == []
    assert client.post(f"/v1/history/shared-invitations/{f1['id']}/accept", headers=personal("dave")).status_code == 404
    assert mem == [] and _dave_projects(client) == []


def test_pending_role_change_and_only_a_manager_revokes(client, fake, world, mem):
    f1 = _folder(client)
    _invite(client, f1)
    r = client.patch(f"/v1/history/projects/{f1['id']}/shares/dave", headers=personal("alice"), json={"role": "writer"})
    assert r.status_code == 200 and r.json()["status"] == "invited"
    assert client.delete(f"/v1/history/projects/{f1['id']}/shares/dave", headers=personal("carol")).status_code == 403
    client.post(f"/v1/history/shared-invitations/{f1['id']}/accept", headers=personal("dave"))
    assert mem[-1][3]["role"] == "member"


def test_a_manager_can_be_anyone_not_just_the_owner(client, fake, world, mem):
    """«whoever can manage the project's members» (eri-brain-api can_manage): no name is special-cased."""
    f1 = _folder(client)
    assert _invite(client, f1, who="carol").status_code == 403          # carol manages nothing here
    assert mem == []


def test_acceptance_two_users_only_the_shared_project_after_accept(client, fake, world, mem):
    f1, f2 = _folder(client), _folder(client, pid=P2, name="Beta")
    c1, c2 = _project_chat(client, f1), _project_chat(client, f2)
    _invite(client, f1)
    # pending: still nothing, 404 on both chats
    assert client.get(f"/v1/history/conversations/{c1['id']}", headers=H("dave")).status_code == 404
    client.post(f"/v1/history/shared-invitations/{f1['id']}/accept", headers=personal("dave"))
    assert _dave_projects(client) == [f1["id"]]
    assert client.get(f"/v1/history/conversations/{c1['id']}", headers=H("dave")).status_code == 200
    assert client.get(f"/v1/history/conversations/{c2['id']}", headers=H("dave")).status_code == 404


# ── project memory through the work scope ───────────────────────────────────

@pytest.fixture
def memories(fake, mem):
    """The space scope holds two projects' memories; alice's PERSONAL scope holds one more."""
    rows = {
        "m1": {"id": "m1", "user_id": "w-7k2m9q4z", "memory": "Acme pays in 30 days", "metadata": {"project": P1}},
        "m2": {"id": "m2", "user_id": "w-7k2m9q4z", "memory": "Beta is late", "metadata": {"project": P2}},
        "m3": {"id": "m3", "user_id": "alice", "memory": "alice's private fact", "metadata": {"project": P1}},
        "m4": {"id": "m4", "user_id": "w-7k2m9q4z", "memory": "no project", "metadata": {}},
    }
    seen = []

    def lst(req):
        seen.append(req.url.params.get("user_id"))
        who = req.url.params.get("user_id")
        return httpx.Response(200, json={"results": [m for m in rows.values() if m["user_id"] == who]})

    def one(req):
        m = rows.get(req.url.path.rsplit("/", 1)[1])
        return httpx.Response(200, json=m) if m else httpx.Response(404, json={"detail": "x"})

    def patch(req):
        rows[req.url.path.rsplit("/", 1)[1]]["memory"] = json.loads(req.content)["memory"]
        return httpx.Response(200, json={"status": "ok"})

    def delete(req):
        rows.pop(req.url.path.rsplit("/", 1)[1], None)
        return httpx.Response(200, json={"status": "ok"})

    fake.routes["GET mem0/v1/memories/"] = lst
    for mid in ("m1", "m2", "m3", "m4"):
        fake.routes[f"GET mem0/v1/memories/{mid}"] = one
        fake.routes[f"PATCH mem0/v1/memories/{mid}"] = patch
        fake.routes[f"DELETE mem0/v1/memories/{mid}"] = delete
    return rows, seen


def test_a_viewer_reads_only_this_projects_memory_never_personal_ones(client, fake, world, mem, memories):
    rows, seen = memories
    f1 = _folder(client)
    _invite(client, f1)
    client.post(f"/v1/history/shared-invitations/{f1['id']}/accept", headers=personal("dave"))
    d = _ok(client.get(f"/v1/history/projects/{f1['id']}/memories", headers=personal("dave")))
    assert [m["id"] for m in d["results"]] == ["m1"] and d["role"] == "viewer"
    assert set(seen) == {"w-7k2m9q4z"}                 # the space scope only: nobody's personal scope was read
    # by Brain project id too; the owner sees the same
    assert [m["id"] for m in _ok(client.get(f"/v1/history/projects/{P1}/memories",
                                            headers=personal("alice")))["results"]] == ["m1"]
    # a viewer cannot change it, and cannot reach a memory of another project or a personal one
    assert client.patch(f"/v1/history/projects/{f1['id']}/memories/m1", headers=personal("dave"),
                        json={"text": "x"}).status_code == 403
    assert client.delete(f"/v1/history/projects/{f1['id']}/memories/m1", headers=personal("dave")).status_code == 403
    assert rows["m1"]["memory"] == "Acme pays in 30 days"


def test_a_writer_edits_but_only_this_project_and_outsiders_get_404(client, fake, world, mem, memories):
    rows, _ = memories
    f1 = _folder(client)
    assert client.get(f"/v1/history/projects/{f1['id']}/memories", headers=personal("dave")).status_code == 404  # no member yet
    _invite(client, f1, role="writer")
    assert client.get(f"/v1/history/projects/{f1['id']}/memories", headers=personal("dave")).status_code == 404  # still pending
    client.post(f"/v1/history/shared-invitations/{f1['id']}/accept", headers=personal("dave"))
    r = client.patch(f"/v1/history/projects/{f1['id']}/memories/m1", headers=personal("dave"), json={"text": "30 days net"})
    assert r.status_code == 200 and rows["m1"]["memory"] == "30 days net"
    for other in ("m2", "m3", "m4"):                    # another project / alice's personal / untagged
        assert client.patch(f"/v1/history/projects/{f1['id']}/memories/{other}", headers=personal("dave"),
                            json={"text": "x"}).status_code == 404
        assert client.delete(f"/v1/history/projects/{f1['id']}/memories/{other}", headers=personal("dave")).status_code == 404
    assert client.delete(f"/v1/history/projects/{f1['id']}/memories/m1", headers=personal("dave")).status_code == 200
    assert "m1" not in rows and {"m2", "m3", "m4"} <= set(rows)


def test_instructions_of_a_managed_project_by_owner_and_writer_not_viewer(client, fake, world, mem):
    f1 = _folder(client)
    url = f"/v1/history/projects/{f1['id']}/instructions"
    assert client.put(url, headers=personal("dave"), json={"instructions": "x"}).status_code == 404   # outsider
    _invite(client, f1)
    client.post(f"/v1/history/shared-invitations/{f1['id']}/accept", headers=personal("dave"))
    assert client.put(url, headers=personal("dave"), json={"instructions": "x"}).status_code == 403   # viewer
    assert _ok(client.put(url, headers=personal("alice"), json={"instructions": " Answer in French "}))["instructions"] == "Answer in French"
    client.patch(f"/v1/history/projects/{f1['id']}/shares/dave", headers=personal("alice"), json={"role": "writer"})
    assert client.put(url, headers=personal("dave"), json={"instructions": "Be brief"}).status_code == 200
    seen = _ok(client.get("/v1/history/spaces/projects", headers=personal("dave")))["results"]
    assert [f["instructions"] for f in seen if f.get("space")] == ["Be brief"]
