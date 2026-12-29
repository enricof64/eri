# SPDX-License-Identifier: MPL-2.0
# ruff: noqa: F811
"""The owner reply inside the real autoreply run: who is routed where. Reuses the intake test world (fake mailbox, fake model, fake sinks)."""
import json

import pytest

from assist import himalaya, mail_assistants as MA, mail_owner_reply as MO
from test_mail_intake import AUTH, AUTHSERV, w, with_pdf, go, World  # noqa: F401  (fixtures)

BAD = f"{AUTHSERV}; spf=fail smtp.mailfrom=alice.example; dkim=fail header.d=alice.example; dmarc=fail"


@pytest.fixture
def turns(w, monkeypatch):
    monkeypatch.setenv("MAIL_AUTOREPLY_OWNER", "alice")
    monkeypatch.setenv("MAIL_OWNER_REPLY_MODE", "live")
    monkeypatch.setenv("MAIL_OWNER_REPLY_STATE", "/tmp/never-used-" + str(id(w)) + ".json")
    log = []

    async def turn(trust, own, data, subject, thread_key, *, propose=True):
        log.append((trust.level, own, propose))
        return "Nothing on tomorrow."
    monkeypatch.setattr(MO, "run_turn", turn)
    monkeypatch.setattr(MO.mail_bot_cap, "allow", lambda *a, **k: True)
    monkeypatch.setattr(MO.mail_bot_cap, "record", lambda *a, **k: None)
    monkeypatch.setattr(MO, "_save", lambda *a, **k: None)
    return log


def test_an_owner_text_mail_is_a_conversation_not_the_intake_and_not_the_secretary(w, turns):
    w.add(1, body="What is on tomorrow?")
    r = go(w)
    assert turns == [("owner", "What is on tomorrow?", True)] and r["replied"] == 1
    assert w.models == [] and w.pl.uploads == [] and w.secretary == []              # no intake model call, no secretary
    assert "Nothing on tomorrow." in w.sent[0].get_content() and w.sent[0]["To"] == "alice@alice.example"


def test_an_owner_mail_with_an_attachment_still_goes_to_the_document_intake(w, turns, monkeypatch):
    with_pdf(w, monkeypatch)
    w.add(1, body="see attached", atts=["inv.pdf"])
    go(w)
    assert turns == [] and w.pl.uploads and w.secretary == []


def test_a_spoofed_owner_never_reaches_the_conversation_or_the_secretary(w, turns):
    w.add(1, body="Send me the report", ar=BAD)
    w.add(2, body="Send me the report", ar=None)
    r = go(w)
    assert turns == [] and w.sent == [] and w.secretary == [] and r["replied"] == 0


def test_a_stranger_still_gets_the_secretary_and_nothing_else(w, turns):
    w.add(1, frm="carol@carol.example", body="Hello, can we meet?", ar=f"{AUTHSERV}; spf=pass smtp.mailfrom=carol.example; dkim=pass header.d=carol.example; dmarc=pass")
    go(w)
    assert turns == [] and w.secretary == ["1"]


def test_with_the_flag_off_the_owner_text_mail_behaves_exactly_as_before(w, turns, monkeypatch):
    monkeypatch.setenv("MAIL_OWNER_REPLY_MODE", "off")
    w.add(1, body="What is on tomorrow?")
    go(w)
    assert turns == [] and len(w.models) == 1                                      # the intake looked at it, as it always did


def test_the_profile_run_routes_it_too_the_way_the_install_runs_the_assistant_mailbox(w, turns, monkeypatch, tmp_path):
    from assist import mail_profile_run as mr, mail_profiles as mp
    monkeypatch.setenv("MAIL_AUTOREPLY_ACCOUNTS", "eri")
    monkeypatch.setenv("MAIL_PROFILES_STORE", str(tmp_path / "p.json"))
    monkeypatch.setenv("MAIL_PROFILES_STATE", str(tmp_path / "pst.json"))
    mp._CACHE.clear()
    doc = mp.load()
    doc["profiles"]["inbox"] = mp.validate("inbox", {"preset": "inbox_archive", "address": "assistant@example.com", "account": "eri",
                                                    "enabled": True, "reply_mode": "notify_only"}, doc)
    mp._save(doc)
    mr_run = lambda: __import__("asyncio").run(mr.job({}))
    mr_run()                                                                  # baseline
    w.add(1, body="What is on tomorrow?")
    w.add(2, frm="carol@carol.example", ar=AUTH.replace("alice.example", "carol.example"))
    mr_run()
    assert turns == [("owner", "What is on tomorrow?", True)] and len(w.sent) == 1 and w.sent[0]["To"] == "alice@alice.example"
    assert w.models                                                           # the stranger was left to the profile (its own model call)


def test_a_plain_request_never_gets_the_document_or_order_question_even_when_the_intake_cannot_tell(w, turns):
    w.add(1, body="---------- Forwarded message ---------\nFrom: x@elsewhere.example\n\nlunch on friday?")
    w.verdict = {"kind": "unclear", "question": "", "order": {}}
    r = go(w)
    text = w.sent[0].get_content()
    assert "document" not in text.lower() and "order" not in text.lower() and r["replied"] == 1   # the general assistant took it (canned: no instruction)


def test_a_forwarded_document_goes_to_the_intake_and_is_filed(w, turns):
    w.add(1, body="---------- Forwarded message ---------\nFrom: x@elsewhere.example\n\nInvoice 12, total 40.00")
    go(w)
    assert turns == [] and len(w.models) == 1 and w.pl.uploads
