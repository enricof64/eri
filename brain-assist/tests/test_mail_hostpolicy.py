# SPDX-License-Identifier: MPL-2.0
"""A saved mailbox host is re-checked when the mailbox CONNECTS (IMAP, JMAP, the accounts the SMTP sender uses)."""
import asyncio
import ipaddress
import socket

import pytest

from assist import mailboxes
from assist.mailclient import backend as B, hostpolicy as H
from assist.mailclient.adapters import imap as I, jmap as J
from brain_core import mail_check

PUBLIC = "8.8.8.8"


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.delenv("MAIL_ALLOW_PRIVATE_CIDRS", raising=False)
    H.forget()
    yield
    H.forget()


def res(*ips):
    return lambda host, port: list(ips)


@pytest.mark.parametrize("ip", ["127.0.0.1", "::1", "10.0.0.5", "192.168.44.20", "172.17.0.2", "169.254.169.254", "100.64.0.1",
                                "0.0.0.0", "224.0.0.1", "::ffff:127.0.0.1", "fe80::1", "fd00::1", "8.8.8.8", "2001:4860:4860::8888",
                                "100.100.100.200"])
@pytest.mark.parametrize("cidrs", ["", "10.0.0.0/8,100.64.0.0/10,169.254.0.0/16,127.0.0.0/8"])
def test_policy_is_the_one_of_the_test_button(monkeypatch, ip, cidrs):
    monkeypatch.setenv("MAIL_ALLOW_PRIVATE_CIDRS", cidrs)
    a = ipaddress.ip_address(ip)
    assert H.allowed_ip(a) == mail_check.default_policy(a)


def test_blocked_and_unresolved_hosts_end_the_same(monkeypatch):
    monkeypatch.setattr(H, "resolver", res("10.0.0.5"))
    with pytest.raises(B.MailError) as a:
        H.pin("mail.example", 993)
    def nxdomain(h, p):
        raise socket.gaierror("no such host")
    monkeypatch.setattr(H, "resolver", nxdomain)
    with pytest.raises(B.MailError) as b:
        H.pin("mail.example", 993)
    assert (a.value.code, str(a.value)) == (b.value.code, str(b.value)) == ("mail.unreachable", H.UNREACHABLE)


def test_one_private_answer_poisons_the_lot(monkeypatch):
    monkeypatch.setattr(H, "resolver", res(PUBLIC, "127.0.0.1"))
    assert H.verdict("mail.example", 993)[0] == "blocked"


def test_operator_cidr_opens_a_private_net_but_never_loopback_or_metadata(monkeypatch):
    monkeypatch.setenv("MAIL_ALLOW_PRIVATE_CIDRS", "10.0.0.0/8,127.0.0.0/8,169.254.0.0/16")
    monkeypatch.setattr(H, "resolver", res("10.1.2.3"))
    assert H.pin("lan.example", 993) == "10.1.2.3"
    for bad in ("127.0.0.1", "169.254.169.254"):
        monkeypatch.setattr(H, "resolver", res(bad))
        with pytest.raises(B.MailError):
            H.pin("lan.example", 993)


def test_imap_never_touches_the_network_for_a_refused_host(monkeypatch):
    monkeypatch.setattr(H, "resolver", res("127.0.0.1"))
    monkeypatch.setattr(socket, "create_connection", lambda *a, **k: pytest.fail("a refused host was contacted"))
    for sec in ("tls", "starttls"):
        with pytest.raises(B.MailError) as e:
            I.default_connect(I.ImapConfig(host="internal.example", port=993, login="a", password="b", security=sec))
        assert e.value.code == "mail.unreachable"


def test_imap_connects_to_the_checked_address_not_to_a_second_resolution(monkeypatch):
    answers = iter([[PUBLIC], ["127.0.0.1"]])                      # the second answer is the rebinding
    monkeypatch.setattr(H, "resolver", lambda h, p: next(answers))
    seen = []

    def fake_connect(addr, timeout=None, *a, **k):
        seen.append(addr)
        raise OSError("stop here")
    monkeypatch.setattr(socket, "create_connection", fake_connect)
    with pytest.raises(OSError):
        I.default_connect(I.ImapConfig(host="mail.example", port=993, login="a", password="b", security="tls"))
    assert seen == [(PUBLIC, 993)]                                  # the IP that was checked; the name is never resolved again


def test_jmap_session_refuses_a_private_host_with_the_same_code(monkeypatch):
    monkeypatch.setattr(H, "resolver", res("192.168.44.20"))
    be = J.JmapAdapter(J.JmapConfig(session_url="https://jmap.internal.example/.well-known/jmap", token="t", own="a@example.com"))

    async def go():
        async with be._client() as c:
            await be._session(c)
    with pytest.raises(B.MailError) as e:
        asyncio.run(go())
    assert e.value.code == "mail.unreachable"


def test_accounts_of_a_refused_host_are_dropped(monkeypatch):
    monkeypatch.setattr(H, "resolver", lambda h, p: ["127.0.0.1"] if h == "evil.example" else [PUBLIC])
    ok = {"imap_host": "imap.good.example", "imap_port": 993, "smtp_host": "smtp.good.example", "smtp_port": 465}
    assert asyncio.run(mailboxes._host_refused(ok)) is False
    assert asyncio.run(mailboxes._host_refused({**ok, "imap_host": "evil.example"})) is True
    assert asyncio.run(mailboxes._host_refused({**ok, "smtp_host": "evil.example", "smtp_port": "587"})) is True
