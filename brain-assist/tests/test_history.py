# SPDX-License-Identifier: AGPL-3.0-only
"""Conversation history (SPEC §16): store, channels, API v1, scope isolation.

Fictional users only: `alice` and `bob` (two separate tokens, no shared scope).
"""
import asyncio
import json
import os
import sqlite3
import time

import pytest

from conftest import bearer
from test_channels import STRANGER, msg, wa  # noqa: F401 (fixture)

from assist import memory_end, orchestrator
from assist.history import migrations, service as svc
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


def conv(client, cid, h=A):
    r = client.get(f"/v1/history/conversations/{cid}", headers=h)
    assert r.status_code == 200, r.text
    return r.json()


# ── migrations ──────────────────────────────────────────────────────────────

def test_migrations_are_idempotent(tmp_path):
    path = str(tmp_path / "h.sqlite")
    st = SqliteStore(path)
    assert st.migrate() == [v for v, _, _ in migrations.MIGRATIONS]
    assert st.migrate() == []                       # second run: nothing to do
    assert st.version() == migrations.MIGRATIONS[-1][0]


def test_migrations_upgrade_an_older_database(tmp_path):
    path = str(tmp_path / "old.sqlite")
    c = sqlite3.connect(path)
    assert migrations.migrate(c, migrations.MIGRATIONS[:1]) == [1]
    assert migrations.migrate(c) == [v for v, _, _ in migrations.MIGRATIONS[1:]]
    names = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"conversations", "messages", "memory_episodes", "schema_migrations"} <= names
    c.close()


def test_migrations_reject_unordered_versions(tmp_path):
    c = sqlite3.connect(str(tmp_path / "x.sqlite"))
    with pytest.raises(ValueError):
        migrations.migrate(c, [(2, "b", "SELECT 1;"), (1, "a", "SELECT 1;")])


# ── write path: app ─────────────────────────────────────────────────────────

def test_turn_creates_conversation_and_session_continues_it(client, users):
    d = turn(client, users, "Plan a trip to Lisbon in May")
    cid = d["conversation_id"]
    assert d["message_id"]
    d2 = turn(client, users, "and the hotel?", session_id=d["session_id"])
    assert d2["conversation_id"] == cid
    c = conv(client, cid)
    assert c["conversation"]["title"] == "Plan a trip to Lisbon in May"
    assert c["conversation"]["title_source"] == "first_message"
    assert c["conversation"]["channel"] == "app" and c["conversation"]["message_count"] == 4
    assert [m["role"] for m in c["messages"]] == ["user", "assistant", "user", "assistant"]
    assert c["messages"][1]["parent_id"] == c["messages"][0]["id"]
    assert c["conversation"]["deep_link"] == f"brain://chat/{cid}"


def test_continue_from_a_new_session_reloads_context(client, users):
    cid = turn(client, users, "my locker code is 4471", reply="Noted.")["conversation_id"]
    orchestrator.SESSIONS.clear()                       # restart / another device
    n = len(users.llm_requests)
    d = turn(client, users, "what is my locker code?", conversation_id=cid)
    assert d["conversation_id"] == cid
    sent = users.llm_requests[n]["messages"]
    assert {"role": "user", "content": "my locker code is 4471"} in sent
    assert {"role": "assistant", "content": "Noted."} in sent


def test_attachments_metadata_only(client, users):
    from assist import attachments
    att = attachments.from_bytes(b"hello world", "notes.txt", "text/plain")
    p = asyncio.run(_principal("sbmcp_alice"))
    sess = orchestrator.get_session(p, None)
    users.llm_reply("A text file.")
    res = asyncio.run(orchestrator.start_turn(p, sess, "what is this?", files=[att]))
    msgs = conv(client, res.conversation_id)["messages"]
    assert msgs[0]["attachments"] == [{"id": msgs[0]["attachments"][0]["id"], "name": "notes.txt",
                                       "mime": "text/plain", "size": 11, "kind": "text",
                                       "available": True, "thumb": False, "width": None,
                                       "height": None}]
    raw = json.dumps(svc.store().execute("SELECT * FROM attachments"))
    assert "hello world" not in raw


async def _principal(tok):
    from assist import auth
    return await auth.verify_token(tok)


# ── scope isolation ─────────────────────────────────────────────────────────

def test_users_never_see_each_others_conversations(client, users):
    cid = turn(client, users, "secret plan about the garden")["conversation_id"]
    pid = client.post("/v1/history/projects", json={"name": "Garden"}, headers=A).json()["id"]
    for method, path, body in [
            ("GET", f"/v1/history/conversations/{cid}", None),
            ("GET", f"/v1/history/conversations/{cid}/messages", None),
            ("PATCH", f"/v1/history/conversations/{cid}", {"pinned": True}),
            ("POST", f"/v1/history/conversations/{cid}/regenerate", {}),
            ("GET", f"/v1/history/conversations/{cid}/export", None),
            ("DELETE", f"/v1/history/conversations/{cid}", None),
            ("GET", f"/v1/history/projects/{pid}", None),
            ("PATCH", f"/v1/history/projects/{pid}", {"name": "x"}),
            ("DELETE", f"/v1/history/projects/{pid}", None)]:
        r = client.request(method, path, json=body, headers=B)
        assert r.status_code == 404, (method, path, r.text)
    users.llm_reply("no")
    r = client.post("/v1/assist", json={"text": "continue", "conversation_id": cid}, headers=B)
    assert r.status_code == 404 and r.json()["error"]["code"] == "history.not_found"
    assert client.get("/v1/history/conversations", headers=B).json()["results"] == []
    assert client.get("/v1/history/conversations?q=garden", headers=B).json()["results"] == []
    assert client.get("/v1/history/projects", headers=B).json()["results"] == []
    assert client.get("/v1/history/export", headers=B).json()["conversations"] == []
    # bob cannot move his own chat into alice's project either
    bcid = turn(client, users, "hello", h=B)["conversation_id"]
    r = client.patch(f"/v1/history/conversations/{bcid}", json={"project_id": pid}, headers=B)
    assert r.status_code == 404
    # and alice still has everything
    assert conv(client, cid)["conversation"]["message_count"] == 2


# ── search ──────────────────────────────────────────────────────────────────

def test_fts_search_with_safe_snippets(client, users):
    c1 = turn(client, users, "I want to buy a new bicycle <b>today</b>")["conversation_id"]
    turn(client, users, "what's the weather like?")
    c3 = turn(client, users, "notes about the città vecchia")["conversation_id"]
    client.patch(f"/v1/history/conversations/{c3}", json={"title": "Old town walk"}, headers=A)
    r = client.get("/v1/history/conversations", params={"q": "bicyc"}, headers=A).json()["results"]
    assert [x["id"] for x in r] == [c1]
    snip = r[0]["match"]["snippet"]
    assert "<mark>bicycle</mark>" in snip and "&lt;b&gt;today&lt;/b&gt;" in snip and "<b>" not in snip
    # diacritics folded, title matches ranked first
    assert [x["id"] for x in client.get("/v1/history/conversations", params={"q": "citta"},
                                        headers=A).json()["results"]] == [c3]
    r = client.get("/v1/history/conversations", params={"q": "old town"}, headers=A).json()["results"]
    assert r[0]["id"] == c3 and r[0]["match"]["title"] is True
    # FTS operators from the user are plain words, never a syntax error
    r = client.get("/v1/history/conversations", params={"q": 'NEAR("x" AND) *'}, headers=A)
    assert r.status_code == 200


# ── projects ────────────────────────────────────────────────────────────────

def test_project_instructions_go_into_user_message_not_system(client, users):
    pr = client.post("/v1/history/projects", headers=A, json={
        "name": "Kitchen remodel", "instructions": "Always answer in metric units.",
        "color": "#336699"}).json()
    c = client.post("/v1/history/conversations", headers=A,
                    json={"project_id": pr["id"]}).json()
    n = len(users.llm_requests)
    d = turn(client, users, "how wide is the counter?", conversation_id=c["id"])
    assert d["conversation_id"] == c["id"]
    sent = users.llm_requests[n]["messages"]
    assert "metric units" not in sent[0]["content"]               # system prompt untouched
    assert "metric units" in sent[-1]["content"] and "Kitchen remodel" in sent[-1]["content"]
    lst = client.get("/v1/history/conversations", params={"project_id": pr["id"]}, headers=A).json()
    assert [x["id"] for x in lst["results"]] == [c["id"]]
    assert client.get("/v1/history/projects", headers=A).json()["results"][0]["conversation_count"] == 1
    # delete the project: the conversation stays, unfiled
    assert client.delete(f"/v1/history/projects/{pr['id']}", headers=A).json()["conversations_deleted"] == 0
    assert conv(client, c["id"])["conversation"]["project_id"] is None
    lst = client.get("/v1/history/conversations", params={"project_id": "none"}, headers=A).json()
    assert c["id"] in [x["id"] for x in lst["results"]]


def test_pin_archive_rename_delete(client, users):
    cid = turn(client, users, "first")["conversation_id"]
    other = turn(client, users, "second")["conversation_id"]
    r = client.patch(f"/v1/history/conversations/{cid}", headers=A,
                     json={"title": "Renamed", "pinned": True}).json()
    assert r["title"] == "Renamed" and r["title_source"] == "user" and r["pinned"] is True
    assert [x["id"] for x in client.get("/v1/history/conversations?pinned=true", headers=A)
            .json()["results"]] == [cid]
    client.patch(f"/v1/history/conversations/{other}", headers=A, json={"archived": True})
    assert [x["id"] for x in client.get("/v1/history/conversations", headers=A).json()["results"]] == [cid]
    assert [x["id"] for x in client.get("/v1/history/conversations?archived=true", headers=A)
            .json()["results"]] == [other]
    r = client.delete(f"/v1/history/conversations/{other}", headers=A).json()
    assert r["deleted"] == other and r["trashed"] is True            # SPEC §74: the trash
    assert client.get(f"/v1/history/conversations/{other}", headers=A).status_code == 404


# ── branches ────────────────────────────────────────────────────────────────

def test_regenerate_creates_sibling_and_branch_switch(client, users):
    d = turn(client, users, "suggest a name for my cat", reply="Miso.")
    cid, first_answer = d["conversation_id"], d["message_id"]
    users.llm_reply("Pixel.")
    r = client.post(f"/v1/history/conversations/{cid}/regenerate", headers=A, json={})
    assert r.status_code == 200, r.text
    new = r.json()["message"]
    assert new["content"] == "Pixel." and new["siblings"]["index"] == 1
    assert new["siblings"]["ids"] == [first_answer, new["id"]]
    c = conv(client, cid)
    assert [m["content"] for m in c["messages"]] == ["suggest a name for my cat", "Pixel."]
    assert c["conversation"]["message_count"] == 3              # one user, two answers
    # back to the first answer
    r = client.post(f"/v1/history/conversations/{cid}/branch", headers=A,
                    json={"message_id": first_answer}).json()
    assert [m["content"] for m in r["messages"]] == ["suggest a name for my cat", "Miso."]
    # the next turn continues the ACTIVE branch
    turn(client, users, "why that one?", conversation_id=cid, reply="Because.")
    c = conv(client, cid)
    assert [m["content"] for m in c["messages"]][-3:] == ["Miso.", "why that one?", "Because."]


def test_edit_and_resend_with_parent_id(client, users):
    d = turn(client, users, "translate 'cat' to French", reply="chat")
    cid = d["conversation_id"]
    turn(client, users, "and dog?", session_id=d["session_id"], reply="chien")
    root = conv(client, cid)["messages"][0]
    # edit the first question: new user message under the same parent (root)
    n = len(users.llm_requests)
    assert root["parent_id"] is None
    turn(client, users, "translate 'cat' to Spanish", conversation_id=cid,
         parent_id="root", reply="gato")
    c = conv(client, cid)
    assert [m["content"] for m in c["messages"]] == ["translate 'cat' to Spanish", "gato"]
    assert c["messages"][0]["siblings"] == {"ids": [root["id"], c["messages"][0]["id"]], "index": 1}
    # context of the edited branch does not include the old branch
    assert all("dog" not in json.dumps(m) for m in users.llm_requests[n]["messages"][1:])


def test_regenerate_nothing_and_unknown_parent(client, users):
    c = client.post("/v1/history/conversations", headers=A, json={}).json()
    r = client.post(f"/v1/history/conversations/{c['id']}/regenerate", headers=A, json={})
    assert r.status_code == 409 and r.json()["error"]["code"] == "history.cannot_regenerate"
    users.llm_reply("x")
    r = client.post("/v1/assist", headers=A, json={"text": "hi", "conversation_id": c["id"],
                                                    "parent_id": "nope"})
    assert r.status_code == 404 and r.json()["error"]["code"] == "history.message_not_found"


# ── titles ──────────────────────────────────────────────────────────────────

def test_title_generation_mocked(client, users):
    cid = turn(client, users, "we should plan the move to the new flat")["conversation_id"]
    n = len(users.llm_requests)
    users.llm_reply('Title: "Moving to the new flat".\nextra line')
    assert asyncio.run(svc.generate_title(cid)) == "Moving to the new flat"
    req = users.llm_requests[n]
    assert req["model"] == "role-batch-fixture" and "tools" not in req and req["max_tokens"] == 40
    c = conv(client, cid)["conversation"]
    assert c["title"] == "Moving to the new flat" and c["title_source"] == "auto"
    # a manual title is never overwritten by the automatic one
    client.patch(f"/v1/history/conversations/{cid}", headers=A, json={"title": "Mine"})
    assert asyncio.run(svc.generate_title(cid)) is None
    assert conv(client, cid)["conversation"]["title"] == "Mine"
    # explicit retitle does
    users.llm_reply("Flat move")
    assert client.post(f"/v1/history/conversations/{cid}/title", headers=A).json()["title"] == "Flat move"


def test_first_exchange_schedules_the_auto_title(client, users, monkeypatch):
    monkeypatch.setenv("CHAT_HISTORY_AUTO_TITLE", "1")
    spawned = []
    monkeypatch.setattr(svc, "spawn", lambda coro: (spawned.append(coro.__name__), coro.close()))
    d = turn(client, users, "first question")
    turn(client, users, "second question", session_id=d["session_id"])
    assert spawned == ["generate_title"]                  # only after the first exchange


def test_clean_title():
    assert svc.clean_title("**«Trip to Rome»**") == "Trip to Rome"
    assert svc.clean_title("") == ""
    assert len(svc.clean_title("x" * 300)) <= 80


def _bare_message(**meta):
    return {"id": "m1", "seq": 1, "role": "assistant", "content": "x", "created_at": 1.0, "meta": meta}


def test_public_message_exposes_approvals_only_when_a_list():
    """SPEC §26.7: a debounced batch is one history entry with every outcome
    in `meta.approvals`; clients that predate this read `event` (the first
    one) instead. Unknown-key decoders (the Android apps, `BrainJson`) ignore
    the new field, so this is additive."""
    one = svc.public_message(_bare_message(event={"status": "executed"}))
    assert "approvals" not in one and one["event"] == {"status": "executed"}
    batch = svc.public_message(_bare_message(event={"status": "executed"},
                                              approvals=[{"status": "executed"}, {"status": "failed"}]))
    assert len(batch["approvals"]) == 2
    for bad in (None, {}, "x", 1):
        assert "approvals" not in svc.public_message(_bare_message(approvals=bad))


def test_public_message_exposes_approval_id_only_on_the_approval_note():
    """SPEC §393: clients hide the `mcp_approval` note behind its outcome card; additive field."""
    note = svc.public_message(_bare_message(kind="mcp_approval", approval_id="ap1", ok=True))
    assert note["approval_id"] == "ap1" and note["kind"] == "mcp_approval"
    assert "approval_id" not in svc.public_message(_bare_message(approval_id="ap1"))


# ── export / import ─────────────────────────────────────────────────────────

def test_export_json_markdown_and_import_roundtrip(client, users):
    pr = client.post("/v1/history/projects", headers=A, json={"name": "Recipes"}).json()
    c = client.post("/v1/history/conversations", headers=A, json={"project_id": pr["id"]}).json()
    turn(client, users, "pancakes for 4?", conversation_id=c["id"], reply="200 g flour, 2 eggs.")
    md = client.get(f"/v1/history/conversations/{c['id']}/export?format=markdown", headers=A)
    assert md.headers["content-type"].startswith("text/markdown")
    assert "**User**" in md.text and "200 g flour, 2 eggs." in md.text
    one = client.get(f"/v1/history/conversations/{c['id']}/export", headers=A).json()
    assert one["format"] == "brain-assist.history" and one["project"]["name"] == "Recipes"
    full = client.get("/v1/history/export", headers=A).json()
    assert full["version"] == 1 and len(full["conversations"]) == 1
    # bob imports alice's export: new ids, bob owns them
    res = client.post("/v1/history/import", headers=B, json=full).json()
    assert res == {"projects": 1, "conversations": 1, "messages": 2}
    lst = client.get("/v1/history/conversations", headers=B).json()["results"]
    assert len(lst) == 1 and lst[0]["id"] != c["id"]
    msgs = conv(client, lst[0]["id"], h=B)["messages"]
    assert [m["content"] for m in msgs] == ["pancakes for 4?", "200 g flour, 2 eggs."]
    assert conv(client, c["id"])["conversation"]["message_count"] == 2       # alice untouched
    r = client.post("/v1/history/import", headers=B, json={"format": "other"})
    assert r.status_code == 422


# ── retention ───────────────────────────────────────────────────────────────

def test_retention_per_user_keeps_pinned(client, users):
    old = turn(client, users, "old chat")["conversation_id"]
    pinned = turn(client, users, "old but pinned")["conversation_id"]
    fresh = turn(client, users, "fresh chat")["conversation_id"]
    client.patch(f"/v1/history/conversations/{pinned}", headers=A, json={"pinned": True})
    month_ago = time.time() - 30 * 86400
    svc.store().execute("UPDATE conversations SET updated_at=? WHERE id IN (?,?)",
                        (month_ago, old, pinned))
    assert svc.purge() == 0                                       # default: keep forever
    s = client.put("/v1/history/settings", headers=A, json={"retention_days": 7}).json()
    assert s["retention_days"] == 7 and s["retention_days_default"] == 0
    assert svc.purge() == 1
    ids = {x["id"] for x in client.get("/v1/history/conversations", headers=A).json()["results"]}
    assert ids == {pinned, fresh}
    assert client.put("/v1/history/settings", headers=A,
                      json={"retention_days": None}).json()["retention_days"] == 0


# ── channels ────────────────────────────────────────────────────────────────

def test_openai_api_persists_and_accepts_conversation_header(client, users):
    users.llm_reply("Hi!")
    r = client.post("/v1/chat/completions", headers={**A, "x-session-id": "s1"},
                    json={"model": "eri", "messages": [{"role": "user", "content": "hello there"}]})
    cid = r.json()["conversation_id"]
    assert r.headers["x-conversation-id"] == cid
    assert conv(client, cid)["conversation"]["channel"] == "api"
    # same client session -> same conversation
    users.llm_reply("Sure.")
    client.post("/v1/chat/completions", headers={**A, "x-session-id": "s1"}, json={
        "model": "eri", "messages": [{"role": "user", "content": "hello there"},
                                     {"role": "assistant", "content": "Hi!"},
                                     {"role": "user", "content": "more"}]})
    assert conv(client, cid)["conversation"]["message_count"] == 4
    # continue an app conversation from an OpenAI client
    app_cid = turn(client, users, "app chat")["conversation_id"]
    users.llm_reply("ok")
    r = client.post("/v1/chat/completions", headers={**A, "x-conversation-id": app_cid},
                    json={"model": "eri", "messages": [{"role": "user", "content": "from api"}]})
    assert r.json()["conversation_id"] == app_cid
    # someone else's id: clean 404, also when streaming
    for stream in (False, True):
        r = client.post("/v1/chat/completions", headers={**B, "x-conversation-id": app_cid},
                        json={"model": "eri", "stream": stream,
                              "messages": [{"role": "user", "content": "x"}]})
        assert r.status_code == 404


def test_openai_stream_reports_conversation_in_final_chunk(client, users):
    users.llm_reply("Streaming answer.")
    with client.stream("POST", "/v1/chat/completions", headers=A, json={
            "model": "eri", "stream": True, "messages": [{"role": "user", "content": "stream me"}]}) as r:
        chunks = [json.loads(line[6:]) for line in r.iter_lines()
                  if line.startswith("data: {")]
    final = [c for c in chunks if c.get("choices") and c["choices"][0]["finish_reason"] == "stop"]
    assert final and final[0]["conversation_id"]


def test_api_header_mode_records_only_with_header(client, users, monkeypatch):
    monkeypatch.setenv("CHAT_HISTORY_API_MODE", "header")
    users.llm_reply("x")
    r = client.post("/v1/chat/completions", headers=A,
                    json={"model": "eri", "messages": [{"role": "user", "content": "ephemeral"}]})
    assert r.json()["conversation_id"] is None
    assert client.get("/v1/history/conversations", headers=A).json()["results"] == []


def test_ws_hello_conversation_and_done_carries_ids(client, users):
    cid = turn(client, users, "remember the blue door", reply="Okay.")["conversation_id"]
    with client.websocket_connect("/v1/assist/ws", headers=A) as ws:
        ws.send_json({"type": "hello", "tts": False, "conversation_id": cid, "client": "chat"})
        ready = ws.receive_json()
        assert ready["type"] == "ready" and ready["conversation_id"] == cid
        users.llm_reply("The blue one.")
        ws.send_json({"type": "text", "turn_id": "t1", "text": "which door?"})
        while (m := ws.receive_json())["type"] != "done":
            pass
        assert m["conversation_id"] == cid and m["message_id"]
        # a plain new WS session creates its own conversation, channel = client
        ws.send_json({"type": "end_session"})
        ws.receive_json()
        users.llm_reply("Hi.")
        ws.send_json({"type": "text", "turn_id": "t2", "text": "new topic"})
        while (m := ws.receive_json())["type"] != "done":
            pass
        assert m["conversation_id"] != cid
    assert conv(client, cid)["conversation"]["message_count"] == 4
    assert conv(client, m["conversation_id"])["conversation"]["channel"] == "chat"


def test_ws_hello_with_foreign_conversation_is_refused(client, users):
    cid = turn(client, users, "private")["conversation_id"]
    from starlette.websockets import WebSocketDisconnect
    with client.websocket_connect("/v1/assist/ws", headers=B) as ws:
        ws.send_json({"type": "hello", "conversation_id": cid})
        assert ws.receive_json()["code"] == "history.not_found"
        with pytest.raises(WebSocketDisconnect):
            ws.receive_json()


def test_whatsapp_one_conversation_per_chat_split_daily(wa, fake, monkeypatch):  # noqa: F811
    from test_channels import ERIN
    for t in ("hello", "how are you?"):
        fake.llm_reply("Fine.")
        asyncio.run(wa.handle(msg(ERIN, ERIN, t)))
    rows = svc.store().execute("SELECT * FROM conversations")
    assert len(rows) == 1 and rows[0]["channel"] == "whatsapp" and rows[0]["message_count"] == 4
    # yesterday's chat: the next message opens today's conversation
    svc.store().execute("UPDATE conversations SET updated_at=?", (time.time() - 86400 * 2,))
    fake.llm_reply("Morning.")
    asyncio.run(wa.handle(msg(ERIN, ERIN, "good morning")))
    rows = svc.store().execute("SELECT * FROM conversations ORDER BY created_at")
    assert len(rows) == 2 and rows[1]["message_count"] == 2
    assert rows[0]["channel_key"] == rows[1]["channel_key"]


def test_whatsapp_idle_split_mode(wa, fake, monkeypatch):  # noqa: F811
    from test_channels import ERIN
    monkeypatch.setenv("CHAT_HISTORY_WA_SPLIT", "idle")
    monkeypatch.setenv("CHAT_HISTORY_WA_IDLE_S", "600")
    fake.llm_reply("a")
    asyncio.run(wa.handle(msg(ERIN, ERIN, "one")))
    svc.store().execute("UPDATE conversations SET updated_at=?", (time.time() - 300,))
    fake.llm_reply("b")
    asyncio.run(wa.handle(msg(ERIN, ERIN, "two")))
    assert len(svc.store().execute("SELECT id FROM conversations")) == 1
    svc.store().execute("UPDATE conversations SET updated_at=?", (time.time() - 900,))
    fake.llm_reply("c")
    asyncio.run(wa.handle(msg(ERIN, ERIN, "three")))
    assert len(svc.store().execute("SELECT id FROM conversations")) == 2


def test_secretary_conversation_is_read_only_for_the_owner(client, fake, wa):  # noqa: F811
    fake.llm_reply("I'll pass it on.")
    asyncio.run(wa.handle(msg(STRANGER, STRANGER, "please call me back", push_name="Dana")))
    owner = wa.conf.owner_user_id
    row = svc.store().execute("SELECT * FROM conversations")[0]
    assert row["owner"] == owner and row["read_only"] == 1 and row["title"] == "Dana"
    fake.add_token("sbmcp_owner", owner, [owner], name="app-owner")
    h = bearer("sbmcp_owner")
    projects = client.get("/v1/history/projects", headers=h).json()["results"]
    assert projects[0]["kind"] == "secretary" and projects[0]["system"] is True
    c = client.get(f"/v1/history/conversations/{row['id']}", headers=h).json()
    assert c["conversation"]["read_only"] and c["conversation"]["contact"]["name"] == "Dana"
    assert c["messages"][0]["sender"]["name"] == "Dana"
    fake.llm_reply("no")
    r = client.post("/v1/assist", headers=h, json={"text": "reply", "conversation_id": row["id"]})
    assert r.status_code == 409 and r.json()["error"]["code"] == "history.read_only"
    assert client.post(f"/v1/history/conversations/{row['id']}/regenerate", headers=h,
                       json={}).status_code == 409
    assert client.patch(f"/v1/history/conversations/{row['id']}", headers=h,
                        json={"project_id": None}).status_code == 409
    assert client.delete(f"/v1/history/projects/{projects[0]['id']}", headers=h).status_code == 409
    # pin/archive are fine
    assert client.patch(f"/v1/history/conversations/{row['id']}", headers=h,
                        json={"pinned": True}).json()["pinned"] is True
    # no memory episode for the secretary
    assert memory_end._exec("SELECT * FROM memory_episodes") == []


# ── memory_end integration ──────────────────────────────────────────────────

def test_memory_end_reads_the_history_and_follows_deletion(client, users):
    memory_end._exec("DELETE FROM memory_episodes")
    h = A
    d = turn(client, users, "we adopted a kitten", h=h)
    turn(client, users, "her name is Luna", h=h, session_id=d["session_id"])
    ep = memory_end._exec("SELECT * FROM memory_episodes")
    assert len(ep) == 1 and ep[0]["conversation_id"] == d["conversation_id"] and ep[0]["from_seq"] == 1
    assert [t["user"] for t in memory_end.episode_turns(ep[0])] == ["we adopted a kitten",
                                                                    "her name is Luna"]
    # the user deletes the chat before it is distilled: the episode goes too
    client.delete(f"/v1/history/conversations/{d['conversation_id']}", headers=h)
    assert memory_end._exec("SELECT * FROM memory_episodes") == []
    assert asyncio.run(memory_end.sweep(time.time() + 99999)) == 0


def test_store_rejects_postgres_for_now():
    from assist.history.store import open_store
    with pytest.raises(NotImplementedError):
        open_store("postgresql://db/history")


def test_history_info_endpoint(client, users):
    d = client.get("/v1/history", headers=A).json()
    assert d["api_version"] == "1" and d["retention_days"] == 0
    assert client.get("/v1/history").status_code == 401


def test_default_store_path_is_under_data():
    env = os.environ.pop("CHAT_HISTORY_STORE")
    try:
        assert svc.cfg()["store"] == "/data/history.sqlite"
    finally:
        os.environ["CHAT_HISTORY_STORE"] = env
