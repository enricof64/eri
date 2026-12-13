# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §897.4: a pause in the TTS stream is logged (numbers only, never the text)."""
import asyncio
import logging

from assist import llm


class _Resp:
    status_code = 200

    def __init__(self, chunks, sleeps):
        self._chunks, self._sleeps = chunks, sleeps

    async def aiter_bytes(self):
        for c, s in zip(self._chunks, self._sleeps):
            await asyncio.sleep(s)
            yield c

    async def aread(self):
        return b""


class _Ctx:
    def __init__(self, resp):
        self.resp = resp

    async def __aenter__(self):
        return self.resp

    async def __aexit__(self, *a):
        return False


class _Client:
    def __init__(self, resp):
        self.resp = resp

    def stream(self, *a, **k):
        return _Ctx(self.resp)


def _run(monkeypatch, sleeps, gap_s):
    monkeypatch.setenv("TTS_GAP_LOG_S", gap_s)
    monkeypatch.setattr(llm.http, "client", lambda: _Client(_Resp([b"a", b"b"], sleeps)))

    async def go():
        return [c async for c in llm.speech_stream("frase segreta di prova")]

    return asyncio.run(go())


def test_a_pause_longer_than_the_threshold_is_logged_without_the_text(monkeypatch, caplog):
    with caplog.at_level(logging.WARNING, logger="assist.tts"):
        out = _run(monkeypatch, [0.0, 0.25], "0.1")
    assert out == [b"a", b"b"]
    msgs = [r.getMessage() for r in caplog.records if r.name == "assist.tts"]
    assert len(msgs) == 1 and "tts gap" in msgs[0] and "mid-stream" in msgs[0]
    assert "segreta" not in msgs[0] and "22 chars" in msgs[0]


def test_no_log_when_the_stream_is_fast_or_the_log_is_off(monkeypatch, caplog):
    with caplog.at_level(logging.WARNING, logger="assist.tts"):
        _run(monkeypatch, [0.0, 0.0], "2")
        _run(monkeypatch, [0.0, 0.2], "0")
    assert not [r for r in caplog.records if r.name == "assist.tts"]
