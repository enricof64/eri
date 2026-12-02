# SPDX-License-Identifier: AGPL-3.0-only
"""The address the login / pairing rate limits count (audit: behind a proxy everyone was the proxy)."""
import time
from types import SimpleNamespace

import pytest

from assist import auth_exchange, clientip


def req(peer, **headers):
    return SimpleNamespace(client=SimpleNamespace(host=peer) if peer else None,
                           headers={k.replace("_", "-"): v for k, v in headers.items()})


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.delenv("ASSIST_TRUSTED_PROXIES", raising=False)
    auth_exchange.reset()


def test_nothing_is_trusted_by_default():
    assert clientip.client_ip(req("172.30.0.5", x_forwarded_for="203.0.113.9")) == "172.30.0.5"
    assert clientip.client_ip(req(None)) == "?"


def test_a_trusted_proxy_vouches_for_the_right_most_untrusted_hop(monkeypatch):
    monkeypatch.setenv("ASSIST_TRUSTED_PROXIES", "172.30.0.0/24, 10.0.0.1")
    # the client forged the left part; the proxy appended the real peer on the right
    r = req("172.30.0.5", x_forwarded_for="1.2.3.4, 203.0.113.9")
    assert clientip.client_ip(r) == "203.0.113.9"
    # a second trusted hop (CDN/proxy chain) is skipped
    assert clientip.client_ip(req("172.30.0.5", x_forwarded_for="203.0.113.9, 10.0.0.1")) == "203.0.113.9"
    assert clientip.client_ip(req("172.30.0.5", x_real_ip="203.0.113.7")) == "203.0.113.7"
    assert clientip.client_ip(req("172.30.0.5")) == "172.30.0.5"
    assert clientip.client_ip(req("172.30.0.5", x_forwarded_for="not-an-ip")) == "172.30.0.5"
    assert clientip.client_ip(req("172.30.0.5", x_forwarded_for="2001:db8::1")) == "2001:db8::1"


def test_an_untrusted_peer_cannot_borrow_the_header(monkeypatch):
    monkeypatch.setenv("ASSIST_TRUSTED_PROXIES", "172.30.0.0/24")
    assert clientip.client_ip(req("198.51.100.4", x_forwarded_for="203.0.113.9", x_real_ip="203.0.113.9")) == "198.51.100.4"


def test_bad_config_entries_are_ignored(monkeypatch):
    monkeypatch.setenv("ASSIST_TRUSTED_PROXIES", "garbage, ,172.30.0.0/24")
    assert clientip.client_ip(req("172.30.0.5", x_forwarded_for="203.0.113.9")) == "203.0.113.9"


def test_two_clients_behind_the_proxy_no_longer_share_a_bucket(monkeypatch):
    monkeypatch.setenv("ASSIST_TRUSTED_PROXIES", "172.30.0.5")
    now = time.monotonic()
    attacker = clientip.client_ip(req("172.30.0.5", x_forwarded_for="198.51.100.66"))
    victim = clientip.client_ip(req("172.30.0.5", x_forwarded_for="203.0.113.9"))
    assert [auth_exchange._limited(attacker, now) for _ in range(auth_exchange.PER_IP + 1)][-1] is True
    assert auth_exchange._limited(victim, now) is False
    # without the setting (the old behaviour) the victim shares the proxy's bucket and is locked out
    monkeypatch.delenv("ASSIST_TRUSTED_PROXIES")
    auth_exchange.reset()
    shared = clientip.client_ip(req("172.30.0.5", x_forwarded_for="198.51.100.66"))
    for _ in range(auth_exchange.PER_IP):
        auth_exchange._limited(shared, now)
    assert auth_exchange._limited(clientip.client_ip(req("172.30.0.5", x_forwarded_for="203.0.113.9")), now) is True


def test_the_table_of_addresses_is_bounded():
    now = time.monotonic()
    for i in range(3000):
        auth_exchange._limited(f"203.0.{i // 250}.{i % 250}", now)
    assert len(auth_exchange._by_ip) <= 1000
