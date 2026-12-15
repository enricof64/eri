# SPDX-License-Identifier: MPL-2.0
"""The 30-day trash (SPEC §74): chats, ERI Note's notes, the tickets' app
routes and the daily purge.

* chats: a delete moves the conversation to the trash — hidden from every list,
  count, search, export, turn and artifact; restore and delete forever by the
  same people who may delete it; «Svuota cestino»; the purge after
  TRASH_RETENTION_DAYS; a turn still running when its chat is trashed is not
  recorded; the history migration 11 is additive on an older database;
* leaks: another person, a work space vs Personal both ways, a member who did
  not write a private chat, a non-member;
* notes: Nextcloud's own trash bin, notes only (never other files of the
  account), lazy expiry, a server without a trash bin;
* tickets: the app routes forward to eri-brain-api as the person; the worker asks
  eri-brain-api to purge and sweeps the files.

Fictional people only (alice, bob, carol, dave).
"""
import asyncio
import sqlite3
import time

import httpx
import pytest

from conftest import bearer
from fake_notes import FakeNotes
from test_spaces_stores import H, WS, _folder, _ids, _ok, _project_chat, _turn, world  # noqa: F401

from assist import docstores, orchestrator, trash
from assist.history import migrations
from assist.history import service as svc
from assist.history.store import SqliteStore

A, B = bearer("sbmcp_alice"), bearer("sbmcp_bob")


@pytest.fixture
def users(fake):
    fake.add_token("sbmcp_alice", "alice", ["alice"], name="app-alice")
    fake.add_token("sbmcp_bob", "bob", ["bob"], name="app-bob")
    return fake


def turn(client, fake, text, h=A, reply="Ok.", **body):
    fake.llm_reply(reply)
    r = client.post("/v1/assist", json={"text": text, **body}, headers=h)
    assert r.status_code == 200, r.text
    return r.json()


def listed(client, h=A, **params):
    r = client.get("/v1/history/conversations", headers=h, params=params)
    assert r.status_code == 200, r.text
    return [c["id"] for c in r.json()["results"]]


def in_trash(client, h=A):
    r = client.get("/v1/history/trash", headers=h)
    assert r.status_code == 200, r.text
    return r.json()


# ── chats ───────────────────────────────────────────────────────────────────

def test_a_deleted_chat_goes_to_the_trash_and_comes_back(client, users):
    cid = turn(client, users, "parola-cestino-unica sul giardino")["conversation_id"]
    keep = turn(client, users, "altra chat", session_id="s2")["conversation_id"]
    pid = client.post("/v1/history/projects", json={"name": "Orto"}, headers=A).json()["id"]
    assert client.patch(f"/v1/history/conversations/{cid}", headers=A,
                        json={"project_id": pid}).status_code == 200

    r = client.delete(f"/v1/history/conversations/{cid}", headers=A)
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["trashed"] is True and d["purge_after"] == pytest.approx(d["deleted_at"] + 30 * 86400)
    # hidden everywhere
    assert listed(client) == [keep]
    assert cid not in listed(client, q="parola-cestino-unica")
    assert client.get(f"/v1/history/conversations/{cid}", headers=A).status_code == 404
    assert client.get(f"/v1/history/conversations/{cid}/export", headers=A).status_code == 404
    assert client.get("/v1/history/categories", headers=A).json()["counts"]["chat"] + \
        client.get("/v1/history/categories", headers=A).json()["counts"]["assistant"] == 1
    exported = client.get("/v1/history/export", headers=A).json()
    assert cid not in [c["conversation"]["id"] if "conversation" in c else c.get("id")
                       for c in exported["conversations"]]
    projects = client.get("/v1/history/projects", headers=A).json()["results"]
    assert [p["conversation_count"] for p in projects if p["id"] == pid] == [0]
    users.llm_reply("no")
    r = client.post("/v1/assist", json={"text": "continuo", "conversation_id": cid}, headers=A)
    assert r.status_code == 404
    assert client.delete(f"/v1/history/conversations/{cid}", headers=A).status_code == 404

    # the trash
    t = in_trash(client)
    assert t["retention_days"] == 30
    assert [(x["id"], x["deleted_by"]) for x in t["results"]] == [(cid, "alice")]
    assert t["results"][0]["purge_after"] > time.time()
    # another person: nothing, and 404 on every id
    assert in_trash(client, B)["results"] == []
    assert client.post(f"/v1/history/trash/{cid}/restore", headers=B).status_code == 404
    assert client.delete(f"/v1/history/trash/{cid}", headers=B).status_code == 404
    assert client.delete("/v1/history/trash", headers=B).json() == {"purged": 0}
    # a live chat is not «in the trash»
    assert client.delete(f"/v1/history/trash/{keep}", headers=A).status_code == 404
    assert client.post(f"/v1/history/trash/{keep}/restore", headers=A).status_code == 404

    # restore: back with its messages, its folder and its search entry
    r = client.post(f"/v1/history/trash/{cid}/restore", headers=A)
    assert r.status_code == 200 and r.json()["id"] == cid and r.json()["project_id"] == pid
    assert sorted(listed(client)) == sorted([cid, keep])
    assert cid in listed(client, q="parola-cestino-unica")
    msgs = client.get(f"/v1/history/conversations/{cid}", headers=A).json()["messages"]
    assert [m["role"] for m in msgs] == ["user", "assistant"]
    assert turn(client, users, "e ora continuo", conversation_id=cid)["conversation_id"] == cid
    assert in_trash(client)["results"] == []


def test_delete_forever_and_empty_the_trash(client, users):
    c1 = turn(client, users, "uno")["conversation_id"]
    c2 = turn(client, users, "due", session_id="s2")["conversation_id"]
    c3 = turn(client, users, "tre", session_id="s3")["conversation_id"]
    for c in (c1, c2, c3):
        assert client.delete(f"/v1/history/conversations/{c}", headers=A).status_code == 200
    assert client.delete(f"/v1/history/trash/{c1}", headers=A).json() == {"purged": c1}
    assert svc.store().conversation_any(c1) is None
    assert svc.store().execute("SELECT count(*) AS n FROM messages WHERE conversation_id=?", (c1,))[0]["n"] == 0
    assert client.post(f"/v1/history/trash/{c1}/restore", headers=A).status_code == 404
    assert client.delete("/v1/history/trash", headers=A).json() == {"purged": 2}
    assert in_trash(client)["results"] == []
    assert all(svc.store().conversation_any(c) is None for c in (c2, c3))


def test_the_daily_purge_deletes_only_what_is_older_than_the_retention(client, users, monkeypatch):
    old = turn(client, users, "vecchia")["conversation_id"]
    new = turn(client, users, "recente", session_id="s2")["conversation_id"]
    live = turn(client, users, "viva", session_id="s3")["conversation_id"]
    now = time.time()
    assert svc.store().trash_conversation(old, "alice", now=now - 31 * 86400)
    assert svc.store().trash_conversation(new, "alice", now=now - 29 * 86400)
    assert trash.purge_chats(now) == 1
    assert svc.store().conversation_any(old) is None
    assert svc.store().trashed_conversation(new) is not None
    assert svc.store().get_conversation(live) is not None
    monkeypatch.setenv("TRASH_RETENTION_DAYS", "7")
    assert trash.retention_days() == 7 and trash.purge_chats(now) == 1
    for bad in ("0", "-1", "x", "100000"):
        monkeypatch.setenv("TRASH_RETENTION_DAYS", bad)
        assert trash.retention_days() == 30


def test_trash_drops_the_pending_memory_episode_and_the_bound_session(client, users, monkeypatch):
    monkeypatch.setenv("MEMORY_END_SESSION", "on")
    d = turn(client, users, "mi piace il basilico")
    cid = d["conversation_id"]
    svc.store().execute("INSERT INTO memory_episodes (id, conversation_id, session_id, user_id, token_name, "
                        "channel, from_seq, status, created, last) VALUES "
                        "('e1', ?, 's', 'alice', 'app-alice', 'app', 1, 'open', 1, 1)", (cid,))
    assert client.delete(f"/v1/history/conversations/{cid}", headers=A).status_code == 200
    assert svc.store().execute("SELECT * FROM memory_episodes WHERE conversation_id=?", (cid,)) == []
    assert all(getattr(s, "conversation_id", None) != cid for s in orchestrator.SESSIONS.values())
    # the next turn of that session starts a new chat, never the trashed one
    d2 = turn(client, users, "e il rosmarino?", session_id=d["session_id"])
    assert d2["conversation_id"] != cid
    assert svc.store().trashed_conversation(cid)["message_count"] == 2


def test_a_turn_running_while_its_chat_is_trashed_is_not_recorded(client, users):
    cid = turn(client, users, "prima domanda")["conversation_id"]
    b = svc.Binding(cid, "alice", "app")
    assert svc.store().trash_conversation(cid, "alice")

    class Sess:
        id, device_tools, conversation_id, conversation_new = "s-x", {}, cid, False
    assert svc.record_turn(b, Sess(), "domanda", "risposta", []) is None
    row = svc.store().trashed_conversation(cid)
    assert row is not None and row["message_count"] == 2


def test_deleting_a_folder_with_its_chats_trashes_them(client, users):
    pid = client.post("/v1/history/projects", json={"name": "Viaggi"}, headers=A).json()["id"]
    r = client.post("/v1/history/conversations", headers=A, json={"title": "Lisbona", "project_id": pid})
    cid = r.json()["id"]
    r = client.delete(f"/v1/history/projects/{pid}", headers=A, params={"delete_conversations": "true"})
    assert r.json()["conversations_trashed"] == 1
    assert [x["id"] for x in in_trash(client)["results"]] == [cid]
    assert client.post(f"/v1/history/trash/{cid}/restore", headers=A).json()["project_id"] is None


def test_history_migration_11_is_additive(tmp_path):
    """A copy of an older history database: the rows stay live, the previous
    image's statements still work on the migrated schema."""
    path = str(tmp_path / "h.sqlite")
    c = sqlite3.connect(path)
    migrations.migrate(c, migrations.MIGRATIONS[:10])
    c.execute("INSERT INTO conversations (id, owner, title, channel, created_at, updated_at) "
              "VALUES ('c1','alice','T','app',1,1)")
    c.commit()
    c.close()
    SqliteStore._migrated.pop(path, None)
    st = SqliteStore(path)
    assert st.migrate() == [v for v, _, _ in migrations.MIGRATIONS if v >= 11] and st.migrate() == []
    row = st.get_conversation("c1")
    assert row["deleted_at"] is None and row["deleted_by"] is None
    assert [r["id"] for r in st.list_conversations("alice")] == ["c1"]
    st.execute("INSERT INTO conversations (id, owner, project_id, title, title_source, channel, "
               "channel_key, read_only, model, meta, created_at, updated_at, category) "
               "VALUES ('c2','alice',NULL,'x','none','app',NULL,0,NULL,'{}',2,2,'chat')")
    assert len(st.list_conversations("alice")) == 2
    idx = {r["name"] for r in st.execute("SELECT name FROM sqlite_master WHERE type='index'")}
    assert "ix_conversations_trash" in idx


# ── chats in a work space (leaks both ways) ──────────────────────────────────

def test_work_chat_trash_respects_the_space(client, fake, world):  # noqa: F811 (the fixture)
    folder = _folder(client)
    shared = _project_chat(client, folder)                       # alice's, shared with the project
    private = _project_chat(client, folder, who="bob", visibility="private")
    pcid = _ok(_turn(client, fake, H("alice", False), "personale"))["conversation_id"]
    # a member cannot delete alice's chat; bob trashes his private one
    assert client.delete(f"/v1/history/conversations/{shared['id']}", headers=H("bob")).status_code == 403
    assert _ok(client.delete(f"/v1/history/conversations/{private['id']}", headers=H("bob")))["trashed"]
    assert _ok(client.delete(f"/v1/history/conversations/{shared['id']}", headers=H("alice")))["trashed"]
    assert _ok(client.delete(f"/v1/history/conversations/{pcid}", headers=H("alice", False)))["trashed"]

    def trash_ids(h):
        return [x["id"] for x in _ok(client.get("/v1/history/trash", headers=h))["results"]]
    # alice in the space: her shared chat, not bob's private one, not her personal one
    assert trash_ids(H("alice")) == [shared["id"]]
    # alice in Personal: only the personal chat
    assert trash_ids(H("alice", False)) == [pcid]
    # bob: only his private chat (alice's shared one he could not delete)
    assert trash_ids(H("bob")) == [private["id"]]
    assert client.post(f"/v1/history/trash/{shared['id']}/restore", headers=H("bob")).status_code == 404
    # across the boundary: nothing, either way
    assert client.post(f"/v1/history/trash/{pcid}/restore", headers=H("alice")).status_code == 404
    assert client.post(f"/v1/history/trash/{shared['id']}/restore",
                       headers=H("alice", False)).status_code == 404
    assert client.delete(f"/v1/history/trash/{private['id']}", headers=H("alice")).status_code == 404
    # a non-member: refused by the space itself
    assert client.get("/v1/history/trash", headers=H("dave")).status_code == 404
    # «Svuota cestino» in the space touches only what the caller may delete there
    assert _ok(client.delete("/v1/history/trash", headers=H("alice"))) == {"purged": 1}
    assert svc.store().trashed_conversation(private["id"]) is not None
    assert svc.store().trashed_conversation(pcid) is not None
    # bob restores his own
    assert _ok(client.post(f"/v1/history/trash/{private['id']}/restore", headers=H("bob")))["id"] == private["id"]
    assert private["id"] in _ids(client.get("/v1/history/conversations", headers=H("bob")))


# ── notes: Nextcloud's own trash bin ────────────────────────────────────────

@pytest.fixture
def nc(fake, monkeypatch):
    fake.add_token("sbmcp_alice", "alice", ["alice"], name="app-alice")
    fake.add_token("sbmcp_bob", "bob", ["bob"], name="app-bob")
    docstores.reset_cache()
    fake.routes["GET mem0/v1/internal/connections/nextcloud"] = lambda r: httpx.Response(
        200, json={"service": "nextcloud", "scope": "per_user", "users": {
            "alice": {"url": "http://nc", "user": "alice-nc", "password": "pw"}}})
    clock = {"t": int(time.time())}
    notes = FakeNotes(clock=lambda: clock["t"])
    from notes_mem0 import Mem0Notes
    from assist import notes_backend
    notes_backend.reset_cache()
    mem0 = Mem0Notes(clock=lambda: clock["t"])
    orig = fake.handler

    def handler(req):
        if mem0.owns(req):
            return mem0.handle(req)
        return notes.httpx_handler(req) if req.url.host == "nc" else orig(req)
    from assist import http
    http.reset(httpx.MockTransport(handler))
    yield notes, clock
    docstores.reset_cache()


def test_deleted_notes_are_in_nextclouds_trash_and_come_back(client, nc):
    notes, clock = nc
    n1 = notes.add("Lista spesa", "pane", "Casa")
    n2 = notes.add("Idee", "x")
    other = notes.trash_file("Documents/fattura.pdf")                 # not a note: never shown
    att = notes.trash_file("Notes/.attachments.7/foto.png")          # a note's image: never shown
    assert client.delete(f"/v1/notes/{n1['id']}", headers=A).status_code == 204
    clock["t"] += 10
    assert client.delete(f"/v1/notes/{n2['id']}", headers=A).status_code == 204
    t = client.get("/v1/notes/trash", headers=A).json()
    assert t["available"] is True and t["retention_days"] == 30
    assert [(x["title"], x["category"]) for x in t["items"]] == [("Idee", ""), ("Lista spesa", "Casa")]
    assert t["items"][0]["purge_after"] == t["items"][0]["deleted_at"] + 30 * 86400
    item = t["items"][1]["id"]
    r = client.post(f"/v1/notes/trash/{item}/restore", headers=A)
    assert r.status_code == 200 and r.json()["title"] == "Lista spesa"
    assert n1["id"] in [n["id"] for n in client.get("/v1/notes", headers=A).json()["notes"]]
    # delete forever, and «Svuota cestino» of the notes only
    item2 = t["items"][0]["id"]
    assert client.delete(f"/v1/notes/trash/{item2}", headers=A).json() == {"purged": item2}
    assert client.post(f"/v1/notes/trash/{item2}/restore", headers=A).status_code == 404
    assert client.delete(f"/v1/notes/{n1['id']}", headers=A).status_code == 204
    assert client.delete("/v1/notes/trash", headers=A).json() == {"purged": 1}
    assert set(notes.trash) == {other, att}                          # the rest of the account untouched
    for bad in (other, att, "nope", "x.d12x"):
        assert client.post(f"/v1/notes/trash/{bad}/restore", headers=A).status_code == 404, bad
        assert client.delete(f"/v1/notes/trash/{bad}", headers=A).status_code in (404, 405), bad


def test_notes_trash_expires_and_is_per_person(client, nc):
    notes, clock = nc
    n = notes.add("Vecchia", "x")
    assert client.delete(f"/v1/notes/{n['id']}", headers=A).status_code == 204
    old_item = next(iter(notes.trash))
    notes.trash[old_item]["deleted"] = int(time.time()) - 31 * 86400
    clock["t"] += 5
    m = notes.add("Nuova", "y")
    assert client.delete(f"/v1/notes/{m['id']}", headers=A).status_code == 204
    t = client.get("/v1/notes/trash", headers=A).json()
    assert [x["title"] for x in t["items"]] == ["Nuova"] and old_item not in notes.trash
    # no Nextcloud of one's own: ERI's own store, its own (empty) trash, never someone else's
    r = client.get("/v1/notes/trash", headers=B)
    assert r.status_code == 200 and r.json()["items"] == []
    # a Nextcloud without the trash bin app: said plainly
    notes.trashbin = False
    assert client.get("/v1/notes/trash", headers=A).json() == {"available": False, "retention_days": 30,
                                                               "items": []}


# ── tickets: the apps' door and the worker ──────────────────────────────────

def test_ticket_trash_routes_forward_as_the_person(client, fake):
    fake.add_token("sbmcp_erin", "erin", ["erin"])
    seen = []

    def up(req):
        seen.append((req.method, req.url.path, dict(req.url.params), req.headers.get("authorization")))
        return httpx.Response(200, json={"ok": True})
    tid = "tk_01JAAAAAAAAAAAAAAAAAAAAAAA"
    for key in (f"GET mem0/v1/spaces/{WS}/trash", f"POST mem0/v1/spaces/{WS}/trash/{tid}/restore",
                f"DELETE mem0/v1/spaces/{WS}/trash/{tid}", f"DELETE mem0/v1/spaces/{WS}/trash"):
        fake.routes[key] = up
    h = bearer("sbmcp_erin")
    assert client.get(f"/v1/app/spaces/{WS}/trash", headers=h, params={"project": "pr_x"}).status_code == 200
    assert client.post(f"/v1/app/spaces/{WS}/trash/{tid}/restore", headers=h).status_code == 200
    assert client.delete(f"/v1/app/spaces/{WS}/trash/{tid}", headers=h).status_code == 200
    assert client.delete(f"/v1/app/spaces/{WS}/trash", headers=h).status_code == 200
    assert [s[:2] for s in seen] == [("GET", f"/v1/spaces/{WS}/trash"),
                                     ("POST", f"/v1/spaces/{WS}/trash/{tid}/restore"),
                                     ("DELETE", f"/v1/spaces/{WS}/trash/{tid}"),
                                     ("DELETE", f"/v1/spaces/{WS}/trash")]
    assert seen[0][2] == {"project": "pr_x"}
    assert all(s[3] == "Bearer sbmcp_erin" for s in seen)
    assert client.get(f"/v1/app/spaces/{WS}/trash/../x", headers=h).status_code == 404


def test_the_worker_purges_tickets_and_then_sweeps_their_files(fake, monkeypatch):
    monkeypatch.setenv("SPACES_ENABLED", "1")
    monkeypatch.setenv("TRASH_RETENTION_DAYS", "12")
    from assist import spaces
    from assist.tickets import files_sweep
    spaces.reset_cache()
    calls, swept = [], []

    def purge(req):
        import json
        calls.append(json.loads(req.content))
        return httpx.Response(200, json={"tickets": 2, "comments": 1, "days": 12, "available": True})
    fake.routes["POST mem0/v1/internal/trash/purge"] = purge

    async def sweep():
        swept.append(1)
        return {"checked": 0, "removed": 0, "kept": 0}
    monkeypatch.setattr(files_sweep, "sweep", sweep)
    out = asyncio.run(trash.purge_once())
    assert calls == [{"days": 12}] and swept == [1]
    assert out["tickets"]["tickets"] == 2
    # eri-brain-api down: nothing purged, nothing swept, no exception
    fake.routes["POST mem0/v1/internal/trash/purge"] = lambda r: httpx.Response(503, json={})
    out = asyncio.run(trash.purge_once())
    assert out["tickets"] is None and swept == [1]
    # spaces off: eri-brain-api is not asked at all
    monkeypatch.delenv("SPACES_ENABLED")
    spaces.reset_cache()
    calls.clear()
    asyncio.run(trash.purge_once())
    assert calls == []
