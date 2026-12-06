# SPDX-License-Identifier: AGPL-3.0-only
"""Small fixes of the 2026-12-04 security audit (2.3a, 3.3b, 4.2, N13). Fictional people only."""
import asyncio
import types

import httpx
import pytest

from assist import orchestrator  # noqa: F401  (import order)
from assist import egress, gifs, http, mail_autoreply
from assist.auth import Principal
from assist.errors import ApiError
from assist.orchestration import state


def _p(user, token):
    return Principal(user_id=user, scopes=(user,), token_name=token, declared_scope=user)


def test_foreign_session_id_answers_like_a_missing_one_even_on_ephemeral_mismatch():
    """2.3a: no 409-vs-404 existence oracle on a session id."""
    s = state.get_session(_p("alice", "t1"), "sid-audit-1")
    s.ephemeral = True
    try:
        with pytest.raises(ApiError) as e:
            state.get_session(_p("bob", "t2"), "sid-audit-1", ephemeral=False)
        assert e.value.status_code == 404
        with pytest.raises(ApiError) as own:                         # the owner still learns the real reason
            state.get_session(_p("alice", "t1"), "sid-audit-1", ephemeral=False)
        assert own.value.status_code == 409
    finally:
        state.SESSIONS.pop(s.id, None)


def test_reply_to_is_never_followed():
    """3.3b"""
    env = types.SimpleNamespace(from_addr="Mallory <mallory@evil.example>")
    h = {"from": "Mallory <mallory@evil.example>", "reply-to": "victim@bank.example"}
    assert mail_autoreply._reply_target(h, env) == "mallory@evil.example"
    h["reply-to"] = "support@evil.example"                      # same domain: still ignored (From only, 2026-12-06)
    assert mail_autoreply._reply_target(h, env) == "mallory@evil.example"
    assert mail_autoreply._reply_target({}, env) == "mallory@evil.example"


def test_gif_download_stops_at_the_cap_while_reading(monkeypatch):
    """4.2: the cap applies to the stream, and a Content-Length over it is refused before any byte is read."""
    monkeypatch.setattr(gifs, "MEDIA_MAX_BYTES", 1000)
    read = {"n": 0}

    class Big(httpx.AsyncByteStream):
        async def __aiter__(self):
            for _ in range(100):
                read["n"] += 100
                yield b"x" * 100

    def handler(req):
        if req.url.path == "/big":
            return httpx.Response(200, stream=Big())
        if req.url.path == "/declared":
            return httpx.Response(200, headers={"content-length": "999999"}, content=b"x")
        return httpx.Response(200, content=b"GIF89a")
    http.reset(httpx.MockTransport(handler))
    with pytest.raises(ApiError):
        asyncio.run(gifs._fetch_capped("https://static.example/big", "t"))
    assert read["n"] < 100 * 100                                   # it did not read it all
    with pytest.raises(ApiError):
        asyncio.run(gifs._fetch_capped("https://static.example/declared", "t"))
    assert asyncio.run(gifs._fetch_capped("https://static.example/ok", "t")) == b"GIF89a"
