# SPDX-License-Identifier: AGPL-3.0-only
"""Unit tests for the minimal Matrix REST client (SPEC §190): joined rooms,
one page of a room's timeline, one event, room state, join, a one-shot sync
for invites. Everything through `httpx.MockTransport` — no network, no
dependency on the FastAPI app, matching the client's own design (it is
usable standalone, outside brain-assist's HTTP stack)."""
import asyncio

import httpx
import pytest

from assist.errors import ApiError
from assist.matrix import client as mx


def _client(handler) -> mx.MatrixClient:
    return mx.MatrixClient(base_url="https://matrix.test", access_token="tok",
                           http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))


def test_joined_rooms():
    def handler(request):
        assert request.url.path == "/_matrix/client/v3/joined_rooms"
        assert request.headers["authorization"] == "Bearer tok"
        return httpx.Response(200, json={"joined_rooms": ["!a:test", "!b:test"]})

    c = _client(handler)
    assert asyncio.run(c.joined_rooms()) == ["!a:test", "!b:test"]


def test_room_state_returns_the_raw_list():
    events = [{"type": "m.room.create", "content": {}}, {"type": "m.room.member", "state_key": "@x:test"}]

    def handler(request):
        assert request.url.path == "/_matrix/client/v3/rooms/!r:test/state"
        return httpx.Response(200, json=events)

    c = _client(handler)
    assert asyncio.run(c.room_state("!r:test")) == events


def test_room_messages_forwards_pagination_params():
    seen = {}

    def handler(request):
        seen.update(request.url.params)
        return httpx.Response(200, json={"chunk": [{"type": "m.room.message"}], "end": "tok2"})

    c = _client(handler)
    d = asyncio.run(c.room_messages("!r:test", from_token="tok1", direction="f", limit=10))
    assert seen == {"dir": "f", "limit": "10", "from": "tok1"}
    assert d["end"] == "tok2" and len(d["chunk"]) == 1


def test_room_event():
    def handler(request):
        assert request.url.path.endswith("/event/$e1")
        return httpx.Response(200, json={"event_id": "$e1", "content": {"body": "hi"}})

    c = _client(handler)
    d = asyncio.run(c.room_event("!r:test", "$e1"))
    assert d["content"]["body"] == "hi"


def test_join_room_returns_the_canonical_room_id():
    def handler(request):
        assert request.method == "POST"
        assert request.url.path.endswith("/join")
        return httpx.Response(200, json={"room_id": "!r:test"})

    c = _client(handler)
    assert asyncio.run(c.join_room("!r:test")) == "!r:test"


def test_whoami():
    def handler(request):
        return httpx.Response(200, json={"user_id": "@brain-assist:test"})

    c = _client(handler)
    assert asyncio.run(c.whoami()) == "@brain-assist:test"


def test_sync_once_sets_since_and_timeout():
    seen = {}

    def handler(request):
        seen.update(request.url.params)
        return httpx.Response(200, json={"next_batch": "s2", "rooms": {}})

    c = _client(handler)
    d = asyncio.run(c.sync_once(since="s1"))
    assert seen["since"] == "s1" and seen["timeout"] == "0"
    assert d["next_batch"] == "s2"


def test_matrix_error_surfaces_errcode_and_message():
    def handler(request):
        return httpx.Response(403, json={"errcode": "M_FORBIDDEN", "error": "no way"})

    c = _client(handler)
    with pytest.raises(ApiError) as e:
        asyncio.run(c.joined_rooms())
    assert e.value.status_code == 403
    assert e.value.code == "matrix.m_forbidden"
    assert e.value.message == "no way"


def test_no_token_configured_raises_before_any_request():
    c = mx.MatrixClient(base_url="https://matrix.test", access_token="")
    with pytest.raises(ApiError) as e:
        asyncio.run(c.joined_rooms())
    assert e.value.code == "matrix.no_token"


def test_token_file_is_read_and_stripped(tmp_path, monkeypatch):
    f = tmp_path / "matrix_token"
    f.write_text("  the-token  \n")
    monkeypatch.delenv("MATRIX_TOKEN", raising=False)
    monkeypatch.setenv("MATRIX_TOKEN_FILE", str(f))
    monkeypatch.setenv("MATRIX_HOMESERVER", "https://matrix.test")
    assert mx.token() == "the-token"
    assert mx.configured() is True


def test_no_default_homeserver_unset_means_not_configured(monkeypatch):
    monkeypatch.delenv("MATRIX_HOMESERVER", raising=False)
    monkeypatch.setenv("MATRIX_TOKEN", "tok")
    assert mx.homeserver() == ""
    assert mx.configured() is False
