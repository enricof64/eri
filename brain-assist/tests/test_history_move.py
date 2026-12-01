# SPDX-License-Identifier: AGPL-3.0-only
"""Moving a chat into a project of another space, and taking it out again
(assist/history/move.py). Fictional people: alice (owner of the work space),
bob (member), carol (project-scoped member of P1), dave (nobody's)."""
import json
import sqlite3
import time

import httpx
import pytest

from test_spaces_stores import (P1, P2, SC, WS, H, _folder, _ok, _project_chat,  # noqa: F401
                                world)

from assist import turns
from assist.artifacts import store as art_store
from assist.feedback import store as fb_store
from assist.history import move as chat_move
from assist.history import service as history

pytestmark = pytest.mark.usefixtures("world")

WS2 = "ws_01JABCDEFGHJKMNPQRSTVWXYZ9"
SC2 = "w-other99"
URL = "/v1/history/conversations/"


@pytest.fixture(autouse=True)
def _stores(monkeypatch, tmp_path, fake):
    monkeypatch.setenv("CHAT_FEEDBACK_STORE", str(tmp_path / "feedback.sqlite"))
    monkeypatch.setenv("TIMERS_STORE", str(tmp_path / "timers.sqlite"))
    fake.routes[f"GET mem0/v1/internal/spaces/{WS2}/context"] = lambda req: (
        httpx.Response(200, json={
            "personal": False, "role": "owner", "project_scope": "all", "projects": [], "project_ids": [],
            "space": {"id": WS2, "kind": "work", "scope_id": SC2, "agent_scope": SC2 + "-agents",
                      "name": "Altro", "instructions": "", "status": "active"},
            "readable": [SC2], "writable": [SC2]}) if req.url.params.get("as_user") == "alice"
        else httpx.Response(404, json={"detail": "space not found"}))


def _personal_chat(who="alice", title="mia", project=None):
    st = history.store()
    c = st.create_conversation(who, "chat", title=title, project_id=project)
    st.add_message(c["id"], "user", f"parole uniche {title}", None)
    return c["id"]


def _personal_folder(client, who="alice", name="Casa"):
    return _ok(client.post("/v1/history/projects", headers=H(who, False), json={"name": name}))


def _patch(client, cid, who, space, **body):
    return client.patch(URL + cid, headers=H(who, space), json=body)


def _row(cid):
    return history.store().conversation_any(cid)


def _seed_satellites(cid, owner):
    now = time.time()
    a = art_store.store()._conn()
    with a:
        a.execute("INSERT INTO artifacts (id, conversation_id, owner, type, title, latest_version, "
                  "created_at, updated_at) VALUES ('art-' || ?, ?, ?, 'markdown', 'Doc', 1, ?, ?)",
                  (cid, cid, owner, now, now))
    a.close()
    f = fb_store._db()
    with f:
        f.execute("INSERT INTO feedback (id, person, owner, space_id, conversation_id, message_id, status, "
                  "created, updated) VALUES ('fb-' || ?, 'alice', ?, NULL, ?, 'm1', 'new', ?, ?)",
                  (cid, owner, cid, now, now))
    f.close()
    from assist import timers
    t = timers.store()._conn()
    with t:
        t.execute("INSERT INTO timers (id, owner, person, conversation_id, label, duration_s, started_at, "
                  "state, created_at, updated_at) VALUES ('t-' || ?, ?, 'alice', ?, 'x', 60, ?, 'done', ?, ?)",
                  (cid, owner, cid, now, now, now))
    t.close()


def _episode(cid, status, eid):
    now = time.time()
    history.store().execute(
        "INSERT INTO memory_episodes (id, conversation_id, user_id, channel, from_seq, created, last, status) "
        "VALUES (?, ?, 'alice', 'chat', 1, ?, ?, ?)", (eid, cid, now, now, status))


def leftovers(cid, owner, space_id):
    """The dry-run check: every row that carries the chat's owner/space and does NOT match
    where the chat now lives. Empty = nothing kept the old space."""
    bad = []
    r = _row(cid)
    if (r["owner"], r.get("space_id")) != (owner, space_id):
        bad.append(("conversations", r["owner"], r.get("space_id")))
    c = history.store()._connect()
    try:
        for u in c.execute("SELECT user_id FROM conversation_user_state WHERE conversation_id=?", (cid,)):
            if space_id is None:
                bad.append(("conversation_user_state", u[0]))
        for e in c.execute("SELECT id, status FROM memory_episodes WHERE conversation_id=? AND "
                           "status IN ('open','pending')", (cid,)):
            bad.append(("memory_episodes", e[0], e[1]))
    finally:
        c.close()
    for name, conn, sql in (
            ("artifacts", art_store.store()._conn(), "SELECT owner, space_id FROM artifacts WHERE conversation_id=?"),
            ("feedback", fb_store._db(), "SELECT owner, space_id FROM feedback WHERE conversation_id=?")):
        for row in conn.execute(sql, (cid,)):
            if row[0] != owner or (row[1] or None) != space_id:
                bad.append((name, row[0], row[1]))
        conn.close()
    from assist import timers
    t = timers.store()._conn()
    for row in t.execute("SELECT owner FROM timers WHERE conversation_id=?", (cid,)):
        if row[0] != owner:
            bad.append(("timers", row[0]))
    t.close()
    return bad


# ── into another space, and out again ────────────────────────────────────────

def test_personal_chat_into_a_work_project_and_back(client):
    folder = _folder(client)                                    # Acme (P1) in the work space
    cid = _personal_chat(title="piano")
    history.store().update_conversation(cid, {"pinned": 1, "knowledge_folders": [
        {"provider": "nextcloud", "path": "/Privato"}]})
    _seed_satellites(cid, "alice")
    _episode(cid, "done", "ep-done")
    _episode(cid, "open", "ep-open")
    out = _ok(_patch(client, cid, "alice", False, project_id=folder["id"]))
    assert out["moved"] is True and out["project_id"] == folder["id"] and out["space_id"] == WS
    assert out["origin"] == {"space_id": None, "project_id": None}
    r = _row(cid)
    assert (r["owner"], r["space_id"], r["author"], r["visibility"]) == (SC, WS, "alice", "project")
    assert r["knowledge_folders"] is None and r["pinned"] == 0          # personal links dropped
    assert leftovers(cid, SC, WS) == []
    st = history.store()
    assert st.get_user_state(cid, "alice") == {"pinned": 1, "archived": 0}  # the person's pin followed
    eps = {e["id"]: e["status"] for e in st.execute("SELECT id, status FROM memory_episodes WHERE conversation_id=?", (cid,))}
    assert eps == {"ep-done": "done", "ep-open": "moved"}                # nothing re-extracted
    # visible to the project, gone from Personal (list, read, search)
    assert cid in {c["id"] for c in _ok(client.get(URL + "?limit=100", headers=H("bob")))["results"]}
    assert client.get(URL + cid, headers=H("bob")).status_code == 200
    assert client.get(URL + cid, headers=H("alice", False)).status_code == 404
    assert cid not in {c["id"] for c in _ok(client.get(URL + "?limit=100", headers=H("alice", False)))["results"]}
    hits = lambda who, sp: [h["id"] for h in _ok(client.get(URL + "?q=piano", headers=H(who, sp)))["results"]]  # noqa: E731
    assert cid in hits("bob", True) and cid not in hits("alice", False)
    # «No project»: back to Personal, unfiled, with what it had there
    back = _ok(_patch(client, cid, "alice", True, project_id=None))
    assert back["moved"] is True and back["project_id"] is None and "origin" not in back or back["origin"] is None
    r = _row(cid)
    assert (r["owner"], r["space_id"], r["author"], r["visibility"], r["project_id"]) == ("alice", None, None, None, None)
    assert r["knowledge_folders"] == [{"provider": "nextcloud", "path": "/Privato"}] and r["pinned"] == 1
    assert "origin" not in r["meta"]
    assert leftovers(cid, "alice", None) == []
    assert client.get(URL + cid, headers=H("bob")).status_code == 404
    assert client.get(URL + cid, headers=H("alice", False)).status_code == 200


def test_work_chat_into_a_personal_project_and_undo_to_its_project(client):
    wf = _folder(client)
    chat = _project_chat(client, wf)
    mine = _personal_folder(client)
    out = _ok(_patch(client, chat["id"], "alice", True, project_id=mine["id"]))
    assert out["moved"] and out["project_id"] == mine["id"] and out["space_id"] is None
    assert out["origin"] == {"space_id": WS, "project_id": wf["id"]}
    assert leftovers(chat["id"], "alice", None) == []
    # undo = move back to the previous project (a normal move into that project)
    undo = _ok(_patch(client, chat["id"], "alice", False, project_id=wf["id"]))
    assert undo["project_id"] == wf["id"] and undo["space_id"] == WS
    r = _row(chat["id"])
    assert (r["owner"], r["author"], r["visibility"]) == (SC, "alice", "project") and "origin" not in r["meta"]
    assert leftovers(chat["id"], SC, WS) == []


def test_no_project_returns_a_moved_chat_to_its_origin_space_unfiled(client):
    wf = _folder(client)
    chat = _project_chat(client, wf)
    mine = _personal_folder(client)
    _ok(_patch(client, chat["id"], "alice", True, project_id=mine["id"]))
    back = _ok(_patch(client, chat["id"], "alice", False, project_id=None))
    r = _row(chat["id"])
    assert back["moved"] and (r["space_id"], r["owner"], r["project_id"], r["visibility"]) == (WS, SC, None, "private")
    assert r["author"] == "alice" and "origin" not in r["meta"]


def test_a_chat_that_never_changed_space_just_becomes_unfiled(client):
    mine = _personal_folder(client)
    cid = _personal_chat(project=mine["id"])
    out = _ok(_patch(client, cid, "alice", False, project_id=None))
    assert out["project_id"] is None and "moved" not in out
    assert _row(cid)["space_id"] is None and "origin" not in _row(cid)["meta"]


def test_work_to_work_keeps_the_first_origin(client):
    wf = _folder(client)
    chat = _project_chat(client, wf, visibility="private")
    st = history.store()
    other = st.create_project(SC2, "Altro progetto", space_id=WS2, brain_project_id="pr_01JBBBBBBBBBBBBBBBBBBBBBB1")
    out = _ok(_patch(client, chat["id"], "alice", True, project_id=other["id"]))
    r = _row(chat["id"])
    assert (r["owner"], r["space_id"], r["visibility"], r["author"]) == (SC2, WS2, "private", "alice")
    assert out["origin"] == {"space_id": WS, "project_id": wf["id"]}
    mine = _personal_folder(client)
    r2 = client.patch(URL + chat["id"], headers={**H("alice", False), "X-Brain-Space": WS2},
                      json={"project_id": mine["id"]})
    assert _ok(r2)["origin"] == {"space_id": WS, "project_id": wf["id"]}     # still where it started
    assert leftovers(chat["id"], "alice", None) == []


# ── permissions ──────────────────────────────────────────────────────────────

def test_a_space_the_caller_is_not_in_is_403_and_unknown_ids_404(client):
    cid = _personal_chat()
    st = history.store()
    foreign = st.create_project("w-nobody", "Estraneo", space_id="ws_01JZZZZZZZZZZZZZZZZZZZZZZZ",
                                brain_project_id="pr_01JCCCCCCCCCCCCCCCCCCCCCC1")
    r = _patch(client, cid, "alice", False, project_id=foreign["id"])
    assert r.status_code == 403 and r.json()["error"]["code"] == "history.space_forbidden"
    assert _patch(client, cid, "alice", False, project_id="nope").status_code == 404
    # bob is not in WS2
    wf2 = st.create_project(SC2, "P", space_id=WS2, brain_project_id="pr_01JBBBBBBBBBBBBBBBBBBBBBB2")
    bob_chat = _personal_chat("bob")
    r = _patch(client, bob_chat, "bob", False, project_id=wf2["id"])
    assert r.status_code == 403
    assert _row(bob_chat)["space_id"] is None and _row(cid)["space_id"] is None


def test_someone_elses_personal_project_is_not_a_destination(client):
    alice_folder = _personal_folder(client)
    bob_chat = _personal_chat("bob")
    r = _patch(client, bob_chat, "bob", False, project_id=alice_folder["id"])
    assert r.status_code in (403, 404) and _row(bob_chat)["project_id"] is None


def test_another_users_chat_cannot_be_moved_or_seen(client):
    wf = _folder(client)
    alice_chat = _personal_chat("alice")
    r = _patch(client, alice_chat, "bob", False, project_id=_personal_folder(client, "bob")["id"])
    assert r.status_code == 404
    private = _project_chat(client, wf, visibility="private")
    r = _patch(client, private["id"], "bob", True, project_id=_personal_folder(client, "bob")["id"])
    assert r.status_code == 404
    shared = _project_chat(client, wf)
    r = _patch(client, shared["id"], "bob", True, project_id=_personal_folder(client, "bob")["id"])
    assert r.status_code == 403                       # a member who is not its author
    assert _row(shared["id"])["space_id"] == WS and _row(private["id"])["space_id"] == WS


def test_a_project_scoped_member_reaches_only_their_projects(client):
    _folder(client)
    f2 = _folder(client, pid=P2, name="Beta")
    cid = _personal_chat("carol")
    r = _patch(client, cid, "carol", False, project_id=f2["id"])
    assert r.status_code in (403, 404) and _row(cid)["space_id"] is None


def test_not_movable_kinds_are_refused(client):
    wf = _folder(client)
    st = history.store()
    code = st.create_conversation("alice", "code", title="s", category="code")
    assert _patch(client, code["id"], "alice", False, project_id=wf["id"]).status_code == 409
    ro = st.create_conversation("alice", "chat", title="ro", read_only=True)
    assert _patch(client, ro["id"], "alice", False, project_id=wf["id"]).status_code == 409
    assert _row(code["id"])["space_id"] is None and _row(ro["id"])["space_id"] is None


# ── safety: running turn, blockers, atomicity, idempotency ───────────────────

def test_a_running_turn_is_refused_with_a_clear_409(client, monkeypatch):
    wf = _folder(client)
    cid = _personal_chat()

    class Run:
        finished = False
    with monkeypatch.context() as m:
        m.setattr(turns, "running", lambda c: Run() if c == cid else None)
        r = _patch(client, cid, "alice", False, project_id=wf["id"])
    assert r.status_code == 409 and r.json()["error"]["code"] == "history.turn_running"
    assert _row(cid)["space_id"] is None
    # another worker's turn is only in the table
    history.store().execute("INSERT INTO turn_runs (conversation_id, user_id, turn_id, status, started_at, "
                            "updated_at) VALUES (?, 'alice', 't1', 'streaming', ?, ?)",
                            (cid, time.time(), time.time()))
    r = _patch(client, cid, "alice", False, project_id=wf["id"])
    assert r.status_code == 409 and r.json()["error"]["code"] == "history.turn_running"
    history.store().execute("UPDATE turn_runs SET status='done' WHERE conversation_id=?", (cid,))
    assert _patch(client, cid, "alice", False, project_id=wf["id"]).status_code == 200


def test_work_still_tied_to_the_old_space_blocks_the_move(client):
    from assist.schedules import store as sched_store
    wf = _folder(client)
    cid = _personal_chat()
    s = sched_store._db()
    with s:
        s.execute("INSERT INTO schedules (id, owner, name, prompt, spec, cron, conversation_id, enabled, "
                  "principal, created_at, updated_at) VALUES ('sch1', 'alice', 'n', 'p', 'daily', '0 8 * * *', "
                  "?, 1, '{}', 1, 1)", (cid,))
    s.close()
    r = _patch(client, cid, "alice", False, project_id=wf["id"])
    assert r.status_code == 409 and r.json()["error"]["code"] == "history.move_blocked"
    assert _row(cid)["space_id"] is None


def test_a_memory_episode_being_distilled_blocks_the_move(client):
    wf = _folder(client)
    cid = _personal_chat()
    _episode(cid, "processing", "ep-p")
    r = _patch(client, cid, "alice", False, project_id=wf["id"])
    assert r.status_code == 409 and r.json()["error"]["code"] == "history.move_blocked"


def test_the_history_half_is_one_transaction(client):
    cid = _personal_chat()
    st = history.store()
    st.set_user_state(cid, "alice", {"pinned": True})
    _episode(cid, "open", "ep-open")
    before = [dict(r) for r in st.execute("SELECT * FROM conversations WHERE id=?", (cid,))]
    c = st._connect()
    c.execute("CREATE TRIGGER boom BEFORE UPDATE OF owner ON conversations BEGIN SELECT RAISE(ABORT, 'boom'); END")
    c.commit()
    c.close()
    dest = chat_move.Dest(WS, SC, "alice", "project", None)
    with pytest.raises(sqlite3.Error):
        chat_move.apply_history(cid, dest, "alice")
    c = st._connect()
    c.execute("DROP TRIGGER boom")
    c.commit()
    c.close()
    assert [dict(r) for r in st.execute("SELECT * FROM conversations WHERE id=?", (cid,))] == before
    assert st.get_user_state(cid, "alice")["pinned"] == 1
    assert [e["status"] for e in st.execute("SELECT status FROM memory_episodes WHERE conversation_id=?", (cid,))] == ["open"]


def test_repeating_the_move_changes_nothing_and_heals_the_other_stores(client):
    wf = _folder(client)
    cid = _personal_chat()
    _seed_satellites(cid, "alice")
    first = _ok(_patch(client, cid, "alice", False, project_id=wf["id"]))
    assert first["moved"]
    snap = json.dumps(_row(cid), sort_keys=True, default=str)
    again = _ok(_patch(client, cid, "alice", True, project_id=wf["id"]))
    assert json.dumps(_row(cid), sort_keys=True, default=str) == snap and again["project_id"] == wf["id"]
    # a crash between the two halves left an artifact behind: the repeated request heals it
    a = art_store.store()._conn()
    with a:
        a.execute("UPDATE artifacts SET owner='alice', space_id=NULL WHERE conversation_id=?", (cid,))
    a.close()
    assert leftovers(cid, SC, WS) != []
    _ok(_patch(client, cid, "alice", True, project_id=wf["id"]))
    assert leftovers(cid, SC, WS) == []
    # and so is a direct repeat of the history half
    assert chat_move.apply_history(cid, chat_move.Dest(WS, SC, "alice", "project", wf["id"]), "alice") == {"moved": False}


def test_an_origin_no_longer_reachable_just_unfiles_the_chat_where_it_is(client):
    wf = _folder(client)
    cid = _personal_chat()
    _ok(_patch(client, cid, "alice", False, project_id=wf["id"]))
    # the chat claims to come from a space alice has left
    st = history.store()
    row = _row(cid)
    meta = dict(row["meta"])
    meta["origin"] = {"space_id": "ws_01JZZZZZZZZZZZZZZZZZZZZZZZ", "project_id": None, "owner": "w-x"}
    st.update_conversation(cid, {"meta": meta})
    out = _ok(_patch(client, cid, "alice", True, project_id=None))
    assert out["project_id"] is None and _row(cid)["space_id"] == WS
