# SPDX-License-Identifier: AGPL-3.0-only
"""Budget, formatting, licence flags and Sources footer of docs_search/docs_open (SPEC 781.3, 781.7)."""
import asyncio
import importlib.util
import os

import httpx
import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
spec = importlib.util.spec_from_file_location("docs_tools", os.path.join(ROOT, "eri-coding-mcp", "docs_tools.py"))
dt = importlib.util.module_from_spec(spec)
import sys; sys.modules["docs_tools"] = dt
spec.loader.exec_module(dt)


class Clock:
    t = 1000.0
    def __call__(self): return self.t


def res(i, **kw):
    r = {"id": f"so:{i}", "source": "so", "source_label": "Stack Overflow", "kind": "qa", "accepted": True, "score": 87, "year": 2021,
         "licence": "CC BY-SA 4.0", "author": "Ann", "url": f"https://stackoverflow.com/questions/{i}", "copy": "ask",
         "excerpt": "Use job.cancel() only cooperates if the loop calls ensureActive().\n```kotlin\nwhile (isActive) { }\n```",
         "attribution": f"Stack Overflow post {i} by Ann, CC BY-SA 4.0 (https://stackoverflow.com/questions/{i})"}
    r.update(kw)
    return r


def test_budget_4_searches_3_opens_then_refusal_line():
    b = dt.DocsBudget(Clock())
    for _ in range(4):
        t, why = b.admit("s", "turn1", "search")
        assert why is None
    assert b.admit("s", "turn1", "search") == (None, dt.REFUSED)
    for _ in range(3):
        assert b.admit("s", "turn1", "open")[1] is None
    assert b.admit("s", "turn1", "open")[1] == dt.REFUSED
    # a new turn id resets the counters
    assert b.admit("s", "turn2", "search")[1] is None
    assert "budget for this turn used" in dt.REFUSED


def test_token_budget_stops_everything():
    b = dt.DocsBudget(Clock())
    t, _ = b.admit("s", "t", "search")
    t.tokens = 4000
    assert b.admit("s", "t", "open") == (None, dt.REFUSED)
    assert "~0.0k/4k tokens left" in b.header(t)


def test_turn_without_id_resets_after_idle_gap():
    c = Clock(); b = dt.DocsBudget(c)
    for _ in range(4):
        b.admit("s", None, "search")
    assert b.admit("s", None, "search")[1] == dt.REFUSED
    c.t += dt.IDLE_TURN_S + 1
    assert b.admit("s", None, "search")[1] is None


def test_session_loop_guard_60_calls():
    b = dt.DocsBudget(Clock())
    seen = 0
    for i in range(70):
        t, why = b.admit("s", f"t{i}", "search")
        seen += why is None
    assert seen == 60 and b.admit("s", "new", "search")[0] is None


def test_sessions_are_independent():
    b = dt.DocsBudget(Clock())
    for _ in range(4):
        b.admit("a", "t", "search")
    assert b.admit("b", "t", "search")[1] is None


def test_search_format_header_flags_and_cap():
    b = dt.DocsBudget(Clock()); t, _ = b.admit("s", "t", "search")
    out = dt.format_search("cancel a coroutine", {"mode": "hybrid+rerank", "results": [res(1), res(2, copy="no", licence="CC BY-SA 3.0", accepted=False, excerpt="x" * 900)]}, b.header(t))
    assert out.startswith('docs_search "cancel a coroutine" -> 2 results [mode: hybrid+rerank; budget: 1/4 searches, 0/3 opens, ~4.0k/4k tokens left')
    assert "copy: ask (<=6 lines" in out and "copy: no (explain the idea, do not paste code)" in out
    assert "id=so:1  Stack Overflow, qa, answer, accepted, +87, 2021, CC BY-SA 4.0, by Ann" in out
    assert max(len(l) for l in out.split("\n")) < 700 and ("x" * 551) not in out        # excerpt cap enforced here too
    assert dt.est_tokens(out) < 800


def test_empty_result_message():
    assert "no match" in dt.format_search("zzz", {"mode": "keyword", "results": []}, "budget")


def test_footer_is_deterministic_and_put_opened_first():
    b = dt.DocsBudget(Clock()); t, _ = b.admit("s", "t", "search")
    dt.record(t, [res(1), res(2), res(3)], opened=False)
    dt.record(t, [res(3)], opened=True)
    dt.record(t, [res(2)], opened=False)                       # duplicate: not listed twice
    f = dt.sources_footer(t)
    lines = f.split("\n")
    assert lines[0] == "Sources:" and lines[1].startswith("- Stack Overflow post 3 by Ann, CC BY-SA 4.0")
    assert len(lines) == 4 and dt.sources_footer(t) == f
    assert dt.sources_footer(None) == "" and dt.sources_footer(dt.Turn("x")) == ""


def test_footer_caps_lines():
    b = dt.DocsBudget(Clock()); t, _ = b.admit("s", "t", "search")
    dt.record(t, [res(i) for i in range(10)], opened=False)
    assert len(dt.sources_footer(t).split("\n")) == 1 + 6


def test_call_index_maps_errors_to_short_messages():
    def handler(req):
        if req.url.path == "/v1/open":
            return httpx.Response(404)
        return httpx.Response(200, json={"results": []})
    real = httpx.AsyncClient
    httpx.AsyncClient = lambda **k: real(transport=httpx.MockTransport(handler), **{x: y for x, y in k.items() if x != "transport"})
    try:
        assert asyncio.run(dt.call_index("http://x", "", "/v1/search", {})) == (True, {"results": []})
        assert asyncio.run(dt.call_index("http://x", "", "/v1/open", {})) == (False, "unknown id")
    finally:
        httpx.AsyncClient = real
    assert asyncio.run(dt.call_index("http://127.0.0.1:9", "", "/v1/search", {}, timeout=1))[0] is False
