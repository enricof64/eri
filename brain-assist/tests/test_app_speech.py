# SPDX-License-Identifier: AGPL-3.0-only
"""`POST /v1/app/speech`: one piece of an answer in ERI's own voice (per-message read aloud)."""
from conftest import bearer


def _tok(fake):
    fake.add_token("sbmcp_e", "erin+family", ["erin", "family"])
    return bearer("sbmcp_e")


def test_speech_returns_pcm_and_rate(fake, client):
    r = client.post("/v1/app/speech", json={"text": "Ciao a tutti.", "lang": "it"}, headers=_tok(fake))
    assert r.status_code == 200
    assert r.headers["x-sample-rate"] == "24000"
    assert len(r.content) > 0 and len(r.content) % 2 == 0
    assert r.content[:4] != b"RIFF"          # the WAV header is stripped: raw PCM16
    assert fake.tts_requests and fake.tts_requests[-1]["input"].strip()


def test_speech_needs_a_token(client):
    assert client.post("/v1/app/speech", json={"text": "x"}).status_code in (401, 403)


def test_speech_rejects_empty_and_huge_text(fake, client):
    h = _tok(fake)
    assert client.post("/v1/app/speech", json={"text": ""}, headers=h).status_code == 422
    assert client.post("/v1/app/speech", json={"text": "a" * 1501}, headers=h).status_code == 422


def _wav(pcm: bytes) -> bytes:
    import struct
    return (b"RIFF" + struct.pack("<I", 36 + len(pcm)) + b"WAVEfmt " + struct.pack("<IHHIIHH", 16, 1, 1, 24000, 48000, 2, 16)
            + b"data" + struct.pack("<I", len(pcm)) + pcm)


def test_speech_is_streamed_in_the_order_the_voice_sends_it(fake, client, monkeypatch):
    """SPEC §853.7: bytes go out as the voice renders them (a sentence at a time), the WAV header is cut, the voice request is closed."""
    from assist import llm
    state = {"closed": False}

    async def fake_stream(text, fmt="pcm", lang=None):
        try:
            yield _wav(b"\x01\x00" * 100)[:60]          # the header split across chunks
            yield _wav(b"\x01\x00" * 100)[60:]
            yield b"\x02\x00" * 50
        finally:
            state["closed"] = True

    monkeypatch.setattr(llm, "speech_stream", fake_stream)
    r = client.post("/v1/app/speech", json={"text": "Ciao a tutti.", "lang": "it"}, headers=_tok(fake))
    assert r.status_code == 200 and r.headers["x-sample-rate"] == "24000"
    assert r.content == b"\x01\x00" * 100 + b"\x02\x00" * 50
    assert state["closed"]


def test_speech_voice_error_before_the_first_sample_is_a_proper_error(fake, client, monkeypatch):
    from assist import llm
    from assist.errors import ApiError

    async def broken(text, fmt="pcm", lang=None):
        raise ApiError(502, "tts.error", "TTS HTTP 503: busy")
        yield b""  # pragma: no cover

    monkeypatch.setattr(llm, "speech_stream", broken)
    r = client.post("/v1/app/speech", json={"text": "Ciao."}, headers=_tok(fake))
    assert r.status_code == 502
