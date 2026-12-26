# SPDX-License-Identifier: MPL-2.0
"""A mailbox host that leads inside the install is refused when the mailbox is SAVED (same policy as the Test button)."""
import sys
from pathlib import Path

import pytest

_PACKAGES = Path(__file__).resolve().parents[1]
if str(_PACKAGES) not in sys.path:
    sys.path.insert(0, str(_PACKAGES))

from brain_core import mail_check  # noqa: E402
from brain_core.connectors import email  # noqa: E402

BASE = {"address": "a@example.com", "password": "x"}


def problems(**kw):
    return email.Email().problems({**BASE, **kw}) if hasattr(email, "Email") else None


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.delenv("MAIL_ALLOW_PRIVATE_CIDRS", raising=False)


@pytest.mark.parametrize("host", ["127.0.0.1", "localhost", "10.0.0.5", "192.168.44.20", "169.254.169.254", "[::1]"])
def test_internal_hosts_are_refused_with_one_text(host):
    h = host.strip("[]")
    out = problems(imap_host=h)
    assert out == ["imap_host: nome host non ammesso"] or out == ["imap_host: nome host non valido"]
    assert problems(smtp_host=h, smtp_port=465) in (["smtp_host: nome host non ammesso"], ["smtp_host: nome host non valido"])


def test_a_public_literal_and_an_unresolvable_name_are_accepted():
    assert problems(imap_host="8.8.8.8") == []
    assert problems(imap_host="imap.no-such-host.invalid") == []        # fails by itself when it connects


def test_operator_cidr_opens_a_private_lan_but_not_loopback(monkeypatch):
    monkeypatch.setenv("MAIL_ALLOW_PRIVATE_CIDRS", "192.168.0.0/16,127.0.0.0/8")
    assert problems(imap_host="192.168.44.20") == []
    assert problems(imap_host="127.0.0.1") != []


def test_host_refused_helper():
    assert mail_check.host_refused("x.example", resolver=lambda h, p: ["10.0.0.1"]) is True
    assert mail_check.host_refused("x.example", resolver=lambda h, p: ["8.8.8.8"]) is False
    def boom(h, p):
        raise OSError("nx")
    assert mail_check.host_refused("x.example", resolver=boom) is False
