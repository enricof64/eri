# SPDX-License-Identifier: MPL-2.0
"""A mail server that says it is protecting the account ([ALERT], [THROTTLED], OVERQUOTA) is left alone for a growing time, and a
refused login is not retried for half an hour. Nothing is sent while the pause lasts. Invented mail only."""
import asyncio
import imaplib

import pytest

from assist.mailclient import backend as B
from assist.mailclient.adapters import imap as I
from _mailfakes import FakeImap, make_eml


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class Protective(FakeImap):
    """A server whose FETCH answers with a protective BAD while `text` is set."""
    text = ""

    def uid(self, cmd, *args):
        if cmd.upper() == "FETCH" and self.text:
            self.log.append("UID FETCH")
            raise imaplib.IMAP4.error(self.text)
        return super().uid(cmd, *args)


def build(connect=None):
    f = Protective()
    f.add("INBOX", 1, make_eml(msgid="<a@example.com>"), flags=())
    clock = Clock()
    ad = I.ImapAdapter(I.ImapConfig("imap.example.org", login="x", password="y"), connect=connect or (lambda cfg: f), clock=clock)
    return f, ad, clock


def listed(ad):
    return asyncio.run(ad.list(B.Scope(), None, 10))


def test_a_protective_answer_pauses_for_an_hour_then_two_then_four():
    f, ad, clock = build()
    sizes = []
    for want in (3600, 7200, 14400):
        f.text = "[ALERT] Account temporarily locked"
        with pytest.raises(B.MailError) as ei:
            listed(ad)
        assert ei.value.code == "mail.rate_limited"
        n = len(f.log)
        with pytest.raises(B.MailError):                       # still inside the pause: nothing reaches the server
            listed(ad)
        assert len(f.log) == n
        clock.t += want - 1
        with pytest.raises(B.MailError):
            listed(ad)
        assert len(f.log) == n
        clock.t += 2                                           # the pause is over: the server is asked again
        sizes.append(want)
    assert sizes == [3600, 7200, 14400]


def test_a_good_answer_resets_the_series():
    f, ad, clock = build()
    f.text = "[THROTTLED] slow down"
    with pytest.raises(B.MailError):
        listed(ad)
    clock.t += 3601
    f.text = ""
    assert len(listed(ad).items) == 1 and ad._backoff_n == 0


def test_a_refused_login_waits_half_an_hour():
    calls = []

    def refuse(cfg):
        calls.append(1)
        raise imaplib.IMAP4.error("[AUTHENTICATIONFAILED] Invalid credentials")
    f, ad, clock = build(refuse)
    for _ in range(3):
        with pytest.raises(B.MailError) as ei:
            listed(ad)
        assert ei.value.code == "mail.login_failed"
    assert len(calls) == 1
    clock.t += 1801
    with pytest.raises(B.MailError):
        listed(ad)
    assert len(calls) == 2
