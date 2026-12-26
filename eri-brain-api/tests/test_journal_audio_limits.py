

# SPDX-License-Identifier: MPL-2.0
"""Diary audio: a size cap and generic error texts."""
from __future__ import annotations

import base64

from brain_api import journal
from conftest import CALLERS

H = CALLERS["oidc-alice"]


def test_diary_audio_over_the_cap_is_refused_before_decoding(client, monkeypatch):
    monkeypatch.setattr(journal, "AUDIO_MAX_BYTES", 1000)
    big = base64.b64encode(b"\0" * 5000).decode()
    r = client.post("/v1/journal/audio", json={"audio_b64": big, "user_id": "alice"}, headers=H)
    assert r.status_code == 413


def test_diary_audio_errors_never_echo_internals(client, monkeypatch):
    def boom(audio, filename):
        raise RuntimeError("upstream http://stt.internal:9000/v1 refused: secret-detail")
    monkeypatch.setattr(journal, "_stt_transcribe", boom)
    ok = base64.b64encode(b"RIFF" + b"\0" * 100).decode()
    r = client.post("/v1/journal/audio", json={"audio_b64": ok, "user_id": "alice"}, headers=H)
    assert r.status_code == 502
    assert "stt.internal" not in r.text and "secret-detail" not in r.text and "RuntimeError" not in r.text
