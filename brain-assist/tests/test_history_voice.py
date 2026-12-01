# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §78.4: a chat with a spoken turn keeps its voice marker, and «Voce»
lists it with the assistant's quick requests, whatever channel it started on
(the assistant pill continues the ERI tab's `app` conversation). Fictional
users only."""
import sqlite3
import types

import pytest

from conftest import bearer

from assist.history import migrations
from assist.history import service as svc
from assist.history.store import SqliteStore

A = bearer("sbmcp_alice")


@pytest.fixture
def users(fake):
    fake.add_token("sbmcp_alice", "alice", ["alice"], name="app-alice")
    return fake


def _turn(tc, fake, text, **body):
    fake.llm_reply("Ok.")
    r = tc.post("/v1/assist", json={"text": text, **body}, headers=A)
    assert r.status_code == 200, r.text
    return r.json()["conversation_id"]


def _spoken(cid, text="e domani?"):
    """A spoken turn recorded into an existing `app` conversation (what the pill does)."""
    sess = types.SimpleNamespace(conversation_id=cid, conversation_new=False, device_tools={})
    b = svc.Binding(conversation_id=cid, owner="alice", channel="app")
    assert svc.record_turn(b, sess, text, "Sì.", [], input_kind="voice") is not None


def _ids(client, **params):
    r = client.get("/v1/history/conversations", headers=A, params=params)
    assert r.status_code == 200, r.text
    return {c["id"]: c for c in r.json()["results"]}


def test_spoken_chat_is_marked_and_listed_under_voce(client, users):
    typed = _turn(client, users, "solo testo", client="chat")
    spoken = _turn(client, users, "parto a voce", client="chat")
    _spoken(spoken)
    quick = _turn(client, users, "che ore sono", client="assist")   # the side-key Assist: category assistant
    assert _ids(client)[quick]["category"] == "assistant"
    rows = _ids(client)
    assert rows[spoken]["voice"] is True and rows[spoken]["category"] == "chat"
    assert "voice" not in rows[typed]                         # absent, as before, on typed chats
    voce = _ids(client, category="voice")
    assert spoken in voce and quick in voce and typed not in voce
    # «Chat» keeps every chat, spoken or not; an unknown filter is still refused
    assert {spoken, typed} <= set(_ids(client, category="chat"))
    assert client.get("/v1/history/conversations", headers=A, params={"category": "nope"}).status_code == 422


def test_voice_filter_across_spaces_too(client, users):
    spoken = _turn(client, users, "parto a voce", client="chat")
    _spoken(spoken)
    r = client.get("/v1/history/spaces/conversations", headers=A, params={"category": "voice"})
    assert r.status_code == 200 and spoken in {c["id"] for c in r.json()["results"]}


def test_migration_marks_existing_spoken_chats(tmp_path):
    path = str(tmp_path / "h.sqlite")
    c = sqlite3.connect(path)
    migrations.migrate(c, [m for m in migrations.MIGRATIONS if m[0] < 12])
    now = 1.0
    for cid, meta in (("c-voice", "{}"), ("c-text", "{}"), ("c-bad", "not json")):
        c.execute("INSERT INTO conversations (id, owner, channel, category, meta, created_at, updated_at) "
                  "VALUES (?, 'alice', 'app', 'chat', ?, ?, ?)", (cid, meta, now, now))
    cols = {r[1] for r in c.execute("PRAGMA table_info(messages)")}
    assert {"conversation_id", "meta"} <= cols
    c.execute("INSERT INTO messages (id, conversation_id, seq, role, content, meta, created_at) "
              "VALUES ('m1', 'c-voice', 1, 'user', 'ciao', '{\"input\": \"voice\"}', 1.0)")
    c.execute("INSERT INTO messages (id, conversation_id, seq, role, content, meta, created_at) "
              "VALUES ('m2', 'c-text', 1, 'user', 'ciao', '{}', 1.0)")
    c.commit()
    assert migrations.migrate(c) == [v for v, _, _ in migrations.MIGRATIONS if v >= 12]
    meta = dict(c.execute("SELECT id, meta FROM conversations"))
    assert '"voice":true' in meta["c-voice"].replace(" ", "")
    assert meta["c-text"] == "{}" and meta["c-bad"] == "not json"      # nothing else touched
    c.close()
    st = SqliteStore(path)
    assert st.migrate() == []
