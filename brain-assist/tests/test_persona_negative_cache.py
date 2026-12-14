# SPDX-License-Identifier: MPL-2.0
"""A failed or empty persona lookup is remembered for seconds, never for the 6 h of a real persona."""
import asyncio

from assist import brain
from assist.errors import ApiError


def _run(c):
    return asyncio.run(c)


def _setup(monkeypatch, replies):
    calls = []

    async def req(method, url, **kw):
        calls.append(url)
        r = replies.pop(0)
        if isinstance(r, Exception):
            raise r
        return r

    monkeypatch.setattr(brain, "_req", req)
    brain._PERSONA.clear()
    return calls


def test_failure_is_not_cached_for_six_hours(monkeypatch):
    calls = _setup(monkeypatch, [ApiError(503, "down", "down"), {"results": [{"memory": "likes tea"}]}])
    t = [1000.0]
    monkeypatch.setattr(brain.time, "time", lambda: t[0])
    assert _run(brain.persona("u")) == ""
    assert _run(brain.persona("u")) == ""          # inside the short window: no second call
    assert len(calls) == 1
    t[0] += 61                                      # past the 45 s default
    assert _run(brain.persona("u")) == "likes tea"
    assert len(calls) == 2
    t[0] += 3600                                    # a real persona stays for hours
    assert _run(brain.persona("u")) == "likes tea"
    assert len(calls) == 2


def test_negative_ttl_is_configurable_and_zero_means_never(monkeypatch):
    calls = _setup(monkeypatch, [{"results": []}, {"results": []}])
    monkeypatch.setenv("PERSONA_NEGATIVE_TTL_S", "0")
    assert _run(brain.persona("u")) == ""
    assert _run(brain.persona("u")) == ""
    assert len(calls) == 2
    monkeypatch.setenv("PERSONA_NEGATIVE_TTL_S", "oops")
    assert brain.persona_negative_ttl_s() == 45.0
