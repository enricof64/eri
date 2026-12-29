# SPDX-License-Identifier: MPL-2.0
"""Who owns a notification, and the single exit (SPEC §769).

- the owner comes from a table, not from the deep link: approvals are always ERI
  Chat's, the briefing and the newsletter go where their chat is (or to Second
  Brain when there is none to open), every source in the code has a row;
- everything that is pushed to a person leaves through `notify.notify` (archived,
  all channels) or `notify.send_data` (silent data): the check-ins and the shared
  lists no longer talk to `push.send_push` themselves;
- the lock screen default is generic and `NOTIFY_LOCKSCREEN=full` restores the old text.

All data is fictional.
"""
import asyncio
import pathlib
import re

import pytest

from assist import checkins, notify, notify_owner, push

ASSIST = pathlib.Path(__file__).resolve().parent.parent / "assist"


def run(coro):
    return asyncio.run(coro)


# ── the table ───────────────────────────────────────────────────────────────

@pytest.mark.parametrize("payload,source,category,app,how", [
    # approvals: always Chat, whoever asked and whatever the link says
    ({"deep_link": "brain://approvals/x"}, "mcp", "approval", "chat", "category"),
    ({"deep_link": "brain://approvals/x"}, "azione_server", "approval", "chat", "category"),
    ({"deep_link": "brain://approvals/x"}, "approval_deferred", "approval", "chat", "category"),
    ({"deep_link": "brain://code/s1"}, "eri-code", "approval", "chat", "category"),
    # the briefing and the newsletter live in a chat: that is where they open
    ({"deep_link": "brain://chat/c1"}, "job:briefing", "briefing", "chat", "link"),
    ({"deep_link": "brain://chat/c2"}, "job:news", "briefing", "chat", "link"),
    # …unless the chat could not be written: the text is the notification, Second Brain shows it
    ({"deep_link": "brain://today"}, "job:briefing", "briefing", "brain", "link"),
    ({"deep_link": "brain://news"}, "job:news", "briefing", "brain", "link"),
    # pinned by the table, whatever the link
    ({}, "timer", "reminder", "chat", "source"),
    ({"deep_link": "brain://tasks/list/x"}, "tasks:shared", "message", "tasks", "source"),
    ({}, "note-reminder", "reminder", "notes", "source"),
    ({}, "checkin", "reminder", "tasks", "source"),
    ({}, "proactive:infra", "job", "brain", "source"),
    ({}, "push:infra", "job", "brain", "source"),
    ({"deep_link": "brain://chat/c9"}, "chat_turn", "message", "chat", "source"),
    # explicit wins
    ({"app": "notes"}, "server", "job", "notes", "explicit"),
    # a source nobody listed: the documented fallback (link, then Second Brain)
    ({"deep_link": "brain://chat/c1"}, "brand-new-sender", "job", "chat", "link"),
    ({}, "brand-new-sender", "job", "brain", "default"),
])
def test_owner_table(payload, source, category, app, how):
    assert notify_owner.resolve(payload, source, category) == (app, how)
    assert notify.target_app(payload, source, category) == app


def test_approvals_app_can_be_changed_and_rolled_back(monkeypatch):
    monkeypatch.setenv("NOTIFY_APPROVALS_APP", "brain")
    assert notify.target_app({}, "mcp", "approval") == "brain"
    monkeypatch.delenv("NOTIFY_APPROVALS_APP")
    monkeypatch.setenv("NOTIFY_OWNERSHIP", "legacy")
    assert notify.target_app({"deep_link": "brain://approvals/x"}, "mcp", "approval") == "brain"
    assert notify.target_app({"deep_link": "brain://chat/c1"}, "job:briefing", "briefing") == "chat"


def _literal_sources():
    """Every `source="..."` written inside a call to notify()/notify.notify() in the server code."""
    found = {}
    for f in ASSIST.rglob("*.py"):
        txt = f.read_text(encoding="utf-8")
        for m in re.finditer(r"\bnotify(?:_mod)?\.notify\(|\bnotify\(", txt):
            window = txt[m.end():m.end() + 900]
            nxt = re.search(r"\bnotify(?:_mod)?\.notify\(|\bnotify\(", window)
            if nxt:
                window = window[:nxt.start()]
            for s in re.findall(r"""\bsource\s*=\s*f?["']([^"'{]+)""", window):
                found.setdefault(s, f.name)
    return found


def test_every_source_in_the_code_has_a_row():
    found = _literal_sources()
    assert len(found) > 15, "the scan found almost nothing: the regex broke"
    missing = {s: f for s, f in found.items() if notify_owner.source_row(s) is None}
    assert not missing, (f"sources with no row in notify_owner.OWNER_BY_SOURCE: {missing}. "
                         "Decide which app owns them (SPEC §769).")


# ── the single exit ─────────────────────────────────────────────────────────

def test_only_notify_talks_to_push_send_push():
    """checkins, shared lists and the widget/note refreshes used to call `push.send_push` themselves:
    no archive, no APNs, no Web Push. Now there is one door (`push.py` itself keeps its /test route)."""
    offenders = []
    for f in ASSIST.rglob("*.py"):
        if f.name in ("notify.py", "push.py"):
            continue
        for i, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            if re.search(r"\bpush\.send_push\(|\bsend_push\(", line) and not line.lstrip().startswith(("#", '"""')):
                offenders.append(f"{f.relative_to(ASSIST)}:{i}")
    assert not offenders, f"push.send_push outside notify.py: {offenders}"


def test_checkin_goes_through_notify_with_its_buttons(monkeypatch):
    sent = []

    async def fake_notify(uid, payload, channel=None, **kw):
        sent.append((uid, payload, channel, kw))
        return notify.DeliveryResult(user_id=uid, category="reminder", requested="push", delivered=True)

    async def no_direct(*a, **k):
        raise AssertionError("a check-in must not call push.send_push itself")
    monkeypatch.setattr(notify, "notify", fake_notify)
    monkeypatch.setattr(push, "send_push", no_direct)
    row = {"id": "ck1", "text": "Prendi la pastiglia"}
    r = run(checkins._deliver(checkins.Route("push", "alice", "alice"), row, "Prendi la pastiglia"))
    assert r["ok"] is True
    uid, payload, channel, kw = sent[0]
    assert uid == "alice" and channel == "push"
    assert kw["category"] == "reminder" and kw["source"] == "checkin" and kw["app"] == "tasks"
    assert kw["fallback"] is False                      # the person's own phone, never a WhatsApp
    assert payload["deep_link"] == "brain://checkin/ck1"
    assert [a["id"] for a in payload["checkin"]["actions"]] == ["yes", "snooze"]


def test_notify_keeps_the_checkin_buttons_in_the_push():
    clean = notify._clean_payload({"title": "Promemoria", "body": "x", "type": "reminder",
                                   "checkin": {"id": "ck1", "actions": [{"id": "yes", "label": "Sì"}]}},
                                  "reminder")
    assert clean["checkin"]["id"] == "ck1"


def test_send_data_is_silent_and_archives_nothing(monkeypatch):
    from assist import inbox
    calls = []

    async def fake_send(uid, payload, device_id=None, app=None, fallback=True):
        calls.append((uid, payload["type"], device_id, app, fallback))
        return {"sent": 1, "failed": 0, "results": [{"ok": True}], "app": app}
    monkeypatch.setattr(push, "send_push", fake_send)
    before = inbox.unread_count("alice")
    r = run(notify.send_data("alice", {"type": "refresh", "title": "ERI Note", "body": ""},
                             app="notes", device_id="phone-1"))
    assert r["sent"] == 1 and calls == [("alice", "refresh", "phone-1", "notes", False)]
    assert inbox.unread_count("alice") == before


# ── lock screen default ─────────────────────────────────────────────────────

def test_lock_screen_is_generic_by_default_and_full_on_request(monkeypatch):
    got = []

    async def fake_send(uid, payload, device_id=None, app=None, fallback=True):
        got.append(push.PushPayload(**{**payload, "app": app}).clean())
        return {"sent": 1, "failed": 0, "results": [{"ok": True}], "app": app, "app_fallback": False}
    monkeypatch.setattr(push, "send_push", fake_send)
    msg = {"title": "ERI ha risposto", "body": "testo privato", "deep_link": "brain://chat/c1"}
    run(notify.notify("alice", msg, channel="push", category="message", source="chat_turn"))
    assert "lock" not in got[-1]                        # clients keep the text private until unlock
    monkeypatch.setenv("NOTIFY_LOCKSCREEN", "full")
    run(notify.notify("alice", msg, channel="push", category="message", source="chat_turn"))
    assert got[-1]["lock"] == "public"
    # a work space is never shown in full on the lock screen
    run(notify.notify("alice", msg, channel="push", category="message", source="chat_turn",
                      space={"id": "ws_1", "name": "Lavoro"}))
    assert "lock" not in got[-1]


def test_a_timer_is_readable_on_the_lock_screen_even_with_the_generic_default(monkeypatch):
    got = []

    async def fake_send(uid, payload, device_id=None, app=None, fallback=True):
        got.append(push.PushPayload(**{**payload, "app": app}).clean())
        return {"sent": 1, "failed": 0, "results": [{"ok": True}], "app": app, "app_fallback": False}
    monkeypatch.setattr(push, "send_push", fake_send)
    run(notify.notify("alice", {"title": "Timer finito", "body": "Pasta"}, channel="push",
                      category="reminder", source="timer", app="chat"))
    assert got[-1]["lock"] == "public"


def test_call_notes_belong_to_eri_phone():
    """The notes of the calls the server processed are ERI Phone's (it produced the recordings), not ERI Brain's."""
    assert notify_owner.resolve({"deep_link": "brain://calls/c1"}, "calls", "message") == ("phone", "source")
    assert "phone" in notify_owner.APPS
