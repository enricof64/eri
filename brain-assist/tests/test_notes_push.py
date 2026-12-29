# SPDX-License-Identifier: MPL-2.0
"""ERI Note's server pushes (SPEC §188.2): refresh of the other phones, note reminders.

Fictional people only (alice, bob); no network: the push store is a temp file
and `push.send_push` / `notify.notify` are replaced by recorders.
"""
import asyncio
import json

import pytest

from conftest import bearer

from assist import notes_push, notify, push

A, B = bearer("sbmcp_alice"), bearer("sbmcp_bob")


def run(coro):
    return asyncio.run(coro)


def reg(app, device, user="alice", stale=False):
    r = {"user_id": user, "device_id": device, "instance": "", "updated": 1, "created": 1, "failures": 0,
         "endpoint": f"https://ntfy.example.com/up{user}{device}{app}?up=1", "token_name": f"app-{user}"}
    if app:
        r["app"] = app
    if stale:
        r["stale"] = True
    return r


@pytest.fixture
def regs(tmp_path, monkeypatch):
    monkeypatch.setenv("PUSH_STORE", str(tmp_path / "push.json"))

    def write(*items):
        (tmp_path / "push.json").write_text(json.dumps({"version": 1, "registrations": list(items)}))
        push.reset()
    yield write
    push.reset()
    notes_push.reset()


@pytest.fixture
def sent(monkeypatch):
    out = []

    async def fake_send(user_id, payload, device_id=None, app=None, fallback=True):
        out.append({"user": user_id, "device": device_id, "app": app, "fallback": fallback, **payload})
        return {"sent": 1}
    monkeypatch.setattr(push, "send_push", fake_send)
    return out


# ── refresh ──────────────────────────────────────────────────────────────────

def test_refresh_goes_to_the_other_note_phones_only(regs, sent):
    regs(reg("notes", "phone-a"), reg("notes", "phone-b"), reg("notes", "phone-c", stale=True),
         reg(None, "phone-a"), reg("chat", "phone-b"), reg("notes", "phone-z", user="bob"))
    assert run(notes_push.note_devices("alice")) == ["phone-a", "phone-b"]
    n = run(notes_push.send_refresh("alice", {"phone-a"}))
    assert n == 1
    assert sent == [{"user": "alice", "device": "phone-b", "app": "notes", "fallback": False,
                     "type": "refresh", "title": "ERI Note", "body": ""}]


def test_refresh_from_two_phones_reaches_both(regs, sent):
    regs(reg("notes", "phone-a"), reg("notes", "phone-b"))
    run(notes_push.send_refresh("alice", {"phone-a", "phone-b"}))
    assert sorted(s["device"] for s in sent) == ["phone-a", "phone-b"]
    sent.clear()
    # no origin (the web, an older app): every phone
    run(notes_push.send_refresh("alice", {""}))
    assert sorted(s["device"] for s in sent) == ["phone-a", "phone-b"]


def test_plan_coalesces_and_spaces_the_pushes(monkeypatch):
    notes_push.reset()
    monkeypatch.setattr(notes_push, "REFRESH_MIN_S", 15.0)
    assert notes_push.plan("alice", "phone-a", 1000.0) == 0.0
    # a second change while the first is waiting: coalesced, origins merged
    assert notes_push.plan("alice", "phone-b", 1001.0) is None
    assert notes_push._waiting["alice"] == {"phone-a", "phone-b"}
    notes_push._waiting.pop("alice")
    notes_push._last["alice"] = 1001.0
    # just after a push: waits for the rest of the interval
    assert notes_push.plan("alice", "phone-a", 1006.0) == pytest.approx(10.0)
    # another person is independent
    assert notes_push.plan("bob", None, 1006.0) == 0.0
    notes_push.reset()


def test_clean_device():
    assert notes_push.clean_device(" phone-1 ") == "phone-1"
    assert notes_push.clean_device("a/b") is None
    assert notes_push.clean_device("x" * 65) is None
    assert notes_push.clean_device(None) is None


def test_note_edits_schedule_a_refresh(client, fake, monkeypatch):
    import httpx
    from fake_notes import FakeNotes
    from assist import docstores, http
    fake.add_token("sbmcp_alice", "alice", ["alice"], name="app-alice")
    docstores.reset_cache()
    fake.routes["GET mem0/v1/internal/connections/nextcloud"] = lambda r: httpx.Response(
        200, json={"service": "nextcloud", "scope": "per_user", "users": {
            "alice": {"url": "http://nc", "user": "alice-nc", "password": "pw"}}})
    notes = FakeNotes(clock=lambda: 1_800_000_000)
    orig = fake.handler
    http.reset(httpx.MockTransport(lambda req: notes.httpx_handler(req) if req.url.host == "nc" else orig(req)))
    calls = []
    monkeypatch.setattr(notes_push, "changed", lambda uid, origin: calls.append((uid, origin)))
    h = {**A, "X-Push-Device": "phone-a"}
    r = client.post("/v1/notes", json={"title": "Groceries", "content": "eggs"}, headers=h)
    assert r.status_code == 201, r.text
    nid = r.json()["id"]
    assert client.put(f"/v1/notes/{nid}", json={"content": "eggs, milk"}, headers=A).status_code == 200
    assert client.delete(f"/v1/notes/{nid}", headers=h).status_code == 204
    assert calls == [("alice", "phone-a"), ("alice", None), ("alice", "phone-a")]
    # a read never pushes
    client.get("/v1/notes", headers=A)
    assert len(calls) == 3
    docstores.reset_cache()


# ── reminders ────────────────────────────────────────────────────────────────

@pytest.fixture
def people(fake, tmp_path, monkeypatch):
    monkeypatch.setenv("NOTE_REMINDERS_STORE", str(tmp_path / "rem.json"))
    fake.add_token("sbmcp_alice", "alice", ["alice"], name="app-alice")
    fake.add_token("sbmcp_bob", "bob", ["bob"], name="app-bob")
    return fake


def test_reminder_crud_is_per_person(client, people):
    import time
    at = int(time.time()) + 3600
    r = client.post("/v1/note-reminders", json={"note_id": 42, "title": "  Call   the plumber ", "at": at}, headers=A)
    assert r.status_code == 201, r.text
    rem = r.json()
    assert rem["note_id"] == 42 and rem["title"] == "Call the plumber" and rem["at"] == at
    assert [x["id"] for x in client.get("/v1/note-reminders", headers=A).json()["reminders"]] == [rem["id"]]
    assert client.get("/v1/note-reminders", params={"note_id": 7}, headers=A).json()["reminders"] == []
    assert client.get("/v1/note-reminders", headers=B).json()["reminders"] == []
    # Bob cannot delete Alice's reminder
    assert client.delete(f"/v1/note-reminders/{rem['id']}", headers=B).status_code == 404
    assert client.delete(f"/v1/note-reminders/{rem['id']}", headers=A).status_code == 204
    assert client.get("/v1/note-reminders", headers=A).json()["reminders"] == []
    assert client.delete("/v1/note-reminders/../x", headers=A).status_code == 404


@pytest.mark.parametrize("body,code", [
    ({"note_id": 0, "at": 2_000_000_000}, 422),
    ({"note_id": 3, "at": 1}, 422),
    ({"note_id": 3, "at": 4_000_000_000}, 422),
    ({"note_id": 3}, 422),
])
def test_reminder_validation(client, people, body, code):
    r = client.post("/v1/note-reminders", json=body, headers=A)
    assert r.status_code == code


def test_reminder_needs_a_token_and_a_person(client, people):
    assert client.get("/v1/note-reminders").status_code == 401


def test_reminder_limit(people, monkeypatch):
    monkeypatch.setattr(notes_push, "PER_PERSON_MAX", 2)
    run(notes_push.add("alice", 1, "a", 5000, now=1000))
    run(notes_push.add("alice", 2, "b", 5000, now=1000))
    from assist.errors import ApiError
    with pytest.raises(ApiError):
        run(notes_push.add("alice", 3, "c", 5000, now=1000))
    run(notes_push.add("bob", 3, "c", 5000, now=1000))


def test_sweep_notifies_once_through_the_preferences(people, monkeypatch):
    got = []

    async def fake_notify(uid, payload, channel=None, *, category=None, source=None, app=None, **kw):
        got.append((uid, payload, source, app))
        flags.append(kw.get("app_fallback"))
    flags = []
    monkeypatch.setattr(notify, "notify", fake_notify)
    run(notes_push.add("alice", 42, "Call the plumber", 2000, now=1000))
    run(notes_push.add("alice", 43, "", 9000, now=1000))
    assert run(notes_push.sweep(now=1500)) == 0 and got == []
    assert run(notes_push.sweep(now=2001)) == 1
    uid, payload, source, app = got[0]
    assert uid == "alice" and source == "note-reminder" and app == "notes"
    assert payload["category"] == "reminder" and payload["deep_link"] == "brain://notes/note/42"
    assert payload["body"] == "Call the plumber"
    assert flags == [False], "ERI Note owns its reminders: never shown in ERI Brain instead"
    # fired once, then forgotten; the later one stays
    assert run(notes_push.sweep(now=2002)) == 0
    assert [r["note_id"] for r in notes_push.mine("alice")] == [43]
    run(notes_push.sweep(now=9001))
    assert got[1][1]["body"] == "Una tua nota"
