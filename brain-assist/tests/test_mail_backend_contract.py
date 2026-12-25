# SPDX-License-Identifier: MPL-2.0
"""ERI Mail (SPEC §941, slice 1): the SAME assertions on the Gmail adapter (a fake Gmail over httpx.MockTransport) and
the IMAP adapter (a fake IMAP client that records every command). Synthetic mail only. The read connection must issue
no write verb."""
import asyncio
import ast
import re
import os

import pytest

from assist.mailclient import backend as B
from assist.mailclient import query as Q
from assist.mailclient.adapters.gmail import GmailAdapter
from assist.mailclient.adapters.imap import ImapAdapter, ImapConfig, ReadGuard
from assist.mailclient.adapters.jmap import JmapAdapter, JmapConfig
from assist import mail_triage
from _mailfakes import FakeGmail, FakeImap, WRITE_VERBS, install_gmail, make_eml
from _jmapfake import FakeJmap, TOKEN as JMAP_TOKEN
import _jmapreal

PDF = b"%PDF-1.4 synthetic invoice bytes " * 20
ROOT = "<root1@example.com>"
EMLS = {
    1: make_eml(subject="Project kickoff", text="First message of the thread.", msgid=ROOT, date="2026-12-01 09:00:00"),
    2: make_eml(frm="Owner <owner@example.com>", to="Anna Rossi <anna@example.com>", subject="Re: Project kickoff",
                text="Thanks Anna.", msgid="<r2@example.com>", refs=ROOT, date="2026-12-01 10:00:00"),
    3: make_eml(subject="Re: Project kickoff", text="See the attached invoice.", msgid="<r3@example.com>",
                refs=f"{ROOT} <r2@example.com>", date="2026-12-01 11:00:00", atts=[("invoice.pdf", PDF, "application/pdf")]),
    4: make_eml(frm="Shop <news@example.net>", subject="Weekly newsletter", text="Deals", msgid="<n4@example.net>",
                date="2026-12-02 08:00:00", extra={"List-Id": "<weekly.example.net>", "List-Unsubscribe": "<mailto:u@example.net>"}),
}


def run(c):
    return asyncio.run(c)


class Kit:
    """An adapter plus how to inspect what reached the 'server'."""

    def __init__(self, kind, adapter, fake, inbox="INBOX"):
        self.kind, self.adapter, self.fake, self.inbox = kind, adapter, fake, inbox

    def read_only(self):
        if self.kind == "gmail":
            assert self.fake.writes == [] and {m for m, _p, _q in self.fake.log} == {"GET"}
        elif self.kind == "jmap-real":
            assert self.fake.calls and all(m.split("/")[1] in ("get", "query", "changes") for m in self.fake.calls), self.fake.calls
            assert all(p.startswith("/jmap/") for m, p in self.fake.http if m == "POST"), self.fake.http
        elif self.kind == "jmap":
            assert self.fake.calls and all(m.split("/")[1] in ("get", "query", "changes") for m in self.fake.calls), self.fake.calls
            assert {m for m, p in self.fake.http if m == "POST"} <= {"POST"} and all(p == "/api" for m, p in self.fake.http if m == "POST")
        else:
            used = set(self.fake.log)
            assert not used & WRITE_VERBS, used
            assert "EXAMINE" in used or "STATUS" in used


def build(kind, monkeypatch):
    if kind == "gmail":
        fake = FakeGmail()
        for n, raw in EMLS.items():
            fake.add(f"m{n}", raw, labels=("INBOX",) if n == 2 else ("INBOX", "UNREAD"), thread="th1" if n < 4 else "th4",
                     ms=1796112000000 + n * 3600_000)
        install_gmail(monkeypatch, fake)
        return Kit("gmail", GmailAdapter("owner", "acc1", email="owner@example.com"), fake)
    if kind == "jmap":
        fake = FakeJmap()
        for n, raw in EMLS.items():
            fake.add(f"e{n}", raw, keywords=("$seen",) if n == 2 else (), thread=None)
        fake.start()
        return Kit("jmap", JmapAdapter(JmapConfig(fake.url + "/.well-known/jmap", JMAP_TOKEN, own="owner@example.com", allow_http=True)), fake)
    if kind == "jmap-real":
        # a real Stalwart (jmap_real/stalwart.sh); seeded from the same four messages through Email/import, emptied after
        real = _jmapreal.RealJmap()
        real.wipe()
        for n, raw in EMLS.items():
            real.add(f"e{n}", raw, keywords=("$seen",) if n == 2 else ())
        ad = _jmapreal.adapter_for(real)
        return Kit("jmap-real", ad, real, real.inbox)
    fake = FakeImap()
    for n, raw in EMLS.items():
        fake.add("INBOX", n, raw, flags=("\\Seen",) if n == 2 else ())
    fake.folders["Sent"] = {"uv": 3, "flags": ["\\Sent"], "msgs": {}}
    ad = ImapAdapter(ImapConfig("imap.example.com", login="owner@example.com", password="x", own="owner@example.com"),
                     connect=lambda cfg: fake)
    return Kit("imap", ad, fake)


REAL = pytest.param("jmap-real", marks=pytest.mark.skipif(not _jmapreal.configured(), reason="no real JMAP server (jmap_real/stalwart.sh, ERI_JMAP_REAL_URL)"))


@pytest.fixture(params=["gmail", "imap", "jmap", REAL])
def kit(request, monkeypatch):
    k = build(request.param, monkeypatch)
    yield k
    if k.kind in ("jmap", "jmap-real"):
        k.fake.stop()


def first_page(kit, **kw):
    return run(kit.adapter.list(B.Scope(container=kit.inbox, **kw), None, 10))


def test_folders_name_the_inbox_by_role(kit):
    f = run(kit.adapter.folders())
    inbox = [x for x in f if x.role == "inbox"]
    assert len(inbox) == 1 and inbox[0].id == kit.inbox
    assert {x.kind for x in f} == ({"label"} if kit.kind == "gmail" else {"folder"})
    kit.read_only()


def test_list_is_newest_first_and_pages_with_an_opaque_cursor(kit):
    sc = B.Scope(container=kit.inbox)
    p1 = run(kit.adapter.list(sc, None, 3))
    assert [e.subject for e in p1.items][0] == "Weekly newsletter" and len(p1.items) == 3 and p1.next_cursor
    p2 = run(kit.adapter.list(sc, p1.next_cursor, 3))
    ids = [e.id for e in p1.items + p2.items]
    assert len(ids) == 4 == len(set(ids)) and p2.next_cursor is None
    dates = [e.date for e in p1.items + p2.items]
    assert dates == sorted(dates, reverse=True)
    with pytest.raises(B.MailError) as ei:                # a cursor is only valid for the scope it was made for
        run(kit.adapter.list(B.Scope(container=kit.inbox, unread_only=True), p1.next_cursor, 3))
    assert ei.value.code == "mail.bad_cursor"
    kit.read_only()


def test_envelope_fields(kit):
    items = {e.subject: e for e in first_page(kit).items}
    e = [x for x in first_page(kit).items if x.has_attachment][0]
    assert e.from_addr == "anna@example.com" and e.from_name == "Anna Rossi"
    assert "owner@example.com" in e.to[0]
    assert e.date.startswith("2026-12-01") and e.size > 0
    assert e.msg is not None and isinstance(e.msg, mail_triage.Msg)
    news = items["Weekly newsletter"]
    assert news.list_id == "<weekly.example.net>" and news.seen is False
    owner_reply = [x for x in first_page(kit).items if x.from_addr == "owner@example.com"][0]
    assert owner_reply.seen is True


def test_unread_scope_and_flags(kit):
    unread = run(kit.adapter.list(B.Scope(container=kit.inbox, unread_only=True), None, 10)).items
    assert len(unread) == 3 and all(not e.seen for e in unread)


def test_message_text_html_attachments(kit):
    env = [e for e in first_page(kit).items if "invoice" in e.snippet or e.has_attachment][0]
    m = run(kit.adapter.message(env.id, fetch="text"))
    assert "See the attached invoice." in m.text
    assert [(a.name, a.mime) for a in m.attachments] == [("invoice.pdf", "application/pdf")]
    assert m.envelope.has_attachment and m.envelope.subject == "Re: Project kickoff"
    kit.read_only()


def test_raw_and_attachment_bytes_round_trip(kit):
    env = [e for e in first_page(kit).items if e.has_attachment][0]
    raw = run(kit.adapter.raw(env.id))
    assert raw == EMLS[3]
    got = b"".join(run(_collect(kit.adapter.attachment(env.id, "p0"))))
    assert got == PDF
    with pytest.raises(B.MailError):
        run(_collect(kit.adapter.attachment(env.id, "p9")))
    kit.read_only()


async def _collect(agen):
    return [c async for c in agen]


def test_thread_returns_the_whole_conversation_in_date_order(kit):
    env = [e for e in first_page(kit).items if e.subject == "Re: Project kickoff" and e.has_attachment][0]
    t = run(kit.adapter.thread(env.thread_id))
    assert [e.date for e in t] == sorted(e.date for e in t)
    assert len(t) == 3 and t[0].subject == "Project kickoff"
    kit.read_only()


def test_search_renders_the_neutral_query(kit):
    s = lambda text: [e.subject for e in run(kit.adapter.search(Q.parse(text), None, 10)).items]
    assert s("from:news") == ["Weekly newsletter"]
    assert sorted(s("kickoff")) == ["Project kickoff", "Re: Project kickoff", "Re: Project kickoff"]
    assert s("has:attachment") == ["Re: Project kickoff"]
    assert s("zzznomatch") == []
    kit.read_only()


def test_changes_cursor_added_and_reset(kit):
    c0 = run(kit.adapter.changes(None))
    assert c0.cursor and not c0.added and not c0.reset
    if kit.kind == "gmail":
        kit.fake.history = {"history": [{"messagesAdded": [{"message": {"id": "m9"}}]}], "historyId": "600"}
    elif kit.kind in ("jmap", "jmap-real"):
        kit.fake.add("e9", make_eml(subject="Later", msgid="<l9@example.com>"))
    else:
        kit.fake.add("INBOX", 9, make_eml(subject="Later", msgid="<l9@example.com>"), flags=())
    c1 = run(kit.adapter.changes(c0.cursor))
    assert len(c1.added) == 1 and not c1.reset and c1.cursor != c0.cursor
    # a stale cursor: Gmail's history is gone (404) / the folder's UIDVALIDITY changed
    if kit.kind in ("gmail", "jmap", "jmap-real"):
        kit.fake.gone = True
    else:
        kit.fake.folders["INBOX"]["uv"] = 99
    assert run(kit.adapter.changes(c0.cursor)).reset is True
    kit.read_only()


def test_estimate(kit):
    assert run(kit.adapter.estimate()).messages == 4


# ── IMAP only: the guard, TLS, ids ───────────────────────────────────────────

def test_the_guard_refuses_every_write_verb_before_the_server():
    fake = FakeImap()
    g = ReadGuard(fake)
    for call in (lambda: g.uid("STORE", "1", "+FLAGS", "(\\Seen)"), lambda: g.uid("COPY", "1", "Trash"),
                 lambda: g.uid("MOVE", "1", "Trash"), lambda: g.uid("EXPUNGE", "1"),
                 lambda: g.uid("FETCH", "1", "(BODY[])"), lambda: g.uid("FETCH", "1", "(RFC822)"),
                 lambda: g.uid("FETCH", "1", "(RFC822.TEXT)"), lambda: g.select('"INBOX"', readonly=False),
                 lambda: g.store("1"), lambda: g.append("INBOX"), lambda: g.expunge(), lambda: g.delete("x"),
                 lambda: g.create("x"), lambda: g.rename("a", "b"), lambda: g.copy("1", "b"),
                 lambda: g.status('"INBOX"', "(MESSAGES FLAGS)")):
        with pytest.raises(mail_triage.ReadOnlyViolation):
            call()
    assert fake.log == ["EXAMINE"] or fake.log == []
    g.select('"INBOX"', readonly=True)
    fake.log.clear()
    g.uid("FETCH", "1", "(UID FLAGS RFC822.SIZE INTERNALDATE BODY.PEEK[HEADER.FIELDS (FROM)] BODY.PEEK[TEXT]<0.2048>)")
    assert fake.log == ["UID FETCH"]


def test_imap_never_selects_read_write_and_never_fetches_without_peek(monkeypatch):
    kit = build("imap", monkeypatch)
    run(kit.adapter.list(B.Scope(container=kit.inbox), None, 5))
    run(kit.adapter.message(run(kit.adapter.list(B.Scope(container=kit.inbox), None, 5)).items[0].id))
    assert "SELECT" not in kit.fake.log and "EXAMINE" in kit.fake.log


def test_default_connect_verifies_tls_and_refuses_plaintext(monkeypatch):
    import imaplib
    import ssl
    from assist.mailclient.adapters import imap as I
    seen = {}

    from assist.mailclient import hostpolicy

    class Dummy:
        def __init__(self, host, ip, port, ctx, *a, **k):
            seen["ssl_context"] = ctx

        def login(self, *a):
            return "OK", []
    monkeypatch.setattr(I, "_PinnedIMAPS", Dummy)                  # the connection is pinned to an address the host policy checked
    monkeypatch.setattr(hostpolicy, "pin", lambda host, port: "192.0.2.10")     # no DNS in a test
    I.default_connect(I.ImapConfig("imap.example.com", login="u", password="p"))
    ctx = seen["ssl_context"]
    assert ctx.verify_mode == ssl.CERT_REQUIRED and ctx.check_hostname is True
    with pytest.raises(B.MailError) as ei:
        I.default_connect(I.ImapConfig("imap.example.com", security="none"))
    assert ei.value.code == "mail.tls_required"


def test_utf7_folder_names_and_ids():
    from assist.mailclient.adapters.imap import utf7_decode
    assert utf7_decode("Bo&AO4-te &- co") == "Boîte & co"


def test_imap_message_ids_carry_the_uidvalidity(monkeypatch):
    kit = build("imap", monkeypatch)
    e = run(kit.adapter.list(B.Scope(container=kit.inbox), None, 5)).items[0]
    assert e.id.startswith("i:") and e.id.split(".")[1] == "7"
    kit.fake.folders["INBOX"]["uv"] = 8                    # renumbered: an old id is void, not silently another message
    with pytest.raises(B.MailError):
        run(kit.adapter.message(e.id))


def test_non_ascii_search_term_goes_as_a_literal(monkeypatch):
    kit = build("imap", monkeypatch)
    kit.fake.add("INBOX", 5, make_eml(subject="Fattura èlettrica", msgid="<f5@example.com>"), flags=())
    got = run(kit.adapter.search(Q.parse("subject:èlettrica"), None, 10)).items
    assert [e.subject for e in got] == ["Fattura èlettrica"]


def test_the_sources_hold_no_write_verb():
    """The extended AST test: no module of the package issues a mailbox write (SPEC §941.10, acceptance 2)."""
    root = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "assist", "mailclient")
    bad_calls = {"store", "expunge", "rename", "create", "setacl", "send_message", "sendmail", "sendall"}
    # slice 3: the WRITE half lives in `write/` (own test below); `compose.py` only fills a card of the card store (`mail_card.create`)
    # M5: the SEND half lives in `send/` (own allow-list test in test_mail_send_m5.py: two send endpoints, three draft ones)
    skip = {"write", "send", "compose.py"}
    write_uid = {"STORE", "COPY", "MOVE", "EXPUNGE"}
    bad_words = {"trash", "untrash", "modify", "batchmodify", "send", "drafts", "insert", "import"}
    for dp, _d, files in os.walk(root):
        if os.path.basename(dp) in skip:
            continue
        for f in files:
            if not f.endswith(".py") or f in skip:
                continue
            tree = ast.parse(open(os.path.join(dp, f), encoding="utf-8").read())
            for n in ast.walk(tree):
                if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute):
                    assert n.func.attr not in bad_calls, (f, n.func.attr)
                    if n.func.attr == "uid" and n.args and isinstance(n.args[0], ast.Constant):
                        assert str(n.args[0].value).upper() not in write_uid, (f, n.args[0].value)
                if isinstance(n, ast.Constant) and isinstance(n.value, str):
                    if n.value.startswith("/") and "$" in n.value:                  # a request path pattern
                        assert not set(n.value.lower().replace("^", "/").replace("$", "/").split("/")) & bad_words, (f, n.value)
                    if "adapters" in dp:
                        assert n.value.upper() not in ("APPEND", "STORE", "EXPUNGE", "MOVE", "COPY"), (f, n.value)
                    # `unsub.py` makes the ONE outbound POST that is not a mailbox write: the person-approved RFC 8058 one-click, to an address vetted public
                    # by netguard (own tests in test_mail_unsubscribe.py); it never touches a mailbox
                    assert n.value not in ("POST", "PUT", "PATCH", "DELETE") or f in ("routes.py", "unsub.py"), (f, n.value)


def test_writes_are_reachable_only_through_the_actions_module():
    """Slice 3 (SPEC §941.7): the provider writers (`write/gmail.py`, `write/imap.py`) are imported by NOTHING except `service.py`
    (to build one) and `write/actions.py` is the only module that calls `.apply(` on a writer; the routes call `actions.apply`."""
    root = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "assist", "mailclient")
    importers, appliers = set(), set()
    for dp, _d, files in os.walk(root):
        for f in files:
            if not f.endswith(".py"):
                continue
            rel = os.path.relpath(os.path.join(dp, f), root)
            src = open(os.path.join(dp, f), encoding="utf-8").read()
            tree = ast.parse(src)
            for n in ast.walk(tree):
                if isinstance(n, ast.ImportFrom) and ((n.module or "").endswith("write.gmail") or (n.module or "").endswith("write.imap")):
                    importers.add(rel)
                if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "apply" \
                        and isinstance(n.func.value, ast.Name) and n.func.value.id == "writer":
                    appliers.add(rel)
    assert importers == {"service.py"}, importers
    assert appliers == {os.path.join("write", "actions.py")}, appliers
    # the read adapters never import the writers, and the writers never import the read connection's guard
    for rel in ("adapters/gmail.py", "adapters/imap.py", "adapters/mime.py", "backend.py", "store.py"):
        assert "write" not in re.findall(r"^from \.+ import (\w+)", open(os.path.join(root, rel)).read(), re.M), rel


def test_a_message_the_server_cannot_read_is_counted_not_silently_dropped(kit):
    """Conformance with the fake servers' malice knobs (see `_mailfakes.FakeImap`; the Gmail and JMAP fakes have their own in
    `_gmailimapfake.py` and `_jmapfake.py`): a message that fails must cost only itself and must show up in the error counters."""
    if kit.kind != "imap":
        pytest.skip("the NO/BAD knob exists on the IMAP fake; the REST adapters answer per message already (`gaps`)")
    kit.fake.fail_uids = {3: "NO"}
    page = first_page(kit)
    assert sorted(e.subject for e in page.items) == ["Project kickoff", "Re: Project kickoff", "Weekly newsletter"]
    assert [c["count"] for c in kit.adapter.error_counters()] == [1]
