# SPDX-License-Identifier: MPL-2.0
"""brain-assist picks the read-only service token for reads (docs/dev/service-token-narrowing.md, stage 1).

With only BRAIN_REST_TOKEN set the headers are exactly what they were; with BRAIN_REST_TOKEN_RO set, reads and
the search POSTs carry it, everything else (writes, /v1/internal/*) keeps the full token."""
import asyncio

import httpx
import pytest

from assist import brain, config, http


def _run(coro):
    return asyncio.run(coro)


@pytest.fixture
def wire(monkeypatch):
    seen = []

    def handler(request: httpx.Request):
        seen.append((request.method, request.url.path, request.headers.get("authorization")))
        return httpx.Response(200, json={"results": []})

    def setup(ro=""):
        if ro:
            monkeypatch.setenv("BRAIN_REST_TOKEN_RO", ro)
        else:
            monkeypatch.delenv("BRAIN_REST_TOKEN_RO", raising=False)
        config.settings.cache_clear()
        monkeypatch.setattr(http, "client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)))
        return seen
    yield setup
    config.settings.cache_clear()


def test_without_the_ro_variable_every_call_carries_the_full_token(wire):
    seen = wire()
    _run(brain._req("GET", "http://mem0/v1/memories/", params={"user_id": "a"}))
    _run(brain._req("POST", "http://mem0/v1/memories/", json={"user_id": "a"}))
    assert [a for _, _, a in seen] == ["Bearer svc", "Bearer svc"]


def test_reads_and_searches_use_the_ro_token_writes_do_not(wire):
    seen = wire("sbmcp_ro")
    _run(brain._req("GET", "http://mem0/v1/memories/", params={"user_id": "a"}))
    _run(brain._req("POST", "http://mem0/v1/memories/search/", json={"user_id": "a", "query": "x"}))
    _run(brain._req("POST", "http://rag/v1/search", json={"user_id": "a", "query": "x"}))
    _run(brain._req("POST", "http://mem0/v1/memories/", json={"user_id": "a"}))
    _run(brain._req("DELETE", "http://rag/v1/source/x", params={"user_id": "a"}))
    assert [a for _, _, a in seen] == ["Bearer sbmcp_ro"] * 3 + ["Bearer svc"] * 2


def test_users_registry_and_unlisted_reads_keep_the_full_token(wire):
    seen = wire("sbmcp_ro")
    _run(brain._req("GET", "http://mem0/v1/users/"))
    _run(brain._req("GET", "http://mem0/v1/connectors"))
    assert [a for _, _, a in seen] == ["Bearer svc", "Bearer svc"]


def test_a_work_space_call_keeps_the_full_token(wire, monkeypatch):
    seen = wire("sbmcp_ro")
    monkeypatch.setattr(brain.spaces, "header_for", lambda users: {"X-Brain-Space": "s1"})
    _run(brain._req("GET", "http://mem0/v1/memories/", params={"user_id": "w"}))
    assert seen[0][2] == "Bearer svc"


def test_a_bad_ro_value_is_ignored(wire):
    seen = wire("not-prefixed")                 # no sbmcp_ prefix: the core would refuse to register it
    _run(brain._req("GET", "http://mem0/v1/memories/", params={"user_id": "a"}))
    assert seen[0][2] == "Bearer svc"
    seen2 = wire("svc")                         # equal to the full token
    _run(brain._req("GET", "http://mem0/v1/memories/", params={"user_id": "a"}))
    assert seen2[-1][2] == "Bearer svc"


def test_internal_routes_keep_the_full_token_even_for_reads(wire):
    seen = wire("sbmcp_ro")
    _run(brain._req("GET", "http://mem0/v1/internal/integrations", params={"user_id": "a"}))
    assert seen[0][2] == "Bearer svc"


def test_a_read_refused_as_service_only_is_retried_once_with_the_full_token(monkeypatch):
    calls = []

    def handler(request: httpx.Request):
        calls.append(request.headers.get("authorization"))
        if request.headers.get("authorization") == "Bearer sbmcp_ro":
            return httpx.Response(403, json={}, headers={"X-Error-Code": "auth.service_only"})
        return httpx.Response(200, json={"ok": 1})

    monkeypatch.setenv("BRAIN_REST_TOKEN_RO", "sbmcp_ro")
    config.settings.cache_clear()
    monkeypatch.setattr(http, "client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    assert _run(brain._req("GET", "http://mem0/v1/memories/x")) == {"ok": 1}
    assert calls == ["Bearer sbmcp_ro", "Bearer svc"]
    config.settings.cache_clear()


def test_the_no_argument_header_helper_is_still_the_full_token(monkeypatch):
    monkeypatch.setenv("BRAIN_REST_TOKEN_RO", "sbmcp_ro")
    config.settings.cache_clear()
    assert brain._h() == {"Authorization": "Bearer svc"}      # notes_internal / notes_backend call it bare
    config.settings.cache_clear()


def test_sensitive_note_calls_carry_the_dedicated_assist_credential(monkeypatch):
    calls = []

    def handler(request: httpx.Request):
        calls.append(request.headers.get("authorization"))
        return httpx.Response(200, json={})

    monkeypatch.setenv("BRAIN_REST_TOKEN_RO", "sbmcp_ro")
    monkeypatch.setenv("BRAIN_REST_TOKEN_ASSIST", "sbmcp_assist")
    config.settings.cache_clear()
    monkeypatch.setattr(http, "client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    _run(brain._req("GET", "http://mem0/v1/crm/contacts/1", params={"user_id": "a", "include_sensitive": "true"}))
    _run(brain._req("GET", "http://mem0/v1/crm/contacts/1", params={"user_id": "a"}))
    _run(brain._req("PATCH", "http://mem0/v1/crm/notes/5", json={"user_id": "a"}))
    _run(brain._req("POST", "http://mem0/v1/memories/", json={"user_id": "a"}))
    assert calls == ["Bearer sbmcp_assist", "Bearer sbmcp_ro", "Bearer sbmcp_assist", "Bearer svc"]
    monkeypatch.delenv("BRAIN_REST_TOKEN_ASSIST")
    config.settings.cache_clear()
    calls.clear()
    _run(brain._req("GET", "http://mem0/v1/crm/contacts/1", params={"user_id": "a", "include_sensitive": "true"}))
    assert calls == ["Bearer sbmcp_ro"]            # no assist credential configured: nothing special, the core filters
    config.settings.cache_clear()
