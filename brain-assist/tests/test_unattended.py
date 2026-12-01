# SPDX-License-Identifier: AGPL-3.0-only
"""The shared read-only loop of background and scheduled tasks."""
import asyncio
from types import SimpleNamespace

from assist import llm, orchestrator, unattended


def test_refuses_tools_not_offered_and_ends_without_tools(monkeypatch):
    sent, ran = [], []
    replies = [
        {"message": {"content": "", "tool_calls": [
            {"function": {"name": "weather", "arguments": "{}"}},
            {"function": {"name": "mail_send", "arguments": "{}"}}]}},
        {"message": {"content": "", "tool_calls": [
            {"function": {"name": "weather", "arguments": "{}"}}]}},
        {"message": {"content": " Report. "}},
    ]

    async def chat(messages, tools, model, max_tokens=None, timeout=None):
        sent.append(tools)
        return replies[len(sent) - 1]

    async def exec_tool(ctx, call):
        ran.append(call["function"]["name"])
        return call["id"], call["function"]["name"], "ok", True, 1

    monkeypatch.setattr(llm, "chat", chat)
    monkeypatch.setattr(orchestrator, "_exec_tool", exec_tool)
    spec = asyncio.Event()

    async def go():
        bg = asyncio.ensure_future(asyncio.sleep(60))
        sp = asyncio.ensure_future(spec.wait())
        ctx = SimpleNamespace(background=[bg], speculative={"task": sp})
        out = await unattended.run(ctx, [], [{"type": "function"}], ["weather"], "m", 3, 100)
        await asyncio.sleep(0)
        return out, bg.cancelled(), sp.cancelled()

    (text, steps, used), bg_cancelled, sp_cancelled = asyncio.run(go())
    assert text == "Report." and steps == 3
    assert ran == ["weather", unattended.NOT_OFFERED + "mail_send", "weather"]
    assert used == ran
    assert sent[0] and sent[1] and sent[2] is None          # the last step offers no tools
    assert bg_cancelled and sp_cancelled
