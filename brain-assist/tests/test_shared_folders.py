# SPDX-License-Identifier: AGPL-3.0-only
"""Shared chat folders (SPEC §805). Fictional users only: `alice` owns the
folder, `bob` is invited, `carol` is a stranger who is in the same shared
group, `dave` has no shared group at all."""
import pytest

from conftest import bearer

from assist import shared_folders as sf
from assist.history import service as svc

A, B, C, D = (bearer("sbmcp_alice"), bearer("sbmcp_bob"), bearer("sbmcp_carol"), bearer("sbmcp_dave"))


@pytest.fixture
def world(fake, monkeypatch):
    monkeypatch.setenv("SHARED_FOLDERS", "1")
    fake.users = [
        {"user_id": "alice", "display_name": "Alice", "kind": "human", "is_admin": True,
         "memberships": ["family"]},
        {"user_id": "bob", "display_name": "Bob", "kind": "human", "memberships": ["family"]},
        {"user_id": "carol", "display_name": "Carol", "kind": "human", "memberships": ["family"]},
        {"user_id": "dave", "display_name": "Dave", "kind": "human", "memberships": []},
        {"user_id": "family", "display_name": "Family", "kind": "shared"},
    ]
    fake.add_token("sbmcp_alice", "alice", ["alice", "family"], name="app-alice")
    fake.add_token("sbmcp_bob", "bob", ["bob", "family"], name="app-bob")
    fake.add_token("sbmcp_carol", "carol", ["carol", "family"], name="app-carol")
    fake.add_token("sbmcp_dave", "dave", ["dave"], name="app-dave")
    return fake


def folder(client, name="Trips", h=A):
    r = client.post("/v1/history/projects", json={"name": name}, headers=h)
    assert r.status_code == 201, r.text
    return r.json()["id"]


def share(client, pid, who="bob", role="writer", accept=True):
    r = client.post(f"/v1/history/projects/{pid}/shares", json={"user_id": who, "role": role}, headers=A)
    assert r.status_code == 201, r.text
    if accept:
        h = {"bob": B, "carol": C}[who]
        a = client.post(f"/v1/history/shared-invitations/{pid}/accept", headers=h)
        assert a.status_code == 200, a.text
    return r.json()


def chat(client, pid, h=A, title="Plan"):
    r = client.post("/v1/history/conversations", json={"project_id": pid, "title": title}, headers=h)
    assert r.status_code == 201, r.text
    return r.json()["id"]


def say(client, world, cid, text, h):
    world.llm_reply("Noted.")
    return client.post("/v1/assist", json={"text": text, "conversation_id": cid}, headers=h)


def ids(r):
    assert r.status_code == 200, r.text
    return [x["id"] for x in r.json()["results"]]


# ── flag and invitation flow ────────────────────────────────────────────────

def test_flag_off_everything_is_private(client, fake, monkeypatch):
    fake.users = [{"user_id": "alice", "kind": "human", "memberships": ["family"]},
                  {"user_id": "bob", "kind": "human", "memberships": ["family"]},
                  {"user_id": "family", "kind": "shared"}]
    fake.add_token("sbmcp_alice", "alice", ["alice"], name="a")
    pid = folder(client)
    r = client.post(f"/v1/history/projects/{pid}/shares", json={"user_id": "bob"}, headers=A)
    assert r.status_code == 404
    assert client.get("/v1/history/shared-invitations", headers=A).status_code == 404
    assert client.get("/v1/history", headers=A).json()["shared_folders"] is False


def test_invitation_must_be_accepted(client, world):
    pid = folder(client)
    cid = chat(client, pid)
    share(client, pid, accept=False)
    # invited is not a member: nothing visible
    assert client.get(f"/v1/history/conversations/{cid}", headers=B).status_code == 404
    assert client.get("/v1/history/projects", headers=B).json()["results"] == []
    inv = client.get("/v1/history/shared-invitations", headers=B).json()["results"]
    assert [i["folder_id"] for i in inv] == [pid] and inv[0]["invited_by"] == "alice"
    # only the invitee answers
    assert client.post(f"/v1/history/shared-invitations/{pid}/accept", headers=C).status_code == 404
    assert client.post(f"/v1/history/shared-invitations/{pid}/accept", headers=B).status_code == 200
    assert [p["id"] for p in client.get("/v1/history/projects", headers=B).json()["results"]] == [pid]


def test_decline_and_reinvite(client, world):
    pid = folder(client)
    share(client, pid, accept=False)
    assert client.post(f"/v1/history/shared-invitations/{pid}/decline", headers=B).status_code == 200
    assert client.get("/v1/history/projects", headers=B).json()["results"] == []
    share(client, pid)                               # a declined row can be reopened
    assert len(client.get("/v1/history/projects", headers=B).json()["results"]) == 1


def test_no_common_group_is_refused(client, world):
    pid = folder(client)
    r = client.post(f"/v1/history/projects/{pid}/shares", json={"user_id": "dave"}, headers=A)
    assert r.status_code == 422 and r.json()["error"]["code"] == "shared.no_common_scope"
    r = client.post(f"/v1/history/projects/{pid}/shares", json={"user_id": "family"}, headers=A)
    assert r.status_code == 422                       # a shared account is not a person
    r = client.post(f"/v1/history/projects/{pid}/shares", json={"user_id": "alice"}, headers=A)
    assert r.status_code == 422


def test_only_owner_manages(client, world):
    pid = folder(client)
    share(client, pid)
    assert client.post(f"/v1/history/projects/{pid}/shares", json={"user_id": "carol"},
                       headers=B).status_code == 403
    assert client.patch(f"/v1/history/projects/{pid}", json={"name": "x"}, headers=B).status_code == 403
    assert client.delete(f"/v1/history/projects/{pid}", headers=B).status_code == 403
    assert client.post(f"/v1/history/projects/{pid}/shares", json={"user_id": "carol"},
                       headers=C).status_code == 404   # a stranger learns nothing
    assert client.get(f"/v1/history/projects/{pid}/shares", headers=C).status_code == 404


def test_not_shareable_folders(client, world):
    pid = client.post("/v1/history/projects", json={"name": "Docs", "knowledge_folders": []},
                      headers=A).json()["id"]
    svc.store().update_project(pid, {"default_agent_id": "agent-x"})
    r = client.post(f"/v1/history/projects/{pid}/shares", json={"user_id": "bob"}, headers=A)
    assert r.status_code == 409 and r.json()["error"]["code"] == "shared.folder_has_sources"
    wid = folder(client, "Work")
    svc.store().execute("UPDATE projects SET space_id='ws_abc' WHERE id=?", (wid,))
    assert client.post(f"/v1/history/projects/{wid}/shares", json={"user_id": "bob"},
                       headers=A).status_code == 409


def test_member_limit(client, world, monkeypatch):
    monkeypatch.setenv("SHARED_FOLDERS_MAX_MEMBERS", "2")        # owner + one
    pid = folder(client)
    share(client, pid, "bob")
    r = client.post(f"/v1/history/projects/{pid}/shares", json={"user_id": "carol"}, headers=A)
    assert r.status_code == 409 and r.json()["error"]["code"] == "shared.limit"


def test_folders_per_owner_limit(client, world, monkeypatch):
    monkeypatch.setenv("SHARED_FOLDERS_MAX_PER_USER", "1")
    share(client, folder(client, "One"), "bob", accept=False)
    r = client.post(f"/v1/history/projects/{folder(client, 'Two')}/shares",
                    json={"user_id": "bob"}, headers=A)
    assert r.status_code == 409


# ── ACL: owner / writer / viewer / stranger ──────────────────────────────────

def test_acl_matrix(client, world):
    pid = folder(client)
    share(client, pid, "bob", "writer")
    cid = chat(client, pid)
    assert say(client, world, cid, "where to go in May?", A).status_code == 200
    for h, code in ((A, 200), (B, 200), (C, 404), (D, 404)):
        assert client.get(f"/v1/history/conversations/{cid}", headers=h).status_code == code, h
        assert client.get(f"/v1/history/conversations/{cid}/export", headers=h).status_code == code
    assert ids(client.get(f"/v1/history/conversations?project_id={pid}", headers=B)) == [cid]
    assert ids(client.get("/v1/history/conversations?q=May", headers=B)) == [cid]
    assert ids(client.get("/v1/history/conversations?scope=shared", headers=B)) == [cid]
    assert ids(client.get("/v1/history/conversations?scope=mine", headers=B)) == []
    for h in (C, D):
        assert client.get("/v1/history/conversations?q=May", headers=h).json()["results"] == []
        assert client.get("/v1/history/conversations", headers=h).json()["results"] == []
        assert client.get("/v1/history/projects", headers=h).json()["results"] == []
        assert client.get(f"/v1/history/projects/{pid}", headers=h).status_code == 404
        assert client.post("/v1/history/conversations", json={"project_id": pid}, headers=h).status_code in (403, 404)
    r = say(client, world, cid, "hi", C)
    assert r.status_code == 404
    # B's export has no chat of A's
    exp = client.get("/v1/history/export", headers=B).json()
    assert exp["conversations"] == []


def test_viewer_reads_but_cannot_write(client, world):
    pid = folder(client)
    share(client, pid, "bob", "viewer")
    cid = chat(client, pid)
    say(client, world, cid, "first", A)
    assert client.get(f"/v1/history/conversations/{cid}", headers=B).status_code == 200
    r = say(client, world, cid, "second", B)
    assert r.status_code == 403 and r.json()["error"]["code"] == "shared.read_only_role"
    assert client.post("/v1/history/conversations", json={"project_id": pid}, headers=B).status_code == 403
    for path in ("regenerate", "condense", "title", "second-opinion"):
        r = client.post(f"/v1/history/conversations/{cid}/{path}", json={"model": "m"}, headers=B)
        assert r.status_code == 403, (path, r.text)
    assert client.patch(f"/v1/history/conversations/{cid}", json={"title": "x"}, headers=B).status_code == 403
    # a viewer may pin for themselves
    assert client.patch(f"/v1/history/conversations/{cid}", json={"pinned": True}, headers=B).status_code == 200
    assert client.delete(f"/v1/history/conversations/{cid}", headers=B).status_code == 403
    # promoted to writer: now allowed
    client.patch(f"/v1/history/projects/{pid}/shares/bob", json={"role": "writer"}, headers=A)
    assert say(client, world, cid, "third", B).status_code == 200


def test_writer_chat_authorship_and_rules(client, world):
    pid = folder(client)
    share(client, pid, "bob", "writer")
    mine = chat(client, pid, A, "Alice chat")
    his = chat(client, pid, B, "Bob chat")
    conv = svc.store().get_conversation(his)
    assert conv["owner"] == "alice" and conv["author"] == "bob" and conv["visibility"] == "folder"
    say(client, world, his, "my idea", B)
    say(client, world, his, "and mine", A)
    msgs = client.get(f"/v1/history/conversations/{his}", headers=A).json()["messages"]
    users = [m for m in msgs if m["role"] == "user"]
    assert [m["sender"]["id"] for m in users] == ["bob", "alice"]
    assert users[0]["sender"]["name"] == "Bob"
    # a writer deletes only what they authored
    assert client.delete(f"/v1/history/conversations/{mine}", headers=B).status_code == 403
    assert client.delete(f"/v1/history/conversations/{his}", headers=B).status_code == 200
    # the owner can restore (and delete) anything
    assert client.post(f"/v1/history/trash/{his}/restore", headers=A).status_code == 200
    assert client.delete(f"/v1/history/conversations/{mine}", headers=A).status_code == 200


def test_pre_existing_and_moved_chats_stay_private(client, world):
    pid = folder(client)
    old = chat(client, pid, A, "Old")                       # started before sharing
    say(client, world, old, "private thought", A)
    share(client, pid, "bob", "writer")
    assert client.get(f"/v1/history/conversations/{old}", headers=B).status_code == 404
    assert ids(client.get(f"/v1/history/conversations?project_id={pid}", headers=B)) == []
    other = client.post("/v1/history/conversations", json={"title": "x"}, headers=A).json()["id"]
    r = client.patch(f"/v1/history/conversations/{other}", json={"project_id": pid}, headers=A)
    assert r.status_code == 409 and r.json()["error"]["code"] == "shared.move_in_refused"


# ── privacy of the assistant ─────────────────────────────────────────────────

def test_turn_runs_shared_with_closed_tool_list(client, world):
    pid = folder(client)
    share(client, pid, "bob", "writer")
    cid = chat(client, pid)
    for h in (A, B):                                         # the owner's own turns too
        world.llm_requests.clear()
        assert say(client, world, cid, "plan the week", h).status_code == 200
        declared = {t["function"]["name"] for t in (world.llm_requests[0].get("tools") or [])}
        assert declared <= (sf.SHARED_FOLDER_TOOLS | {"load_tools", "use_tool"}), declared


def test_remember_goes_to_shared_scope_and_personal_tools_refused(client, world):
    import json as _json
    pid = folder(client)
    share(client, pid, "bob", "writer")
    cid = chat(client, pid)
    world.routes["POST mem0/v1/memories/"] = lambda req: __import__("httpx").Response(200, json={"id": "m1"})
    world.llm_reply("", tool_calls=[("remember", {"text": "we like the sea"}),
                                    ("home_control", {"entity": "light.x", "service": "turn_on"}),
                                    ("mail_search", {"query": "invoice"})])
    world.llm_reply("done")
    r = client.post("/v1/assist", json={"text": "remember we like the sea", "conversation_id": cid}, headers=B)
    assert r.status_code == 200, r.text
    mem = [c for c in world.calls if c.url.host == "mem0" and c.url.path.startswith("/v1/memories")
           and c.method == "POST"]
    assert mem, world.paths()
    for c in mem:
        assert _json.loads(c.content).get("user_id") == "family"
    assert not [p for p in world.paths() if "homeassistant" in p or "himalaya" in p or "/v1/mail" in p]


def test_agents_and_knowledge_folders_are_refused(client, world):
    pid = folder(client)
    share(client, pid, "bob", "writer")
    r = client.patch(f"/v1/history/projects/{pid}", json={"default_agent_id": "a1"}, headers=A)
    assert r.status_code == 409 and r.json()["error"]["code"] == "shared.folder_has_sources"
    r = client.patch(f"/v1/history/projects/{pid}",
                     json={"knowledge_folders": [{"provider": "nextcloud", "path": "/X"}]}, headers=A)
    assert r.status_code == 409
    cid = chat(client, pid)
    assert client.patch(f"/v1/history/conversations/{cid}", json={"agent_id": "a1"},
                        headers=B).status_code == 409


def test_scope_gone_blocks_the_turn(client, world):
    pid = folder(client)
    share(client, pid, "bob", "writer")
    cid = chat(client, pid)
    world.users[1]["memberships"] = []                       # bob leaves the shared group
    from assist import brain
    brain._REG["exp"] = 0
    r = say(client, world, cid, "hello", B)
    assert r.status_code == 403 and r.json()["error"]["code"] == "shared.scope_gone"


# ── revoke, leave, delete ────────────────────────────────────────────────────

def test_revoke_closes_access_and_copies_authored_chats(client, world):
    pid = folder(client)
    share(client, pid, "bob", "writer")
    his = chat(client, pid, B, "Bob chat")
    say(client, world, his, "bob wrote this", B)
    r = client.delete(f"/v1/history/projects/{pid}/shares/bob", headers=A)
    assert r.status_code == 200 and r.json()["status"] == "revoked" and r.json()["copied_chats"] == 1
    assert client.get(f"/v1/history/conversations/{his}", headers=B).status_code == 404
    assert client.get("/v1/history/projects", headers=B).json()["results"] == []
    # the original stays for the owner, bob keeps a copy in his own account
    assert client.get(f"/v1/history/conversations/{his}", headers=A).status_code == 200
    mine = client.get("/v1/history/conversations?scope=mine", headers=B).json()["results"]
    assert [c["title"] for c in mine] == ["Bob chat"]
    # revoked cannot write
    assert say(client, world, his, "still here?", B).status_code == 404


def test_leave_and_audit(client, world):
    pid = folder(client)
    share(client, pid, "bob", "writer")
    assert client.delete(f"/v1/history/projects/{pid}/shares/bob", headers=B).json()["status"] == "left"
    assert client.delete(f"/v1/history/projects/{pid}/shares/bob", headers=B).status_code == 404
    # a member cannot remove another one
    share(client, pid, "bob", "writer")
    share(client, pid, "carol", "writer")
    assert client.delete(f"/v1/history/projects/{pid}/shares/carol", headers=B).status_code == 403
    actions = [r["action"] for r in svc.store().execute(
        "SELECT action FROM shared_folder_audit WHERE folder_id=? ORDER BY id", (pid,))]
    assert actions[:3] == ["invite", "accept", "leave"]
    assert svc.store().get_project(pid) is not None


def test_revoke_pending_invitation(client, world):
    pid = folder(client)
    share(client, pid, accept=False)
    assert client.delete(f"/v1/history/projects/{pid}/shares/bob", headers=A).status_code == 200
    assert client.post(f"/v1/history/shared-invitations/{pid}/accept", headers=B).status_code == 404


def test_folder_delete_keeps_member_copies(client, world):
    pid = folder(client)
    share(client, pid, "bob", "writer")
    his = chat(client, pid, B, "Kept")
    say(client, world, his, "hello", B)
    assert client.delete(f"/v1/history/projects/{pid}", headers=A).status_code == 200
    assert [c["title"] for c in client.get("/v1/history/conversations?scope=mine",
                                           headers=B).json()["results"]] == ["Kept"]
    assert client.get("/v1/history/projects", headers=B).json()["results"] == []


def test_flag_off_after_sharing_hides_from_member(client, world, monkeypatch):
    pid = folder(client)
    share(client, pid, "bob", "writer")
    cid = chat(client, pid)
    assert client.get(f"/v1/history/conversations/{cid}", headers=B).status_code == 200
    monkeypatch.delenv("SHARED_FOLDERS")
    assert client.get(f"/v1/history/conversations/{cid}", headers=B).status_code == 404
    assert client.get(f"/v1/history/conversations/{cid}", headers=A).status_code == 200


# ── notifications ────────────────────────────────────────────────────────────

def test_notifications_to_the_others_only_and_deduped(client, world, monkeypatch):
    sent = []

    async def fake_notify(user_id, payload, *a, **kw):
        sent.append((user_id, kw.get("source"), kw.get("dedupe_key"), payload))

        class R:
            pass
        return R()
    from assist import notify
    monkeypatch.setattr(notify, "notify", fake_notify)
    pid = folder(client)
    share(client, pid, "bob", "writer")
    assert ("bob", "shared_folder:invite") in [(u, s) for u, s, _, _ in sent]
    assert ("alice", "shared_folder:answer") in [(u, s) for u, s, _, _ in sent]
    cid = chat(client, pid)
    sent.clear()
    say(client, world, cid, "secret plan text", B)
    import asyncio
    asyncio.run(asyncio.sleep(0))
    msgs = [x for x in sent if x[1] == "shared_folder:message"]
    assert all(u == "alice" for u, *_ in msgs)               # never to the author
    assert all("secret plan text" not in str(x[3]) for x in msgs)


def test_deep_link_per_notification_kind():
    from assist import shared_folders as sf
    assert sf.deep_link("shared_folder:invite", "p1") == "brain://projects/invites?folder=p1"
    assert sf.deep_link("shared_folder:answer", "p1") == "brain://projects?folder=p1"
    assert sf.deep_link("shared_folder:message", "p1") == "brain://chat/folder/p1"
    assert "?folder=a%2Fb" in sf.deep_link("shared_folder:invite", "a/b")        # an id never breaks out of the link


def test_invite_goes_to_the_invitations_and_may_fall_back(client, world, monkeypatch):
    sent = []

    async def fake_notify(user_id, payload, *a, **kw):
        sent.append((user_id, kw.get("source"), payload["deep_link"], kw.get("app"), kw.get("fallback")))

        class R:
            pass
        return R()
    from assist import notify
    monkeypatch.setattr(notify, "notify", fake_notify)
    pid = folder(client)
    assert client.post(f"/v1/history/projects/{pid}/shares", headers=A, json={"user_id": "bob", "role": "writer"}).status_code == 201
    inv = [x for x in sent if x[1] == "shared_folder:invite"]
    # the invitee cannot open the folder yet: the link leads to the pending invitation, in ERI Chat, never lost to a fallback=False
    assert inv == [("bob", "shared_folder:invite", f"brain://projects/invites?folder={pid}", "chat", True)]
    sent.clear()
    assert client.post(f"/v1/history/shared-invitations/{pid}/accept", headers=B).status_code == 200
    ans = [x for x in sent if x[1] == "shared_folder:answer"]
    assert ans == [("alice", "shared_folder:answer", f"brain://projects?folder={pid}", "chat", False)]


def test_public_shapes_tell_clients_about_sharing(client, world):
    pid = folder(client)
    plain = client.get(f"/v1/history/projects/{pid}", headers=A).json()
    assert "sharing" not in plain                          # a private folder keeps its shape
    share(client, pid, "bob", "viewer")
    mine = client.get(f"/v1/history/projects/{pid}", headers=A).json()["sharing"]
    theirs = client.get(f"/v1/history/projects/{pid}", headers=B).json()["sharing"]
    assert mine == {"role": "owner", "members": ["bob"]} and theirs["role"] == "viewer"
    cid = chat(client, pid)
    c = client.get(f"/v1/history/conversations/{cid}", headers=B).json()["conversation"]
    assert c["shared_folder"] is True and c["author"] == "alice"


# ── the invitee picker (GET .../share-candidates) ───────────────────────────

def test_candidates_list_only_invitable_people(client, world):
    pid = folder(client)
    r = client.get(f"/v1/history/projects/{pid}/share-candidates", headers=A)
    assert r.status_code == 200, r.text
    people = r.json()["people"]
    # dave has no shared group (the invite would be 422); the group account is not a person; alice is the owner
    assert [p["user_id"] for p in people] == ["bob", "carol"]
    assert people[0] == {"user_id": "bob", "name": "Bob"}
    share(client, pid, "bob", accept=False)                       # invited people drop out too
    people = client.get(f"/v1/history/projects/{pid}/share-candidates", headers=A).json()["people"]
    assert [p["user_id"] for p in people] == ["carol"]


def test_candidates_are_owner_only_and_flag_gated(client, world, monkeypatch):
    pid = folder(client)
    share(client, pid, "bob")
    assert client.get(f"/v1/history/projects/{pid}/share-candidates", headers=B).status_code == 403
    assert client.get(f"/v1/history/projects/{pid}/share-candidates", headers=C).status_code == 404
    assert client.get(f"/v1/history/projects/{pid}/share-candidates").status_code in (401, 403)
    monkeypatch.setenv("SHARED_FOLDERS", "0")
    assert client.get(f"/v1/history/projects/{pid}/share-candidates", headers=A).status_code == 404
