# SPDX-License-Identifier: MPL-2.0
"""Audit 2026-11-29 (S4): the assist WebSocket survives a malformed hello, caps open sockets per person and per address, and the
server is started with a frame limit. Invented names only."""
import json

import pytest
from starlette.websockets import WebSocketDisconnect

from assist import serve
from assist.voice import ws as wsmod


def _connect(client, fake, hello, tok="sbmcp_w"):
    fake.add_token(tok, "erin+family", ["erin", "family"])
    ws = client.websocket_connect("/v1/assist/ws", headers={"Authorization": f"Bearer {tok}"})
    return ws, json.dumps(hello) if not isinstance(hello, str) else hello


@pytest.mark.parametrize("raw", ["[]", "42", '"hello"', "null"])
def test_a_hello_that_is_not_an_object_is_refused_without_an_exception(client, fake, raw):
    ws, _ = _connect(client, fake, {})
    with ws:
        ws.send_text(raw)
        d = json.loads(ws.receive_text())
        assert d["type"] == "error" and d["code"] == "ws.hello_required"
        with pytest.raises(WebSocketDisconnect):
            ws.receive_text()
    assert not wsmod._OPEN_BY_IP and not wsmod._OPEN_BY_USER          # the counters are released


def test_a_later_message_that_is_not_an_object_is_an_error_not_a_crash(client, fake):
    ws, hello = _connect(client, fake, {"type": "hello", "device_id": "t", "client": "chat", "tts": False})
    with ws:
        ws.send_text(hello)
        assert json.loads(ws.receive_text())["type"] == "ready"
        ws.send_text("[]")
        assert json.loads(ws.receive_text())["code"] == "ws.bad_json"
        ws.send_text(json.dumps({"type": "ping"}))
        assert json.loads(ws.receive_text())["type"] in ("pong", "ping")      # the socket is still alive


def test_open_sockets_per_person_are_capped_and_released(client, fake, monkeypatch):
    monkeypatch.setenv("ASSIST_WS_MAX_PER_USER", "2")
    hello = {"type": "hello", "device_id": "t", "client": "chat", "tts": False}
    a, h = _connect(client, fake, hello)
    b, _ = _connect(client, fake, hello)
    with a, b:
        for w in (a, b):
            w.send_text(h)
            assert json.loads(w.receive_text())["type"] == "ready"
        c, _ = _connect(client, fake, hello)
        with c:
            c.send_text(h)
            d = json.loads(c.receive_text())
            assert d["type"] == "error" and d["code"] == "ws.too_many_connections"
    assert not wsmod._OPEN_BY_USER                                          # all released: a new one is accepted
    d2, _ = _connect(client, fake, hello)
    with d2:
        d2.send_text(h)
        assert json.loads(d2.receive_text())["type"] == "ready"


def test_open_sockets_per_address_are_capped(client, fake, monkeypatch):
    monkeypatch.setenv("ASSIST_WS_MAX_PER_IP", "1")
    hello = {"type": "hello", "device_id": "t", "client": "chat", "tts": False}
    a, h = _connect(client, fake, hello)
    with a:
        a.send_text(h)
        assert json.loads(a.receive_text())["type"] == "ready"
        with pytest.raises(WebSocketDisconnect) as e:
            with client.websocket_connect("/v1/assist/ws", headers={"Authorization": "Bearer sbmcp_w"}) as b:
                b.receive_text()
        assert e.value.code == 1013


def test_the_server_sets_a_frame_limit(monkeypatch):
    seen = {}

    class FakeServer:
        def __init__(self, config):
            seen["cfg"] = config

        def run(self):
            pass
    monkeypatch.setattr(serve, "DrainServer", FakeServer)
    serve.main()
    assert 65536 <= seen["cfg"].ws_max_size <= 8 * 1024 * 1024
