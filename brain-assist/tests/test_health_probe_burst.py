# SPDX-License-Identifier: MPL-2.0
"""/health/deep: a burst after the cache expires makes ONE probe; a failed generation probe is re-tried soon."""
import asyncio

import httpx

from assist import health


class _Client:
    def __init__(self, status=200):
        self.gets = 0
        self.posts = 0
        self.status = status

    async def get(self, url, **kw):
        self.gets += 1
        await asyncio.sleep(0.01)
        return httpx.Response(200, json={})

    async def post(self, url, **kw):
        self.posts += 1
        return httpx.Response(self.status, json={})


def _reset(monkeypatch, c):
    monkeypatch.setattr(health, "_LLM", {"at": 0.0, "out": None})
    monkeypatch.setattr(health, "_GEN", {})
    monkeypatch.setattr(health.http, "client", lambda: c)
    monkeypatch.setattr(health, "_probe_models", lambda: ["m1"])


def test_a_burst_runs_one_probe(monkeypatch):
    c = _Client()
    _reset(monkeypatch, c)

    async def go():
        return await asyncio.gather(*(health._llm(1000.0) for _ in range(5)))
    out = asyncio.run(go())
    assert c.gets == 1 and c.posts == 1 and all(o["ok"] for o in out)


def test_a_failed_generation_probe_is_retried_after_seconds_not_minutes(monkeypatch):
    c = _Client(status=503)
    _reset(monkeypatch, c)
    asyncio.run(health._gen_probe("m1", 1000.0))
    asyncio.run(health._gen_probe("m1", 1010.0))
    assert c.posts == 1                                   # still cached
    asyncio.run(health._gen_probe("m1", 1040.0))
    assert c.posts == 2                                   # 40 s later: probed again
    c.status = 200
    asyncio.run(health._gen_probe("m1", 1100.0))
    asyncio.run(health._gen_probe("m1", 1200.0))
    assert c.posts == 3                                   # a success keeps the long cache
