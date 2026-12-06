# SPDX-License-Identifier: AGPL-3.0-only
"""Declarative tool retry (SPEC §843.3): only read-only tools, never on voice, bounded."""
import asyncio
import json

import httpx
import pytest

from assist import orchestrator  # noqa: F401 — imports every tools module
from assist.auth import Principal
from assist.errors import ApiError
from assist.eval.policy import READ_ONLY
from assist.orchestration import tooling
from assist.tools import REGISTRY, MAX_RETRIES, ServerTool, ToolContext, report

P = Principal("erin", ("erin", "family"), "t", "erin+family")


class _Sess:
    def __init__(self, client="chat"):
        self.client = client


def _tool(handler, **kw):
    kw.setdefault("idempotency", "natural")
    return ServerTool("flaky", "d", {"type": "object", "properties": {}}, handler, timeout_s=0.5, **kw)


def _run(tool, ctx=None, args=None):
    ctx = ctx or ToolContext(principal=P, turn_id="t1", session=_Sess())
    ctx.extra_tools = {"flaky": tool}
    call = {"id": "c1", "function": {"name": "flaky", "arguments": json.dumps(args or {})}}
    return asyncio.run(tooling._exec_tool(ctx, call))


def _flaky(fail_times, exc):
    calls = {"n": 0}

    async def h(ctx, args):
        calls["n"] += 1
        if calls["n"] <= fail_times:
            raise exc
        return "fine"
    return h, calls


def test_a_registered_tool_cannot_declare_retries_unless_read_only_natural():
    for t in ("key", "none", ""):
        with pytest.raises(ValueError):
            from assist.tools import register
            register(_tool(lambda c, a: None, idempotency=t, retries=1))
    with pytest.raises(ValueError):
        from assist.tools import register
        register(_tool(lambda c, a: None, retries=MAX_RETRIES + 1))


def test_every_tool_with_retries_is_natural_and_read_only():
    declared = {n: t for n, t in REGISTRY.items() if t.retries}
    assert "read_url" in declared                       # the one tool enabled by this change
    for n, t in declared.items():
        assert t.idempotency == "natural", n
        assert n in READ_ONLY, f"{n} retries but is not a read-only tool"
        assert t.retry_backoff_s <= 0.3, n
        assert 1 <= t.retries <= MAX_RETRIES, n


def test_default_is_no_retry_and_one_call():
    h, calls = _flaky(1, ApiError(502, "up.down", "bad gateway"))
    res = _run(_tool(h))
    assert res[3] is False and calls["n"] == 1


def test_5xx_is_retried_once_then_succeeds_and_attempts_are_logged():
    h, calls = _flaky(1, ApiError(503, "up.down", "x"))
    res = _run(_tool(h, retries=1, retry_backoff_s=0.0))
    assert res[3] is True and res[2] == "fine" and calls["n"] == 2
    assert res[5]["attempts"] == 2


def test_gives_up_after_the_declared_attempts():
    h, calls = _flaky(9, ApiError(500, "up.down", "x"))
    res = _run(_tool(h, retries=1, retry_backoff_s=0.0))
    assert res[3] is False and calls["n"] == 2 and res[5]["attempts"] == 2


def test_a_4xx_and_an_unlisted_kind_are_not_retried():
    h, calls = _flaky(1, ApiError(404, "nf", "x"))
    assert _run(_tool(h, retries=1, retry_backoff_s=0.0))[3] is False and calls["n"] == 1
    h, calls = _flaky(1, asyncio.TimeoutError())
    assert _run(_tool(h, retries=1, retry_backoff_s=0.0))[3] is False and calls["n"] == 1   # default retry_on has no timeout
    h, calls = _flaky(1, asyncio.TimeoutError())
    assert _run(_tool(h, retries=1, retry_on=("timeout",), retry_backoff_s=0.0))[3] is True and calls["n"] == 2


def test_network_error_retried_but_read_timeout_follows_the_timeout_rule():
    h, calls = _flaky(1, httpx.ConnectError("down"))
    assert _run(_tool(h, retries=1, retry_backoff_s=0.0))[3] is True and calls["n"] == 2
    h, calls = _flaky(1, httpx.ReadTimeout("slow"))
    assert _run(_tool(h, retries=1, retry_backoff_s=0.0))[3] is False and calls["n"] == 1


def test_soft_error_reported_by_the_tool_is_retried():
    n = {"n": 0}

    async def h(ctx, args):
        n["n"] += 1
        if n["n"] == 1:
            report(err="http_502")
            return "Unable to read"
        return "page"
    res = _run(_tool(h, retries=1, retry_backoff_s=0.0))
    assert res[3] is True and res[2] == "page" and n["n"] == 2

    n["n"] = -5

    async def hard(ctx, args):
        n["n"] += 1
        report(err="http_404")
        return "gone"
    res = _run(_tool(hard, retries=1, retry_backoff_s=0.0))
    assert res[3] is False and n["n"] == -4              # a 404 is not a transient failure


def test_never_on_voice_or_on_an_unmeasured_surface():
    for ctx in (ToolContext(principal=P, turn_id="t", session=_Sess("chat"), voice=True),
                ToolContext(principal=P, turn_id="t", session=_Sess("assist")),
                ToolContext(principal=P, turn_id="t", session=_Sess("whatsapp"))):
        h, calls = _flaky(1, ApiError(500, "x", "x"))
        res = _run(_tool(h, retries=1, retry_backoff_s=0.0), ctx)
        assert res[3] is False and calls["n"] == 1
    h, calls = _flaky(1, ApiError(500, "x", "x"))           # background work (no session) may retry
    assert _run(_tool(h, retries=1, retry_backoff_s=0.0), ToolContext(principal=P, turn_id="t"))[3] is True


def test_a_key_tool_is_never_retried_even_if_the_field_was_set_by_hand():
    h, calls = _flaky(1, ApiError(500, "x", "x"))
    res = _run(_tool(h, idempotency="key", retries=1))   # bypasses `register` (a dataclass is mutable)
    assert res[3] is False and calls["n"] == 1


def test_total_time_is_bounded_by_timeout_times_attempts():
    async def slow(ctx, args):
        await asyncio.sleep(5)
    t = _tool(slow, retries=1, retry_on=("timeout",), retry_backoff_s=0.0)
    t.timeout_s = 0.05
    import time
    t0 = time.perf_counter()
    res = _run(t)
    assert res[3] is False and time.perf_counter() - t0 < 1.0 and res[5]["attempts"] == 2
