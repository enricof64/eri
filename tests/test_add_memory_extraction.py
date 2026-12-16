# SPDX-License-Identifier: MPL-2.0
"""add_memory must not lose facts to a missing brace, nor hide a failed extraction.

Hotfix of 2026-09-09, run for a month as a bind-mount over the image and
ported here: some local models emit the mem0 extraction with the final `}`
missing, mem0 swallowed the parse error and answered 200 {"results": []}, and
the MCP tool said "Memory processed." exactly as on success.

Like test_calendar_scope.py, the servers are not imported (they pull in mem0,
psycopg2, fastmcp...): the functions under test are extracted from the AST and
executed on their own. If one disappears or is renamed the test FAILS.
"""
import ast
import json
import os
import threading
from types import SimpleNamespace

import pytest

import mem0_api_source as m0src

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MCP = os.path.join(ROOT, "eri-brain-mcp", "server.py")


def _load(path, names, ns):
    with open(path, encoding="utf-8") as f:
        tree = ast.parse(f.read(), filename=path)
    found = {n.name: n for n in ast.walk(tree)
             if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name in names}
    missing = set(names) - set(found)
    assert not missing, f"not found in {path}: {sorted(missing)}"
    mod = ast.Module(body=[found[n] for n in names], type_ignores=[])
    exec(compile(mod, path, "exec"), ns)
    return ns


def _load_api(names, ns):
    tree = m0src.tree()
    found = {n.name: n for n in ast.walk(tree)
             if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name in names}
    missing = set(names) - set(found)
    assert not missing, f"not found in eri-brain-api: {sorted(missing)}"
    mod = ast.Module(body=[found[n] for n in names], type_ignores=[])
    exec(compile(mod, str(m0src.API_DIR / "server.py"), "exec"), ns)
    return ns


@pytest.fixture(scope="module")
def api():
    ns = {"json": json, "_extract_state": threading.local(),
          "_orig_parse_response": lambda self, response, tools: "TOOLS"}
    return _load_api(["_extract_reset", "_extract_error", "_repair_json",
                      "_qwopus_parse_response", "_with_extraction_error",
                      "_coerce_response_format"], ns)


@pytest.fixture(scope="module")
def reply():
    return _load(MCP, ["_add_memory_reply"], {})["_add_memory_reply"]


def _resp(content, reasoning=None):
    msg = SimpleNamespace(content=content, reasoning_content=reasoning)
    return SimpleNamespace(choices=[SimpleNamespace(message=msg)])


# ── _repair_json: what it repairs ────────────────────────────────────────────

@pytest.mark.parametrize("broken,expected", [
    # the observed defect: final brace missing
    ('{"memory": [{"id": "0", "text": "Alice likes tea", "event": "ADD"}]',
     {"memory": [{"id": "0", "text": "Alice likes tea", "event": "ADD"}]}),
    # several closers missing, in reverse order of opening
    ('{"memory": [{"id": "0", "linked_memory_ids": ["1", "2"',
     {"memory": [{"id": "0", "linked_memory_ids": ["1", "2"]}]}),
    # dangling comma dropped
    ('{"facts": ["a", "b",', {"facts": ["a", "b"]}),
    # braces and escaped quotes inside strings are not structure
    ('{"t": "a {b} [c] \\"q\\" \\\\"', {"t": 'a {b} [c] "q" \\'}),
    # trailing whitespace
    ('{"a": 1  \n', {"a": 1}),
])
def test_repair_json_repairs_missing_closers(api, broken, expected):
    out = api["_repair_json"](broken)
    assert out is not None
    assert json.loads(out) == expected


# ── _repair_json: what it refuses (never invents content) ───────────────────

@pytest.mark.parametrize("text", [
    "",                                   # nothing
    None,                                 # nothing
    '{"a": 1}',                           # already closed
    '{"a": "unterminated',                # cut inside a string
    '{"a":',                              # value missing
    '{"a": [1, 2}',                       # mismatched closer
    '{"a": 1}}',                          # closer without opener
    "just prose, no json",                # nothing open
    '{"a" "b"',                           # still invalid once closed
])
def test_repair_json_refuses(api, text):
    assert api["_repair_json"](text) is None


# ── _qwopus_parse_response: repair path and error signalling ────────────────

def test_parse_valid_json_untouched(api):
    api["_extract_state"].error = "stale"
    out = api["_qwopus_parse_response"](None, _resp('{"facts": []}'), None)
    assert out == '{"facts": []}'
    assert api["_extract_error"]() is None        # reset on every call


def test_parse_tools_delegates(api):
    assert api["_qwopus_parse_response"](None, _resp("x"), [{"t": 1}]) == "TOOLS"


def test_parse_fence_and_prose(api):
    out = api["_qwopus_parse_response"](None, _resp('```json\n{"facts": ["x"]}\n```'), None)
    assert json.loads(out) == {"facts": ["x"]}
    out = api["_qwopus_parse_response"](None, _resp('Here you go: {"facts": ["x"]} done'), None)
    assert json.loads(out) == {"facts": ["x"]}
    assert api["_extract_error"]() is None


def test_parse_repairs_missing_brace(api):
    out = api["_qwopus_parse_response"](
        None, _resp('Sure. {"memory": [{"id": "0", "text": "x", "event": "ADD"}]'), None)
    assert json.loads(out) == {"memory": [{"id": "0", "text": "x", "event": "ADD"}]}
    assert api["_extract_error"]() is None


def test_parse_reasoning_content_fallback(api):
    out = api["_qwopus_parse_response"](None, _resp(None, '{"facts": []}'), None)
    assert out == '{"facts": []}'


@pytest.mark.parametrize("content,needle", [
    ('{"memory": [{"text": "cut inside a str', "not parseable"),
    ("no json at all", "not parseable"),
    ("", "empty"),
])
def test_parse_unrecoverable_sets_error(api, content, needle):
    api["_qwopus_parse_response"](None, _resp(content), None)
    err = api["_extract_error"]()
    assert err and needle in err


# ── add_memory route: the error reaches the response ────────────────────────

def test_with_extraction_error(api):
    f = api["_with_extraction_error"]
    assert f({"results": []}, None) == {"results": []}
    assert f({"results": []}, "boom") == {"results": [], "extraction_error": "boom"}
    assert f(None, "boom") == {"results": [], "extraction_error": "boom"}
    ok = {"results": [{"event": "ADD", "memory": "x"}]}
    assert f(ok, "boom") == {"results": [{"event": "ADD", "memory": "x"}]}


def test_coerce_response_format(api):
    f = api["_coerce_response_format"]
    out = f({"type": "json_object"})
    assert out["type"] == "json_schema"
    assert out["json_schema"]["schema"] == {"type": "object"}
    other = {"type": "json_schema", "json_schema": {"name": "x", "schema": {}}}
    assert f(other) is other
    assert f(None) is None


# ── MCP add_memory: zero memories is not reported as success ────────────────

def test_mcp_reply_success(reply):
    out = reply({"results": [{"event": "ADD", "memory": "a"},
                             {"event": "UPDATE", "memory": "b"},
                             {"event": "DELETE", "memory": "c"}]})
    assert out == "Stored: a | Updated: b | Removed: c"


def test_mcp_reply_extraction_error(reply):
    out = reply({"results": [], "extraction_error": "LLM extraction is not parseable"})
    assert out.startswith("NOT SAVED") and "not parseable" in out


def test_mcp_reply_nothing_extracted(reply):
    for data in ({"results": []}, {}, {"results": [{"event": "NONE", "memory": "x"}]}):
        out = reply(data)
        assert out.startswith("NOT SAVED")
        assert "Memory processed" not in out
