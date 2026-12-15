# SPDX-License-Identifier: MPL-2.0
"""eri-brain-mcp ask_brain shows /v1/ask's partial-result notice first (SPEC §121).

Same harness as test_mcp_owner_gate.py: the server imported for real, a fake
access token, httpx through MockTransport."""
import asyncio
from types import SimpleNamespace

import httpx
import pytest

import test_mcp_owner_gate as gate

_REAL_CLIENT = httpx.AsyncClient


@pytest.fixture(scope="module")
def brain():
    return gate._load("brain_mcp_server_notice", "eri-brain-mcp/server.py")


@pytest.fixture
def as_alice(monkeypatch, brain):
    tok = SimpleNamespace(claims=dict(gate.CALLERS["alice"]))
    monkeypatch.setattr(gate.brain_auth, "get_access_token", lambda: tok)
    monkeypatch.setattr(brain, "get_access_token", lambda: tok)


def _answer(monkeypatch, body):
    def client(*a, **kw):
        kw["transport"] = httpx.MockTransport(lambda r: httpx.Response(200, json=body))
        return _REAL_CLIENT(*a, **kw)
    monkeypatch.setattr(httpx, "AsyncClient", client)


def test_notice_comes_first(monkeypatch, brain, as_alice):
    _answer(monkeypatch, {"results": [{"layer": "memory", "text": "x", "id": "m1", "user_id": "alice"}],
                          "notice": {"kind": "money", "partial": True,
                                     "text": "partial: never add them up"}})
    out = asyncio.run(brain.ask_brain("quanto ho speso a marzo"))
    assert out.startswith("NOTE (partial: never add them up)\n\n[memory]")


def test_no_notice_unchanged(monkeypatch, brain, as_alice):
    _answer(monkeypatch, {"results": []})
    assert asyncio.run(brain.ask_brain("trova il contratto")) == "Nothing relevant found in any layer."
    _answer(monkeypatch, {"results": [], "notice": {"kind": "count", "text": "partial: count"}})
    assert asyncio.run(brain.ask_brain("quante fatture")).startswith("NOTE (partial: count)\n\nNothing")
