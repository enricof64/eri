# SPDX-License-Identifier: AGPL-3.0-only
"""read_url 404 recovery and the loop guard's push toward web_search. No network."""
import asyncio

import httpx

from assist import steps
from assist.auth import Principal
from assist.mcp_client import netguard
from assist.sources import TurnSources
from assist.tools import REGISTRY, ToolContext

P = Principal("erin", ("erin", "family"), "t", "erin+family")
GUESS = "https://docs.example/law/3418-PGE/GUESSED"
REAL = "https://docs.example/law/real-page"


def _run(name, args, ctx=None):
    ctx = ctx or ToolContext(principal=P)
    return asyncio.run(REGISTRY[name].handler(ctx, args))


def _routes(fake, monkeypatch):
    monkeypatch.setattr(netguard, "RESOLVER", lambda host, port: ["93.184.216.34"])
    fake.routes["GET docs.example/law/3418-PGE/GUESSED"] = lambda req: httpx.Response(404, text="nope")
    fake.routes["GET docs.example/law/real-page"] = lambda req: httpx.Response(404, text="nope")


def test_404_is_a_hint_not_a_bare_error(fake, monkeypatch):
    _routes(fake, monkeypatch)
    out = _run("read_url", {"url": GUESS})
    assert "HTTP 404" in out and "does not exist" in out
    assert "Do not retry variants" in out and "web_search" in out
    assert "site:docs.example" in out
    assert "not in any search result" in out        # guessed: soft warning


def test_404_of_a_searched_url_has_no_guess_warning(fake, monkeypatch):
    _routes(fake, monkeypatch)
    ctx = ToolContext(principal=P)
    ctx.sources = TurnSources()
    ctx.sources.add_web(REAL, "A real result")
    out = _run("read_url", {"url": REAL}, ctx)
    assert "does not exist" in out and "not in any search result" not in out


def test_descriptions_forbid_guessing():
    d = REGISTRY["read_url"].description
    assert "Only URLs from web_search" in d and "404" in d and "never build URLs" in d
    assert "Never invent a URL" in REGISTRY["web_search"].description


def test_system_rules_carry_the_procedure():
    from assist import prompt
    assert "never construct deep links from memory" in prompt.RULES


def test_search_output_shows_full_urls(fake, monkeypatch):
    from assist import config
    long = "https://docs.example/" + "a/" * 60 + "page.html"
    monkeypatch.setenv("SEARXNG_URL", "http://searx.test")
    config.reset()
    fake.routes["GET searx.test/search"] = lambda req: httpx.Response(
        200, json={"results": [{"url": long, "title": "T", "content": "c"}]})
    out = _run("web_search", {"query": "x"})
    assert long in out and "read_url" in out


def _404(g, url="https://x.example/a"):
    return g.observe("read_url", {"url": url}, "HTTP 404: this URL does not exist.", failed=True)


def test_guard_nudges_to_search_after_repeated_404():
    g = steps.LoopGuard()
    _404(g, "https://x.example/1")
    assert g.take_nudge() == ""
    _404(g, "https://x.example/2")
    n = g.take_nudge()
    assert "web_search" in n and "404" in n
    assert g.take_nudge() == ""                     # taken once


def test_guard_search_resets_the_404_streak():
    g = steps.LoopGuard()
    for i in range(4):
        _404(g, f"https://x.example/{i}")
    g.take_nudge()
    g.observe("web_search", {"query": "q"}, "results")
    assert g.fails["read_url"] == 0 and g.not_found == 0
    assert _404(g, "https://x.example/9") is None and g.take_nudge() == ""
    assert not g.blocked("read_url")


def _ok(g, url, offset=0):
    return g.observe("read_url", {"url": url, "offset": offset}, f"text of {url}")


def test_fifteen_different_pages_are_fine():
    g = steps.LoopGuard()
    for i in range(15):
        url = f"https://x.example/page-{i}"
        assert g.refuse("read_url", {"url": url}) is None
        assert _ok(g, url) is None
    assert not g.blocked("read_url") and g.take_nudge() == ""


def test_same_page_blocked_after_the_limit_only_that_page():
    g = steps.LoopGuard()
    u = "https://x.example/a?q=1#frag"
    for _ in range(3):
        assert g.refuse("read_url", {"url": u}) is None
        _ok(g, u)
    r = g.refuse("read_url", {"url": "https://X.example/a/?q=1"})        # normalized: same page
    assert r and r[1] == "same_page" and "already read" in r[0]
    assert g.refuse("read_url", {"url": u, "offset": 3800}) is None       # next chunk is another read
    assert g.refuse("read_url", {"url": "https://x.example/a?q=2"}) is None
    assert g.first_warning("read_url", {"url": u}, "same_page")
    assert not g.first_warning("read_url", {"url": u}, "same_page")       # one warning per page


def test_failed_reads_budget_across_urls_and_search_does_not_reset_it():
    g = steps.LoopGuard()
    for i in range(10):
        assert g.refuse("read_url", {"url": f"https://x.example/{i}"}) is None
        g.observe("read_url", {"url": f"https://x.example/{i}"}, "Unable to read URL: timeout", failed=True)
        if i == 4:
            g.observe("web_search", {"query": "q"}, "results")
    assert g.take_nudge()
    r = g.refuse("read_url", {"url": "https://x.example/new"})
    assert r and r[1] == "read_errors" and "web_search" in r[0]
    assert g.refuse("web_search", {"query": "q"}) is None
    assert not g.blocked("read_url")


def test_limits_are_configurable_by_env(monkeypatch):
    monkeypatch.setenv("READ_URL_SAME_LIMIT", "1")
    monkeypatch.setenv("READ_URL_FAIL_BUDGET", "2")
    monkeypatch.setenv("READ_URL_NOT_FOUND_NUDGE", "1")
    g = steps.LoopGuard()
    assert (g.read_same, g.read_fails, g.nf_nudge) == (1, 2, 1)
    _ok(g, "https://x.example/a")
    assert g.refuse("read_url", {"url": "https://x.example/a"})
    _404(g, "https://x.example/b")
    assert g.take_nudge()
    monkeypatch.setenv("READ_URL_SAME_LIMIT", "oops")
    assert steps.LoopGuard().read_same == 3


def test_loop_step_carries_the_reason():
    import asyncio
    log = steps.StepLog()
    asyncio.run(log.loop("read_url", 10, "read_errors"))
    st = log.steps[-1]
    assert st["kind"] == "loop_detected" and st["reason"] == "read_errors"


def test_other_failures_do_not_nudge():
    g = steps.LoopGuard()
    for i in range(3):
        g.observe("read_url", {"url": f"https://x.example/{i}"}, "URL responded HTTP 500.", failed=True)
    assert g.take_nudge() == ""
