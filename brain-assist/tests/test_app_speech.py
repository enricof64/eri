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
