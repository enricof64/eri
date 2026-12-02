# SPDX-License-Identifier: AGPL-3.0-only
"""guard_sync(): a cache hit returns the same vetted, pinnable Target as a miss; the verdict tables are bounded."""
import pytest

from brain_core import netguard


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.setenv("OUTBOUND_GUARD_MODE", "enforce")
    monkeypatch.delenv("OUTBOUND_ALLOWED_NETWORKS", raising=False)
    monkeypatch.delenv("MCP_ALLOWED_NETWORKS", raising=False)
    netguard._OK.clear()
    netguard._WARNED.clear()
    yield
    netguard._OK.clear()
    netguard._WARNED.clear()


def test_a_cache_hit_returns_the_vetted_target_even_if_dns_changes(monkeypatch):
    answers = iter([["93.184.216.34"], ["10.0.0.5"]])           # second answer = a rebinding attempt
    monkeypatch.setattr(netguard, "RESOLVER", lambda h, p: next(answers))
    first = netguard.guard_sync("https://dav.example.org/x", "carddav")
    again = netguard.guard_sync("https://dav.example.org/x", "carddav")      # a hit: no second resolution
    assert first is not None and again is first
    url, headers, ext = again.pinned()
    assert "93.184.216.34" in url and headers["Host"] == "dav.example.org" and ext["sni_hostname"] == "dav.example.org"


def test_the_pin_expires_with_the_verdict(monkeypatch):
    answers = iter([["93.184.216.34"], ["10.0.0.5"]])
    monkeypatch.setattr(netguard, "RESOLVER", lambda h, p: next(answers))
    t = netguard.guard_sync("https://dav.example.org/x", "carddav")
    key = next(iter(netguard._OK))
    netguard._OK[key] = (0.0, t)                                  # expired
    with pytest.raises(netguard.BlockedURL):                      # re-resolved: the private answer is now refused
        netguard.guard_sync("https://dav.example.org/x", "carddav")


def test_the_tables_are_bounded(monkeypatch):
    monkeypatch.setattr(netguard, "OK_MAX", 8)
    monkeypatch.setattr(netguard, "RESOLVER", lambda h, p: ["93.184.216.34"])
    for i in range(50):
        netguard.guard_sync(f"https://h{i}.example.org/", "carddav")
    assert len(netguard._OK) == 8
    monkeypatch.setenv("OUTBOUND_GUARD_MODE", "warn")
    monkeypatch.setattr(netguard, "RESOLVER", lambda h, p: ["10.0.0.9"])
    for i in range(50):
        assert netguard.guard_sync(f"http://w{i}.example.org/", "caldav") is None
    assert len(netguard._WARNED) == 8


def test_warn_mode_still_returns_none_for_a_refused_address(monkeypatch):
    monkeypatch.setenv("OUTBOUND_GUARD_MODE", "warn")
    monkeypatch.setattr(netguard, "RESOLVER", lambda h, p: ["10.0.0.9"])
    assert netguard.guard_sync("http://nas.example/", "caldav") is None
