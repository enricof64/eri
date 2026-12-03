# SPDX-License-Identifier: AGPL-3.0-only
import pytest

from browser_agent import netpolicy
from browser_agent.netpolicy import Blocked, check_ip, resolve


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    for k in ("BROWSER_ALLOWED_NETWORKS", "BROWSER_ALLOWED_HOSTS", "BROWSER_ALLOWED_PORTS",
              "BROWSER_ALLOWED_PRIVATE_PORTS"):
        monkeypatch.delenv(k, raising=False)


@pytest.mark.parametrize("ip", ["10.0.0.1", "192.168.0.10", "172.17.0.2", "127.0.0.1", "100.64.0.5",
                                "169.254.169.254", "fd00::1", "fe80::1", "::1", "::ffff:192.168.0.1",
                                "64:ff9b::7f00:1", "0.0.0.0", "224.0.0.1"])
def test_private_and_special_refused(ip):
    with pytest.raises(Blocked):
        check_ip(ip, "x.example", 443)


def test_public_allowed_on_web_ports_only():
    check_ip("93.184.215.14", "www.example.com", 443)
    check_ip("93.184.215.14", "www.example.com", 80)
    with pytest.raises(Blocked, match="port"):
        check_ip("93.184.215.14", "www.example.com", 22)


def test_explicit_allowlist(monkeypatch):
    monkeypatch.setenv("BROWSER_ALLOWED_NETWORKS", "192.0.2.0/24")
    check_ip("192.0.2.7", "nas.home.test", 443)           # the web ports once allowed
    monkeypatch.setenv("BROWSER_ALLOWED_HOSTS", "printer.home.test")
    check_ip("10.1.2.3", "printer.home.test", 80)
    with pytest.raises(Blocked):
        check_ip("10.1.2.3", "other.home.test", 80)


def test_metadata_never_even_if_allowed(monkeypatch):
    monkeypatch.setenv("BROWSER_ALLOWED_NETWORKS", "169.254.0.0/16")
    with pytest.raises(Blocked, match="metadata"):
        check_ip("169.254.169.254", "x", 80)


def test_every_resolved_address_must_pass(monkeypatch):
    monkeypatch.setattr(netpolicy, "RESOLVER", lambda h, p: ["93.184.215.14", "10.0.0.5"])
    with pytest.raises(Blocked):
        resolve("rebind.example", 443)
    monkeypatch.setattr(netpolicy, "RESOLVER", lambda h, p: ["93.184.215.14"])
    assert resolve("ok.example", 443) == "93.184.215.14"


@pytest.mark.parametrize("host", ["", "a/b", "a@b", "x" * 300])
def test_bad_hosts(host):
    with pytest.raises(Blocked):
        resolve(host, 443)


# ── V4-H2: a private allowance opens the web ports, not every service ───────

@pytest.mark.parametrize("port", [22, 5432, 6379, 2375, 8080])
def test_v4h2_allowed_private_network_is_not_open_on_every_port(monkeypatch, port):
    monkeypatch.setenv("BROWSER_ALLOWED_NETWORKS", "192.0.2.0/24")
    monkeypatch.setenv("BROWSER_ALLOWED_HOSTS", "printer.home.test")
    with pytest.raises(Blocked, match="port"):
        check_ip("192.0.2.7", "nas.home.test", port)
    with pytest.raises(Blocked, match="port"):
        check_ip("10.1.2.3", "printer.home.test", port)


def test_v4h2_private_ports_are_configurable_and_per_host(monkeypatch):
    monkeypatch.setenv("BROWSER_ALLOWED_NETWORKS", "192.0.2.0/24")
    monkeypatch.setenv("BROWSER_ALLOWED_PRIVATE_PORTS", "443,8096")
    check_ip("192.0.2.7", "jelly.home.test", 8096)
    with pytest.raises(Blocked):
        check_ip("192.0.2.7", "jelly.home.test", 22)
    monkeypatch.setenv("BROWSER_ALLOWED_HOSTS", "nas.home.test:5000")
    check_ip("10.1.2.3", "nas.home.test", 5000)
    with pytest.raises(Blocked):
        check_ip("10.1.2.3", "nas.home.test", 443)     # the entry pinned ONE port
    with pytest.raises(Blocked):
        check_ip("10.1.2.3", "nas.home.test", 22)


def test_v4h2_public_ports_unchanged(monkeypatch):
    monkeypatch.setenv("BROWSER_ALLOWED_PRIVATE_PORTS", "22")
    with pytest.raises(Blocked, match="BROWSER_ALLOWED_PORTS"):
        check_ip("93.184.215.14", "www.example.com", 22)
