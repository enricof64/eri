# SPDX-License-Identifier: AGPL-3.0-only
"""Secure defaults of brain-assist (SPEC §788): no interactive docs, security headers,
publish-address warning. In-process, no network."""
import asyncio
import logging

import pytest

from assist import secure_defaults as sd


def test_docs_are_off_by_default(client):
    for path in ("/docs", "/redoc", "/openapi.json"):
        assert client.get(path).status_code == 404, path


def test_docs_flag(monkeypatch):
    monkeypatch.delenv("ERI_API_DOCS", raising=False)
    assert sd.docs_kwargs() == {"docs_url": None, "redoc_url": None, "openapi_url": None}
    monkeypatch.setenv("ERI_API_DOCS", "1")
    assert sd.docs_kwargs() == {}


def test_responses_carry_nosniff_and_no_referrer(client):
    r = client.get("/health")
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["referrer-policy"] == "no-referrer"
    assert "x-frame-options" not in r.headers and "cross-origin-resource-policy" not in r.headers


def test_a_route_header_is_not_overwritten():
    sent = []

    async def app(scope, receive, send):
        await send({"type": "http.response.start", "status": 200,
                    "headers": [(b"X-Content-Type-Options", b"custom")]})
        await send({"type": "http.response.body", "body": b""})

    async def collect(m):
        sent.append(m)

    asyncio.run(sd.SecurityHeaders(app)({"type": "http"}, None, collect))
    names = [k.lower() for k, _ in sent[0]["headers"]]
    assert names.count(b"x-content-type-options") == 1 and b"referrer-policy" in names


@pytest.mark.parametrize("spec,loop", [
    ("127.0.0.1:8790", True), ("localhost:8790", True), ("[::1]:8790", True),
    ("8790", False), (":8790", False), ("0.0.0.0:8790", False), ("192.0.2.10:8790", False),
])
def test_loopback_publish(spec, loop):
    assert sd.is_loopback_publish(spec) is loop


def test_startup_warns_only_when_published_beyond_loopback(monkeypatch, caplog):
    caplog.set_level(logging.WARNING, logger="brain-assist.secure")
    monkeypatch.setenv("ERI_PUBLISHED", "127.0.0.1:8790")
    sd.warn_at_startup()
    assert not caplog.records
    monkeypatch.setenv("ERI_PUBLISHED", "0.0.0.0:8790")
    sd.warn_at_startup()
    assert any("non-loopback" in r.message for r in caplog.records)
    caplog.clear()
    monkeypatch.delenv("ERI_PUBLISHED")           # a compose that does not set it stays silent
    sd.warn_at_startup()
    assert not caplog.records
