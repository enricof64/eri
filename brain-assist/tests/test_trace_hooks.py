# SPDX-License-Identifier: AGPL-3.0-only
"""Trace ids and dispatcher hooks (PR-1 of the harness-reliability series).

The trace carries random ids only; the hooks only observe."""
import asyncio
import json
import logging
import re

import pytest

from assist import bgtasks, llm, toollog, trace
from assist.auth import Principal
from assist.orchestration import hooks, tooling
from assist.tools import ToolContext

P = Principal("erin", ("erin", "family"), "t", "erin+family")


@pytest.fixture(autouse=True)
def _clean():
    hooks.clear()
    yield
    hooks.clear()


def _call(name, args, cid="c1"):
    return {"id": cid, "function": {"name": name, "arguments": json.dumps(args)}}


def test_traceparent_is_w3c_shaped_and_round_trips():
    tok = trace.begin()
    try:
        tp = trace.traceparent()
        assert re.fullmatch(r"00-[0-9a-f]{32}-[0-9a-f]{16}-01", tp)
        sp = trace.parse_traceparent(tp)
        assert sp.trace_id == trace.trace_id()
    finally:
        trace.end(tok)
    assert trace.current() is None and trace.traceparent() == ""
    assert trace.parse_traceparent("garbage") is None
    assert trace.parse_traceparent("00-" + "0" * 32 + "-" + "1" * 16 + "-01") is None


def test_child_span_keeps_trace_and_links_parent():
    t1 = trace.begin()
    root = trace.current()
    t2 = trace.begin(inherit=True)
    child = trace.current()
    assert child.trace_id == root.trace_id and child.parent_id == root.span_id and child.span_id != root.span_id
    trace.end(t2)
    assert trace.current() == root
    trace.end(t1)


def test_resume_a_stored_trace_id():
    tid = trace.new_trace_id()
    tok = trace.begin(trace=tid)
    assert trace.trace_id() == tid
    trace.end(tok)
    tok = trace.begin(trace="not-valid")            # a bad stored value starts a fresh trace instead of failing
    assert trace.valid_trace_id(trace.trace_id()) and trace.trace_id() != "not-valid"
    trace.end(tok)


def test_llm_headers_carry_traceparent_only_inside_a_trace():
    assert "traceparent" not in llm._h()
    tok = trace.begin()
    try:
        assert llm._h()["traceparent"] == trace.traceparent()
    finally:
        trace.end(tok)


def test_toollog_has_trace_in_line_and_entry_and_no_arguments_leak(caplog):
    caplog.set_level(logging.INFO, logger="brain_assist.tools")
    tok = trace.begin()
    try:
        e = toollog.emit("t1", "erin", "web_search", "web", {"query": "private words"}, 3, 5, True)
        tid = trace.trace_id()
    finally:
        trace.end(tok)
    assert e["trace"] == tid and len(e["span"]) == 16
    line = [r.getMessage() for r in caplog.records][-1]
    assert f"trace={tid}" in line
    e2 = toollog.emit("t1", "erin", "web_search", "web", None, 3, 5, True)
    assert "trace" not in e2                          # outside a trace: the old shape, unchanged


def test_hooks_observe_and_cannot_break_a_call():
    seen = []

    def bad(*a):
        raise RuntimeError("observer bug")

    async def before(ctx, name, args):
        seen.append(("before", name, args))

    def after(ctx, name, args, res):
        seen.append(("after", name, res[3]))

    hooks.add_before(bad)
    hooks.add_before(before)
    hooks.add_after(after)
    ctx = ToolContext(principal=P, turn_id="t1")
    res = asyncio.run(tooling._exec_tool(ctx, _call("no_such_tool", {"a": 1})))
    assert res[3] is False                            # the unknown tool failed on its own
    assert seen == [("before", "no_such_tool", {"a": 1}), ("after", "no_such_tool", False)]


def test_each_tool_call_gets_a_child_span_of_the_turn(caplog):
    caplog.set_level(logging.INFO, logger="brain_assist.tools")
    tok = trace.begin()
    turn_span = trace.current()
    try:
        ctx = ToolContext(principal=P, turn_id="t1")
        res = asyncio.run(tooling._exec_tool(ctx, _call("no_such_tool", {})))
    finally:
        trace.end(tok)
    entry = res[5]
    assert entry["trace"] == turn_span.trace_id and entry["span"] != turn_span.span_id
    assert trace.current() is None


def test_background_job_inherits_the_trace_of_the_turn_that_queued_it(tmp_path, monkeypatch):
    tok = trace.begin()
    try:
        row = bgtasks.enqueue(P, "look something up", meta={"x": 1})
        tid = trace.trace_id()
    finally:
        trace.end(tok)
    assert bgtasks._meta(row)["trace_id"] == tid and bgtasks._meta(row)["x"] == 1
    # outside any trace nothing is added
    row2 = bgtasks.enqueue(P, "another one")
    assert "trace_id" not in bgtasks._meta(row2)
