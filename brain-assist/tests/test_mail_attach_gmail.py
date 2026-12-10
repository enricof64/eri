# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §860: `mail_save_attachments` on a Gmail mailbox connected through «Connect Google». The attachments come from the
Gmail API (fake Gmail behind httpx.MockTransport); the gate, the confirmation, the idempotency and Nextcloud are the same
code as for himalaya (fake scanner, in-memory WebDAV). Everything is invented."""
import asyncio

import httpx
import pytest

from assist import docstores, http, mail_profile_attach, mailboxes, orchestrator
from assist.auth import Principal
from assist.tools import REGISTRY, ToolContext, mail_attach
from assist.tools import files as ftools

from test_gmail_api import _att_msg, b64, gm, gmsg, world  # noqa: F401  (fixtures + builders)
from test_mail_attach_nextcloud import BASE, NC, FakeScanner, WebDav  # noqa: F401


def run(c):
    return asyncio.run(c)


@pytest.fixture
def gmail_env(world, gm, fake, monkeypatch):  # noqa: F811
    dav, scanner = WebDav(), FakeScanner()
    # one transport: Nextcloud's WebDAV for its host, the conftest fake (mem0-api registry) for the rest
    http.reset(httpx.MockTransport(lambda r: dav.handle(r) if r.url.host == "nc.example" else fake.handler(r)))
    docstores.reset_cache()
    ftools.DRAFTS.clear()
    monkeypatch.setenv("ATTACH_GATE_URL", "http://gate.example")
    monkeypatch.setenv("ATTACH_GATE_TOKEN", "t")

    async def conf(uid):
        return docstores.NextcloudConf(NC, "alice", "pw") if uid == "cleo" else None
    monkeypatch.setattr(docstores, "nextcloud_conf", conf)
    monkeypatch.setattr(mail_profile_attach, "default_scanner", lambda: scanner)
    mail_attach.register_all()
    gm.add(_att_msg("m1", [{"mimeType": "application/pdf", "filename": "invoice.pdf", "body": {"attachmentId": "A1", "size": 6}},
                           {"mimeType": "text/plain", "filename": "terms.txt", "body": {"attachmentId": "A2", "size": 5}}]))
    gm.add(_att_msg("m2", [{"mimeType": "application/octet-stream", "filename": "bad.exe", "body": {"attachmentId": "A3", "size": 7}}]))
    gm.add(gmsg("m3", subject="No files"))
    gm.atts.update({"A1": b"%PDF-1", "A2": b"terms", "A3": b"EICAR x"})
    yield dav, scanner, gm
    REGISTRY.pop("mail_save_attachments", None)
    docstores.reset_cache()
    ftools.DRAFTS.clear()


def _ctx(text="save the attachments to Nextcloud", turn="t1", sess=None):
    p = Principal("cleo", ("cleo", "family"), "tok", "cleo+family")
    sess = sess or orchestrator.Session(id="s1", user_id="cleo", token_name="tok")
    return ToolContext(principal=p, session=sess, user_text=text, turn_id=turn, channel={})


def _args(**kw):
    return {"account": mailboxes.google_name("gacc1"), "nextcloud_folder": "Docs/Invoices", "since": "2020-01-01", **kw}


def test_dry_run_downloads_over_the_api_lists_files_and_writes_nothing(gmail_env):
    dav, scanner, g = gmail_env
    out = run(mail_attach._handler(_ctx(), _args()))
    assert "NOT DONE YET" in out and "confirm_id" in out
    for needle in ("invoice.pdf", "terms.txt", "bad.exe", "new"):
        assert needle in out
    assert "No files" not in out and "m3" not in out
    assert dav.writes == [] and scanner.seen == []
    assert {m for m, _p, _q in g.log} == {"GET"}
    assert any("has:attachment" in " ".join(q.get("q", [])) for _m, p, q in g.log if p.endswith("/messages"))


def test_confirmed_run_scans_every_file_saves_the_clean_ones_and_is_idempotent(gmail_env):
    dav, scanner, _ = gmail_env
    sess = orchestrator.Session(id="s1", user_id="cleo", token_name="tok")
    run(mail_attach._handler(_ctx(sess=sess), _args()))
    cid = next(iter(ftools.DRAFTS))
    out = run(mail_attach._handler(_ctx("yes", "t2", sess), {**_args(), "confirm_id": cid}))
    assert sorted(dav.files) == ["Docs/Invoices/invoice.pdf", "Docs/Invoices/terms.txt"]
    assert dav.files["Docs/Invoices/invoice.pdf"] == b"%PDF-1"
    assert "bad.exe" in out and "NOT SAVED" in out
    assert sorted(n for _o, n in scanner.seen) == ["bad.exe", "invoice.pdf", "terms.txt"]
    # the same request again: nothing new to save, nothing written
    before = len(dav.writes)
    again = run(mail_attach._handler(_ctx(sess=sess), _args(id="m1")))
    assert "already in the folder" in again and len(dav.writes) == before


def test_same_turn_confirmation_still_refused_for_gmail(gmail_env):
    dav, _, _ = gmail_env
    sess = orchestrator.Session(id="s1", user_id="cleo", token_name="tok")
    run(mail_attach._handler(_ctx(sess=sess), _args()))
    cid = next(iter(ftools.DRAFTS))
    out = run(mail_attach._handler(_ctx("yes", "t1", sess), {**_args(), "confirm_id": cid}))
    assert "NEXT message" in out and dav.writes == []


def test_second_person_never_reaches_the_mailbox(gmail_env):
    dav, _, g = gmail_env
    p = Principal("erin", ("erin", "family"), "tok", "erin+family")
    ctx = ToolContext(principal=p, session=orchestrator.Session(id="s2", user_id="erin", token_name="tok"),
                      user_text="save", turn_id="t1", channel={})
    out = run(mail_attach._handler(ctx, _args()))
    assert "not configured" in out or "No mailbox" in out or "not available" in out
    assert dav.writes == [] and not any("attachments" in p for _m, p, _q in g.log)


def test_gate_off_saves_nothing_for_gmail(gmail_env, monkeypatch):
    monkeypatch.delenv("ATTACH_GATE_URL", raising=False)
    out = run(mail_attach._handler(_ctx(), _args()))
    assert "gate is not configured" in out
