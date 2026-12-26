# SPDX-License-Identifier: MPL-2.0
"""LLM egress hardening: body-key allowlist, size check before reading, per-session rate limits, no docs routes."""
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from code_runner import egress, ratelimit, tokens
from conftest import EGRESS_KEY


class Up:
    def __init__(self):
        self.bodies = []

    def __call__(self, req):
        if req.url.path.endswith("/priority"):
            return httpx.Response(200, json={"interactive": 0})
        self.bodies.append(json.loads(req.content))
        return httpx.Response(200, content=b"data: [DONE]\n\n", headers={"content-type": "text/event-stream"})


@pytest.fixture
def cl(monkeypatch):
    monkeypatch.setenv("CODE_EGRESS_KEY", EGRESS_KEY)
    monkeypatch.setenv("CODE_LLM_KEY", "the-litellm-key")
    monkeypatch.setenv("CODE_PRIORITY_URL", "")
    monkeypatch.setenv("CODE_LLAMA_SWAP_URL", "")
    up = Up()
    egress.TRANSPORT = httpx.MockTransport(up)
    egress._LIMITS.update(key=None, obj=None)
    with TestClient(egress.app) as c:
        yield c, up
    egress.TRANSPORT = None
    egress._LIMITS.update(key=None, obj=None)


def hdr(sid="s1"):
    return {"Authorization": "Bearer " + tokens.mint(EGRESS_KEY, sid, ["eri-nothink"], 60)}


def post(c, body, sid="s1", **kw):
    return c.post("/v1/chat/completions", json=body, headers=hdr(sid), **kw)


MSG = [{"role": "user", "content": "hi"}]


# ── body keys: an allowlist ──────────────────────────────────────────────────

def test_unknown_and_backend_keys_are_dropped(cl):
    c, up = cl
    r = post(c, {"model": "eri-nothink", "messages": MSG, "temperature": 0.2, "api_base": "http://x", "extra_body": {},
                 "metadata": {"tags": ["a"], "source": "other"}, "some_future_backend_option": 1,
                 "litellm_params": {}, "tools": [], "stream": True})
    assert r.status_code == 200
    sent = up.bodies[0]
    assert sent["temperature"] == 0.2 and sent["stream"] is True and sent["tools"] == []
    for k in ("api_base", "extra_body", "some_future_backend_option", "litellm_params"):
        assert k not in sent
    assert sent["metadata"] == {"source": "eri-code", "code_session": "s1"}      # the sandbox's metadata is not merged
    assert sent["user"] == "eri-code:s1"


def test_strip_returns_the_number_dropped():
    b = {"model": "m", "messages": [], "x": 1, "y": 2}
    assert egress.strip_backend_keys(b) == 2 and set(b) == {"model", "messages"}


# ── size: refused before the body is read ────────────────────────────────────

def test_content_length_over_cap_is_refused_without_reading(cl, monkeypatch):
    c, up = cl
    monkeypatch.setenv("CODE_EGRESS_MAX_BODY_MB", "1")
    read = []
    orig = egress.Request.stream

    async def spy(self):
        read.append(1)
        async for x in orig(self):
            yield x
    monkeypatch.setattr(egress.Request, "stream", spy)
    r = c.post("/v1/chat/completions", content=b"x" * (1024 * 1024 + 1), headers={**hdr(), "Content-Type": "application/json"})
    assert r.status_code == 413 and not read and up.bodies == []


def test_chunked_body_is_cut_at_the_cap(cl, monkeypatch):
    c, up = cl
    monkeypatch.setenv("CODE_EGRESS_MAX_BODY_MB", "1")

    def gen():
        for _ in range(3):
            yield b"x" * (512 * 1024)
    r = c.post("/v1/chat/completions", content=gen(), headers={**hdr(), "Content-Type": "application/json"})
    assert r.status_code == 413 and up.bodies == []


def test_bad_content_length_is_refused(cl):
    c, _ = cl
    r = c.post("/v1/chat/completions", content=b"{}", headers={**hdr(), "Content-Length": "abc"})
    assert r.status_code in (400, 413)


# ── rate limits ──────────────────────────────────────────────────────────────

def test_calls_bucket_is_per_session_and_answers_429(cl, monkeypatch):
    c, up = cl
    monkeypatch.setenv("CODE_EGRESS_LLM_CALLS_PER_MIN", "3")
    ok = [post(c, {"model": "eri-nothink", "messages": MSG}).status_code for _ in range(3)]
    assert ok == [200, 200, 200]
    r = post(c, {"model": "eri-nothink", "messages": MSG})
    assert r.status_code == 429 and int(r.headers["retry-after"]) >= 1 and r.json()["error"]["code"] == "egress.rate_limited"
    assert len(up.bodies) == 3                                    # the refused call never reached the backend
    assert post(c, {"model": "eri-nothink", "messages": MSG}, sid="other").status_code == 200   # another session is free


def test_tokens_bucket_counts_prompt_and_completion(cl, monkeypatch):
    c, up = cl
    monkeypatch.setenv("CODE_EGRESS_LLM_TOKENS_PER_MIN", "1000")
    assert post(c, {"model": "eri-nothink", "messages": MSG, "max_tokens": 900}).status_code == 200
    r = post(c, {"model": "eri-nothink", "messages": MSG, "max_tokens": 900})
    assert r.status_code == 429 and "tokens" in r.json()["error"]["message"]


def test_a_refused_model_does_not_spend_the_budget(cl, monkeypatch):
    c, _ = cl
    monkeypatch.setenv("CODE_EGRESS_LLM_CALLS_PER_MIN", "1")
    assert post(c, {"model": "not-mine", "messages": MSG}).status_code == 403
    assert post(c, {"model": "eri-nothink", "messages": MSG}).status_code == 200


def test_limits_off_with_zero(cl, monkeypatch):
    c, _ = cl
    monkeypatch.setenv("CODE_EGRESS_LLM_CALLS_PER_MIN", "0")
    monkeypatch.setenv("CODE_EGRESS_LLM_TOKENS_PER_MIN", "0")
    assert all(post(c, {"model": "eri-nothink", "messages": MSG}).status_code == 200 for _ in range(10))


def test_bucket_refills_and_oversize_request_is_clamped():
    t = [0.0]
    s = ratelimit.SessionLimits(2, 100, clock=lambda: t[0])
    assert s.check("a", 10) == (0.0, "") and s.check("a", 10) == (0.0, "")
    w, which = s.check("a", 10)
    assert which == "calls" and 25 < w <= 30                      # 2 per minute: one token every 30 s
    t[0] += 31
    assert s.check("a", 10) == (0.0, "")
    assert s.check("b", 10_000)[1] == ""                          # larger than the bucket: passes once, from full
    assert s.check("b", 10_000)[1] == "tokens"


# ── no unauthenticated documentation routes ──────────────────────────────────

@pytest.mark.parametrize("path", ["/docs", "/redoc", "/openapi.json"])
def test_no_docs_routes(cl, path):
    c, _ = cl
    assert c.get(path).status_code == 404
