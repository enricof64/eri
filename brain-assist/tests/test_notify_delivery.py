# SPDX-License-Identifier: MPL-2.0
"""Notification delivery (SPEC §775): dedup, the digest and quiet hours, the synced dismiss, the delivery measure.

All names and texts are fictional.
"""
import asyncio
import json
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from conftest import bearer
from assist import inbox, notify, notify_digest, notify_policy, push

EP = "https://ntfy.example.com/upErin1?up=1"
PARIS = ZoneInfo("Europe/Paris")


def run(coro):
    return asyncio.run(coro)


def at(day, hh, mm=0):
    return datetime(2026, 12, day, hh, mm, tzinfo=PARIS).timestamp()


@pytest.fixture(autouse=True)
def _env(tmp_path, monkeypatch):
    monkeypatch.setenv("PUSH_STORE", str(tmp_path / "push.json"))
    monkeypatch.setenv("NOTIFY_PREFS_STORE", str(tmp_path / "prefs.json"))
    monkeypatch.setenv("NOTIFY_INBOX_STORE", str(tmp_path / "notifications.sqlite"))
    monkeypatch.setenv("NTFY_PUSH_TOKEN", "tk_test")
    push.reset()
    inbox.reset()
    monkeypatch.setenv("NOTIFY_DIGEST", "1")           # the suites' default is off (conftest)
    monkeypatch.setenv("NOTIFY_DEDUPE_S", "120")
    monkeypatch.setenv("NOTIFY_TZ", "Europe/Paris")     # the slot arithmetic below is written in Paris time
    notify.reset_stats()
    notify.set_whatsapp_sender(None)
    sent = []

    async def fake_send(uid, payload, device_id=None, app=None, fallback=True):
        sent.append({"uid": uid, "app": app, "type": payload.get("type"), "title": payload.get("title"),
                     "body": payload.get("body")})
        return {"sent": 1, "failed": 0, "results": [{"ok": True}], "app": app, "app_fallback": False}
    monkeypatch.setattr(push, "send_push", fake_send)
    yield sent
    push.reset()


def _job(title, hint=None, source="proactive:infra", **kw):
    p = {"title": title, "body": "dettaglio"}
    if hint:
        p["priority_hint"] = hint
    return run(notify.notify("erin", p, channel="push", category="job", source=source, **kw))


# ── dedup ───────────────────────────────────────────────────────────────────

def test_the_same_event_is_delivered_once(_env):
    a = run(notify.notify("erin", {"title": "Ordine spedito", "body": "x"}, channel="push", category="message",
                          source="mail", dedupe_key="order:42"))
    b = run(notify.notify("erin", {"title": "Ordine spedito (di nuovo)", "body": "x"}, channel="push",
                          category="message", source="mail", dedupe_key="order:42"))
    assert a.delivered and not a.deduped and b.deduped and b.delivered and b.notification_id == a.notification_id
    assert len(_env) == 1 and notify.STATS["deduped"] == 1
    # another key, another event
    run(notify.notify("erin", {"title": "Altro", "body": "x"}, channel="push", category="message", source="mail",
                      dedupe_key="order:43"))
    assert len(_env) == 2


def test_an_automatic_note_fired_twice_is_delivered_once_but_a_person_asking_twice_is_not_deduped(_env):
    run(notify.notify("erin", {"title": "Disco quasi pieno", "body": "92%"}, channel="push", category="alert",
                      source="wa-bridge"))
    b = run(notify.notify("erin", {"title": "Disco quasi pieno", "body": "92%"}, channel="push", category="alert",
                          source="wa-bridge"))
    assert b.deduped and len(_env) == 1
    for _ in range(2):      # an answer is never held back as a duplicate
        run(notify.notify("erin", {"title": "Fatto", "body": "ok"}, channel="push", category="message",
                          source="chat_turn", app="chat"))
    assert len(_env) == 3


def test_dedup_expires_with_its_window(_env, monkeypatch):
    monkeypatch.setenv("NOTIFY_DEDUPE_S", "0.01")
    run(notify.notify("erin", {"title": "T", "body": "b"}, channel="push", category="alert", source="wa-bridge"))
    import time
    time.sleep(0.05)
    b = run(notify.notify("erin", {"title": "T", "body": "b"}, channel="push", category="alert", source="wa-bridge"))
    assert not b.deduped and len(_env) == 2


# ── digest ──────────────────────────────────────────────────────────────────

def test_what_nobody_waits_for_is_held_and_what_matters_is_not(_env):
    held = _job("Backup riuscito")
    assert held.queued and held.delivered and _env == []
    assert inbox.get(held.notification_id)["status"] == "queued"
    assert _job("Backup riuscito 2", source="push:infra").queued
    # urgent, or not automatic infra: out at once
    assert not _job("Disco pieno", hint="critical").queued
    assert not _job("Servizio giù", hint="warning").queued
    a = run(notify.notify("erin", {"title": "Allarme", "body": "x"}, channel="push", category="alert", source="push:infra"))
    assert not a.queued
    for src, cat in (("job:briefing", "briefing"), ("timer", "reminder"), ("chat_turn", "message")):
        r = run(notify.notify("erin", {"title": "x " + src, "body": "b"}, channel="push", category=cat, source=src))
        assert not r.queued, src
    assert run(notify.notify("erin", {"title": "Sì", "body": "b"}, channel="push", category="approval",
                             source="mcp")).queued is False


def test_digest_can_be_switched_off(_env, monkeypatch):
    monkeypatch.setenv("NOTIFY_DIGEST", "0")
    assert not _job("Backup riuscito").queued and len(_env) == 1
    monkeypatch.delenv("NOTIFY_DIGEST")
    run(notify.set_user_section("erin", "digest", {"enabled": False}))       # the person's choice wins
    assert not _job("Altro avviso").queued


def test_two_digests_a_day_at_their_slots_and_never_at_night(_env):
    _job("Uno")
    _job("Due", source="push:infra")
    created = inbox.queued("erin")
    assert len(created) == 2
    # the notes were written "now"; pretend that was last night 21:30 (after the evening slot)
    for r in created:
        inbox._exec("UPDATE notifications SET created_at=? WHERE id=?", (at(1, 21, 30), r["id"]))
    assert run(notify_digest.flush_due(at(1, 23, 0))) == {"erin": {"held": "quiet"}}
    assert run(notify_digest.flush_due(at(2, 7, 5))) == {}                    # no slot yet since they were held
    assert _env == []
    out = run(notify_digest.flush_due(at(2, 9, 31)))
    assert out["erin"]["sent"] == 2
    assert len(_env) == 1 and _env[0]["title"] == "Riepilogo: 2 avvisi" and "• Uno" in _env[0]["body"]
    # the held notes are read and point at the digest; a second tick sends nothing
    assert all(inbox.get(r["id"])["read_at"] and inbox.get(r["id"])["digest_id"] for r in created)
    assert run(notify_digest.flush_due(at(2, 9, 40))) == {}
    # a note held after 09:30 waits for 18:30
    n = _job("Tre")
    inbox._exec("UPDATE notifications SET created_at=? WHERE id=?", (at(2, 11, 0), n.notification_id))
    assert run(notify_digest.flush_due(at(2, 12, 0))) == {}
    assert run(notify_digest.flush_due(at(2, 18, 31)))["erin"]["sent"] == 1
    assert [s["title"] for s in _env] == ["Riepilogo: 2 avvisi", "Riepilogo: 1 avviso"]


def test_slots_and_quiet_hours_are_replaceable_by_the_person(_env):
    run(notify.set_user_section("erin", "digest", {"times": ["23:00"], "quiet": ["01:00", "02:00"]}))
    n = _job("Uno")
    inbox._exec("UPDATE notifications SET created_at=? WHERE id=?", (at(3, 12, 0), n.notification_id))
    out = run(notify_digest.flush_due(at(3, 23, 10)))                           # 23:10: not quiet for this person
    assert out["erin"]["sent"] == 1


def test_quiet_hours_wrap_midnight():
    q = ("22:00", "07:00")
    assert notify_policy.in_quiet(23 * 60, q) and notify_policy.in_quiet(6 * 60 + 59, q)
    assert not notify_policy.in_quiet(7 * 60, q) and not notify_policy.in_quiet(21 * 60 + 59, q)


def test_a_reopened_briefing_is_never_held(_env):
    r = run(notify.notify("erin", {"title": "Buongiorno", "body": "x"}, channel="push", category="job",
                          source="proactive:infra", immediate=True))
    assert not r.queued and len(_env) == 1


# ── synced dismiss ──────────────────────────────────────────────────────────

def test_reading_in_one_app_dismisses_it_in_the_others(fake, tmp_path, _env):
    (tmp_path / "push.json").write_text(json.dumps({"version": 1, "registrations": [
        {"user_id": "erin", "device_id": "pixel9", "instance": "", "endpoint": EP, "updated": 1, "created": 1, "failures": 0},
        {"user_id": "erin", "device_id": "pixel9", "instance": "", "app": "chat",
         "endpoint": "https://ntfy.example.com/upErin2?up=1", "updated": 1, "created": 1, "failures": 0}]}))
    push.reset()
    fake.add_token("sbmcp_tok_e", "erin", ["erin", "family"])
    r = run(notify.notify("erin", {"title": "Risposta", "body": "x"}, channel="push", category="message", source="chat_turn", app="chat"))
    h = bearer("sbmcp_tok_e")
    from fastapi.testclient import TestClient
    from assist.main import app
    c = TestClient(app)
    _env.clear()
    assert c.post(f"/v1/app/notifications/{r.notification_id}/read", headers=h).status_code == 200
    dismiss = [s for s in _env if s["type"] == "dismiss"]
    assert sorted(s["app"] for s in dismiss) == ["brain", "chat"]
    assert all(s["body"] == r.notification_id for s in dismiss)
    # reading it again changes nothing and sends nothing
    _env.clear()
    c.post(f"/v1/app/notifications/{r.notification_id}/read", headers=h)
    assert _env == []
    # read-all dismisses what was unread, in one push per app
    a = run(notify.notify("erin", {"title": "Uno", "body": "x"}, channel="push", category="message", source="chat_turn", app="chat"))
    b = run(notify.notify("erin", {"title": "Due", "body": "x"}, channel="push", category="message", source="chat_turn", app="chat"))
    _env.clear()
    c.post("/v1/app/notifications/read-all", headers=h)
    d = [s for s in _env if s["type"] == "dismiss"]
    assert len(d) == 2 and set(d[0]["body"].split(",")) == {a.notification_id, b.notification_id}


# ── delivery measure ────────────────────────────────────────────────────────

def test_ack_records_when_the_app_showed_it_and_stats_summarise(fake, tmp_path, _env):
    fake.add_token("sbmcp_tok_e", "erin", ["erin", "family"])
    r1 = run(notify.notify("erin", {"title": "A", "body": "x"}, channel="push", category="message", source="chat_turn", app="chat"))
    r2 = run(notify.notify("erin", {"title": "B", "body": "x"}, channel="push", category="message", source="chat_turn", app="chat"))
    row = inbox.get(r1.notification_id)
    assert row["app"] == "chat" and row["sent_at"] and row["shown_at"] is None
    from fastapi.testclient import TestClient
    from assist.main import app
    c = TestClient(app)
    h = bearer("sbmcp_tok_e")
    assert c.post("/v1/app/notifications/ack", headers=h, json={"ids": [r1.notification_id, "nope"],
                                                                 "shown_at": row["sent_at"] + 2.5}).json() == {"acked": 1}
    assert c.post("/v1/app/notifications/ack", headers=h, json={"ids": [r1.notification_id]}).json() == {"acked": 0}
    st = inbox.delivery_stats(1)["apps"]["chat"]
    assert st["sent"] == 2 and st["shown"] == 1 and st["median_s"] == 2.5 and st["shown_rate"] == 0.5
    assert r2.notification_id


# ── archived chats stay silent ──────────────────────────────────────────────

def test_a_notification_about_an_archived_chat_is_archived_but_never_pushed(_env):
    from assist.history import service as history
    st = history.store()
    conv = st.create_conversation("erin", "chat", title="Old thread", title_source="user", category="chat")
    link = f"brain://chat/{conv['id']}"
    st.set_user_state(conv["id"], "erin", {"archived": True})
    quiet = run(notify.notify("erin", {"title": "Answer", "body": "x", "deep_link": link}, channel="push",
                              category="message", source="job:x", immediate=True))
    assert quiet.delivered and quiet.notification_id and not _env
    assert quiet.channels == {"archived": {"ok": True, "silent": True}}
    # approvals and timers still ring
    run(notify.notify("erin", {"title": "Approve?", "body": "x", "deep_link": link, "type": "approval"},
                      channel="push", category="message", source="job:x", immediate=True))
    assert len(_env) == 1
    # an unarchived chat rings
    st.set_user_state(conv["id"], "erin", {"archived": False})
    run(notify.notify("erin", {"title": "Answer 2", "body": "y", "deep_link": link}, channel="push",
                      category="message", source="job:y", immediate=True))
    assert len(_env) == 2
