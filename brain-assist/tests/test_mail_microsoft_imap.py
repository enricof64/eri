# SPDX-License-Identifier: MPL-2.0
"""ERI Mail over Microsoft, the read path (roadmap M7): XOAUTH2 against a fake IMAP server, the token client against a fake
brain-api that stands in for the Microsoft identity platform, and the mailbox registry. Invented mail only (example.com), no
network."""
import asyncio
import base64
import imaplib

import pytest

from assist import mailboxes, microsoft_mail_token as T
from assist.errors import ApiError
from assist.mailclient import backend as B
from assist.mailclient import service as V
from assist.mailclient.adapters import microsoft_imap as MI
from assist.mailclient.send import factory as send_factory
from _mailfakes import FakeImap, make_eml


def run(c):
    return asyncio.run(c)


class FakeMsImap(FakeImap):
    """FakeImap that only signs in with `AUTHENTICATE XOAUTH2` and one access token (a stand-in for outlook.office365.com)."""

    def __init__(self, accept="tok-1", user="owner@example.com"):
        super().__init__()
        self.accept, self.user, self.payloads = accept, user, []

    def login(self, u, p):                       # a password login must never be tried
        raise AssertionError("LOGIN used on a Microsoft mailbox")

    def authenticate(self, mech, cb):
        self.log.append("AUTHENTICATE " + mech)
        assert mech == "XOAUTH2"
        payload = cb(b"")
        self.payloads.append(payload)
        want = f"user={self.user}\x01auth=Bearer {self.accept}\x01\x01".encode()
        if payload != want:
            raise imaplib.IMAP4.error("AUTHENTICATE failed.")
        return "OK", [b"ok"]


def adapter(f, tokens, factory=None):
    asked = []

    async def provider(fresh):
        asked.append(fresh)
        return tokens.pop(0) if len(tokens) > 1 else tokens[0]
    ad = MI.MicrosoftImapAdapter("enrico", "acc1", email="owner@example.com", token_provider=provider,
                                 client_factory=factory or (lambda: f))
    return ad, asked


def mailbox(n=2):
    f = FakeMsImap()
    for u in range(1, n + 1):
        f.add("INBOX", u, make_eml(subject=f"m{u}", msgid=f"<m{u}@example.com>"), flags=("\\Seen",))
    return f


def test_reads_with_xoauth2_and_never_a_password():
    f = mailbox()
    ad, asked = adapter(f, ["tok-1"])
    c = run(ad.changes(None))
    assert '"next": 3' in c.cursor
    assert f.payloads == [b"user=owner@example.com\x01auth=Bearer tok-1\x01\x01"]
    assert "LOGIN" not in f.log and asked == [False]


def test_host_is_pinned_not_configurable():
    assert (MI.HOST, MI.PORT) == ("outlook.office365.com", 993)
    ad, _ = adapter(mailbox(), ["tok-1"])
    assert (ad.cfg.host, ad.cfg.port) == ("outlook.office365.com", 993)


def test_a_refused_token_is_retried_once_with_a_fresh_one():
    f = mailbox()
    ad, asked = adapter(f, ["stale", "tok-1"])
    c = run(ad.changes(None))
    assert '"next": 3' in c.cursor
    assert asked == [False, True]


def test_two_refusals_mean_reconnect_not_a_half_hour_password_pause():
    f = mailbox()
    f.accept = "something-else"
    ad, asked = adapter(f, ["bad1", "bad2"])
    with pytest.raises(B.MailError) as e:
        run(ad.changes(None))
    assert e.value.code == "mail.needs_reauth"
    assert asked == [False, True]
    f.accept = "bad3"                                   # the person reconnected: the very next call works, no pause
    ad2_tokens = ["bad3"]

    async def provider(fresh):
        return ad2_tokens[0]
    ad._token_provider = provider
    assert '"next": 3' in run(ad.changes(None)).cursor


def test_the_token_never_appears_in_an_error():
    f = mailbox()
    f.accept = "x"
    ad, _ = adapter(f, ["secret-token-123", "secret-token-456"])
    with pytest.raises(B.MailError) as e:
        run(ad.changes(None))
    assert "secret-token" not in str(e.value)


def test_a_token_with_control_characters_is_refused_before_the_wire():
    f = mailbox()
    ad, _ = adapter(f, ["tok\x01injected"])
    with pytest.raises(B.MailError):
        run(ad.changes(None))
    assert f.payloads == []


# ── token client against a fake brain-api (the identity platform behind it) ─────────────────────────────────────────

class FakeBrain:
    def __init__(self):
        self.calls = []
        self.answer = {"access_token": "tok-1", "expires_in": 3600, "email": "owner@example.com"}
        self.error = None

    async def req(self, method, url, **kw):
        self.calls.append((method, url, kw.get("json")))
        if self.error:
            e = ApiError(self.error[0], "x", "x")
            e.upstream_code = self.error[1]
            raise e
        if url.endswith("/microsoft/mail/accounts"):
            return {"users": {"enrico": [{"id": "acc1", "email": "owner@example.com", "needs_reauth": False, "can": []}]}}
        return self.answer


@pytest.fixture
def brain(monkeypatch):
    from assist import brain as BR
    fb = FakeBrain()
    monkeypatch.setattr(BR, "_req", fb.req)
    monkeypatch.setattr(BR, "_m", lambda p: "http://api" + p)
    T.reset()
    mailboxes._M.update(at=0.0, users={})
    return fb


def test_token_is_cached_per_use(brain):
    assert run(T.fetch_token("enrico", "acc1", "imap")) == "tok-1"
    run(T.fetch_token("enrico", "acc1", "imap"))
    assert len(brain.calls) == 1
    run(T.fetch_token("enrico", "acc1", "send"))              # another use is another token, never the cached read one
    assert [c[2] for c in brain.calls] == [{"use": "imap"}, {"use": "send"}]
    assert brain.calls[0][1].endswith("/v1/internal/microsoft/mail/enrico/acc1/token")


@pytest.mark.parametrize("status,up,code", [(409, "microsoft.needs_reauth", "mail.needs_reauth"),
                                            (403, "microsoft.mail_not_enabled", "mail.not_enabled"),
                                            (429, "microsoft.rate_limited", "mail.rate_limited"),
                                            (500, "", "mail.provider")])
def test_token_errors_map_to_stable_codes(brain, status, up, code):
    brain.error = (status, up)
    with pytest.raises(B.MailError) as e:
        run(T.fetch_token("enrico", "acc1", "imap"))
    assert e.value.code == code


def test_unknown_use_is_refused(brain):
    with pytest.raises(B.MailError):
        run(T.fetch_token("enrico", "acc1", "admin"))
    assert brain.calls == []


# ── registry and wiring ─────────────────────────────────────────────────────

def test_microsoft_mailbox_is_listed_only_for_the_mail_client(brain, monkeypatch):
    async def none(user):
        return {}
    monkeypatch.setattr(mailboxes, "_connector_rows", none)
    monkeypatch.setattr(mailboxes, "_google_rows", lambda u: asyncio.sleep(0, []))
    monkeypatch.setattr(mailboxes, "legacy_owner", lambda: "")
    plain = run(mailboxes.for_user("enrico"))
    assert [a.source for a in plain] == []                     # the agent's tools and jobs never see it
    mailboxes._M.update(at=0.0, users={})
    boxes = run(mailboxes.for_user("enrico", microsoft=True))
    assert [(a.source, a.email, a.ref) for a in boxes] == [("microsoft", "owner@example.com", "acc1")]
    b = V.Box("enrico", boxes[0], {})
    assert b.supported and b.provider == "microsoft_imap"
    assert V.writer_for(b) is None                              # read only in this slice
    assert isinstance(V.backend_for(b), MI.MicrosoftImapAdapter)


def test_sending_from_microsoft_is_not_offered_yet(brain):
    from assist import himalaya
    acc = himalaya.Account(name="outlook-1", email="owner@example.com", source="microsoft", owner="enrico", ref="acc1")
    assert send_factory.may_send_from("enrico", acc) is False
