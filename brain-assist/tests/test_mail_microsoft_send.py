# SPDX-License-Identifier: MPL-2.0
"""ERI Mail over Microsoft, the send path (M7): SMTP + XOAUTH2 to a pinned host, the person's proof first, the token per use, what a
failure at each stage means for «did it leave?». A fake SMTP object and a fake brain-api; invented data only."""
import asyncio
import smtplib

import pytest

from assist import himalaya, mail_card, mailboxes, microsoft_mail_token as T
from assist.errors import ApiError
from assist.mailclient.send import factory, microsoft as MS, switch
from assist.mailclient.send.base import SendError

ACC = himalaya.Account(name="outlook-abc123", email="owner@example.com", source="microsoft", owner="erin", ref="acc1")


def run(c):
    return asyncio.run(c)


def msg(to="ada@example.org"):
    return himalaya.build_message(ACC, [to], "Hello", "Body.")


def auth():
    return himalaya.mint_authority("erin", ACC.name, "card")


class FakeSmtp:
    def __init__(self, **kw):
        self.log, self.kw, self.payload = [], kw, None

    def ehlo(self):
        self.log.append("EHLO")

    def starttls(self, context=None):
        assert context is not None and context.verify_mode.name == "CERT_REQUIRED"
        self.log.append("STARTTLS")

    def auth(self, mech, obj, initial_response_ok=True):
        assert "STARTTLS" in self.log, "the login must come after STARTTLS"
        self.payload = obj()
        self.log.append("AUTH " + mech)
        if self.kw.get("auth_error") and len(FAKES) <= self.kw.get("auth_fail_times", 99):
            raise smtplib.SMTPAuthenticationError(535, self.kw["auth_error"])

    def send_message(self, m, from_addr=None):
        self.log.append(f"SEND from={from_addr}")
        if "data_error" in self.kw:
            raise smtplib.SMTPDataError(*self.kw["data_error"])
        if self.kw.get("lost"):
            raise smtplib.SMTPServerDisconnected("gone")
        if self.kw.get("refused"):
            raise smtplib.SMTPRecipientsRefused({"x@example.org": (550, b"no")})
        return {}

    def quit(self):
        self.log.append("QUIT")


FAKES = []


def sender(monkeypatch, tokens=("tok-1",), **kw):
    FAKES.clear()
    asked = []

    async def fetch(user, acc, use="imap", fresh=False):
        asked.append((use, fresh))
        return tokens[min(len(asked) - 1, len(tokens) - 1)]
    monkeypatch.setattr(T, "fetch_token", fetch)

    def mk():
        f = FakeSmtp(**kw)
        FAKES.append(f)
        return f
    monkeypatch.setenv("ERI_MAIL_SEND", "live")
    return MS.MicrosoftSender("erin", "acc1", smtp_factory=mk), asked


def test_host_is_pinned_and_the_login_is_xoauth2_after_starttls(monkeypatch):
    assert (MS.HOST, MS.PORT) == ("smtp.office365.com", 587)
    s, asked = sender(monkeypatch)
    run(s.send(ACC, msg(), authority=auth()))
    f = FAKES[0]
    assert f.log[:4] == ["EHLO", "STARTTLS", "EHLO", "AUTH XOAUTH2"] and f.log[-2:] == ["SEND from=owner@example.com", "QUIT"]
    assert f.payload == "user=owner@example.com\x01auth=Bearer tok-1\x01\x01" and asked == [("send", False)]


def test_no_proof_no_token_and_no_connection(monkeypatch):
    s, asked = sender(monkeypatch)
    for bad in (None, himalaya.mint_authority("frank", ACC.name, "card"), himalaya.mint_authority("erin", "other", "card")):
        with pytest.raises(SendError) as e:
            run(s.send(ACC, msg(), authority=bad))
        assert e.value.code == "mail.person_only"
    assert asked == [] and FAKES == []
    with pytest.raises(SendError):
        run(s.send(himalaya.Account(name="x", email="a@example.com", source="connector", owner="erin"), msg(), authority=auth()))


def test_the_kill_switch_stops_it_before_any_token(monkeypatch):
    s, asked = sender(monkeypatch)
    monkeypatch.setenv("ERI_MAIL_SEND", "off")
    with pytest.raises(SendError) as e:
        run(s.send(ACC, msg(), authority=auth()))
    assert e.value.code == "mail.send_off" and asked == [] and FAKES == []
    monkeypatch.delenv("ERI_MAIL_SEND")                          # unset: a Microsoft mailbox needs an explicit `live`, like Gmail's
    assert switch.mode(ACC) == switch.OFF


def test_a_refused_login_is_retried_once_with_a_fresh_token_then_needs_reauth(monkeypatch):
    s, asked = sender(monkeypatch, tokens=("old", "new"), auth_error=b"5.7.3 Authentication unsuccessful", auth_fail_times=1)
    run(s.send(ACC, msg(), authority=auth()))
    assert asked == [("send", False), ("send", True)]
    s, asked = sender(monkeypatch, tokens=("a", "b"), auth_error=b"5.7.3 Authentication unsuccessful")
    with pytest.raises(SendError) as e:
        run(s.send(ACC, msg(), authority=auth()))
    assert e.value.code == "mail.needs_reauth" and e.value.outcome == "not_sent"


def test_smtp_auth_switched_off_by_the_tenant_is_said_in_words(monkeypatch):
    s, _ = sender(monkeypatch, auth_error=b"5.7.139 Authentication unsuccessful, SmtpClientAuthentication is disabled for the Tenant")
    with pytest.raises(SendError) as e:
        run(s.send(ACC, msg(), authority=auth()))
    assert e.value.code == "mail.not_enabled" and "administrator" in str(e.value)


def test_what_each_failure_means_for_did_it_leave(monkeypatch):
    s, _ = sender(monkeypatch, refused=True)
    with pytest.raises(SendError) as e:
        run(s.send(ACC, msg(), authority=auth()))
    assert (e.value.code, e.value.outcome) == ("mail.rejected", "not_sent")
    s, _ = sender(monkeypatch, data_error=(452, b"try later"))
    with pytest.raises(SendError) as e:
        run(s.send(ACC, msg(), authority=auth()))
    assert e.value.outcome == "not_sent" and e.value.retryable is True
    s, _ = sender(monkeypatch, lost=True)                                     # the connection broke after the body went out
    with pytest.raises(SendError) as e:
        run(s.send(ACC, msg(), authority=auth()))
    assert (e.value.code, e.value.outcome) == ("mail.unknown", "unknown")
    assert run(s.find_sent(ACC, "<x@example.com>")) is None                    # SMTP cannot tell


def test_a_token_that_would_inject_a_field_is_refused():
    for bad in ("tok\x01x", "tok\r\nx", "t ok", "tök"):
        with pytest.raises(SendError):
            MS.xoauth2("owner@example.com", bad)
    with pytest.raises(SendError):
        MS.xoauth2("owner\x01@example.com", "tok")


def test_token_failures_become_send_errors(monkeypatch):
    from assist.mailclient import backend as B
    s, _ = sender(monkeypatch)

    async def boom(user, acc, use="imap", fresh=False):
        raise B.MailError("mail.not_enabled", "x")
    monkeypatch.setattr(T, "fetch_token", boom)
    with pytest.raises(SendError) as e:
        run(s.send(ACC, msg(), authority=auth()))
    assert e.value.code == "mail.scope_needed" and FAKES == []


# ── who may send, and where ─────────────────────────────────────────────────

def test_a_microsoft_mailbox_sends_only_with_release_switch_and_grant(monkeypatch):
    from assist.mailclient import settings as cfg
    from assist.mailclient.write import actions as W
    monkeypatch.setattr(W, "operator_released", lambda: True)
    monkeypatch.setattr(cfg, "get", lambda person, box: {"send_enabled": True})
    mailboxes._M.update(at=9e18, users={"erin": [{"id": "acc1", "email": "owner@example.com", "can": []}]})
    assert factory.may_send_from("erin", ACC) is False                          # Microsoft did not grant SMTP.Send
    mailboxes._M["users"]["erin"][0]["can"] = ["send"]
    assert factory.may_send_from("erin", ACC) is True
    monkeypatch.setattr(cfg, "get", lambda person, box: {"send_enabled": False})
    assert factory.may_send_from("erin", ACC) is False                          # the person did not switch sending on
    monkeypatch.setattr(cfg, "get", lambda person, box: {"send_enabled": True})
    monkeypatch.setattr(W, "operator_released", lambda: False)
    assert factory.may_send_from("erin", ACC) is False                          # the operator did not release writes
    assert isinstance(factory.sender_for("erin", ACC), MS.MicrosoftSender)
    with pytest.raises(SendError):
        factory.drafts_for("erin", ACC)                                         # no provider-side drafts yet


def test_the_generic_sender_never_takes_a_microsoft_mailbox(monkeypatch):
    from assist.mailclient.send.smtp import SmtpSender
    with pytest.raises(SendError):
        run(SmtpSender().send(ACC, msg(), authority=auth()))


def test_the_mailbox_list_says_whether_sending_is_available(monkeypatch):
    from assist.mailclient import routes, service as V, settings as cfg
    from assist.mailclient.write import actions as W
    monkeypatch.setattr(W, "operator_released", lambda: True)
    monkeypatch.setattr(cfg, "get", lambda person, box: {"send_enabled": True, "write_enabled": False, "signature": "", "aliases": [], "undo_s": 10, "limits": {}})
    mailboxes._M.update(at=9e18, users={"erin": [{"id": "acc1", "email": "owner@example.com", "can": []}]})
    box = V.Box("erin", ACC, {})
    assert routes._box_json(box)["send"]["available"] is False
    mailboxes._M["users"]["erin"][0]["can"] = ["send"]
    assert routes._box_json(box)["send"]["available"] is True
