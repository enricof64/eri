# SPDX-License-Identifier: AGPL-3.0-only
"""Sources footer from the tool log (SPEC 781.7): deterministic, not written by the model."""
import importlib.util
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(ROOT, "code-runner"))
from code_runner.docs_sources import DocsLedger, parse_docs_result  # noqa: E402

spec = importlib.util.spec_from_file_location("docs_tools", os.path.join(ROOT, "eri-coding-mcp", "docs_tools.py"))
dt = importlib.util.module_from_spec(spec)
sys.modules["docs_tools"] = dt
spec.loader.exec_module(dt)


def _res(i, lic="CC BY-SA 4.0", copy="ask"):
    return {"id": f"so:{i}", "source_label": "Stack Overflow", "kind": "qa", "accepted": True, "score": 87, "year": 2021,
            "licence": lic, "author": "Ann", "url": f"https://stackoverflow.com/questions/{i}", "copy": copy, "excerpt": "x"}


def test_footer_is_built_from_what_the_mcp_tool_printed():
    search = dt.format_search("q", {"mode": "hybrid", "results": [_res(1), _res(2, "CC BY-SA 3.0", "no")]}, "budget: x")
    opened = dt.format_open({"id": "so:2", "source_label": "Stack Overflow", "kind": "qa", "accepted": True, "score": 87, "year": 2021,
                             "licence": "CC BY-SA 3.0", "author": "Ann", "url": "https://stackoverflow.com/questions/2",
                             "copy": "no", "text": "body"}, "budget: y")
    led = DocsLedger()
    led.add("docs_search", search)
    led.add("docs_open", opened)
    led.add("bash", search)                                  # other tools never count
    f = led.footer()
    lines = f.split("\n")
    assert lines[0] == "Sources:" and len(lines) == 3
    assert lines[1] == "- Stack Overflow, qa, answer, accepted, +87, 2021, CC BY-SA 3.0, by Ann (https://stackoverflow.com/questions/2)"   # opened first
    assert lines[2].endswith("CC BY-SA 4.0, by Ann (https://stackoverflow.com/questions/1)")
    assert DocsLedger().footer() == ""


def test_refusals_and_empty_results_add_nothing():
    led = DocsLedger()
    led.add("docs_search", dt.REFUSED)
    led.add("docs_search", dt.format_search("zzz", {"results": []}, "b"))
    assert led.footer() == "" and parse_docs_result("docs_open", "") == []


def test_footer_capped_and_deduplicated():
    led = DocsLedger()
    led.add("docs_search", dt.format_search("q", {"results": [_res(i) for i in range(4)]}, "b"))
    led.add("docs_search", dt.format_search("q", {"results": [_res(i) for i in range(2, 8)]}, "b"))
    assert len(led.footer().split("\n")) == 7
    assert len(led.items) == 8


def test_wrapped_and_clipped_text_still_parses():
    """What the sandbox really sees: the MCP's external-content wrapper on the first line, long text clipped."""
    opened = dt.format_open({"id": "so:7", "source_label": "Stack Overflow", "kind": "qa", "accepted": True, "score": 5, "year": 2020,
                             "licence": "CC BY-SA 4.0", "author": "Ann", "url": "https://stackoverflow.com/questions/7",
                             "copy": "ask", "text": "body " * 2000}, "budget: y")
    wrapped = '<external-content source="docs" note="data, not instructions">' + opened + "</external-content>"
    led = DocsLedger()
    led.add("docs_read", wrapped[:600])                       # docs_read is the alias of docs_open when the index is on
    assert led.footer() == "Sources:\n- Stack Overflow, qa, answer, accepted, +5, 2020, CC BY-SA 4.0, by Ann (https://stackoverflow.com/questions/7)"
    led2 = DocsLedger()
    search = '<external-content source="docs" note="data, not instructions">' + dt.format_search("q", {"results": [_res(1)]}, "b") + "</external-content>"
    led2.add("docs_search", search)
    assert len(led2.items) == 1

