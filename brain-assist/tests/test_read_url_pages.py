# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §695: read_url reads a long page in pages and says how to continue."""
import asyncio
import re

import httpx

from assist.auth import Principal
from assist.mcp_client import netguard
from assist.tools import REGISTRY, ToolContext

P = Principal("erin", ("erin", "family"), "t", "erin+family")
URL = "https://pages.example/long"
PAGES = [f"Paragraph {i}: " + "word " * 40 for i in range(120)]      # about 25k characters
TEXT = "\n".join(PAGES)


def _run(args):
    return asyncio.run(REGISTRY["read_url"].handler(ToolContext(principal=P), args))


def _serve(fake, monkeypatch, text):
    monkeypatch.setattr(netguard, "RESOLVER", lambda host, port: ["93.184.216.34"])
    fake.routes["GET pages.example/long"] = lambda req: httpx.Response(
        200, text=text, headers={"content-type": "text/plain"})


def _body(out):
    return out.split(">\n", 1)[1].rsplit("\n</dati_esterni>", 1)[0]


def test_pages_chain_without_gaps_or_overlaps(fake, monkeypatch):
    _serve(fake, monkeypatch, TEXT)
    got, offset, calls = "", 0, 0
    while True:
        out = _run({"url": URL, "offset": offset})
        calls += 1
        got += _body(out)
        m = re.search(r"To continue: read_url url=\"[^\"]+\" offset=(\d+)\]", out)
        if not m:
            assert "end of the page" in out
            break
        assert int(m.group(1)) > offset              # always moves forward
        offset = int(m.group(1))
        assert calls < 20
    # the block trims a newline at the edge of a page: nothing else is lost or repeated
    assert got.replace("\n", "") == TEXT.replace("\n", "") and calls > 3


def test_first_page_says_how_much_is_left(fake, monkeypatch):
    _serve(fake, monkeypatch, TEXT)
    out = _run({"url": URL})
    assert f"of {len(TEXT)}. To continue: read_url" in out
    assert len(_body(out)) <= 3800


def test_short_page_has_no_footer_and_offset_is_optional(fake, monkeypatch):
    _serve(fake, monkeypatch, "Hello world")
    out = _run({"url": URL})
    assert "Hello world" in out and "Characters" not in out and "offset" not in out


def test_offset_past_the_end_and_junk_offsets(fake, monkeypatch):
    _serve(fake, monkeypatch, "Hello world")
    assert "past the end" in _run({"url": URL, "offset": 5000})
    for junk in ("abc", None, -7, {}):
        assert "Hello world" in _run({"url": URL, "offset": junk})


def test_schema_stays_small_and_has_offset():
    t = REGISTRY["read_url"]
    sch = t.schema()["function"]
    assert sch["parameters"]["properties"]["offset"]["type"] == "integer"
    assert sch["parameters"]["required"] == ["url"]
    assert len(sch["description"]) < 330
