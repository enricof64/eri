# SPDX-License-Identifier: MPL-2.0
"""ERI Mail read routes (SPEC §941.8): flag, person-only, ownership, live and index modes, threads, messages, HTML,
attachments through the gate, privacy. Everything synthetic; the providers are fakes."""
import base64
import json
import logging
import os
import secrets
import time

import pytest

from assist import attachment_files as af, attachment_gate, himalaya, mailboxes
from assist.mailclient import service as V
from assist.mailclient.adapters.gmail import GmailAdapter
from assist.mailclient.adapters.imap import ImapAdapter, ImapConfig
from conftest import bearer
from _mailfakes import FakeGmail, FakeImap, install_gmail, make_eml

MARK_SUBJECT, MARK_ADDR, MARK_BODY = "QUASARSUBJECT", "pulsaraddr@example.com", "NEBULABODYWORDS"
PDF = b"%PDF-1.4 synthetic " * 30
GM = himalaya.Account(name="gmail-a1b2c3", email="erin@example.com", default=True, source="google", owner="erin", ref="acc1", label="Erin Gmail")
IM = himalaya.Account(name="work-imap", email="erin@work.example.org", source="connector", owner="erin", label="Work")
AG = himalaya.Account(name="assistant", email="assistant@example.com", source="connector", owner="erin", label="Assistant",
                      audience={"chat": "none", "agents": {}, "ai_cloud": False})
FM = himalaya.Account(name="gmail-ffffff", email="frank@example.com", default=True, source="google", owner="frank", ref="accF")
HTML_MAIL = ('<html><body><p>Hello <b>Erin</b></p><img src="http://tracker.example.com/p.gif"><script>alert(1)</script>'
             '<a href="https://shop.example.com/x?utm_source=a">offer</a></body></html>')


def ms(stamp):
    """Gmail's internalDate for a UTC `YYYY-MM-DD HH:MM:SS`: the same instant as the message's Date header."""
    from datetime import datetime, timezone
    return int(datetime.strptime(stamp, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc).timestamp() * 1000)


def keyfile(tmp_path):
    p = tmp_path / "key"
    p.write_text(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode() + "\n")
    os.chmod(p, 0o600)
    return str(p)


class Env:
    pass


@pytest.fixture
def env(fake, client, monkeypatch, tmp_path):
    fake.users = [{"user_id": "erin", "display_name": "Erin", "kind": "human"}, {"user_id": "frank", "display_name": "Frank", "kind": "human"},
                  {"user_id": "bot", "display_name": "Bot", "kind": "agent"}]
    fake.add_token("sbmcp_erin", "erin", ["erin"], name="app-erin-phone")
    fake.add_token("sbmcp_frank", "frank", ["frank"], name="app-frank-phone")
    fake.add_token("sbmcp_all", "erin", ["all"], name="service")
    fake.add_token("sbmcp_lan", "erin", ["erin"], name="lan:erin")
    fake.add_token("sbmcp_bot", "bot", ["bot"], name="app-bot-phone")
    for n in ("pi", "hermes", "mcp-erin"):
        fake.add_token(f"sbmcp_x_{n}", "erin", ["erin"], name=n)
    monkeypatch.setenv("MAIL_CLIENT_ENABLED", "1")
    monkeypatch.setenv("MAIL_STORE_ALLOW_ROOTFS", "1")
    monkeypatch.setenv("MAIL_STORE_MIN_FREE_GB", "0")
    monkeypatch.setenv("MAIL_STORE_KEY_FILE", keyfile(tmp_path))
    monkeypatch.setenv("MAIL_STORE_DIR", str(tmp_path / "store"))
    monkeypatch.setenv("MAIL_TRIAGE_DIR", str(tmp_path / "triage"))

    e = Env()
    e.gmail, e.imap, e.fgmail = FakeGmail(), FakeImap(), FakeGmail()
    e.gmail.add("m1", make_eml(subject="Project kickoff", text="First message.", msgid="<root1@example.com>", date="2026-12-01 09:00:00"),
                labels=("INBOX", "UNREAD"), thread="th1", ms=ms("2026-12-01 09:00:00"))
    e.gmail.add("m2", make_eml(frm="Erin <erin@example.com>", to="Anna <anna@example.com>", subject="Re: Project kickoff", text="Thanks.",
                               msgid="<r2@example.com>", refs="<root1@example.com>", date="2026-12-01 10:00:00"),
                labels=("SENT",), thread="th1", ms=ms("2026-12-01 10:00:00"))       # the owner's reply: Gmail labels it SENT only
    e.gmail.add("m3", make_eml(subject="Re: Project kickoff", text="See the attached invoice. " + MARK_BODY, msgid="<r3@example.com>",
                               refs="<root1@example.com> <r2@example.com>", date="2026-12-01 11:00:00",
                               atts=[("invoice.pdf", PDF, "application/pdf"), ("setup.exe", b"MZ" + b"0" * 50, "application/octet-stream")]),
                labels=("INBOX", "UNREAD"), thread="th1", ms=ms("2026-12-01 11:00:00"))
    e.gmail.add("m4", make_eml(frm="Shop <news@example.net>", subject="Weekly newsletter", text="Deals", html=HTML_MAIL, msgid="<n4@example.net>",
                               date="2026-12-02 08:00:00", extra={"List-Id": "<weekly.example.net>", "List-Unsubscribe": "<mailto:u@example.net>"}),
                labels=("INBOX", "UNREAD", "CATEGORY_PROMOTIONS"), thread="th4", ms=ms("2026-12-02 08:00:00"))
    e.gmail.add("m5", make_eml(frm=f"Pulsar <{MARK_ADDR}>", subject=MARK_SUBJECT + " report", text="body " + MARK_BODY, msgid="<p5@example.com>",
                               date="2026-12-03 08:00:00"), labels=("INBOX", "UNREAD"), thread="th5", ms=ms("2026-12-03 08:00:00"))
    e.fgmail.add("f1", make_eml(subject="Frank only"), labels=("INBOX",), thread="tf")
    for n in (1, 2):
        e.imap.add("INBOX", n, make_eml(subject=f"Work mail {n}", msgid=f"<w{n}@example.org>", date=f"2026-12-0{n} 10:00:00"), flags=())
    install_gmail(monkeypatch, e.gmail)
    e.adapters = {("erin", GM.name): GmailAdapter("erin", "acc1", email="erin@example.com"),
                  ("erin", IM.name): ImapAdapter(ImapConfig("imap.example.org", login="x", password="y"), connect=lambda cfg: e.imap),
                  ("erin", AG.name): ImapAdapter(ImapConfig("imap.example.org", login="x", password="y"), connect=lambda cfg: e.imap),
                  ("frank", FM.name): GmailAdapter("frank", "accF", email="frank@example.com")}
    monkeypatch.setattr(V, "backend_factory", lambda user, acc, row: e.adapters[(user, acc.name)])
    boxes = {"erin": [GM, IM, AG], "frank": [FM]}

    async def for_user(u, **_kw):
        return list(boxes.get(u, []))

    async def rows(user):
        return {}
    monkeypatch.setattr(mailboxes, "for_user", for_user)
    monkeypatch.setattr(mailboxes, "_connector_rows", rows)
    V.reset()
    af._hits.clear()
    yield e
    V.reset()


def get(client, path, tok="sbmcp_erin", **kw):
    return client.get("/v1/mail" + path, headers=bearer(tok), **kw)


def settle(client, box, tok="sbmcp_erin", want="idle"):
    for _ in range(100):
        s = get(client, f"/mailboxes/{box}/changes", tok).json()["status"]
        if s["state"] == want and s.get("last_sync"):
            return s
        time.sleep(0.05)
    raise AssertionError("sync did not settle: " + json.dumps(s))


# ── the flag, the person, the owner ──────────────────────────────────────────

def test_everything_is_off_without_the_flag(client, env, monkeypatch):
    monkeypatch.delenv("MAIL_CLIENT_ENABLED")
    for path in ("/mailboxes", f"/mailboxes/{GM.name}/messages", "/providers"):
        r = get(client, path)
        assert r.status_code == 404 and r.json()["error"]["code"] == "mail.disabled", path


def test_every_route_is_the_persons_own_session_reads_included(client, env):
    for tok in ("sbmcp_all", "sbmcp_lan", "sbmcp_x_pi", "sbmcp_x_hermes", "sbmcp_x_mcp-erin", "sbmcp_bot"):
        for path in ("/mailboxes", f"/mailboxes/{GM.name}/messages", f"/mailboxes/{GM.name}/threads/th1",
                     f"/mailboxes/{GM.name}/messages/g:m1", "/providers"):
            r = get(client, path, tok)
            assert r.status_code == 403 and r.json()["error"]["code"] == "mail.person_only", (tok, path)


def test_another_persons_mailbox_is_a_404(client, env):
    assert get(client, f"/mailboxes/{FM.name}/messages").status_code == 404
    assert get(client, f"/mailboxes/{FM.name}/messages/g:f1").status_code == 404
    r = get(client, f"/mailboxes/{GM.name}/messages/g:f1")          # a message that is not in Erin's account
    assert r.status_code == 404 and not env.fgmail.log
    assert [m["id"] for m in get(client, "/mailboxes", "sbmcp_frank").json()["mailboxes"]] == [FM.name]


def test_the_mailbox_list_carries_mode_audience_depth_and_the_agent_badge(client, env):
    boxes = {m["id"]: m for m in get(client, "/mailboxes").json()["mailboxes"]}
    g = boxes[GM.name]
    assert g["provider"] == "gmail_api" and g["mode"] == "index" and g["depth"] == "connect" and g["write_enabled"] is False
    assert g["audience"]["chat"] == "read" and g["audience"]["legacy"] is True and g["audience"]["label"] == "chat_read"
    assert g["owner_kind"] == "person" and set(g["caps"]) == {"read", "search_server", "raw_fetch", "labels"}
    assert boxes[IM.name]["provider"] == "imap" and boxes[IM.name]["audience"]["label"] == "chat_read"
    assert boxes[AG.name]["audience"]["chat"] == "none" and boxes[AG.name]["audience"]["label"] == "only_you"


def test_without_a_store_every_mailbox_is_live_and_nothing_is_written(client, env, monkeypatch, tmp_path):
    monkeypatch.delenv("MAIL_STORE_DIR")
    g = {m["id"]: m for m in get(client, "/mailboxes").json()["mailboxes"]}[GM.name]
    assert g["mode"] == "live" and g["mode_note"] == "mail.store_unavailable"
    assert not (tmp_path / "store").exists()


def test_work_and_shared_mailboxes_stay_live(client, env, monkeypatch):
    async def rows(user):
        return {IM.name: {"kind": "work"}}
    monkeypatch.setattr(mailboxes, "_connector_rows", rows)
    boxes = {m["id"]: m for m in get(client, "/mailboxes").json()["mailboxes"]}
    assert boxes[IM.name]["mode"] == "live" and boxes[IM.name]["kind"] == "work" and boxes[GM.name]["mode"] == "index"


# ── live mode ────────────────────────────────────────────────────────────────

def test_live_list_is_the_providers_with_smart_views_from_the_page(client, env, monkeypatch):
    monkeypatch.delenv("MAIL_STORE_DIR")
    r = get(client, f"/mailboxes/{GM.name}/messages", params={"container": "INBOX"}).json()
    assert r["source"] == "provider" and r["items"][0]["subject"].startswith(MARK_SUBJECT)
    assert {i["triage"]["label"] for i in r["items"]} >= {"promo"}
    v = get(client, f"/mailboxes/{GM.name}/messages", params={"container": "INBOX", "view": "promo"}).json()
    assert [i["subject"] for i in v["items"]] == ["Weekly newsletter"]
    n = get(client, f"/mailboxes/{GM.name}/messages", params={"view": "needs_reply"}).json()
    assert n["items"] == [] and n["unavailable"] == "needs_index"
    assert get(client, f"/mailboxes/{GM.name}/messages", params={"view": "bogus"}).status_code == 400
    assert not env.gmail.writes


def test_live_paging_and_a_foreign_cursor(client, env, monkeypatch):
    monkeypatch.delenv("MAIL_STORE_DIR")
    p1 = get(client, f"/mailboxes/{GM.name}/messages", params={"container": "INBOX", "limit": 2}).json()
    assert len(p1["items"]) == 2 and p1["next_cursor"]
    p2 = get(client, f"/mailboxes/{GM.name}/messages", params={"container": "INBOX", "limit": 2, "cursor": p1["next_cursor"]}).json()
    assert not {i["id"] for i in p1["items"]} & {i["id"] for i in p2["items"]}
    r = get(client, f"/mailboxes/{GM.name}/messages", params={"container": "INBOX", "limit": 2, "unread": "true", "cursor": p1["next_cursor"]})
    assert r.status_code == 400 and r.json()["error"]["code"] == "mail.bad_cursor"


def test_imap_live_list_and_folders(client, env, monkeypatch):
    monkeypatch.delenv("MAIL_STORE_DIR")
    r = get(client, f"/mailboxes/{IM.name}/messages").json()
    assert r["source"] == "provider" and [i["subject"] for i in r["items"]] == ["Work mail 2", "Work mail 1"]
    f = get(client, f"/mailboxes/{IM.name}/folders").json()
    assert f["containers"][0]["role"] == "inbox" and any(v["id"] == "needs_reply" and v["available"] is False for v in f["views"])


# ── index mode ───────────────────────────────────────────────────────────────

def test_index_first_fill_then_the_store_serves_lists_views_search_and_counts(client, env):
    first = get(client, f"/mailboxes/{GM.name}/messages").json()
    assert first["source"] == "provider"                          # the first fill runs in the background
    settle(client, GM.name)
    r = get(client, f"/mailboxes/{GM.name}/messages").json()
    assert r["source"] == "store" and len(r["items"]) == 4 and r["items"][0]["subject"].startswith(MARK_SUBJECT)   # the sent reply is stored but is not Inbox mail
    assert [i["subject"] for i in get(client, f"/mailboxes/{GM.name}/messages", params={"view": "promo"}).json()["items"]] == ["Weekly newsletter"]
    assert len(get(client, f"/mailboxes/{GM.name}/messages", params={"unread": "true"}).json()["items"]) == 4
    nr = get(client, f"/mailboxes/{GM.name}/messages", params={"view": "needs_reply"}).json()
    assert nr["source"] == "store" and all(i["triage"]["label"] == "people" for i in nr["items"])
    f = get(client, f"/mailboxes/{GM.name}/folders").json()
    inbox = [c for c in f["containers"] if c["role"] == "inbox"][0]
    assert inbox["total"] == 4 and inbox["unread"] == 4 and {v["id"]: v["count"] for v in f["views"]}["promo"] == 1
    s = get(client, f"/mailboxes/{GM.name}/messages", params={"q": "from:news weekly"}).json()
    assert s["source"] == "store" and [i["subject"] for i in s["items"]] == ["Weekly newsletter"]
    assert [i["subject"] for i in get(client, f"/mailboxes/{GM.name}/messages", params={"q": "quasarsubject"}).json()["items"]] == [MARK_SUBJECT + " report"]
    assert get(client, f"/mailboxes/{GM.name}/messages", params={"q": "quasarsubject", "provider": "true"}).json()["source"] == "provider"
    assert not env.gmail.writes and {m for m, _p, _q in env.gmail.log} == {"GET"}


def test_index_sync_picks_up_new_mail_and_a_deletion_and_the_changes_cursor_moves(client, env):
    get(client, f"/mailboxes/{GM.name}/messages")
    s0 = settle(client, GM.name)
    c0 = get(client, f"/mailboxes/{GM.name}/changes").json()
    assert c0["changed"] is True and get(client, f"/mailboxes/{GM.name}/changes", params={"cursor": c0["cursor"]}).json()["changed"] is False
    env.gmail.add("m6", make_eml(subject="Brand new", msgid="<b6@example.com>", date="2026-12-04 08:00:00"), labels=("INBOX", "UNREAD"), thread="th6", ms=ms("2026-12-04 08:00:00"))
    env.gmail.history = {"history": [{"messagesAdded": [{"message": {"id": "m6"}}]}, {"messagesDeleted": [{"message": {"id": "m1"}}]}], "historyId": "600"}
    r = client.post(f"/v1/mail/mailboxes/{GM.name}/sync", json={"force": True}, headers=bearer("sbmcp_erin")).json()
    assert r["status"]["state"] == "idle" and r["status"]["version"] > s0["version"]
    ids = [i["id"] for i in get(client, f"/mailboxes/{GM.name}/messages").json()["items"]]
    assert "g:m6" in ids and ids[0] == "g:m6"
    c1 = get(client, f"/mailboxes/{GM.name}/changes", params={"cursor": c0["cursor"]}).json()
    assert c1["changed"] is True


def test_a_provider_failure_keeps_what_the_store_has_and_says_so(client, env):
    get(client, f"/mailboxes/{GM.name}/messages")
    settle(client, GM.name)
    env.gmail.gone = False
    env.gmail.history = {"history": [], "historyId": "700"}
    import assist.gmail_token as GT

    async def boom(user, account, fresh=False):
        from assist import gmail_errors
        raise gmail_errors.NeedsReauth("reconnect " + MARK_ADDR)
    old = GT.fetch_token
    GT.fetch_token = boom
    try:
        r = client.post(f"/v1/mail/mailboxes/{GM.name}/sync", json={"force": True}, headers=bearer("sbmcp_erin")).json()
        assert r["status"]["state"] == "error" and r["status"]["error"] == "mail.needs_reauth"
        lst = get(client, f"/mailboxes/{GM.name}/messages").json()
        assert lst["source"] == "store" and lst["stale"] is True and len(lst["items"]) == 4
    finally:
        GT.fetch_token = old


def test_imap_index_sync_and_uidvalidity_reset_rematches_without_duplicates(client, env):
    get(client, f"/mailboxes/{IM.name}/messages")
    settle(client, IM.name)
    r = get(client, f"/mailboxes/{IM.name}/messages").json()
    assert r["source"] == "store" and len(r["items"]) == 2
    before = {i["message_id"]: i["id"] for i in r["items"]}
    env.imap.folders["INBOX"]["uv"] = 99                               # the server renumbered the folder
    client.post(f"/v1/mail/mailboxes/{IM.name}/sync", json={"force": True}, headers=bearer("sbmcp_erin"))
    after = get(client, f"/mailboxes/{IM.name}/messages").json()["items"]
    assert len(after) == 2 and {i["message_id"] for i in after} == set(before)
    assert all(i["id"].split(".")[1] == "99" for i in after) and all(i["id"] != before[i["message_id"]] for i in after)


# ── threads, messages, HTML ──────────────────────────────────────────────────

def test_thread_view_opens_the_last_message_and_folds_the_rest(client, env, monkeypatch):
    monkeypatch.delenv("MAIL_STORE_DIR")
    t = get(client, f"/mailboxes/{GM.name}/threads/th1").json()
    assert [m["id"] for m in t["messages"]] == ["g:m1", "g:m2", "g:m3"]
    assert t["messages"][0]["text"] is None and "See the attached invoice." in t["messages"][2]["text"]
    assert [a["name"] for a in t["messages"][2]["attachments"]] == ["invoice.pdf", "setup.exe"]
    t2 = get(client, f"/mailboxes/{GM.name}/threads/th1", params={"open": "g:m1"}).json()
    assert "First message." in t2["messages"][0]["text"]


def test_message_text_goes_through_the_cleaner_and_html_is_sanitised(client, env):
    m = get(client, f"/mailboxes/{GM.name}/messages/g:m4").json()
    assert m["has_html"] is True and m["triage"]["label"] == "promo"
    h = get(client, f"/mailboxes/{GM.name}/messages/g:m4/html")
    assert h.status_code == 200 and h.headers["content-type"].startswith("text/html")
    assert h.headers["cache-control"] == "private, no-store" and h.headers["x-content-type-options"] == "nosniff"
    assert "default-src 'none'" in h.headers["content-security-policy"] and "frame-ancestors 'self'" in h.headers["content-security-policy"]
    assert h.headers["x-eri-images-blocked"] == "1"
    d = h.text
    assert "Hello" in d and "<script" not in d and "tracker.example.com" not in d and "href=" not in d
    assert get(client, f"/mailboxes/{GM.name}/messages/g:m2/html").json()["error"]["code"] == "mail.no_html"
    src = get(client, f"/mailboxes/{GM.name}/messages/g:m4/source").json()
    assert src["headers"]["list-id"] == "<weekly.example.net>" and "Deals" in src["text"]


def test_a_malformed_id_and_an_unknown_message_are_404(client, env):
    for mid in ("g:nope", "x:1", "i:zz.1.1", "g:../../etc"):
        assert get(client, f"/mailboxes/{GM.name}/messages/{mid}").status_code == 404, mid


# ── attachments ──────────────────────────────────────────────────────────────

def _gate(monkeypatch, verdict="delivered", reason=""):
    calls = []

    def scan(owner, name, data, **kw):
        calls.append((owner, name, kw.get("channel")))
        return attachment_gate.Verdict(verdict, mode="av_only" if verdict == "delivered" else "", reason=reason)
    monkeypatch.setattr(attachment_gate, "scan", scan)
    return calls


def test_attachment_preview_and_download_only_through_the_gate(client, env, monkeypatch):
    calls = _gate(monkeypatch)
    p = get(client, f"/mailboxes/{GM.name}/messages/g:m3/attachments/p0/preview")
    assert p.status_code == 200 and p.headers["content-type"] == "application/pdf" and p.headers["x-content-type-options"] == "nosniff"
    d = get(client, f"/mailboxes/{GM.name}/messages/g:m3/attachments/p0/download")
    assert d.status_code == 200 and d.content == PDF and d.headers["content-disposition"].startswith("attachment;")
    assert d.headers["content-type"] == "application/octet-stream" and d.headers["x-content-type-options"] == "nosniff"
    assert calls == [("erin", "invoice.pdf", "share")] * 2


def test_a_blocked_gate_never_lets_bytes_out(client, env, monkeypatch):
    _gate(monkeypatch, "blocked", "virus")
    r = get(client, f"/mailboxes/{GM.name}/messages/g:m3/attachments/p0/download")
    assert r.status_code == 422 and r.json()["error"]["code"] == "mail.attachment_blocked" and b"%PDF" not in r.content


def test_an_unconfigured_gate_means_no_bytes_at_all(client, env, monkeypatch):
    monkeypatch.delenv("ATTACH_GATE_URL", raising=False)
    r = get(client, f"/mailboxes/{GM.name}/messages/g:m3/attachments/p0/preview")
    assert r.status_code == 422 and b"%PDF" not in r.content


def test_a_risky_type_needs_a_confirmation_and_an_oversize_file_is_refused(client, env, monkeypatch):
    _gate(monkeypatch)
    r = get(client, f"/mailboxes/{GM.name}/messages/g:m3/attachments/p1/download")
    assert r.status_code == 409 and r.json()["error"]["code"] == "mail.attachment_risky"
    assert get(client, f"/mailboxes/{GM.name}/messages/g:m3/attachments/p1/download", params={"confirm": "true"}).status_code == 200
    monkeypatch.setenv("MAIL_ATTACH_MAX_MB", "0.00001")
    assert get(client, f"/mailboxes/{GM.name}/messages/g:m3/attachments/p0/download").status_code == 413
    assert get(client, f"/mailboxes/{GM.name}/messages/g:m3/attachments/p9/download").status_code == 404
    assert get(client, f"/mailboxes/{GM.name}/messages/g:m3/attachments/..%2f/download").status_code == 404


def test_an_office_file_has_no_preview_but_downloads(client, env, monkeypatch):
    _gate(monkeypatch)
    env.gmail.add("m7", make_eml(subject="Sheet", msgid="<s7@example.com>", atts=[("a.docx", b"PK\x03\x04" + b"0" * 60, "application/vnd.openxmlformats-officedocument.wordprocessingml.document")]), thread="th7")
    assert get(client, f"/mailboxes/{GM.name}/messages/g:m7/attachments/p0/preview").status_code == 404
    assert get(client, f"/mailboxes/{GM.name}/messages/g:m7/attachments/p0/download").status_code == 200


# ── privacy ──────────────────────────────────────────────────────────────────

def test_mail_content_never_reaches_a_log_an_error_body_or_the_usage_report(client, env, caplog, tmp_path):
    caplog.set_level(logging.DEBUG)
    bodies = []
    for path in ("/mailboxes", f"/mailboxes/{GM.name}/folders", f"/mailboxes/{GM.name}/usage"):
        bodies.append(get(client, path).text)
    get(client, f"/mailboxes/{GM.name}/messages")
    settle(client, GM.name)
    bodies.append(get(client, f"/mailboxes/{GM.name}/usage").text)
    bodies.append(get(client, f"/mailboxes/{GM.name}/changes").text)
    bodies.append(get(client, f"/mailboxes/{GM.name}/messages/g:nope").text)
    bodies.append(get(client, f"/mailboxes/{FM.name}/messages").text)
    import assist.gmail_token as GT

    async def boom(user, account, fresh=False):
        from assist import gmail_errors
        raise gmail_errors.GmailError("failed for " + MARK_ADDR + " " + MARK_SUBJECT)
    old = GT.fetch_token
    GT.fetch_token = boom
    try:
        r = get(client, f"/mailboxes/{GM.name}/messages/g:m5")
        assert r.status_code in (502, 409)
        bodies.append(r.text)
        off = get(client, f"/mailboxes/{GM.name}/threads/th5")        # offline: the index answers, with no bodies, and says so
        assert off.status_code == 200 and off.json()["stale"] is True and off.json()["messages"][0]["text"] is None
        r = get(client, f"/mailboxes/{GM.name}/threads/th-not-in-the-index")
        assert r.status_code in (502, 409)
        bodies.append(r.text)
        client.post(f"/v1/mail/mailboxes/{GM.name}/sync", json={"force": True}, headers=bearer("sbmcp_erin"))
    finally:
        GT.fetch_token = old
    for text in bodies + [caplog.text]:
        for marker in (MARK_SUBJECT, MARK_ADDR, MARK_BODY):
            assert marker not in text, marker
    # and at rest: neither the metadata database nor any path holds a marker (the FTS vocabulary is the documented exception)
    for dp, _d, files in os.walk(tmp_path / "store"):
        for f in files:
            assert MARK_ADDR not in dp and MARK_SUBJECT not in dp
            if f.startswith("meta.db"):
                data = open(os.path.join(dp, f), "rb").read()
                assert MARK_SUBJECT.encode() not in data and MARK_ADDR.encode() not in data


def test_searches_are_rate_limited(client, env):
    codes = [get(client, f"/mailboxes/{GM.name}/messages", params={"q": "x"}).status_code for _ in range(32)]
    assert codes.count(429) >= 1 and 429 not in codes[:29]


def test_the_provider_catalog_and_discovery_stubs_answer_the_person(client, env):
    assert any(p["id"] == "icloud" for p in get(client, "/providers").json()["providers"])
    r = client.post("/v1/mail/discover", json={"address": "x@icloud.com"}, headers=bearer("sbmcp_erin")).json()
    assert r["provider"] == "icloud" and r["confidence"] == "catalog"
    assert client.post("/v1/mail/discover", json={"address": "x@icloud.com"}, headers=bearer("sbmcp_bot")).status_code == 403


# ── index mode: what the store must get right (mail that leaves, replies that were sent, operators) ──────────────

def _sync(client, box):
    return client.post(f"/v1/mail/mailboxes/{box}/sync", json={"force": True}, headers=bearer("sbmcp_erin")).json()["status"]


def _ids(client, box, **params):
    return [i["id"] for i in get(client, f"/mailboxes/{box}/messages", params=params).json()["items"]]


def test_mail_archived_elsewhere_leaves_the_stored_inbox_and_a_new_one_comes_in(client, env):
    get(client, f"/mailboxes/{GM.name}/messages")
    settle(client, GM.name)
    assert "g:m1" in _ids(client, GM.name)
    env.gmail.msgs["m1"]["labels"] = ["UNREAD"]                                      # archived in another client: INBOX removed
    env.gmail.history = {"history": [{"labelsRemoved": [{"message": {"id": "m1"}, "labelIds": ["INBOX"]}]}], "historyId": "601"}
    assert _sync(client, GM.name)["state"] == "idle"
    ids = _ids(client, GM.name)
    assert "g:m1" not in ids and len(ids) == 3
    # and it was fetched by id, one message, not a re-list of the Inbox
    metas = [p for m, p, q in env.gmail.log if p.endswith("/m1") and q.get("format") == ["metadata"]]
    assert metas


def test_imap_mail_deleted_or_moved_elsewhere_leaves_the_list(client, env):
    get(client, f"/mailboxes/{IM.name}/messages")
    settle(client, IM.name)
    assert len(_ids(client, IM.name)) == 2
    del env.imap.folders["INBOX"]["msgs"][1]                                          # deleted/moved in another client
    assert _sync(client, IM.name)["state"] == "idle"
    assert len(_ids(client, IM.name)) == 1
    env.imap.add("INBOX", 9, make_eml(subject="Arrived", msgid="<a9@example.org>", date="2026-12-05 10:00:00"), flags=())
    _sync(client, IM.name)
    assert [i["subject"] for i in get(client, f"/mailboxes/{IM.name}/messages").json()["items"]][0] == "Arrived"


def _contact(tmp_path, addr):
    from assist import mail_triage
    d = tmp_path / "triage"
    d.mkdir(exist_ok=True)
    (d / "contacts.hashes").write_text(mail_triage.h(addr) + "\n")


def test_a_thread_whose_last_message_is_the_owners_reply_is_not_owed(client, env, tmp_path):
    _contact(tmp_path, "anna@example.com")
    get(client, f"/mailboxes/{GM.name}/messages")
    settle(client, GM.name)
    owed = lambda: [i["subject"] for i in get(client, f"/mailboxes/{GM.name}/messages", params={"view": "needs_reply"}).json()["items"]]
    assert owed() == ["Re: Project kickoff"]                                           # Anna's m3 is the newest of th1, Erin's m2 is older
    env.gmail.add("m8", make_eml(frm="Erin <erin@example.com>", to="Anna <anna@example.com>", subject="Re: Project kickoff", text="Done.",
                                 msgid="<r8@example.com>", refs="<root1@example.com> <r3@example.com>", date="2026-12-01 12:00:00"),
                  labels=("SENT",), thread="th1", ms=ms("2026-12-01 12:00:00"))
    env.gmail.history = {"history": [{"messagesAdded": [{"message": {"id": "m8"}}]}], "historyId": "602"}
    _sync(client, GM.name)
    assert owed() == []                                                                # the reply was written: nothing owed
    t = get(client, f"/mailboxes/{GM.name}/threads/th1").json()
    assert [m["id"] for m in t["messages"]][-1] == "g:m8" and "g:m2" in [m["id"] for m in t["messages"]]   # the thread has the replies
    assert get(client, f"/mailboxes/{GM.name}/messages", params={"view": "people"}).json()["items"][0]["id"] != "g:m8"   # sent mail is not Inbox mail


def test_imap_thread_and_needs_reply_include_the_sent_folder(client, env, tmp_path):
    _contact(tmp_path, "anna@example.com")
    env.imap.folders["Sent"] = {"uv": 3, "flags": ["\\Sent"], "msgs": {}}
    env.imap.add("INBOX", 5, make_eml(subject="Question", msgid="<q1@example.com>", date="2026-12-03 09:00:00"), flags=())
    env.imap.add("Sent", 1, make_eml(frm="Erin <erin@work.example.org>", to="Anna Rossi <anna@example.com>", subject="Re: Question",
                                      msgid="<q2@example.com>", refs="<q1@example.com>", date="2026-12-03 10:00:00"))
    get(client, f"/mailboxes/{IM.name}/messages")
    settle(client, IM.name)
    owed = [i["subject"] for i in get(client, f"/mailboxes/{IM.name}/messages", params={"view": "needs_reply"}).json()["items"]]
    assert "Question" not in owed                                                      # a reply sits in Sent
    inbox = get(client, f"/mailboxes/{IM.name}/messages").json()["items"]
    q = [i for i in inbox if i["subject"] == "Question"][0]
    t = get(client, f"/mailboxes/{IM.name}/threads/{q['thread_id']}").json()
    assert [m["subject"] for m in t["messages"]] == ["Question", "Re: Question"]
    assert "Re: Question" not in [i["subject"] for i in inbox]


def test_store_search_applies_every_operator_with_and_without_words(client, env):
    get(client, f"/mailboxes/{GM.name}/messages")
    settle(client, GM.name)
    subj = lambda **p: sorted(i["subject"] for i in get(client, f"/mailboxes/{GM.name}/messages", params=p).json()["items"])
    r = get(client, f"/mailboxes/{GM.name}/messages", params={"q": "has:attachment"}).json()
    assert r["source"] == "store" and [i["subject"] for i in r["items"]] == ["Re: Project kickoff"]
    assert get(client, f"/mailboxes/{GM.name}/messages", params={"q": "is:unread"}).json()["source"] == "store"
    assert len(get(client, f"/mailboxes/{GM.name}/messages", params={"q": "is:unread"}).json()["items"]) == 4
    assert subj(q="after:2026-12-03") == [MARK_SUBJECT + " report"]
    assert subj(q="before:2026-12-02") == ["Project kickoff", "Re: Project kickoff", "Re: Project kickoff"]
    assert subj(q="after:2026-12-02 before:2026-12-03") == ["Weekly newsletter"]
    assert subj(q="from:news") == ["Weekly newsletter"] and subj(q="from:example.com kickoff has:attachment") == ["Re: Project kickoff"]
    assert subj(q="subject:newsletter") == ["Weekly newsletter"] and subj(q="subject:deals") == []
    assert subj(q="deals") == []                                                       # a body word: the index has no bodies in slice 1, and says nothing wrong
    assert get(client, f"/mailboxes/{GM.name}/messages", params={"q": "to:owner@example.com"}).json()["source"] == "provider"
    assert get(client, f"/mailboxes/{GM.name}/messages", params={"q": "in:SPAM kickoff"}).json()["source"] == "provider"


def test_imap_search_sees_the_stored_mail_too(client, env):
    get(client, f"/mailboxes/{IM.name}/messages")
    settle(client, IM.name)
    r = get(client, f"/mailboxes/{IM.name}/messages", params={"q": "is:unread work"}).json()
    assert r["source"] == "store" and len(r["items"]) == 2


def test_an_agent_mailbox_carries_its_unread_count_and_nothing_is_marked_read(client, env, monkeypatch):
    monkeypatch.setattr(himalaya, "is_autoreply", lambda acc: acc.name == AG.name)
    V.reset()
    boxes = {m["id"]: m for m in get(client, "/mailboxes").json()["mailboxes"]}
    assert boxes[AG.name]["owner_kind"] == "agent" and boxes[AG.name]["unread"] == 2
    assert "unread" not in boxes[IM.name] and "unread" not in boxes[GM.name]            # only the agents' mailboxes carry it
    assert not any(v in str(l).upper() for l in env.imap.log for v in ("STORE", "APPEND", "EXPUNGE", "COPY"))


def test_an_agent_mailbox_that_does_not_answer_has_no_count_not_a_wrong_one(client, env, monkeypatch):
    monkeypatch.setattr(himalaya, "is_autoreply", lambda acc: acc.name == AG.name)

    class Down:
        caps = set()

        async def list(self, *a, **k):
            raise RuntimeError("down")
    monkeypatch.setattr(V, "backend_for", lambda box: Down() if box.id == AG.name else V.backend_factory(box.user, box.acc, box.row))
    boxes = {m["id"]: m for m in get(client, "/mailboxes").json()["mailboxes"]}
    assert "unread" not in boxes[AG.name]
