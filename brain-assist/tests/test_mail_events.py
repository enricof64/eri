# SPDX-License-Identifier: MPL-2.0
"""ERI Mail M3: the event log, the SSE stream, `new_mail` through notify() with quiet hours, and the watcher of the worker.
Invented mail only; no network, no real mailbox."""
import asyncio
import base64
import json
import os
import secrets
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from assist import notify
from assist.mailclient import backend as B, events, service as V, store as S, watch
from assist.mailclient.adapters import imap as I
from _mailbackend import FakeBackend


def run(c):
    return asyncio.new_event_loop().run_until_complete(c)


@pytest.fixture
def st(tmp_path, monkeypatch):
    kf = tmp_path / "key"
    kf.write_text(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode() + "\n")
    os.chmod(kf, 0o600)
    monkeypatch.setenv("MAIL_STORE_ALLOW_ROOTFS", "1")
    monkeypatch.setenv("MAIL_STORE_MIN_FREE_GB", "0")
    monkeypatch.setenv("MAIL_STORE_KEY_FILE", str(kf))
    monkeypatch.setenv("MAIL_STORE_DIR", str(tmp_path / "store"))
    s = S.MailStore("erin", "box", own=["owner@example.test"])
    yield s
    s.close()


def now_dt():
    return datetime.now(timezone.utc)


def box(label="Home"):
    return SimpleNamespace(user="erin", id="box", address="owner@example.test", label=label, provider="imap", window_days=None,
                           is_file=False, supported=True, acc=SimpleNamespace(twin=None))


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setenv("MAIL_EVENTS_ENABLED", "1")
    monkeypatch.setenv("MAIL_NOTIFY_NEW", "1")
    sent = []

    async def fake_notify(user, payload, *a, **kw):
        sent.append((user, payload, kw))
        return SimpleNamespace(error=None)
    monkeypatch.setattr(notify, "notify", fake_notify)
    monkeypatch.setattr(events, "in_quiet", lambda user, now=None: False)
    return sent


def wire(monkeypatch, st, be, bx):
    monkeypatch.setattr(V, "mode_of", lambda _b: ("index", None))
    monkeypatch.setattr(V, "store_for", lambda _b: st)
    monkeypatch.setattr(V, "backend_for", lambda _b: be)


def kinds(st):
    return [(e["kind"], e["n"]) for e in events.since(st, 0)]


# ── the log ─────────────────────────────────────────────────────────────────

def test_the_log_keeps_counts_only_and_is_cut(st, monkeypatch):
    monkeypatch.setattr(events, "KEEP", 5)
    for i in range(9):
        events.record(st, "new_mail", i)
    rows = events.since(st, 0)
    assert [r["n"] for r in rows] == [4, 5, 6, 7, 8] and set(rows[0]) == {"seq", "ts", "kind", "n"}
    assert events.last_seq(st) == 9 and events.since(st, 7)[0]["seq"] == 8
    with pytest.raises(ValueError):
        events.record(st, "subject:secret")


def test_off_by_default_nothing_is_recorded_or_sent(st, monkeypatch):
    be = FakeBackend(2)
    monkeypatch.delenv("MAIL_EVENTS_ENABLED", raising=False)
    wire(monkeypatch, st, be, box())
    run(V.sync(box(), force=True))
    be.add("f:new", when=now_dt())
    run(V.sync(box(), force=True))
    assert not st.meta.execute("SELECT name FROM sqlite_master WHERE name='event'").fetchall()


# ── what counts as new mail ─────────────────────────────────────────────────

def test_only_an_incremental_pass_announces_and_only_fresh_unread_mail_counts(st, monkeypatch, on):
    be = FakeBackend(0)
    for i in range(3):
        be.add(f"f:{i}", when=now_dt() - timedelta(minutes=10 + i))
    wire(monkeypatch, st, be, box())
    run(V.sync(box(), force=True))                                       # the first fill: three unread messages, no announcement
    assert [k for k in kinds(st) if k[0] == "new_mail"] == [] and on == []
    be.add("f:read", when=now_dt(), seen=True)                           # read elsewhere: not news
    be.add("f:mine", when=now_dt(), frm="Owner <owner@example.test>")    # sent by the person
    be.add("f:old", when=now_dt() - timedelta(days=9))                   # an old message that merely arrived now
    run(V.sync(box(), force=True))
    assert [k for k in kinds(st) if k[0] == "new_mail"] == [] and on == []
    be.add("f:a", when=now_dt())
    be.add("f:b", when=now_dt())
    run(V.sync(box(), force=True))
    assert [k for k in kinds(st) if k[0] == "new_mail"] == [("new_mail", 2)]
    assert ("changed", int(st.get_state("version"))) in kinds(st)
    assert len(on) == 1
    user, payload, kw = on[0]
    assert user == "erin" and payload["body"] == "2 new mails" and kw["app"] == "mail" and kw["category"] == "message" and kw["immediate"] is True
    assert kw["app_fallback"] is False                                                   # never shown as an ERI Brain notification
    assert payload["deep_link"].startswith("brain://mail?mailbox=")                      # an opaque id only
    blob = json.dumps(payload) + json.dumps(kinds(st))
    assert "Invented subject" not in blob and "anna@example.test" not in blob          # counts only, no sender or subject


def test_a_reset_relisting_never_announces(st, monkeypatch, on):
    be = FakeBackend(0)
    be.add("f:0", when=now_dt())
    wire(monkeypatch, st, be, box())
    run(V.sync(box(), force=True))
    real = be.changes

    async def stale(since):
        c = await real(since)
        return B.Changes(cursor=c.cursor, reset=True)
    be.changes = stale
    be.add("f:1", when=now_dt())
    run(V.sync(box(), force=True))
    assert [k for k in kinds(st) if k[0] == "new_mail"] == [] and on == []


def test_quiet_hours_hold_the_push_and_one_summary_follows(st, monkeypatch, on):
    be = FakeBackend(0)
    be.add("f:0", when=now_dt())
    wire(monkeypatch, st, be, box())
    run(V.sync(box(), force=True))
    monkeypatch.setattr(events, "in_quiet", lambda user, now=None: True)
    be.add("f:1", when=now_dt())
    be.add("f:2", when=now_dt())
    run(V.sync(box(), force=True))
    assert on == [] and [k for k in kinds(st) if k[0] == "new_mail"] == [("new_mail", 2)]      # the event is not held, the push is
    be.add("f:3", when=now_dt())
    run(V.sync(box(), force=True))
    assert on == []
    monkeypatch.setattr(events, "in_quiet", lambda user, now=None: False)
    run(V.sync(box(), force=True))                                       # nothing new, but something is held: one summary
    assert len(on) == 1 and on[0][1]["body"] == "3 new mails"
    run(V.sync(box(), force=True))
    assert len(on) == 1


def test_the_push_switch_is_separate_from_the_events_switch(st, monkeypatch, on):
    monkeypatch.delenv("MAIL_NOTIFY_NEW", raising=False)
    be = FakeBackend(0)
    be.add("f:0", when=now_dt())
    wire(monkeypatch, st, be, box())
    run(V.sync(box(), force=True))
    be.add("f:1", when=now_dt())
    run(V.sync(box(), force=True))
    assert [k for k in kinds(st) if k[0] == "new_mail"] == [("new_mail", 1)] and on == []


def test_quiet_hours_use_the_digest_window(monkeypatch):
    monkeypatch.undo()
    monkeypatch.setattr(notify, "user_section", lambda uid, name: {"quiet": ["22:00", "07:00"]} if name == "digest" else {})
    monkeypatch.setenv("NOTIFY_TZ", "UTC")
    night = datetime(2026, 12, 24, 23, 30, tzinfo=timezone.utc).timestamp()
    noon = datetime(2026, 12, 24, 12, 0, tzinfo=timezone.utc).timestamp()
    assert events.in_quiet("erin", night) is True and events.in_quiet("erin", noon) is False


def test_a_reauth_is_one_event_per_transition(st, monkeypatch, on):
    be = FakeBackend(1)

    async def bad(since):
        raise B.MailError("mail.needs_reauth")
    wire(monkeypatch, st, be, box())
    run(V.sync(box(), force=True))
    be.changes = bad
    run(V.sync(box(), force=True))
    run(V.sync(box(), force=True))
    assert [k for k in kinds(st) if k[0] == "needs_reauth"] == [("needs_reauth", 0)]


# ── the stream ──────────────────────────────────────────────────────────────

async def collect(gen):
    return [x async for x in gen]


def frames_of(chunks):
    return [c for c in chunks if c.startswith(("event:", "id:"))]


def stream_of(stores, last=None, **kw):
    async def gone():
        return False

    async def nosleep(_s):
        return None
    return collect(events.stream("erin", stores, last, gone=gone, sleep=nosleep, **kw))


def test_the_stream_starts_at_now_then_delivers_what_comes(st):
    events.record(st, "new_mail", 9)                                       # before the client came: not replayed

    async def stores():
        return {"box": st}
    calls = []
    orig = events.since

    def since_spy(s, seq, limit=100):
        calls.append(seq)
        if len(calls) == 2:
            events.record(st, "new_mail", 3)
        return orig(s, seq, limit)
    events.since = since_spy
    try:
        out = run(stream_of(stores, max_polls=3))
    finally:
        events.since = orig
    assert out[0] == "retry: 5000\n\n"
    assert out[1].startswith("event: ready\n") or "event: ready" in out[1]
    news = [c for c in out if "new_mail" in c]
    assert len(news) == 1 and '"n":3' in news[0] and '"mailbox":"box"' in news[0] and "id: " in news[0]


def test_last_event_id_replays_exactly_what_was_missed(st):
    for n in (1, 2, 3):
        events.record(st, "new_mail", n)
    eid = events.encode_id({"box": 1})
    assert events.decode_id(eid) == {"box": 1} and events.decode_id("not-base64!!") is None and events.decode_id(None) is None

    async def stores():
        return {"box": st}
    out = run(stream_of(stores, events.decode_id(eid), max_polls=1))
    got = [json.loads(c.split("data: ")[1].split("\n")[0])["n"] for c in out if "new_mail" in c]
    assert got == [2, 3]


def test_a_quiet_stream_sends_a_heartbeat_and_a_gone_client_ends_it(st):
    async def stores():
        return {"box": st}
    t = [0.0]

    def clock():
        t[0] += 10.0
        return t[0]
    out = run(collect(events.stream("erin", stores, None, gone=_never, sleep=_nosleep, clock=clock, max_polls=4, heartbeat_s=15)))
    assert ": hb\n\n" in out

    async def left():
        return True
    assert run(collect(events.stream("erin", stores, None, gone=left, sleep=_nosleep))) == ["retry: 5000\n\n"]


async def _never():
    return False


async def _nosleep(_s):
    return None


# ── the watcher ─────────────────────────────────────────────────────────────

class Idler:
    """A backend that idles: `idle_wait` answers from a script, a MailError in it is a broken connection."""
    caps = B.CAPS_READ | {"meta_by_id"}

    def __init__(self, script):
        self.script = list(script)
        self.waited = []

    async def idle_supported(self):
        return True

    async def idle_wait(self, s):
        self.waited.append(s)
        x = self.script.pop(0)
        if isinstance(x, B.MailError):
            raise x
        return x


def ticking():
    t = [0.0]

    def clock():
        t[0] += 10.0                                                           # every round «took» ten seconds: no minimum-gap sleep
        return t[0]
    return clock


def watch_with(monkeypatch, be, states):
    syncs = []

    async def fake_sync(b, force=False):
        syncs.append(force)
        return {"state": states.pop(0) if states else "idle"}
    monkeypatch.setattr(V, "sync", fake_sync)
    monkeypatch.setattr(V, "backend_for", lambda b: be)
    sleeps = []

    async def sleep(s):
        sleeps.append(s)
    return syncs, sleeps, sleep


def test_the_watcher_syncs_then_idles_and_syncs_again(monkeypatch):
    be = Idler([True, False, True])
    syncs, sleeps, sleep = watch_with(monkeypatch, be, [])
    n = run(watch.watch_box(box(), stop=lambda: False, sleep=sleep, max_rounds=3, clock=lambda: 0.0))
    assert n == 3 and syncs == [True, True, True] and be.waited == [I.IDLE_MAX_S] * 3
    assert sleeps == [watch.MIN_GAP_S] * 3                                 # an IDLE that answers at once still leaves a gap between syncs


def test_the_watcher_backs_off_with_jitter_when_the_connection_breaks(monkeypatch):
    be = Idler([B.MailError("mail.unreachable"), B.MailError("mail.unreachable"), True])
    syncs, sleeps, sleep = watch_with(monkeypatch, be, [])
    run(watch.watch_box(box(), stop=lambda: False, sleep=sleep, rand=lambda: 0.5, max_rounds=3, clock=ticking()))
    assert [round(s) for s in sleeps] == [2, 4]


def test_a_failing_sync_backs_off_and_a_good_one_resets_it(monkeypatch):
    be = Idler([True])
    syncs, sleeps, sleep = watch_with(monkeypatch, be, ["error", "error", "idle"])
    run(watch.watch_box(box(), stop=lambda: False, sleep=sleep, rand=lambda: 0.5, max_rounds=3, clock=ticking()))
    assert [round(s) for s in sleeps] == [2, 4]


def test_without_idle_the_watcher_polls_at_the_provider_pace(monkeypatch):
    class Plain:
        caps = B.CAPS_READ
    syncs, sleeps, sleep = watch_with(monkeypatch, Plain(), [])
    run(watch.watch_box(box(), stop=lambda: False, sleep=sleep, max_rounds=2, clock=ticking()))
    assert sleeps == [120.0, 120.0]
    g = box()
    g.provider = "gmail_api"
    syncs, sleeps, sleep = watch_with(monkeypatch, Plain(), [])
    run(watch.watch_box(g, stop=lambda: False, sleep=sleep, max_rounds=1, clock=ticking()))
    assert sleeps == [45.0]


def test_a_mailbox_switched_to_live_ends_its_watcher(monkeypatch):
    syncs, sleeps, sleep = watch_with(monkeypatch, Idler([]), ["live"])
    assert run(watch.watch_box(box(), stop=lambda: False, sleep=sleep, max_rounds=5)) == 1


def test_the_watcher_is_off_by_default(monkeypatch):
    monkeypatch.delenv("MAIL_WATCH_ENABLED", raising=False)
    assert watch.enabled() is False
    monkeypatch.setenv("MAIL_WATCH_ENABLED", "1")
    assert watch.enabled() is True
