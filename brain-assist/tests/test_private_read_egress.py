# SPDX-License-Identifier: MPL-2.0
"""Security audit 2026-12-04, N2: after mail_read / calendar_* the turn drops read_url / web_search / browser.

Fictional people only."""
import asyncio

import pytest

from assist import orchestrator  # noqa: F401  (import order)
from assist import egress
from assist.auth import Principal
from assist.orchestration import tooling
from assist.tools import REGISTRY, ServerTool, ToolContext


def _call(name, cid="c1"):
    return {"id": cid, "function": {"name": name, "arguments": "{}"}}


@pytest.fixture
def ctx(monkeypatch):
    ran = []

    def fake(name):
        async def h(c, args):
            ran.append(name)
            return "ok"
        return h
    for n in ("mail_read", "calendar_list", "ask_brain", "elenca_documenti", "mcp__brain__search", "oapi__finance__patrimonio", "read_url", "web_search", "weather"):
        monkeypatch.setitem(REGISTRY, n, ServerTool(n, "probe", {"type": "object", "properties": {}}, fake(n)))
    c = ToolContext(principal=Principal(user_id="alice", scopes=("alice",), token_name="t",
                                        declared_scope="alice"), session=object())
    c._ran = ran
    return c


def _run(c, name):
    return asyncio.run(tooling._exec_tool(c, _call(name)))


@pytest.mark.parametrize("private", ["mail_read", "calendar_list", "ask_brain", "elenca_documenti",
                                     "mcp__brain__search", "oapi__finance__patrimonio"])
@pytest.mark.parametrize("egress_tool", ["read_url", "web_search"])
def test_egress_refused_after_a_private_read(ctx, private, egress_tool):
    assert _run(ctx, private)[3] is True
    out = _run(ctx, egress_tool)
    assert out[3] is False and "private data" in out[2]
    assert egress_tool not in ctx._ran


def test_public_tools_still_work_without_a_private_read(ctx):
    assert _run(ctx, "read_url")[3] is True and _run(ctx, "web_search")[3] is True


def test_weather_is_not_blocked(ctx):
    _run(ctx, "mail_read")
    assert _run(ctx, "weather")[3] is True


def test_same_step_order_does_not_matter(ctx):
    """read_url listed BEFORE mail_read in one parallel step is refused too."""
    calls = [_call("read_url", "a"), _call("mail_read", "b")]
    tooling.note_private(ctx, calls)

    async def go():
        return [await tooling._exec_tool(ctx, c) for c in calls]
    outs = asyncio.run(go())
    assert outs[0][3] is False and "read_url" not in ctx._ran


def test_browser_tools_are_covered():
    assert egress.BROWSER_TOOLS <= egress.EGRESS_AFTER_PRIVATE


def test_server_tools_are_private_reads():
    assert egress.is_private_read("mcp__anything__x") and egress.is_private_read("oapi__finance__conti")
    assert not egress.is_private_read("mcp_tool_lookalike") and not egress.is_private_read("web_search")
