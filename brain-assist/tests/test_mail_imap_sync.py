# SPDX-License-Identifier: MPL-2.0
"""IMAP IDLE, CONDSTORE and QRESYNC in the read adapter (ERI Mail M3, docs/dev/eri-mail-m3-plan.md). Every capability is checked
first and every one has a fallback: a server that announces nothing extra behaves exactly as before. Invented mail only."""
import asyncio
import imaplib
import json
import socket
import threading

import pytest

from assist import mail_triage
from assist.mailclient import backend as B
from assist.mailclient.adapters import imap as I
from assist.mailclient.adapters import gmail_imap as GI
from _mailfakes import FakeImap, make_eml


def run(c):
    return asyncio.run(c)


def build(caps=(), n=4):
    f = FakeImap()
    for u in range(1, n + 1):
        f.add("INBOX", u, make_eml(subject=f"m{u}", msgid=f"<m{u}@example.com>"), flags=("\\Seen",))
    f.caps_extra = caps
    connects = []

    def connect(cfg):
        connects.append(1)
        return f
    ad = I.ImapAdapter(I.ImapConfig("imap.example.org", login="x", password="y"), connect=connect)
    return f, ad, connects


def ids(*uids, uv=7):
    return [f"i:{I._fh('INBOX')}.{uv}.{u}" for u in uids]


# ── CONDSTORE / QRESYNC ─────────────────────────────────────────────────────

def test_a_server_with_nothing_extra_gets_the_old_cursor_and_no_new_commands():
    f, ad, _ = build()
    c0 = run(ad.changes(None))
    assert json.loads(c0.cursor) == {"uv": 7, "next": 5}
    f.add("INBOX", 5, make_eml(subject="new", msgid="<n5@example.com>"), flags=())
    f.change_flags("INBOX", 1, ())                       # a flag change nobody can see without CONDSTORE
    c1 = run(ad.changes(c0.cursor))
    assert c1.added == ids(5) and c1.updated == [] and c1.removed == []
    assert not [x for x in f.log if x.startswith("ENABLE")]
    assert not any(x == ["changedsince", 1] or (isinstance(x, list) and x and x[0] == "changedsince") for x in f.fetches)


def test_condstore_reports_flags_changed_elsewhere_without_reading_a_message():
    f, ad, _ = build(("CONDSTORE",))
    c0 = run(ad.changes(None))
    assert json.loads(c0.cursor)["ms"] == f.modseq
    f.change_flags("INBOX", 2, ("\\Seen", "\\Flagged"))
    f.change_flags("INBOX", 3, ())
    c1 = run(ad.changes(c0.cursor))
    assert sorted(c1.updated) == sorted(ids(2, 3)) and not c1.removed and not c1.added and not c1.reset
    assert all(x[0] == "changedsince" for x in f.fetches), f.fetches        # no envelope or body was fetched
    assert run(ad.changes(c1.cursor)).updated == []                         # and the next look is quiet
    assert not [x for x in f.log if x.startswith("ENABLE")]                  # CONDSTORE alone needs no ENABLE


def test_qresync_reports_expunges_and_asks_the_server_to_enable_it_once():
    f, ad, _ = build(("ENABLE", "CONDSTORE", "QRESYNC"))
    c0 = run(ad.changes(None))
    f.expunge_msg("INBOX", 2)
    f.change_flags("INBOX", 3, ("\\Seen", "\\Answered"))
    c1 = run(ad.changes(c0.cursor))
    assert c1.removed == ids(2) and c1.updated == ids(3)
    f.expunge_msg("INBOX", 4)
    c2 = run(ad.changes(c1.cursor))
    assert c2.removed == ids(4)
    assert f.enabled == ["QRESYNC"]


def test_a_cursor_from_before_modseq_existed_still_works_and_catches_up():
    f, ad, _ = build(("CONDSTORE",))
    old = json.dumps({"uv": 7, "next": 5})
    c = run(ad.changes(old))
    assert not c.reset and c.updated == [] and json.loads(c.cursor)["ms"] == f.modseq
    f.change_flags("INBOX", 1, ())
    assert run(ad.changes(c.cursor)).updated == ids(1)


def test_a_new_uidvalidity_is_a_reset_even_with_condstore():
    f, ad, _ = build(("CONDSTORE", "QRESYNC", "ENABLE"))
    c0 = run(ad.changes(None))
    f.folders["INBOX"]["uv"] = 99
    r = run(ad.changes(c0.cursor))
    assert r.reset and json.loads(r.cursor)["uv"] == 99


def test_too_many_changes_ask_for_a_resync_instead_of_hundreds_of_reads(monkeypatch):
    monkeypatch.setattr(I, "MAX_CHANGED", 2)
    f, ad, _ = build(("CONDSTORE",), n=6)
    c0 = run(ad.changes(None))
    for u in (1, 2, 3):
        f.change_flags("INBOX", u, ())
    assert run(ad.changes(c0.cursor)).reset is True


def test_new_mail_and_flag_changes_arrive_together():
    f, ad, _ = build(("CONDSTORE",))
    c0 = run(ad.changes(None))
    f.add("INBOX", 5, make_eml(subject="new", msgid="<n5@example.com>"), flags=())
    f.change_flags("INBOX", 1, ())
    c1 = run(ad.changes(c0.cursor))
    assert c1.added == ids(5) and c1.updated == ids(1)


def test_the_guard_lets_through_only_the_two_sync_forms():
    g = I.ReadGuard(FakeImap())
    g._c.folders["INBOX"]["msgs"][1] = (make_eml(), [])
    g.select('"INBOX"', readonly=True)
    g.uid("FETCH", "1:3", "(UID FLAGS) (CHANGEDSINCE 5 VANISHED)")
    for bad in ("(UID FLAGS) (CHANGEDSINCE 5) BODY[]", "(BODY[]) (CHANGEDSINCE 5)", "(UID FLAGS) (CHANGEDSINCE x)"):
        with pytest.raises(mail_triage.ReadOnlyViolation):
            g.uid("FETCH", "1:3", bad)
    with pytest.raises(mail_triage.ReadOnlyViolation):
        g.uid("FETCH", "1:3", "(UID FLAGS)", "(CHANGEDSINCE 5)")        # an extra argument is not the fetch we vetted
    with pytest.raises(mail_triage.ReadOnlyViolation):
        g.enable("UTF8=ACCEPT")
    with pytest.raises(mail_triage.ReadOnlyViolation):
        g.status('"INBOX"', "(HIGHESTMODSEQ MESSAGES) X")


# ── IDLE ────────────────────────────────────────────────────────────────────

def test_idle_is_only_offered_when_the_server_announces_it():
    f, ad, _ = build()
    assert run(ad.idle_supported()) is False
    f2, ad2, _ = build(("IDLE",))
    assert run(ad2.idle_supported()) is True
    with pytest.raises(B.MailError) as ei:
        run(ad.idle_wait(10))                                   # asked anyway: a clean refusal, not a hang
    assert ei.value.code == "mail.unsupported"


def test_idle_says_changed_or_quiet_and_never_waits_longer_than_25_minutes():
    f, ad, _ = build(("IDLE",))
    f.idle_events = [False, True]
    assert run(ad.idle_wait(30)) is False
    assert run(ad.idle_wait(99999)) is True
    assert f.idle_seconds == [30, I.IDLE_MAX_S] and I.IDLE_MAX_S < 29 * 60
    assert f.selected == "INBOX" and f.readonly is True
    assert "SELECT" not in f.log


def test_a_broken_idle_connection_is_dropped_and_the_next_wait_reconnects():
    f, ad, connects = build(("IDLE",))
    f.idle_drop = 1
    with pytest.raises(B.MailError) as ei:
        run(ad.idle_wait(10))
    assert ei.value.code == "mail.unreachable"
    assert run(ad.idle_wait(10)) is False
    assert len(connects) == 2 and ad._idle_failures == 0


def test_idle_does_not_block_reads_on_the_shared_connection():
    f, ad, _ = build(("IDLE",))
    started, release = threading.Event(), threading.Event()
    orig = f.idle_wait

    def slow(seconds):
        started.set()
        release.wait(5)
        return orig(seconds)
    f.idle_wait = slow
    out = {}
    t = threading.Thread(target=lambda: out.update(v=run(ad.idle_wait(10))))
    t.start()
    assert started.wait(5)
    got = run(asyncio.wait_for(ad.changes(None), 3))             # would time out if both shared one lock
    assert got.cursor
    release.set()
    t.join(5)
    assert "v" in out


def test_gmail_over_imap_never_idles():
    ad = GI.GmailImapAdapter("owner", "acc1", email="owner@example.com")
    assert run(ad.idle_supported()) is False
    with pytest.raises(B.MailError):
        run(ad.idle_wait(5))


def test_reconnect_delay_grows_is_capped_and_jittered():
    lo = [I.reconnect_delay(n, lambda: 0.0) for n in (1, 2, 3, 20)]
    hi = [I.reconnect_delay(n, lambda: 1.0) for n in (1, 2, 3, 20)]
    assert lo == [1.5, 3.0, 6.0, 225.0] and hi == [2.5, 5.0, 10.0, 375.0]


# ── the real wire exchange of IDLE/DONE, against a scripted server on a socket pair ──

class WireClient:
    """Just enough of imaplib's surface for `_imaplib_idle`: tags, send, readline, sock."""

    def __init__(self, sock):
        self.sock = sock
        self._f = sock.makefile("rb")
        self._n = 0

    def _new_tag(self):
        self._n += 1
        return b"A%03d" % self._n

    def send(self, data):
        self.sock.sendall(data)

    def readline(self):
        return self._f.readline()


def serve(script):
    a, b = socket.socketpair()
    seen = []

    def server():
        f = b.makefile("rb")
        line = f.readline()
        seen.append(line)
        b.sendall(b"+ idling\r\n")
        script(b)
        seen.append(f.readline())                                # DONE
        b.sendall(line.split()[0] + b" OK IDLE terminated\r\n")
    t = threading.Thread(target=server, daemon=True)
    t.start()
    return WireClient(a), seen, t, b


def test_idle_over_a_socket_sends_idle_then_done_and_sees_exists():
    c, seen, t, _b = serve(lambda b: b.sendall(b"* 5 EXISTS\r\n"))
    assert I._imaplib_idle(c, 5) is True
    t.join(5)
    assert [x.strip() for x in seen] == [b"A001 IDLE", b"DONE"]


def test_idle_over_a_socket_times_out_quietly():
    c, seen, t, _b = serve(lambda b: None)
    assert I._imaplib_idle(c, 1) is False
    t.join(5)
    assert [x.strip() for x in seen] == [b"A001 IDLE", b"DONE"]


def test_idle_refused_by_the_server_is_an_error():
    a, b = socket.socketpair()
    b.sendall(b"A001 NO IDLE not allowed now\r\n")
    with pytest.raises(imaplib.IMAP4.error):
        I._imaplib_idle(WireClient(a), 1)
