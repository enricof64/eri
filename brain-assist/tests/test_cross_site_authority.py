# SPDX-License-Identifier: AGPL-3.0-only
"""cross_site(): scheme + host + port (audit: it compared only the host name)."""
import pytest

from assist.auth import cross_site

ORIG = "x-eri-host"


@pytest.mark.parametrize("hdrs,expected", [
    # legacy: nginx forwarded Host without the port and nothing else -> host name only, as before
    ({"origin": "https://brain.example.org", "host": "brain.example.org"}, False),
    ({"origin": "http://192.0.2.5:8769", "host": "192.0.2.5"}, False),
    ({"origin": "https://evil.example", "host": "brain.example.org"}, True),
    ({"origin": "null", "host": "brain.example.org"}, True),
    ({"host": "brain.example.org"}, False),
    # with the browser's own Host: the port must match
    ({"origin": "http://192.0.2.5:8769", "host": "192.0.2.5", ORIG: "192.0.2.5:8769"}, False),
    ({"origin": "http://192.0.2.5:9999", "host": "192.0.2.5", ORIG: "192.0.2.5:8769"}, True),
    ({"origin": "http://192.0.2.5", "host": "192.0.2.5", ORIG: "192.0.2.5:8769"}, True),
    ({"origin": "https://brain.example.org:8443", "host": "brain.example.org", ORIG: "brain.example.org"}, True),
    ({"origin": "https://brain.example.org", "host": "brain.example.org", ORIG: "brain.example.org"}, False),
    ({"origin": "https://brain.example.org", "host": "brain.example.org", ORIG: "brain.example.org:443"}, False),
    ({"origin": "https://brain.example.org:8443", "host": "brain.example.org", ORIG: "brain.example.org:8443"}, False),
    # scheme, when the TLS terminator told nginx
    ({"origin": "http://brain.example.org", "host": "brain.example.org", ORIG: "brain.example.org", "x-eri-proto": "https"}, True),
    ({"origin": "https://brain.example.org", "host": "brain.example.org", ORIG: "brain.example.org", "x-eri-proto": "https"}, False),
    ({"origin": "https://brain.example.org", "host": "brain.example.org", ORIG: "brain.example.org", "x-eri-proto": "http"}, True),
    # other host, same port
    ({"origin": "https://evil.example", "host": "brain.example.org", ORIG: "brain.example.org"}, True),
    # IPv6 literal
    ({"origin": "http://[::1]:8769", "host": "[::1]", ORIG: "[::1]:8769"}, False),
])
def test_cross_site_matrix(hdrs, expected):
    assert cross_site(hdrs) is expected


def test_allowed_origins_still_win(monkeypatch):
    monkeypatch.setenv("ASSIST_ALLOWED_ORIGINS", "https://other.example:8443")
    assert cross_site({"origin": "https://other.example:8443", "host": "brain.example.org"}) is False
