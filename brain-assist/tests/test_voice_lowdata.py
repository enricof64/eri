# SPDX-License-Identifier: MPL-2.0
"""Low-data voice profile (spec 1004): codecs, negotiation, fallback, both directions over the real WebSocket."""
import json
import math
import struct

import pytest

from assist.voice import lowdata
from test_ws import _open

needs_opus = pytest.mark.skipif(not lowdata.available(), reason="libopus not in this PyAV build")


def _tone(seconds: float, rate: int, hz: int = 300) -> bytes:
    n = int(seconds * rate)
    return struct.pack("<%dh" % n, *[int(7000 * math.sin(2 * math.pi * hz * i / rate)) for i in range(n)])


@needs_opus
def test_opus_roundtrip_up_and_down():
    for rate, br, ms in ((16000, 16000, 60), (24000, 16000, 40)):
        enc, dec = lowdata.OpusEncoder(rate, br, ms), lowdata.OpusDecoder(rate)
        pkts = enc.feed(_tone(1.0, rate)) + enc.flush()
        assert pkts and all(0 < len(p) <= lowdata.MAX_PACKET for p in pkts)
        pcm = b"".join(dec.decode(p) for p in pkts)
        assert abs(len(pcm) // 2 - rate) < rate * 0.1          # about one second back (frame padding, codec delay)
        assert len(b"".join(pkts)) * 8 < br * 1.3               # the bitrate target holds


@needs_opus
def test_decoder_refuses_garbage():
    dec = lowdata.OpusDecoder(16000)
    for bad in (b"", b"\xff" * (lowdata.MAX_PACKET + 1), b"\xff" * 5):
        with pytest.raises(ValueError):
            dec.decode(bad)


def test_choose_falls_back_to_standard(monkeypatch):
    monkeypatch.setattr(lowdata, "available", lambda: False)
    assert lowdata.choose("low") == "standard"
    assert lowdata.ready_block("standard")["available"] == ["standard"]
    monkeypatch.setattr(lowdata, "available", lambda: True)
    assert lowdata.choose("low") == "low" and lowdata.choose("turbo") == "standard" and lowdata.choose(None) == "standard"
    monkeypatch.setenv("VOICE_LOW_DATA", "0")
    assert lowdata.choose("low") == "standard"


def _hello(ws, profile=None):
    h = {"type": "hello", "device_id": "t", "tts": True, "audio_format": "pcm16_16k"}
    if profile is not None:
        h["profile"] = profile
    ws.send_text(json.dumps(h))
    return json.loads(ws.receive_text())


def test_default_hello_is_unchanged(client, fake):
    with _open(client, fake) as ws:
        ready = _hello(ws)
    assert ready["audio"]["profile"] == "standard" and ready["profile"]["user_id"] == "erin"
    assert ready["audio"]["down"]["codec"] == "pcm16"


def test_unsupported_server_answers_standard(client, fake, monkeypatch):
    monkeypatch.setattr(lowdata, "available", lambda: False)
    with _open(client, fake) as ws:
        ready = _hello(ws, "low")
    assert ready["audio"]["profile"] == "standard" and "low_data" not in ready["features"]


@needs_opus
def test_low_profile_downlink_is_opus(client, fake):
    with _open(client, fake) as ws:
        ready = _hello(ws, "low")
        assert ready["audio"]["profile"] == "low" and "low_data" in ready["features"]
        assert ready["audio"]["down"]["codec"] == "opus" and ready["profile"]["user_id"] == "erin"
        fake.llm_reply("Domani piove. Prendi l'ombrello!")
        ws.send_text(json.dumps({"type": "text", "turn_id": "t1", "text": "ciao"}))
        order, packets, start = [], [], None
        while True:
            m = ws.receive()
            if m.get("bytes") is not None:
                packets.append(m["bytes"])
                order.append("bytes")
                continue
            d = json.loads(m["text"])
            order.append(d["type"])
            if d["type"] == "audio_start":
                start = d
            if d["type"] in ("done", "error"):
                break
    assert start["codec"] == "opus" and start["sample_rate"] == 24000 and start["frame_ms"] == 40
    assert order.index("audio_start") < order.index("bytes") < order.index("audio_end") < order.index("done")
    # the tail is flushed BEFORE the end marker, every message is one valid packet
    assert order[order.index("audio_end") - 1] == "bytes"
    dec = lowdata.OpusDecoder(24000)
    assert sum(len(dec.decode(p)) for p in packets) > 0


@needs_opus
def test_low_profile_uplink_reaches_stt(client, fake):
    with _open(client, fake) as ws:
        _hello(ws, "low")
        fake.stt_text = "Quali luci sono accese?"
        fake.llm_reply("Nessuna.")
        enc = lowdata.OpusEncoder(16000, 16000, 60)
        pkts = enc.feed(_tone(1.0, 16000)) + enc.flush()
        ws.send_text(json.dumps({"type": "audio_start", "turn_id": "v1"}))
        ws.send_bytes(b"\xff" * 5)                      # a bad packet: reported, the turn goes on
        for p in pkts:
            ws.send_bytes(p)
        ws.send_text(json.dumps({"type": "audio_end", "turn_id": "v1"}))
        codes, tr = [], None
        while True:
            m = ws.receive()
            if m.get("bytes") is not None:
                continue
            d = json.loads(m["text"])
            if d["type"] == "error":
                codes.append(d["code"])
            if d["type"] == "transcript":
                tr = d
            if d["type"] == "done":
                break
    assert codes == ["audio.bad_packet"] and tr["text"] == "Quali luci sono accese?"
