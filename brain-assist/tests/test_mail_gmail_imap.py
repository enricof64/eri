# SPDX-License-Identifier: MPL-2.0
"""Gmail over IMAP + OAuth (read only), against a fake IMAP speaker on loopback and a fake token provider.
No real Google, no real mail: invented people at example.com. Hostile server behaviour included."""
import asyncio
import json
import logging
import os
import ssl
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0, os.path.dirname(__file__))
from _gmailimapfake import eml, seeded  # noqa: E402

from assist import gmail_errors, gmail_imap_token, mail_triage  # noqa: E402
from assist.mailclient import backend as B  # noqa: E402
from assist.mailclient import query as Q  # noqa: E402
from assist.mailclient.adapters import gmail_imap as G  # noqa: E402

M1, T1, M2, T2, M3, M4 = 1111111111111111111, 2222222222222222222, 3333333333333333333, 4444444444444444444, 5555555555555555555, 6666666666666666666


def run(c):
    return asyncio.run(c)


class Tokens:
    def __init__(self, srv, seq=None):
        self.srv, self.calls, self.seq = srv, [], list(seq or [])

    async def __call__(self, fresh):
        self.calls.append(fresh)
        return self.seq.pop(0) if self.seq else self.srv.state.token


@pytest.fixture
def srv():
    f = seeded()
    with f:
        yield f


@pytest.fixture(autouse=True)
def _clean():
    G._LIVE.clear()
    gmail_imap_token.reset()
    yield
    G._LIVE.clear()


def adapter(srv, tokens=None, **kw):
    tk = tokens or Tokens(srv)
    ad = G.GmailImapAdapter("erin", "acc1", email="owner@example.com", token_provider=tk, client_factory=srv.factory, **kw)
    ad.tokens = tk
    return ad


def hexid(n):
    return "g:" + format(n, "x")


# ── sign-in ──────────────────────────────────────────────────────────────────

def test_xoauth2_sign_in_sends_the_token_and_reads_only(srv):
    ad = adapter(srv)
    page = run(ad.list(B.Scope(container=""), None, 10))
    assert srv.state.tokens_seen == ["tok-1"] and len(page.items) == 4
    used = set(srv.state.log)
    assert used <= {"CAPABILITY", "AUTHENTICATE", "ENABLE", "LIST", "STATUS", "EXAMINE", "UID SEARCH", "UID FETCH", "LOGOUT"}, used
    assert "SELECT" not in used and not any(w in " ".join(used) for w in ("STORE", "EXPUNGE", "APPEND", "COPY", "MOVE"))
    ad.close()


def test_oauthbearer_is_available_and_works(srv):
    ad = adapter(srv, mechanism="OAUTHBEARER")
    assert len(run(ad.list(B.Scope(), None, 10)).items) == 4
    p = G.oauthbearer_payload("owner@example.com", "tok-1").decode()
    assert p.startswith("n,a=owner@example.com,\x01host=imap.gmail.com\x01port=993\x01auth=Bearer tok-1")


def test_a_refused_token_is_renewed_once_then_it_works(srv):
    srv.state.token = "tok-2"
    tk = Tokens(srv, seq=["stale-token"])           # first call hands out a stale token, the fresh one is right
    ad = adapter(srv, tk)
    assert len(run(ad.list(B.Scope(), None, 10)).items) == 4
    assert tk.calls == [False, True] and srv.state.tokens_seen == ["stale-token", "tok-2"]


def test_two_refusals_are_a_login_failure_not_a_loop(srv):
    srv.state.reject_tokens = 5
    ad = adapter(srv)
    with pytest.raises(B.MailError) as ei:
        run(ad.list(B.Scope(), None, 10))
    assert ei.value.code == "mail.login_failed" and len(srv.state.tokens_seen) == 2
    assert ad._g is None and not G._LIVE                       # nothing left open or counted


def test_too_many_connections_is_rate_limited_and_not_retried(srv):
    srv.state.busy = True
    ad = adapter(srv)
    with pytest.raises(B.MailError) as ei:
        run(ad.list(B.Scope(), None, 10))
    assert ei.value.code == "mail.rate_limited" and len(srv.state.tokens_seen) == 1


def test_a_garbage_challenge_does_not_hang_or_crash(srv):
    srv.state.reject_tokens, srv.state.hostile = 5, "bad_challenge"
    with pytest.raises(B.MailError) as ei:
        run(adapter(srv).list(B.Scope(), None, 10))
    assert ei.value.code in ("mail.login_failed", "mail.provider")


def test_token_errors_become_mail_errors_without_the_token():
    async def nope(fresh):
        raise gmail_errors.NeedsReauth("Google no longer accepts this connection")
    ad = G.GmailImapAdapter("erin", "acc1", email="owner@example.com", token_provider=nope, client_factory=lambda: None)
    with pytest.raises(B.MailError) as ei:
        run(ad.folders())
    assert ei.value.code == "mail.needs_reauth"

    async def off(fresh):
        raise gmail_errors.NotEnabled("not enabled")
    ad = G.GmailImapAdapter("erin", "acc1", email="owner@example.com", token_provider=off, client_factory=lambda: None)
    with pytest.raises(B.MailError) as ei:
        run(ad.folders())
    assert ei.value.code == "mail.not_enabled"


def test_payload_refuses_injection_and_non_ascii():
    for user, tok in (("a@example.com\x01x", "t"), ("a@example.com", "t\x01auth=Bearer x"), ("a@example.com", "t\r\nA1 LOGOUT"),
                      ("é@example.com", "t"), ("a@example.com", "tök"), ("", "t"), ("a@example.com", ""), ("a@example.com", "t" * 5000)):
        with pytest.raises(B.MailError):
            G.xoauth2_payload(user, tok)
    with pytest.raises(B.MailError):
        G.oauthbearer_payload("a,b@example.com", "t")
    assert G.xoauth2_payload("a@example.com", "T") == b"user=a@example.com\x01auth=Bearer T\x01\x01"


def test_host_is_pinned_and_tls_is_verified(monkeypatch):
    seen = {}

    class Dummy:
        def __init__(self, *a, **k):
            seen["a"], seen["k"] = a, k
    monkeypatch.setattr(G, "_BoundedSSL", Dummy)
    G._default_factory()
    assert seen["a"] == ("imap.gmail.com", 993) and seen["k"]["ssl_context"].verify_mode == ssl.CERT_REQUIRED
    assert seen["k"]["ssl_context"].check_hostname is True
    import inspect
    assert "host" not in inspect.signature(G.GmailImapAdapter.__init__).parameters    # nothing can redirect the token


# ── the guard ────────────────────────────────────────────────────────────────

def test_the_guard_lets_through_only_what_a_reader_needs():
    class C:
        def __init__(self):
            self.sent = []

        def uid(self, *a):
            self.sent.append(a)
            return "OK", []

        def status(self, *a):
            self.sent.append(a)
            return "OK", []

        def enable(self, c):
            self.sent.append(("ENABLE", c))
            return "OK", []
    c = C()
    g = G.GmailReadGuard(c)
    g.uid("FETCH", "1", "(UID X-GM-MSGID X-GM-THRID X-GM-LABELS FLAGS BODY.PEEK[HEADER.FIELDS (FROM)])")
    g.uid("FETCH", "1:3", "(UID X-GM-MSGID) (CHANGEDSINCE 12)")
    g.uid("SEARCH", "X-GM-MSGID", "5")
    g.status('"X"', "(MESSAGES UIDNEXT UIDVALIDITY HIGHESTMODSEQ)")
    g.enable("condstore")
    n = len(c.sent)
    for bad in (("FETCH", "1", "(BODY[])"), ("FETCH", "1", "(RFC822)"), ("FETCH", "1", "(UID X-GM-FOO)"),
                ("FETCH", "1", "(UID) (CHANGEDSINCE 1) extra"), ("FETCH", "1", "(UID) (UNCHANGEDSINCE 1)"),
                ("FETCH", "1", "(UID)", "(CHANGEDSINCE 1)"), ("FETCH", "1", "(UID)", "(CHANGEDSINCE 1)", "x"), ("STORE", "1", "+FLAGS", "(\\Deleted)"), ("COPY", "1", "X"),
                ("EXPUNGE",), ("MOVE", "1", "Trash")):
        with pytest.raises(mail_triage.ReadOnlyViolation):
            g.uid(*bad)
    with pytest.raises(mail_triage.ReadOnlyViolation):
        g.status('"X"', "(MESSAGES) FOO")
    with pytest.raises(mail_triage.ReadOnlyViolation):
        g.enable("QRESYNC")
    for name in ("store", "expunge", "append", "delete", "copy", "create", "rename"):
        with pytest.raises(mail_triage.ReadOnlyViolation):
            getattr(g, name)
    with pytest.raises(mail_triage.ReadOnlyViolation):
        g.select("X", readonly=False)
    assert len(c.sent) == n


# ── folders and listing ──────────────────────────────────────────────────────

def test_folders_use_rest_ids_and_roles_never_localised_names(srv):
    srv.state.folders[3] = ('(\\HasNoChildren \\All)', '"[Gmail]/Tous les messages"')      # a French account
    srv.state.all_name = "[Gmail]/Tous les messages"
    f = {x.role: x for x in run(adapter(srv).folders())}
    assert f["all"].id == "" and f["inbox"].id == "INBOX" and f["sent"].id == "SENT" and f["spam"].id == "SPAM" and f["trash"].id == "TRASH"
    assert any(x.id == "Bills" and x.role == "none" for x in run(adapter(srv).folders()))
    assert all(x.kind == "label" for x in f.values()) and not any("[Gmail]" == x.name for x in f.values())
    assert f["all"].total == 4 and f["inbox"].total == 2


def test_no_all_mail_is_said_plainly(srv):
    srv.state.folders = [x for x in srv.state.folders if "All" not in x[0]]
    with pytest.raises(B.MailError) as ei:
        run(adapter(srv).list(B.Scope(), None, 10))
    assert ei.value.code == "mail.not_found" and "All Mail" in str(ei.value)


def test_default_listing_is_the_whole_archive_with_rest_ids_and_mapped_labels(srv):
    page = run(adapter(srv).list(B.Scope(container=""), None, 10))
    ids = [e.id for e in page.items]
    assert ids == [hexid(M4), hexid(M3), hexid(M2), hexid(M1)]                    # All Mail order, newest UID first
    by = {e.id: e for e in page.items}
    inv, lunch, old = by[hexid(M1)], by[hexid(M2)], by[hexid(M4)]
    assert inv.containers == ["INBOX", "Bills"] and inv.seen is False and inv.subject == "Invoice December"
    assert inv.thread_id == format(T1, "x") and inv.gm_msgid == format(M1, "x") and inv.labels == ["\\Inbox", "Bills"]
    assert "IMPORTANT" in lunch.containers and lunch.seen is True and lunch.from_addr == "bruno@example.com"
    assert old.containers == [] and by[hexid(M3)].containers == ["SENT"]            # archived: no label, still mail
    assert inv.message_id == "<inv1@example.com>" and inv.snippet.startswith("Please pay")
    assert isinstance(inv.msg, mail_triage.Msg) and "\\Important" in lunch.msg.gm_labels and inv.msg.folder == "inbox"


def test_rest_id_and_dedup_key():
    assert G.rest_id(0xDEADBEEF) == "g:deadbeef" and G.msgid_of("g:deadbeef") == 0xDEADBEEF
    assert G.dedup_key("<A@Example.com>", "ABC") == "gm:abc" and G.dedup_key("<A@Example.com>") == "mid:<a@example.com>"
    assert G.dedup_key() == ""
    for bad in ("", "g:", "g:xyz", "i:abcd.1.2", "g:" + "f" * 17, "g:12 34", "g:-1", "../etc"):
        with pytest.raises(B.MailError):
            G.msgid_of(bad)


def test_ids_match_the_rest_adapter_shape(srv):
    from assist import gmail_api
    for e in run(adapter(srv).list(B.Scope(), None, 10)).items:
        assert gmail_api.ID_RX.match(e.id[2:]) and gmail_api.ID_RX.match(e.thread_id)


def test_paging_with_an_opaque_cursor_and_scope_binding(srv):
    ad = adapter(srv)
    sc = B.Scope(container="")
    p1 = run(ad.list(sc, None, 3))
    p2 = run(ad.list(sc, p1.next_cursor, 3))
    assert len(p1.items) == 3 and len(p2.items) == 1 and p2.next_cursor is None
    assert len({e.id for e in p1.items + p2.items}) == 4
    with pytest.raises(B.MailError) as ei:
        run(ad.list(B.Scope(container="INBOX"), p1.next_cursor, 3))
    assert ei.value.code == "mail.bad_cursor"


def test_inbox_sent_and_user_label_containers(srv):
    srv.state.sent.append(srv.state.all[2])
    ad = adapter(srv)
    assert [e.id for e in run(ad.list(B.Scope(container="INBOX"), None, 10)).items] == [hexid(M2), hexid(M1)]
    assert [e.id for e in run(ad.list(B.Scope(container="SENT"), None, 10)).items] == [hexid(M3)]
    assert [e.id for e in run(ad.list(B.Scope(container="Bills"), None, 10)).items] == [hexid(M1)]
    assert run(ad.sent_container()) == "SENT"
    for bad in ('x"y', "a\\b", "é", "L" * 300, "\n"):
        with pytest.raises(B.MailError):
            run(ad.list(B.Scope(container=bad), None, 10))


def test_spam_and_trash_are_not_in_the_archive(srv):
    assert run(adapter(srv).list(B.Scope(container="SPAM"), None, 10)).items == []
    assert not any("Spam" in e.id for e in run(adapter(srv).list(B.Scope(), None, 10)).items)
    from assist.mailclient import backfill
    folders = run(adapter(srv).folders())
    ids = asyncio.run(backfill.pick_containers(SimpleNamespace(folders=lambda: _async(folders)), {}))
    assert ids == [""]                                   # index mode: All Mail only


async def _async(v):
    return v


def test_search_uses_gmail_syntax_and_a_literal_for_non_ascii(srv):
    ad = adapter(srv)
    got = run(ad.search(Q.parse("invoice"), None, 10)).items
    assert [e.id for e in got] == [hexid(M1)]
    srv.state.add(eml(subject="Fattura elettrica èlettrica", msgid="<f5@example.com>", text="èlettrica"), 8888888888888888888, 9999999999999999999)
    got = run(ad.search(Q.parse("èlettrica"), None, 10)).items
    assert [e.subject for e in got] == ["Fattura elettrica èlettrica"]


def test_thread_is_the_gmail_thread_including_sent(srv):
    got = run(adapter(srv).thread(format(T2, "x")))
    assert [e.subject for e in got] == ["Lunch?", "Re: Lunch?"]
    for bad in ("", "xyz", "g:abc", "f" * 17, "1;2", "-1"):
        with pytest.raises(B.MailError):
            run(adapter(srv).thread(bad))


def test_message_text_raw_metadata_and_attachments(srv):
    srv.state.add(eml(subject="With file", msgid="<att@example.com>", text="See attached.", atts=[("a.bin", b"\x00\x01\x02" * 100)]),
                  1212121212121212121, 1313131313131313131)
    ad = adapter(srv)
    mid = hexid(1212121212121212121)
    m = run(ad.message(mid))
    assert m.envelope.id == mid and "See attached" in m.text and [a.name for a in m.attachments] == ["a.bin"]
    assert m.envelope.has_attachment and m.envelope.gm_msgid == format(1212121212121212121, "x")
    assert run(ad.message(mid, fetch="metadata")).envelope.subject == "With file"
    assert run(ad.raw(mid)).startswith(b"From:") or b"With file" in run(ad.raw(mid))
    data = b"".join(run(_collect(ad.attachment(mid, m.attachments[0].id))))
    assert data == b"\x00\x01\x02" * 100
    with pytest.raises(B.MailError) as ei:
        run(ad.message(hexid(42)))
    assert ei.value.code == "mail.not_found"


def _collect(agen):
    async def go():
        return [c async for c in agen]
    return go()


# ── sync ─────────────────────────────────────────────────────────────────────

def test_changes_added_updated_and_reset(srv):
    ad = adapter(srv)
    c0 = run(ad.changes(None))
    cur = json.loads(c0.cursor)
    assert cur["t"] == "gimap" and cur["uv"] == 11 and cur["next"] == 5 and cur["n"] == 4 and not c0.added and not c0.reset
    assert run(ad.changes(c0.cursor)).added == [] and not run(ad.changes(c0.cursor)).reset
    srv.state.add(eml(subject="New one", msgid="<n1@example.com>"), 1414141414141414141, 1515151515151515151)
    c1 = run(ad.changes(c0.cursor))
    assert c1.added == [hexid(1414141414141414141)] and not c1.reset and json.loads(c1.cursor)["next"] == 6
    srv.state.modseq += 1                                              # the person marked an old mail as read
    srv.state.all[0].flags, srv.state.all[0].modseq = ["\\Seen"], srv.state.modseq
    c2 = run(ad.changes(c1.cursor))
    assert c2.updated == [hexid(M1)] and c2.added == [] and not c2.reset


def test_an_expunge_or_a_foreign_or_renumbered_cursor_is_a_reset(srv):
    ad = adapter(srv)
    c0 = run(ad.changes(None))
    srv.state.all.pop()                                                 # something vanished: the count no longer adds up
    assert run(ad.changes(c0.cursor)).reset is True
    for foreign in ("500", "not json", json.dumps({"uv": 11, "next": 1}), json.dumps({"t": "gimap", "uv": 12, "next": 1}),
                    json.dumps(["x"]), json.dumps({"t": "gimap", "uv": 11, "next": "zz"})):
        assert run(ad.changes(foreign)).reset is True, foreign         # a REST history id, junk, or another folder generation


def test_ids_listing_and_estimate(srv):
    ad = adapter(srv)
    assert sorted(run(ad.ids(""))) == sorted(hexid(x) for x in (M1, M2, M3, M4))
    assert run(ad.ids("INBOX")) and run(ad.estimate()).messages == 4
    assert "id_listing" not in ad.caps and {"labels", "meta_by_id"} <= ad.caps          # no per-sync listing of a whole folder
    assert len(run(ad.ids("", since="2026-12-01"))) >= 1


def test_without_condstore_everything_still_works(srv):
    srv.state.no_condstore = True
    ad = adapter(srv)
    assert len(run(ad.list(B.Scope(), None, 10)).items) == 4
    # the server does not announce CONDSTORE: no ENABLE is sent, and no HIGHESTMODSEQ is asked for
    assert "ENABLE" not in srv.state.log and ad._condstore is False
    assert not any("HIGHESTMODSEQ" in x for x in srv.state.log)


def test_condstore_is_enabled_only_after_the_server_announces_it(srv):
    ad = adapter(srv)
    run(ad.list(B.Scope(), None, 10))
    log = srv.state.log
    assert ad._condstore is True and "ENABLE" in log and log.index("CAPABILITY") < log.index("ENABLE")


def test_a_server_that_announces_it_and_then_refuses_still_works(srv):
    srv.state.enable_refused = True
    ad = adapter(srv)
    assert len(run(ad.list(B.Scope(), None, 10)).items) == 4 and ad._condstore is False


# ── limits ───────────────────────────────────────────────────────────────────

def test_one_connection_is_reused_and_closed(srv):
    ad = adapter(srv)
    run(ad.list(B.Scope(), None, 10))
    run(ad.folders())
    run(ad.message(hexid(M1)))
    assert srv.state.connections == 1 and sum(G._LIVE.values()) == 1
    ad.close()
    assert not G._LIVE


def test_the_per_account_connection_cap(srv, monkeypatch):
    monkeypatch.setenv("MAIL_GMAIL_IMAP_MAX_CONN", "2")
    ads = [adapter(srv) for _ in range(3)]
    run(ads[0].folders())
    run(ads[1].folders())
    with pytest.raises(B.MailError) as ei:
        run(ads[2].folders())
    assert ei.value.code == "mail.rate_limited" and srv.state.max_open <= 2
    ads[0].close()
    run(ads[2].folders())                                               # a slot is free again
    assert G.max_connections() == 2
    monkeypatch.setenv("MAIL_GMAIL_IMAP_MAX_CONN", "999")
    assert G.max_connections() == 10                                    # never near Gmail's ~15
    for a in ads:
        a.close()


def test_pacing_is_a_token_bucket_with_a_burst():
    now, slept = [0.0], []

    def sleep(s):
        slept.append(s)
        now[0] += s
    ad = G.GmailImapAdapter("u", "a", email="x@example.com", token_provider=None, client_factory=lambda: None,
                            clock=lambda: now[0], sleep=sleep)
    assert ad.rate == 5.0                                               # the default: 5 messages per second
    ad._pace(100)
    assert slept == []                                                  # an interactive page is the burst
    ad._pace(10)
    assert slept == [pytest.approx(2.0)]                                # then 5 msg/s
    ad._pace(5)
    assert slept[-1] == pytest.approx(1.0)
    now[0] += 100
    ad._pace(100)
    assert len(slept) == 2                                              # idle time refills, capped at the burst
    assert G.GmailImapAdapter("u", "a", rate_per_s=9999, token_provider=None, client_factory=lambda: None).rate == 50.0
    assert G.GmailImapAdapter("u", "a", rate_per_s=0, token_provider=None, client_factory=lambda: None).rate == 1.0


def test_listing_many_messages_is_paced(srv):
    for i in range(30):
        srv.state.add(eml(subject=f"bulk {i}", msgid=f"<b{i}@example.com>"), 20000000000000 + i, 30000000000000 + i)
    slept = []
    ad = adapter(srv, rate_per_s=5, sleep=lambda s: slept.append(s))
    ad._bucket = 10.0                                                   # a nearly empty bucket
    run(ad.list(B.Scope(), None, 30))
    assert slept and sum(slept) >= 3.0


# ── hostile server ───────────────────────────────────────────────────────────

def test_a_huge_literal_is_refused_before_it_is_read(srv):
    srv.state.hostile = "huge_literal"
    with pytest.raises(B.MailError) as ei:
        run(adapter(srv).list(B.Scope(), None, 10))
    assert ei.value.code == "mail.provider"


def test_a_connection_dropped_mid_literal_is_retried_once_then_reported(srv):
    srv.state.hostile = "drop_mid"
    with pytest.raises(B.MailError) as ei:
        run(adapter(srv).list(B.Scope(), None, 10))
    assert ei.value.code == "mail.provider" and srv.state.connections == 2     # one reconnect, not a storm


def test_a_drop_that_happens_once_is_invisible(srv):
    srv.state.hostile = "drop_mid"
    ad = adapter(srv)
    orig = ad._factory
    calls = []

    def factory():
        calls.append(1)
        if len(calls) == 2:
            srv.state.hostile = None
        return orig()
    ad._factory = factory
    assert len(run(ad.list(B.Scope(), None, 10)).items) == 4


def test_a_bye_is_a_provider_error_and_the_next_call_reconnects(srv):
    srv.state.hostile = "bye"
    ad = adapter(srv)
    with pytest.raises(B.MailError) as ei:
        run(ad.list(B.Scope(), None, 10))
    assert ei.value.code == "mail.provider" and ad._g is None
    srv.state.hostile = None
    assert len(run(ad.list(B.Scope(), None, 10)).items) == 4


def test_malformed_fetch_responses_are_skipped_not_fatal(srv):
    srv.state.hostile = "bad_fetch"
    page = run(adapter(srv).list(B.Scope(), None, 10))
    assert len(page.items) == 3 and all(e.id.startswith("g:") for e in page.items)    # the broken first one is dropped


def test_bad_encodings_in_headers_do_not_break_a_list(srv):
    srv.state.hostile = "bad_encoding"
    page = run(adapter(srv).list(B.Scope(), None, 10))
    assert len(page.items) == 4 and all(isinstance(e.subject, str) for e in page.items)


@pytest.mark.parametrize("data", [
    None, [], [b""], [b")"], [b"1 ("], [b"1 (UID 1"], [b"1 (UID 1))"], [b"1 UID 1"], [(b"1 (UID 1 BODY[TEXT] {3}", b"abc")],
    [(b"1 (UID 1 BODY[TEXT {3}", b"abc"), b")"], [b"1 (UID 99999999999999999999999 X-GM-MSGID 1)"], [b"1 (UID 1 X-GM-MSGID -5)"],
    [b"1 (UID 1 X-GM-MSGID 1 X-GM-LABELS (" + b"a " * 100000 + b"))"], [b"1 (" + b"(" * 5000 + b")"],
    [b"1 (UID 1 X-GM-MSGID 1 X-GM-LABELS ((\"x\")))"], [b'1 (UID 1 X-GM-LABELS ("unterminated)'], [b"\xff\xfe\x00\x01"],
    [(b"1 (UID 1 X-GM-MSGID 1 BODY[HEADER.FIELDS (FROM)] {2}", b"\xff\xfe"), b" X-GM-THRID 1)"], [123, None, object()],
    [(b"x", None)], [(b"1 (UID 1 X-GM-MSGID 1 BODY[] NIL)", b"")],
])
def test_the_parser_never_raises_on_garbage(data):
    out = G.parse_gm_fetch(data)
    assert isinstance(out, list) and all(m["uid"] > 0 for m in out)


def test_parser_reads_a_real_looking_response_with_literals():
    lab = [(b'1 (UID 7 X-GM-MSGID 11 X-GM-LABELS (\\Inbox {8}', b"My Label"), b") MODSEQ (5))"]
    m = G.parse_gm_fetch(lab)[0]
    assert m["labels"] == ["\\Inbox", "My Label"] and m["modseq"] == 5          # a label sent as a literal
    good = [(b'1 (UID 7 FLAGS (\\Seen) X-GM-MSGID 11 X-GM-THRID 22 X-GM-LABELS (\\Inbox "My Label") MODSEQ (99) '
             b'BODY[HEADER.FIELDS (FROM)] {18}', b"From: a@example.com"), b")"]
    m = G.parse_gm_fetch(good)[0]
    assert (m["uid"], m["msgid"], m["thrid"], m["modseq"], m["flags"]) == (7, 11, 22, 99, ["\\seen"])
    assert m["labels"] == ["\\Inbox", "My Label"] and m["lit"]["header"] == b"From: a@example.com"


# ── token module and wiring ──────────────────────────────────────────────────

def _brain(monkeypatch, replies):
    from assist import brain
    calls = []

    async def req(method, url, **kw):
        calls.append((method, url))
        r = replies.pop(0)
        if isinstance(r, Exception):
            raise r
        return r
    monkeypatch.setattr(brain, "_req", req)
    monkeypatch.setattr(brain, "_m", lambda p: p)
    return calls


def test_imap_token_is_cached_apart_from_the_rest_token(monkeypatch):
    from assist import gmail_token
    gmail_token.reset()
    calls = _brain(monkeypatch, [{"access_token": "imap-tok", "expires_in": 3000}, {"access_token": "imap-tok2", "expires_in": 3000}])
    assert run(gmail_imap_token.fetch_imap_token("erin", "a1")) == "imap-tok"
    assert run(gmail_imap_token.fetch_imap_token("erin", "a1")) == "imap-tok" and len(calls) == 1
    assert calls[0][1].endswith("/v1/internal/google/mail/erin/a1/imap-token")
    assert run(gmail_imap_token.fetch_imap_token("erin", "a1", fresh=True)) == "imap-tok2"
    assert ("erin", "a1") not in gmail_token._TOK and not any(k[:2] == ("erin", "a1") for k in gmail_token._TOK)
    gmail_imap_token.forget_imap_token("erin", "a1")
    assert not gmail_imap_token._TOK


def test_imap_token_errors_are_mapped_and_clean(monkeypatch):
    from assist.errors import ApiError

    def err(status, code):
        e = ApiError(status, "upstream.error", "x")
        e.upstream_code = code
        return e
    for exc, want in ((err(403, "google.imap_not_enabled"), gmail_errors.NotEnabled), (err(409, "google.needs_reauth"), gmail_errors.NeedsReauth),
                      (err(429, "google.rate_limited"), gmail_errors.RateLimited), (err(502, ""), gmail_errors.GmailError)):
        _brain(monkeypatch, [exc])
        gmail_imap_token.reset()
        with pytest.raises(want):
            run(gmail_imap_token.fetch_imap_token("erin", "a1"))
    _brain(monkeypatch, [{}])
    with pytest.raises(gmail_errors.GmailError):
        run(gmail_imap_token.fetch_imap_token("erin", "a1"))


def test_nothing_logs_or_raises_the_token(srv, caplog):
    srv.state.reject_tokens = 5
    ad = adapter(srv, Tokens(srv, seq=["SECRET-TOKEN-1", "SECRET-TOKEN-2"]))
    with caplog.at_level(logging.DEBUG):
        with pytest.raises(B.MailError) as ei:
            run(ad.list(B.Scope(), None, 10))
    assert "SECRET-TOKEN" not in caplog.text and "SECRET-TOKEN" not in str(ei.value) and "SECRET-TOKEN" not in repr(ei.value)


def test_it_is_opt_in_per_mailbox_and_off_by_default(monkeypatch):
    monkeypatch.delenv("MAIL_GMAIL_IMAP_MAILBOXES", raising=False)
    assert G.wanted("erin", "google:a1") is False
    monkeypatch.setenv("MAIL_GMAIL_IMAP_MAILBOXES", "erin/google:a1, bob/x")
    assert G.wanted("erin", "google:a1") and G.wanted("bob", "x") and not G.wanted("erin", "google:a2") and not G.wanted("bob", "google:a1")
    monkeypatch.setenv("MAIL_GMAIL_IMAP_MAILBOXES", "*")
    assert G.wanted("anyone", "anything")
    monkeypatch.delenv("MAIL_GMAIL_IMAP_RATE", raising=False)
    assert G.rate_from_env() == 5.0
    monkeypatch.setenv("MAIL_GMAIL_IMAP_RATE", "x")
    assert G.rate_from_env() == 5.0


def test_the_service_picks_the_adapter_only_when_opted_in(monkeypatch):
    from assist.mailclient import service as S
    from assist.mailclient.adapters.gmail import GmailAdapter
    box = SimpleNamespace(user="erin", id="google:a1", acc=SimpleNamespace(source="google", ref="a1", email="owner@example.com"),
                          row={}, address="owner@example.com")
    monkeypatch.setattr(S, "backend_factory", None)
    S._BACKENDS.clear()
    monkeypatch.delenv("MAIL_GMAIL_IMAP_MAILBOXES", raising=False)
    assert isinstance(S.backend_for(box), GmailAdapter)
    S._BACKENDS.clear()
    monkeypatch.setenv("MAIL_GMAIL_IMAP_MAILBOXES", "erin/google:a1")
    be = S.backend_for(box)
    assert isinstance(be, G.GmailImapOrRest) and isinstance(be.imap, G.GmailImapAdapter) and be.imap.rate == 5.0
    assert isinstance(be.rest, GmailAdapter)
    S._BACKENDS.clear()


def test_the_adapter_is_read_only_by_construction():
    for name in ("apply", "store", "expunge", "append", "delete", "trash", "send", "move", "copy", "create"):
        assert not hasattr(G.GmailImapAdapter, name), name
    assert "write" not in G.GmailImapAdapter.caps


def test_the_selected_folders_own_label_is_put_back(srv):
    srv.state.omit_selected = True
    srv.state.sent.append(srv.state.all[2])
    ad = adapter(srv)
    inbox = run(ad.list(B.Scope(container="INBOX"), None, 10)).items
    assert [e.id for e in inbox] == [hexid(M2), hexid(M1)] and all("INBOX" in e.containers for e in inbox)
    assert all(e.msg.folder == "inbox" for e in inbox)
    sent = run(ad.list(B.Scope(container="SENT"), None, 10)).items
    assert [e.containers for e in sent] == [["SENT"]]
    allm = run(ad.list(B.Scope(container=""), None, 10)).items                        # All Mail: nothing is added
    assert [e.containers for e in allm if e.id == hexid(M4)] == [[]]


# ── the REST fallback and the switch back ────────────────────────────────────

class FakeRest:
    kind = "gmail_api"
    caps = B.CAPS_READ | {"labels", "meta_by_id"}

    def __init__(self):
        self.calls = []

    async def list(self, scope, cursor, limit):
        self.calls.append("list")
        return B.Page([], None)

    async def changes(self, since):
        self.calls.append("changes")
        return B.Changes(cursor="1")

    async def attachment(self, mid, att_id):
        self.calls.append("attachment")
        yield b"rest"


def test_a_listed_mailbox_that_is_not_enabled_falls_back_to_rest(srv):
    async def off(fresh):
        raise gmail_errors.NotEnabled("not enabled")
    now = [0.0]
    imap = G.GmailImapAdapter("erin", "acc1", email="owner@example.com", token_provider=off, client_factory=srv.factory)
    rest = FakeRest()
    be = G.GmailImapOrRest(imap, rest, ttl=60, clock=lambda: now[0])
    assert be.kind == "gmail_imap"
    run(be.list(B.Scope(), None, 5))
    assert rest.calls == ["list"] and be.kind == "gmail_api" and srv.state.connections == 0
    run(be.changes("x"))
    assert rest.calls == ["list", "changes"]
    assert b"".join(run(_collect(be.attachment("g:1", "p1")))) == b"rest"
    now[0] = 61.0                                                                       # the opt-in may have happened since: ask again
    ok = G.GmailImapAdapter("erin", "acc1", email="owner@example.com", token_provider=Tokens(srv), client_factory=srv.factory)
    be.imap = ok
    assert len(run(be.list(B.Scope(), None, 10)).items) == 4 and be.kind == "gmail_imap"


def test_other_errors_do_not_fall_back(srv):
    srv.state.reject_tokens = 5
    be = G.GmailImapOrRest(adapter(srv), FakeRest())
    with pytest.raises(B.MailError) as ei:
        run(be.list(B.Scope(), None, 5))
    assert ei.value.code == "mail.login_failed" and be.rest.calls == []


def test_the_rest_adapter_resets_on_a_cursor_of_the_imap_transport(monkeypatch):
    from assist.mailclient.adapters.gmail import GmailAdapter

    class Be:
        async def current_history_id(self):
            return "777"

        async def changes(self, since):
            raise AssertionError("must not be asked for a foreign cursor")
    ad = GmailAdapter.__new__(GmailAdapter)
    ad.be = Be()
    imap_cursor = json.dumps({"t": "gimap", "uv": 1, "next": 2, "modseq": 3, "n": 1})
    ch = run(ad.changes(imap_cursor))
    assert ch.reset is True and ch.cursor == "777"
