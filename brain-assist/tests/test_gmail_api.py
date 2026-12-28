# SPDX-License-Identifier: MPL-2.0
"""Gmail through «Connect Google», READ ONLY (SPEC §824). A fake Gmail (httpx MockTransport), no network,
no real account, no real mail: every message here is synthetic."""
import ast
import asyncio
import base64
import json
import os
import re
from datetime import date

import httpx
import pytest

from assist import gmail_api, gmail_errors, gmail_token, himalaya, mail_triage, mailboxes
from assist.auth import Principal
from assist.mcp_client import userconn
from assist.tools import REGISTRY, ToolContext, mail, visible

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = [os.path.join(HERE, "..", "assist", f) for f in ("gmail_api.py", "gmail_token.py", "gmail_errors.py")]
WRITE_SEGMENTS = {"modify", "batchmodify", "trash", "untrash", "send", "drafts", "import", "insert", "watch",
                  "stop", "batchdelete", "batch", "settings", "delegates", "filters"}


def run(c):
    return asyncio.run(c)


def b64(s):
    return base64.urlsafe_b64encode(s.encode()).decode().rstrip("=")


def gmsg(mid, frm="Anna <anna@example.test>", subject="Ciao", labels=("INBOX", "UNREAD"), thread=None,
         snippet="hello there", extra=None, internal="1764000000000", body=None):
    hs = [{"name": "From", "value": frm}, {"name": "Subject", "value": subject},
          {"name": "To", "value": "owner@example.test"}, {"name": "Date", "value": "Tue, 25 Nov 2026 10:00:00 +0000"}]
    hs += [{"name": k, "value": v} for k, v in (extra or {}).items()]
    d = {"id": mid, "threadId": thread or "t" + mid, "labelIds": list(labels), "snippet": snippet,
         "internalDate": internal, "historyId": "100",
         "payload": {"mimeType": "multipart/alternative" if body else "text/html", "headers": hs}}
    if body:
        d["payload"]["parts"] = [{"mimeType": "text/plain", "body": {"data": b64(body)}},
                                 {"mimeType": "application/pdf", "filename": "invoice.pdf", "body": {"attachmentId": "A"}}]
    return d


class FakeGmail:
    """What Gmail would answer, and a record of every request (method, path, params)."""

    def __init__(self):
        self.msgs = {}
        self.order = []                 # ids newest first (INBOX/all)
        self.labels = [{"id": "INBOX", "name": "INBOX", "type": "system"}, {"id": "Label_7", "name": "Bills", "type": "user"}]
        self.log = []
        self.history = {"history": [], "historyId": "500"}
        self.history_pages = None
        self.errors = []                # queued (status, json, headers) for the next requests
        self.inflight = self.peak = 0
        self.delay = 0.0
        self.atts = {}                  # attachment id -> raw bytes served by messages.attachments.get

    def add(self, m):
        self.msgs[m["id"]] = m
        self.order.append(m["id"])

    async def handler(self, req: httpx.Request) -> httpx.Response:
        q = {}
        for k, v in req.url.params.multi_items():
            q.setdefault(k, []).append(v)
        self.log.append((req.method, req.url.path, q))
        self.inflight += 1
        self.peak = max(self.peak, self.inflight)
        try:
            if self.delay:
                await asyncio.sleep(self.delay)
            if self.errors:
                st, body, hd = self.errors.pop(0)
                return httpx.Response(st, json=body, headers=hd)
            return self.answer(req, q)
        finally:
            self.inflight -= 1

    def answer(self, req, q):
        p = req.url.path.removeprefix("/gmail/v1/users/me")
        assert req.headers["Authorization"] == "Bearer ya29.access"
        if p == "/profile":
            return httpx.Response(200, json={"emailAddress": "owner@example.test", "historyId": "400"})
        if p == "/labels":
            return httpx.Response(200, json={"labels": self.labels})
        if p == "/messages":
            want = set(q.get("labelIds", []))
            ids = [i for i in self.order if want <= set(self.msgs[i]["labelIds"])
                   and (want or "SPAM" not in self.msgs[i]["labelIds"] or q.get("includeSpamTrash"))]
            qs = (q.get("q") or [""])[0]
            if "-in:sent" in qs:
                ids = [i for i in ids if "SENT" not in self.msgs[i]["labelIds"]]
            n, start = int(q["maxResults"][0]), int((q.get("pageToken") or ["0"])[0])
            page = ids[start:start + n]
            out = {"messages": [{"id": i, "threadId": self.msgs[i]["threadId"]} for i in page]}
            if start + n < len(ids):
                out["nextPageToken"] = str(start + n)
            return httpx.Response(200, json=out)
        m = re.fullmatch(r"/messages/([A-Za-z0-9_-]+)/attachments/([A-Za-z0-9_-]+)", p)
        if m:
            raw = self.atts.get(m.group(2))
            if m.group(1) not in self.msgs or raw is None:
                return httpx.Response(404, json={"error": {"code": 404, "errors": [{"reason": "notFound"}]}})
            return httpx.Response(200, json={"size": len(raw), "data": base64.urlsafe_b64encode(raw).decode()})
        m = re.fullmatch(r"/messages/([A-Za-z0-9_-]+)", p)
        if m:
            d = self.msgs.get(m.group(1))
            if not d:
                return httpx.Response(404, json={"error": {"code": 404, "errors": [{"reason": "notFound"}]}})
            if q.get("format") == ["full"]:
                return httpx.Response(200, json=d)
            return httpx.Response(200, json={k: d[k] for k in ("id", "threadId", "labelIds", "snippet", "internalDate",
                                                             "historyId")} | {"payload": {"mimeType": d["payload"]["mimeType"],
                                                                                          "headers": d["payload"]["headers"]}})
        if p == "/history":
            if self.history_pages is not None:
                tok = (q.get("pageToken") or ["0"])[0]
                return httpx.Response(200, json=self.history_pages[int(tok)])
            return httpx.Response(200, json=self.history)
        return httpx.Response(404, json={})


@pytest.fixture
def gm(monkeypatch):
    g = FakeGmail()
    monkeypatch.setattr(gmail_api, "http_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(g.handler)))

    async def tok(user, account_id, *, fresh=False):
        g.tokens = getattr(g, "tokens", []) + [(user, account_id, fresh)]
        return "ya29.access"
    monkeypatch.setattr(gmail_token, "fetch_token", tok)
    sleeps = []

    async def nosleep(s):
        sleeps.append(s)
    monkeypatch.setattr(gmail_api, "_sleep", nosleep)
    monkeypatch.setattr(gmail_api, "_jitter", lambda x: x)
    g.sleeps = sleeps
    g.tokens = []
    return g


def backend():
    return gmail_api.GmailApiBackend("cleo", "gacc1", email="owner@example.test")


# ── read-only, enforced ──────────────────────────────────────────────────────

def _strings(tree):
    doc = {id(n.body[0].value) for n in ast.walk(tree)
           if isinstance(n, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and n.body
           and isinstance(n.body[0], ast.Expr) and isinstance(getattr(n.body[0], "value", None), ast.Constant)}
    return [n for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in doc]


def test_no_write_call_or_scope_exists_in_the_gmail_modules():
    for path in SRC:
        tree = ast.parse(open(path).read())
        token_module = path.endswith("gmail_token.py")       # talks to eri-brain-api only (it mints the access token)
        for n in ast.walk(tree):
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and not token_module:
                assert n.func.attr not in ("post", "put", "patch", "delete", "head", "stream", "send"), (path, n.lineno)
        for c in _strings(tree):
            if token_module:
                assert "googleapis" not in c.value and "google.com" not in c.value, (path, c.lineno)
            else:
                assert c.value not in ("POST", "PUT", "PATCH", "DELETE"), (path, c.lineno)
            assert "gmail.modify" not in c.value and "gmail.send" not in c.value and "gmail.compose" not in c.value
            assert "mail.google.com" not in c.value and "gmail.insert" not in c.value
            if c.value.startswith("/") and "$" in c.value:        # a request path pattern
                assert not set(re.split(r"[/\^$]", c.value.lower())) & WRITE_SEGMENTS
    # gmail_api.py: the single request is a literal GET, and no token-minting call lives there
    tree = ast.parse(open(SRC[0]).read())
    reqs = [n for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
            and n.func.attr == "request"]
    assert len(reqs) == 1 and isinstance(reqs[0].args[0], ast.Constant) and reqs[0].args[0].value == "GET"


def test_the_client_refuses_every_write_path_before_the_network(gm):
    c = gmail_api.GmailReadClient("cleo", "gacc1")
    for path in ("/messages/abc/trash", "/messages/abc/untrash", "/messages/abc/modify", "/messages/batchModify",
                 "/messages/batchDelete", "/messages/send", "/messages/import", "/messages/insert",
                 "/messages/abc/attachments", "/messages/send/attachments/x", "/messages/abc/attachments/x/y",
                 "/messages/abc/attachments/x?alt=1", "/drafts", "/drafts/send", "/threads/abc/modify", "/watch", "/stop",
                 "/settings/filters", "/labels/Label_7", "/../../x", "/messages/a b"):
        with pytest.raises(gmail_errors.GmailError):
            run(c._get(path))
    assert gm.log == []


def test_a_full_workload_makes_only_gets_on_read_endpoints(gm):
    gm.add(gmsg("m1", body="the text of the mail"))
    gm.add(gmsg("m2", labels=("SPAM",)))
    gm.add(gmsg("m3", labels=("SENT",)))
    be = backend()

    async def go():
        await be.labels()
        await be.envelopes(folder="INBOX", q="after:2026/11/01", limit=10)
        await be.read("m1")
        await be.peek("m1")
        await be.incoming(date(2026, 11, 1))
        await be.relations_from_sent(date(2026, 1, 1), ("owner@example.test",), set())
        await be.current_history_id()
        await be.changes("400")
    run(go())
    assert gm.log and {m for m, _p, _q in gm.log} == {"GET"}
    for _m, p, _q in gm.log:
        assert any(rx.match(p.removeprefix("/gmail/v1/users/me")) for rx in gmail_api.READ_PATHS), p
        assert not set(p.lower().split("/")) & WRITE_SEGMENTS, p


def test_format_full_is_used_only_by_an_explicit_read(gm):
    gm.add(gmsg("m1", body="body of mail one"))
    be = backend()
    run(be.envelopes(folder="INBOX", limit=5))
    run(be.peek("m1"))
    run(be.incoming(date(2026, 11, 1)))
    fmts = [q.get("format") for _m, p, q in gm.log if p.endswith("/m1")]
    assert fmts and set(map(tuple, fmts)) == {("metadata",)}
    run(be.read("m1"))
    assert gm.log[-1][2]["format"] == ["full"]


def test_metadata_asks_only_the_triage_headers(gm):
    gm.add(gmsg("m1"))
    run(backend().peek("m1"))
    q = gm.log[-1][2]
    assert q["format"] == ["metadata"] and q["metadataHeaders"] == list(himalaya.HEADERS) + ["Bcc"]
    assert "snippet" in q["fields"][0] and "payload(mimeType,headers)" in q["fields"][0]


# ── Gmail's verdict as the triage baseline ───────────────────────────────────

REL = mail_triage.Relations()


def _verdict(m):
    return mail_triage.classify(m, REL)


def test_spam_label_maps_to_the_same_verdict_as_the_imap_junk_path(gm):
    d = gmsg("s1", labels=("SPAM", "UNREAD", "CATEGORY_PROMOTIONS"))
    m = gmail_api.msg_from_gmail(d)
    assert m.folder == "spam" and "\\Spam" in m.gm_labels and m.categories == set()       # like the IMAP junk scan
    imap = mail_triage.Msg(headers=gmail_api.headers_of(d), gm_labels={"\\Spam"}, folder="spam", uid="s1")
    assert _verdict(m) == _verdict(imap) and _verdict(m).reason == "gmail_spam" and _verdict(m).label == "spam"


@pytest.mark.parametrize("cat,reason,label", [("CATEGORY_PROMOTIONS", "gmail_promotions", "promo"),
                                              ("CATEGORY_SOCIAL", "gmail_social", "notification"),
                                              ("CATEGORY_FORUMS", "gmail_forums", "newsletter"),
                                              ("CATEGORY_UPDATES", "gmail_updates", "notification")])
def test_each_category_maps_to_what_the_imap_path_gives(gm, cat, reason, label):
    d = gmsg("c1", frm="Shop <hello@shop.example>", subject="Weekly", labels=("INBOX", cat))
    m = gmail_api.msg_from_gmail(d)
    name = gmail_api.CATEGORIES[cat]
    assert m.categories == {name} and m.folder == "inbox"
    imap = mail_triage.Msg(headers=gmail_api.headers_of(d), categories={name}, folder="all", uid="c1")
    v = _verdict(m)
    assert v == _verdict(imap) and (v.reason, v.label) == (reason, label)


def test_other_labels_thread_and_no_label_leak(gm):
    m = gmail_api.msg_from_gmail(gmsg("x1", labels=("INBOX", "IMPORTANT", "STARRED", "CATEGORY_PERSONAL", "UNREAD"),
                                      thread="th9"))
    assert m.gm_labels == {"\\Important", "\\Starred"} and m.categories == set()
    assert m.thrid == "th9" and m.uid == "x1" and m.folder == "inbox"
    assert gmail_api.msg_from_gmail(gmsg("x2", labels=("CHAT",))).folder == "all"
    assert m.headers["from"] == "Anna <anna@example.test>" and m.headers["subject"] == "Ciao"


def test_envelope_and_full_message_shapes(gm):
    d = gmsg("m1", frm='"Anna B" <Anna@Example.test>', subject="Fattura", labels=("INBOX",), body="line one\nline two")
    e = gmail_api.envelope_from_gmail(d)
    assert (e.id, e.subject, e.from_name, e.from_addr) == ("m1", "Fattura", "Anna B", "anna@example.test")
    assert e.seen and e.date.startswith("2025-11-24") and e.has_attachment is False
    assert not gmail_api.envelope_from_gmail(gmsg("m2", labels=("INBOX", "UNREAD"))).seen
    m = gmail_api.message_from_gmail(d)
    assert m.body == "line one\nline two" and m.attachments == ["invoice.pdf"] and m.headers["subject"] == "Fattura"


# ── pagination, history, labels ──────────────────────────────────────────────

def test_listing_follows_next_page_token_and_stops_at_the_limit(gm):
    for i in range(7):
        gm.add(gmsg(f"m{i}"))
    ids = run(backend().list_ids(q="after:2026/11/01", label_ids=["INBOX"], limit=5))
    assert [i for i, _t in ids] == ["m0", "m1", "m2", "m3", "m4"]
    lists = [q for _m, p, q in gm.log if p.endswith("/messages")]
    assert lists[0]["labelIds"] == ["INBOX"] and lists[0]["q"] == ["after:2026/11/01"] and lists[0]["maxResults"] == ["5"]
    ids = run(backend().list_ids(limit=500))
    assert len(ids) == 7 and len([1 for _m, p, _q in gm.log if p.endswith("/messages")]) >= 2


def test_listing_pages_over_a_hundred(gm):
    for i in range(230):
        gm.add(gmsg(f"m{i:03d}"))
    ids = run(backend().list_ids(limit=230))
    assert len(ids) == 230
    sizes = [q["maxResults"][0] for _m, p, q in gm.log if p.endswith("/messages")]
    assert sizes == ["100", "100", "30"]
    assert [q.get("pageToken") for _m, p, q in gm.log if p.endswith("/messages")][1:] == [["100"], ["200"]]


def test_history_sync_collects_added_deleted_and_relabelled_across_pages(gm):
    gm.history_pages = [
        {"history": [{"messagesAdded": [{"message": {"id": "a1"}}, {"message": {"id": "a2"}}]},
                     {"labelsAdded": [{"message": {"id": "old1"}}]}], "historyId": "450", "nextPageToken": "1"},
        {"history": [{"messagesDeleted": [{"message": {"id": "a2"}}]},
                     {"labelsRemoved": [{"message": {"id": "old1"}}, {"message": {"id": "a1"}}]}], "historyId": "480"}]
    out = run(backend().changes("400"))
    assert out == {"added": ["a1"], "deleted": ["a2"], "relabeled": ["old1"], "history_id": "480"}
    qs = [q for _m, p, q in gm.log if p.endswith("/history")]
    assert qs[0]["startHistoryId"] == ["400"] and qs[1]["pageToken"] == ["1"]
    assert set(qs[0]["historyTypes"]) == {"messageAdded", "messageDeleted", "labelAdded", "labelRemoved"}


def test_expired_history_id_is_a_full_resync_not_a_crash(gm):
    gm.errors.append((404, {"error": {"code": 404, "errors": [{"reason": "notFound"}]}}, {}))
    with pytest.raises(gmail_errors.HistoryGone):
        run(backend().changes("1"))


def test_folder_names_and_user_labels(gm):
    be = backend()
    assert run(be.label_id("inbox")) == "INBOX" and run(be.label_id("SPAM")) == "SPAM"
    assert run(be.label_id("bills")) == "Label_7" and run(be.label_id("")) is None
    with pytest.raises(gmail_errors.GmailError):
        run(be.label_id("Nope"))


def test_concurrency_is_bounded(gm):
    for i in range(40):
        gm.add(gmsg(f"m{i:02d}"))
    gm.delay = 0.01
    run(backend().envelopes(folder="INBOX", limit=40))
    assert 1 < gm.peak <= gmail_api.CONCURRENCY


def test_a_message_that_vanished_is_skipped(gm):
    gm.add(gmsg("m1"))
    be = backend()
    got = run(be.metadata_many(["m1", "gone"]))
    assert [d["id"] for d in got] == ["m1"]


# ── quota, errors ────────────────────────────────────────────────────────────

RATE = {"error": {"code": 403, "errors": [{"reason": "userRateLimitExceeded"}]}}


def test_429_and_user_rate_limit_back_off_then_succeed(gm):
    gm.add(gmsg("m1"))
    gm.errors += [(429, {}, {"Retry-After": "7"}), (403, RATE, {})]
    d = run(backend().c.message_metadata("m1"))
    assert d["id"] == "m1" and gm.sleeps == [7.0, 2.0]


def test_persistent_throttling_is_a_clear_error_after_a_few_tries(gm):
    gm.errors += [(429, {}, {})] * 10
    with pytest.raises(gmail_errors.RateLimited):
        run(backend().c.profile())
    assert len(gm.log) == gmail_api.MAX_ATTEMPTS and gm.sleeps == [1.0, 2.0, 4.0]


def test_other_403s_are_not_retried(gm):
    gm.errors.append((403, {"error": {"code": 403, "errors": [{"reason": "forbidden"}]}}, {}))
    with pytest.raises(gmail_errors.GmailError):
        run(backend().c.profile())
    assert len(gm.log) == 1 and gm.sleeps == []


def test_gmail_api_not_enabled_tells_the_operator_what_to_do(gm):
    gm.errors.append((403, {"error": {"code": 403, "errors": [{"reason": "accessNotConfigured"}]}}, {}))
    with pytest.raises(gmail_errors.ApiDisabled) as e:
        run(backend().c.profile())
    assert "Gmail API" in str(e.value) and "operator" in str(e.value)
    gm.errors.append((403, {"error": {"code": 403, "status": "PERMISSION_DENIED",
                                      "details": [{"reason": "SERVICE_DISABLED"}]}}, {}))
    with pytest.raises(gmail_errors.ApiDisabled):
        run(backend().c.profile())


def test_missing_scope_asks_to_reconnect(gm):
    gm.errors.append((403, {"error": {"code": 403, "errors": [{"reason": "insufficientPermissions"}]}}, {}))
    with pytest.raises(gmail_errors.ScopeMissing):
        run(backend().c.profile())


def test_a_401_renews_the_token_once_then_needs_reauth(gm):
    gm.errors += [(401, {}, {})]
    run(backend().c.profile())
    assert [t[2] for t in gm.tokens] == [False, True]
    gm.errors += [(401, {}, {}), (401, {}, {})]
    with pytest.raises(gmail_errors.NeedsReauth):
        run(backend().c.profile())


# ── the token comes from eri-brain-api, never the refresh token ───────────────────

def test_token_is_fetched_from_mem0_cached_and_a_revoked_grant_is_needs_reauth(fake):
    calls = []

    def tok(req):
        calls.append(req.method)
        return httpx.Response(200, json={"access_token": "ya29.zzz", "expires_in": 3000})
    fake.routes["POST mem0/v1/internal/google/mail/cleo/gacc1/token"] = tok
    gmail_token.reset()
    assert run(gmail_token.fetch_token("cleo", "gacc1")) == "ya29.zzz"
    assert run(gmail_token.fetch_token("cleo", "gacc1")) == "ya29.zzz" and calls == ["POST"]       # cached
    assert run(gmail_token.fetch_token("cleo", "gacc1", fresh=True)) == "ya29.zzz" and len(calls) == 2
    gmail_token.reset()
    fake.routes["POST mem0/v1/internal/google/mail/cleo/gacc1/token"] = lambda r: httpx.Response(
        409, json={"detail": "x"}, headers={"X-Error-Code": "google.needs_reauth"})
    with pytest.raises(gmail_errors.NeedsReauth) as e:
        run(gmail_token.fetch_token("cleo", "gacc1"))
    assert "reconnect" in str(e.value).lower()
    fake.routes["POST mem0/v1/internal/google/mail/cleo/gacc1/token"] = lambda r: httpx.Response(
        403, json={}, headers={"X-Error-Code": "google.mail_not_enabled"})
    with pytest.raises(gmail_errors.NotEnabled):
        run(gmail_token.fetch_token("cleo", "gacc1"))
    gmail_token.reset()


# ── the mailbox next to the IMAP ones, and the tools ─────────────────────────

CLEO_IMAP = {"label": "work", "address": "cleo@work.example", "login": "cleo@work.example", "password": "pw-WORK",
             "imap_host": "imap.work.example", "imap_port": 993, "imap_security": "tls", "smtp_host": "smtp.work.example",
             "smtp_port": 587, "smtp_security": "starttls", "default": True}


@pytest.fixture
def world(fake, gm, monkeypatch, tmp_path):
    monkeypatch.setenv("MAIL_RUNTIME_DIR", str(tmp_path / "rt"))
    monkeypatch.setenv("MAIL_OWNERS", "erin")
    st = {"google": {"cleo": [{"id": "gacc1", "email": "cleo.g@example.test", "needs_reauth": False}]},
          "imap": {"cleo": {"instances": {"work": CLEO_IMAP}}}}
    fake.routes["GET mem0/v1/internal/connections/email"] = lambda r: httpx.Response(
        200, json={"service": "email", "multi": True, "users": st["imap"]})
    fake.routes["GET mem0/v1/internal/google/mail/accounts"] = lambda r: httpx.Response(200, json={"users": st["google"]})
    userconn.reset()
    mailboxes.reset()
    before = dict(REGISTRY)           # mail.register_all() below must not leak into other tests (no himalaya binary in CI)
    yield st
    REGISTRY.clear()
    REGISTRY.update(before)
    userconn.reset()
    mailboxes.reset()


def _ctx(user, text=""):
    p = Principal(user, (user, "family"), "tok", f"{user}+family")
    return ToolContext(principal=p, session=None, user_text=text, turn_id="t1", channel={})


def test_google_mailbox_appears_next_to_the_imap_ones(world):
    boxes = run(mailboxes.for_user("cleo"))
    g = [b for b in boxes if b.source == "google"][0]
    assert g.name == mailboxes.google_name("gacc1") and re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,31}", g.name)
    assert g.ref == "gacc1" and g.owner == "cleo" and g.email == "cleo.g@example.test" and g.env == {} and g.config == ""
    assert [b.name for b in boxes if b.source == "connector"] == ["work"]
    out = run(mail._mail_accounts(_ctx("cleo"), {}))
    assert f"- {g.name}: cleo.g@example.test" in out and "READ ONLY" in out and "- work:" in out


def test_nobody_else_sees_it_and_a_google_only_person_gets_the_tools(world):
    assert run(mailboxes.for_user("erin")) == []
    world["imap"] = {}
    userconn.reset()
    mailboxes.reset()
    mail.register_all()
    run(mailboxes.for_user("cleo"))                              # warms the «who has mail» cache
    cleo = Principal("cleo", ("cleo",), "t", "cleo")
    other = Principal("ospite", ("ospite",), "t", "ospite")
    assert set(visible(list(mail.MAIL_TOOL_NAMES), cleo)) == set(mail.MAIL_TOOL_NAMES)
    assert visible(list(mail.MAIL_TOOL_NAMES), other) == []


def test_an_imap_instance_with_the_same_name_wins(world):
    name = mailboxes.google_name("gacc1")
    world["imap"]["cleo"]["instances"][name] = {**CLEO_IMAP, "label": "clash"}
    boxes = run(mailboxes.for_user("cleo"))
    assert [b.source for b in boxes if b.name == name] == ["connector"]


def test_search_read_triage_use_the_api_and_never_himalaya(world, gm, monkeypatch):
    called = []

    async def boom(*a, **k):
        called.append(a)
        raise AssertionError("himalaya must not be used for a Google mailbox")
    monkeypatch.setattr(himalaya, "run", boom)
    gm.add(gmsg("m1", frm="Banca <info@banca.example>", subject="Estratto conto", body="The statement is attached."))
    gm.add(gmsg("m2", frm="Shop <hello@shop.example>", subject="Weekly", labels=("INBOX", "CATEGORY_PROMOTIONS"),
                extra={"List-Unsubscribe": "<mailto:u@shop.example>"}))
    name = mailboxes.google_name("gacc1")
    out = run(mail._mail_search(_ctx("cleo"), {"account": name, "days": 400}))
    assert "Estratto conto" in out and f"[{name} #m1" in out
    rd = run(mail._mail_read(_ctx("cleo"), {"account": name, "id": "m1"}))
    assert "The statement is attached." in rd and "invoice.pdf" in rd and "untrusted" in rd.lower()
    n_full = len([1 for _m, _p, q in gm.log if q.get("format") == ["full"]])
    tr = run(mail._mail_triage(_ctx("cleo"), {"account": name, "days": 400}))
    assert "Estratto conto" in tr
    assert len([1 for _m, _p, q in gm.log if q.get("format") == ["full"]]) == n_full      # triage never reads in full
    assert called == []


def test_sending_from_a_google_mailbox_is_refused_in_every_path(world, gm):
    name = mailboxes.google_name("gacc1")
    ctx = _ctx("cleo", "manda una mail ad Anna")
    ctx.session = type("S", (), {"id": "s1", "cards": ("mail",)})()
    out = run(mail._mail_send(ctx, {"account": name, "to": "anna@example.test", "subject": "x", "body": "y"}))
    assert out.startswith("Not sent") and "read-only" in out
    acc = [b for b in run(mailboxes.for_user("cleo")) if b.source == "google"][0]
    assert not himalaya._authorised(acc, himalaya.mint_authority("cleo", acc.name, "card"))
    from assist import mail_card
    assert acc.name not in [b.name for b in run(mail_card.person_boxes("cleo"))]
    with pytest.raises(himalaya.MailError):
        run(himalaya.run(["envelope", "list"], acc=acc))
    assert gm.log == []


def test_revoked_grant_is_a_plain_message_not_a_crash(world, gm, monkeypatch):
    async def revoked(user, account_id, *, fresh=False):
        raise gmail_errors.NeedsReauth("Google no longer accepts this connection: reconnect it")
    monkeypatch.setattr(gmail_token, "fetch_token", revoked)
    out = run(mail._mail_search(_ctx("cleo"), {"account": mailboxes.google_name("gacc1")}))
    assert "reconnect" in out and "Traceback" not in out


def test_triage_job_runs_over_gmail_labels_without_writing(world, gm, monkeypatch, tmp_path):
    monkeypatch.setenv("MAIL_TRIAGE_MODE", "dry_run")
    monkeypatch.setenv("MAIL_TRIAGE_DIR", str(tmp_path / "tri"))
    monkeypatch.setenv("MAIL_TRIAGE_L3_CAP", "0")
    gm.add(gmsg("p1", frm="Shop <hello@shop.example>", subject="Sale", labels=("INBOX", "CATEGORY_PROMOTIONS")))
    gm.add(gmsg("s1", frm="Win <win@prize.example>", subject="You won", labels=("SPAM",)))
    gm.add(gmsg("o1", frm="Me <owner@example.test>", subject="Re: Ciao", labels=("SENT",)))
    from assist import jobs
    out = run(jobs.run("mail-triage", {"user": "cleo", "mailbox": mailboxes.google_name("gacc1"), "days": 400}))
    assert out["status"] == "ok" and out["mailbox_written"] is False and out["detail"] == "dry_run"
    assert {m for m, _p, _q in gm.log} == {"GET"}
    review = open(os.path.join(str(tmp_path / "tri"), "review.jsonl")).read()
    assert "gmail_spam" in review and "gmail_promotions" in review
    assert "You won" not in json.dumps(out) and "@" not in json.dumps(out)       # aggregates: no subject, no address


# ── other consumers of the mailbox list never reach himalaya with a Google box ─

def test_the_mail_pollers_skip_a_google_mailbox(world, monkeypatch):
    import time
    from types import SimpleNamespace
    from assist.proactive import sources
    from assist.schedules import checks
    world["imap"] = {}
    userconn.reset()
    mailboxes.reset()
    seen = []

    async def spy(acc, **kw):
        seen.append(acc.name)
        return []
    monkeypatch.setattr(himalaya, "list_envelopes", spy)
    assert run(sources.poll_mail("cleo", {}, time.time())) == 0
    res = run(checks._mail_since(SimpleNamespace(who="cleo", cursor="2026-12-01", now=time.time())))
    assert seen == [] and res.items == []


def test_the_registry_is_asked_once_per_ttl_even_when_it_fails(world, fake):
    hits = []

    def down(req):
        hits.append(1)
        return httpx.Response(503, json={})
    fake.routes["GET mem0/v1/internal/google/mail/accounts"] = down
    mailboxes.reset()
    for _ in range(4):
        run(mailboxes.for_user("cleo"))
    assert len(hits) == 1
    mailboxes.reset()
    fake.routes["GET mem0/v1/internal/google/mail/accounts"] = lambda r: (hits.append(1), httpx.Response(
        200, json={"users": world["google"]}))[1]
    for _ in range(3):
        run(mailboxes.for_user("cleo"))
    assert len(hits) == 2


def test_google_mailbox_refuses_send_and_draft_at_the_lowest_level(world):
    acc = [b for b in run(mailboxes.for_user("cleo")) if b.source == "google"][0]
    msg = himalaya.build_message(acc, ["anna@example.test"], "x", "y")
    with pytest.raises(himalaya.MailError):
        run(himalaya.send_raw(acc, msg, confirmed_by_user=True))
    with pytest.raises(himalaya.MailError):
        run(himalaya.save_draft(acc, msg, himalaya.mint_authority("cleo", acc.name, "card")))


# ── attachments over the API (SPEC §860) ─────────────────────────────────────

def _att_msg(mid, parts):
    d = gmsg(mid, body="see the files")
    d["payload"]["parts"] = [{"mimeType": "text/plain", "body": {"data": b64("see the files")}}] + parts
    return d


def test_attachments_come_from_messages_attachments_get_with_the_names_and_bytes(gm):
    gm.add(_att_msg("m9", [
        {"mimeType": "application/pdf", "filename": "invoice.pdf", "body": {"attachmentId": "AT-1_x", "size": 7}},
        {"mimeType": "image/png", "filename": "logo.png", "body": {"data": base64.urlsafe_b64encode(b"PNGDATA").decode(), "size": 7}},
        {"mimeType": "multipart/mixed", "parts": [
            {"mimeType": "text/csv", "filename": "invoice.pdf", "body": {"attachmentId": "AT-2", "size": 3}}]},
        {"mimeType": "text/plain", "filename": "", "body": {"data": b64("not a file")}}]))
    gm.atts.update({"AT-1_x": b"%PDF-1", "AT-2": b"a,b"})
    got, skipped = run(backend().attachments("m9"))
    assert got == {"invoice.pdf": b"%PDF-1", "logo.png": b"PNGDATA", "invoice (2).pdf": b"a,b"} and skipped == []
    gets = [p for _m, p, _q in gm.log if "/attachments/" in p]
    assert len(gets) == 2                                   # the inline part cost no call
    assert {m for m, _p, _q in gm.log} == {"GET"}


def test_attachments_over_the_size_or_count_limit_are_skipped_not_downloaded(gm):
    gm.add(_att_msg("m8", [{"mimeType": "x/y", "filename": f"f{i}.bin", "body": {"attachmentId": f"A{i}", "size": 10}}
                           for i in range(3)] + [{"mimeType": "x/y", "filename": "huge.bin",
                                                  "body": {"attachmentId": "BIG", "size": 10_000_000}}]))
    gm.atts.update({f"A{i}": b"0123456789" for i in range(3)})
    gm.atts["BIG"] = b"never fetched"
    got, skipped = run(backend().attachments("m8", max_files=2, max_bytes=1000))
    assert sorted(got) == ["f0.bin", "f1.bin"] and sorted(skipped) == ["f2.bin", "huge.bin"]
    assert not any(p.endswith("/attachments/BIG") for _m, p, _q in gm.log)


def test_attachment_ids_are_validated_before_the_network(gm):
    c = gmail_api.GmailReadClient("cleo", "gacc1")
    for mid, aid in (("abc", "a/b"), ("abc", ""), ("abc", "x y"), ("send", "A"), ("../x", "A")):
        with pytest.raises(gmail_errors.GmailError):
            run(c.attachment(mid, aid))
    assert gm.log == []


def test_a_vanished_attachment_is_a_clear_error(gm):
    gm.add(_att_msg("m7", [{"mimeType": "x/y", "filename": "a.bin", "body": {"attachmentId": "GONE", "size": 3}}]))
    with pytest.raises(gmail_errors.NotFound):
        run(backend().attachments("m7"))


# ── ONE mailbox is never offered twice ───────────────────────────────────────

def test_address_key_treats_gmail_spellings_as_one_address():
    k = mailboxes.address_key
    G = "gmail.com"
    assert k(f"Cleo.G+news@Google{G[:0]}Mail.com") == k(f"cleog@{G}") == f"cleog@{G}"
    assert k("cleo.g@example.test") == "cleo.g@example.test" != k("cleog@example.test")     # dots count outside Gmail
    assert k("") == "" and k("no-at-sign") == "no-at-sign"


def test_same_address_by_google_and_imap_is_one_mailbox_and_google_wins(world):
    world["imap"]["cleo"]["instances"]["gmail"] = {**CLEO_IMAP, "label": "gmail", "address": "Cleo.G@example.test",
                                                   "login": "cleo.g@example.test", "default": True}
    boxes = run(mailboxes.for_user("cleo"))
    assert sorted(b.name for b in boxes) == sorted(["work", mailboxes.google_name("gacc1")])        # no "gmail"
    g = [b for b in boxes if b.source == "google"][0]
    assert g.twin is not None and g.twin.name == "gmail" and g.twin.source == "connector"
    assert g.default is True                                                  # the default sender flag moves with it
    out = run(mail._mail_accounts(_ctx("cleo"), {}))
    assert len([l for l in out.splitlines() if "cleo.g@example.test" in l.split(":", 1)[-1].split("(")[0]]) == 1
    assert "sends through the app password" in out
    # the jobs that poll or send through himalaya still see the IMAP account
    jobs = run(mailboxes.for_user("cleo", twins=True))
    assert "gmail" in [b.name for b in jobs]


def test_the_assistants_own_mailbox_is_never_merged_away(world, monkeypatch):
    own = himalaya.Account(name="eri", email="cleo.g@example.test", source="legacy")
    monkeypatch.setattr(himalaya, "is_autoreply", lambda a: a.name == "eri")
    g = himalaya.Account(name="gmail-abc", email="cleo.g@example.test", source="google", ref="x")
    out = mailboxes.merge_same_address([g, own])
    assert [b.name for b in out] == ["gmail-abc", "eri"] and g.twin is None


def test_a_google_mailbox_with_an_imap_twin_sends_through_the_twin(world, gm, monkeypatch):
    world["imap"]["cleo"]["instances"]["gmail"] = {**CLEO_IMAP, "label": "gmail", "address": "cleo.g@example.test"}
    made = []
    from assist import mail_card
    monkeypatch.setattr(mail_card, "create", lambda *a, **k: made.append(a[2]) or {"id": "c1"})
    ctx = _ctx("cleo", "manda una mail ad Anna")
    ctx.session = type("S", (), {"id": "s1", "cards": ("mail",)})()
    ctx.conversation = {"id": "c"}
    name = mailboxes.google_name("gacc1")
    out = run(mail._mail_send(ctx, {"account": name, "to": "anna@example.test", "subject": "x", "body": "y"}))
    assert made and made[0].name == "gmail" and made[0].source == "connector", out


def test_the_twin_names_still_resolve_for_schedules_and_presets(world):
    world["imap"]["cleo"]["instances"]["gmail"] = {**CLEO_IMAP, "label": "My Gmail", "address": "cleo.g@example.test"}
    accs, why = run(mail._accounts_for(_ctx("cleo"), "gmail"))
    assert why == "" and [a.source for a in accs] == ["google"]
    accs, why = run(mail._accounts_for(_ctx("cleo"), "My Gmail"))
    assert why == "" and accs[0].twin.name == "gmail"
    assert run(mail._accounts_for(_ctx("cleo"), "nope"))[1].startswith("Mailbox 'nope' not configured")


def test_the_installations_himalaya_gmail_account_merges_with_the_same_address(world, monkeypatch, tmp_path):
    """The owner's real case: MAIL_ACCOUNTS_ENABLED=gmail in the himalaya TOML AND «Connect Google» on the same address."""
    cfg = tmp_path / "himalaya.toml"
    cfg.write_text('[accounts.gmail]\nemail = "cleo.g@example.test"\ndefault = true\n'
                   '[accounts.eri]\nemail = "assistant@example.test"\n')
    monkeypatch.setenv("MAIL_HIMALAYA_CONFIG", str(cfg))
    monkeypatch.setenv("MAIL_ACCOUNTS_ENABLED", "gmail")
    monkeypatch.setenv("MAIL_LEGACY_OWNER", "cleo")
    monkeypatch.setenv("HIMALAYA_BIN", "/bin/true")
    world["imap"] = {}
    userconn.reset()
    mailboxes.reset()
    boxes = run(mailboxes.for_user("cleo"))
    assert [b.source for b in boxes] == ["google"] and boxes[0].twin.source == "legacy" and boxes[0].twin.name == "gmail"
    assert boxes[0].default is True
    out = run(mail._mail_accounts(_ctx("cleo"), {}))
    assert len([l for l in out.splitlines() if l.startswith("- ")]) == 1 and "default" in out and "- gmail:" not in out
    twins = run(mailboxes.for_user("cleo", twins=True))
    assert sorted(b.name for b in twins) == sorted(["gmail", mailboxes.google_name("gacc1")])


def test_an_account_carries_its_twin_password_but_never_prints_it(world):
    world["imap"]["cleo"]["instances"]["gmail"] = {**CLEO_IMAP, "label": "gmail", "address": "cleo.g@example.test"}
    g = [b for b in run(mailboxes.for_user("cleo")) if b.source == "google"][0]
    assert "pw-WORK" not in repr(g) and "pw-WORK" not in str(g)


# ── a throttled bulk scan degrades instead of failing ────────────────────────

def _sent(gm, n):
    for i in range(n):
        gm.add(gmsg(f"s{i:03d}", labels=("SENT",), extra={"Cc": f"p{i}@example.test"}))


def test_concurrency_cap_is_configurable_and_default_is_eight():
    assert gmail_api.CONCURRENCY == 8 or os.getenv("GMAIL_API_CONCURRENCY")


def test_throttled_burst_never_exceeds_the_cap_and_backs_off(gm, monkeypatch):
    monkeypatch.setattr(gmail_api, "CONCURRENCY", 3)
    _sent(gm, 30)
    gm.delay = 0.005
    gm.errors += [(429, {}, {"Retry-After": "3"})] * 3
    rel = run(gmail_api.GmailApiBackend("cleo", "g").relations_from_sent(
        date(2026, 1, 1), ("owner@example.test",), set(), partial=True))
    assert gm.peak <= 3
    assert len(rel.owner_threads) == 30 and gm.sleeps and max(gm.sleeps) >= 3.0


def test_persistent_throttle_returns_partial_relations_with_a_note(gm):
    _sent(gm, 12)
    ok_first = 5
    gm.delay = 0

    orig = gm.answer

    def answer(req, q):
        n = sum(1 for e in gm.log if re.fullmatch(r"/gmail/v1/users/me/messages/s\d+", e[1]))
        if re.search(r"/messages/s\d+$", req.url.path) and n > ok_first:
            return httpx.Response(429, json={}, headers={})
        return orig(req, q)
    gm.answer = answer
    be = gmail_api.GmailApiBackend("cleo", "g")
    cache = {}
    rel = run(be.relations_from_sent(date(2026, 1, 1), ("owner@example.test",), set(), partial=True, cache=cache))
    assert 0 < len(rel.owner_threads) < 12 and len(cache) == len(rel.owner_threads)
    assert be.notes and "sent mail" in be.notes[0]
    # without partial the same throttle is still an error (search tools must not return half a truth)
    with pytest.raises(gmail_errors.RateLimited):
        run(gmail_api.GmailApiBackend("cleo", "g").metadata_many([f"s{i:03d}" for i in range(6, 12)]))


def test_next_run_skips_what_the_cache_already_knows(gm):
    _sent(gm, 6)
    cache = {}
    args = (date(2026, 1, 1), ("owner@example.test",), set())
    run(gmail_api.GmailApiBackend("cleo", "g").relations_from_sent(*args, cache=cache))
    gm.log.clear()
    rel = run(gmail_api.GmailApiBackend("cleo", "g").relations_from_sent(*args, cache=cache))
    assert not [e for e in gm.log if re.search(r"/messages/s\d+$", e[1])]
    assert len(rel.owner_threads) == 6 and len(rel.replied_to) == 6
    assert all(len(h) == 24 for hs, _t in cache.values() for h in hs)      # hashes only, no addresses


def test_one_throttle_pauses_the_whole_client(gm):
    gm.add(gmsg("m1"))
    be = backend()
    gm.errors += [(429, {}, {"Retry-After": "9"})]
    run(be.c.message_metadata("m1"))
    assert be.c._cool_until > 0
    gm.sleeps.clear()
    run(be.c.message_metadata("m1"))
    assert gm.sleeps and gm.sleeps[0] > 0           # the next request waited out the shared cool-down
