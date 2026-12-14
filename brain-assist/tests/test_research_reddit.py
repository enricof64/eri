# SPDX-License-Identifier: MPL-2.0
"""Optional Reddit reader through the Arctic Shift archive (SPEC §930). HTTP is mocked."""
import asyncio

import httpx
import pytest

from assist import config, research, research_read, research_reddit
from assist.mcp_client import netguard

URL = "https://www.reddit.com/r/houseplants/comments/abc123/monstera_help/"
ARCHIVE = "http://archive.example"
PUBLIC_HOSTS = ("reddit.com", "redd.it", "archive.example")
LONG = "Monstera leaves turn yellow when the soil stays wet for too long. " * 8

POST = {"id": "abc123", "title": "Monstera help", "subreddit": "houseplants", "author": "alice",
        "created_utc": 1700000000, "retrieved_on": 1700003600, "score": 42, "num_comments": 3,
        "selftext": "My monstera has yellow leaves."}


def _c(cid, parent, body, author="bob", score=5, replies=None):
    d = {"id": cid, "parent_id": parent, "body": body, "author": author, "score": score}
    if replies is not None:
        d["replies"] = replies
    return d


TREE = [
    _c("c1", "t3_abc123", "Let it dry out between waterings.", "bob", 10, [
        _c("c2", "t1_c1", "Agreed, and check the drainage holes.", "carol", 4, [
            _c("c3", "t1_c2", "[deleted]", "[deleted]", 1, [
                _c("c4", "t1_c3", "Reply under a deleted comment.", "dave", 2)])])]),
    _c("c5", "t3_abc123", "[removed]", "[deleted]", 0),
    _c("c6", "t3_abc123", "Second top-level answer\nwith a second line.", "erin", 7),
    {"kind": "more", "data": {"children": ["x1", "x2"]}},
]


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("BG_STORE", str(tmp_path / "tasks.sqlite"))
    for k in ("FIRECRAWL_URL", "CRAWL4AI_URL", "WEB_READER", "RESEARCH_READER_URL"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.delenv("REDDIT_ARCHIVE", raising=False)
    monkeypatch.delenv("ARCTIC_SHIFT_URL", raising=False)
    monkeypatch.setattr(netguard, "RESOLVER", lambda host, port: (
        ["93.184.216.34"] if host.endswith(PUBLIC_HOSTS) else ["127.0.0.1"]))
    monkeypatch.setattr(research_reddit, "_sleep", _nosleep)


async def _nosleep(d):
    return None


@pytest.fixture
def env(monkeypatch):
    def _set(**kw):
        for k, v in kw.items():
            monkeypatch.setenv(k, v)
        config.reset()
    yield _set
    monkeypatch.undo()
    config.reset()


def _on(env, **kw):
    env(REDDIT_ARCHIVE="arctic_shift", ARCTIC_SHIFT_URL=ARCHIVE, **kw)


def _routes(fake, post=None, tree=None, calls=None):
    def p(req):
        if calls is not None:
            calls.append(req)
        return post(req) if callable(post) else httpx.Response(200, json={"data": [POST] if post is None else post})

    def t(req):
        if calls is not None:
            calls.append(req)
        return tree(req) if callable(tree) else httpx.Response(200, json={"data": TREE if tree is None else tree})
    fake.routes["GET archive.example/api/posts/ids"] = p
    fake.routes["GET archive.example/api/comments/tree"] = t


def _read(url=URL, limit=6000, terms=()):
    return asyncio.run(research_read.read_chain(url, limit, terms))


# ---- settings -------------------------------------------------------------

def test_off_by_default(env):
    env()
    s = config.settings()
    assert s.reddit_archive == "off" and not research_reddit.enabled()


@pytest.mark.parametrize("value,on", [("arctic_shift", True), ("ARCTIC_SHIFT", True), ("on", False),
                                      ("1", False), ("", False), ("bogus", False)])
def test_only_exact_value_enables(env, value, on):
    env(REDDIT_ARCHIVE=value)
    assert research_reddit.enabled() is on


def test_default_base_url_and_override(env):
    env(REDDIT_ARCHIVE="arctic_shift")
    assert research_reddit._base() == "https://arctic-shift.photon-reddit.com"
    env(REDDIT_ARCHIVE="arctic_shift", ARCTIC_SHIFT_URL="http://mirror.example/")
    assert research_reddit._base() == "http://mirror.example"


# ---- URL parsing ----------------------------------------------------------

@pytest.mark.parametrize("url,pid", [
    ("https://www.reddit.com/r/x/comments/AbC123/title/", "abc123"),
    ("https://reddit.com/r/x/comments/abc123", "abc123"),
    ("https://old.reddit.com/r/x/comments/abc123/t/def456/", "abc123"),
    ("https://np.reddit.com/r/x/comments/abc123/t/?context=3", "abc123"),
    ("https://new.reddit.com/r/x/comments/abc123/t/", "abc123"),
    ("https://m.reddit.com/comments/abc123/t/", "abc123"),
    ("https://redd.it/abc123", "abc123"),
    ("http://REDDIT.com/r/x/comments/abc123/t/", "abc123"),
    ("https://www.reddit.com/r/x/", ""),
    ("https://www.reddit.com/r/x/s/AbCdEf", ""),
    ("https://www.reddit.com/user/bob/", ""),
    ("https://notreddit.com/r/x/comments/abc123/t/", ""),
    ("https://reddit.com.evil.example/r/x/comments/abc123/", ""),
    ("https://evil.example/?u=https://reddit.com/comments/abc123", ""),
    ("https://redd.it/a/b", ""),
    ("ftp://reddit.com/comments/abc123", ""),
    ("not a url", ""),
])
def test_post_id(url, pid):
    assert research_reddit.post_id(url) == pid


# ---- rendering ------------------------------------------------------------

def test_render_thread():
    text = research_reddit.render(POST, TREE)
    assert text.startswith("> UNOFFICIAL ARCHIVE SNAPSHOT")
    assert "Captured 2023-11-14" in text and "stale" in text
    assert "# Monstera help" in text and "r/houseplants · u/alice · 2023-11-14 · score 42" in text
    assert "My monstera has yellow leaves." in text
    lines = text.splitlines()
    c1 = next(l for l in lines if "Let it dry out" in l)
    c2 = next(l for l in lines if "drainage holes" in l)
    c4 = next(l for l in lines if "under a deleted" in l)
    assert c1.startswith("- u/bob (score 10)")
    assert c2.startswith("  - u/carol (score 4)")
    assert c4.startswith("      - u/dave")          # the deleted parent is skipped, depth kept
    assert "[removed]" not in text and "[deleted]" not in text.split("## Comments")[1]
    assert text.index("Let it dry") < text.index("drainage") < text.index("Second top-level")
    assert "with a second line." in next(l for l in lines if "Second top-level" in l)   # one line per comment


def test_render_flat_comments_rebuilt_from_parent_id():
    flat = [_c("a", "t3_abc123", "top one"), _c("b", "t1_a", "child of a"), _c("c", "t1_b", "grandchild"),
            _c("d", "t3_abc123", "top two")]
    lines = research_reddit.render(POST, flat).splitlines()
    got = [l for l in lines if l.lstrip().startswith("- u/")]
    assert [l.split(": ", 1)[1] for l in got] == ["top one", "child of a", "grandchild", "top two"]
    assert [len(l) - len(l.lstrip()) for l in got] == [0, 2, 4, 0]


def test_render_reddit_style_wrapped_replies():
    wrapped = [{"kind": "t1", "data": _c("a", "t3_x", "outer", replies={
        "kind": "Listing", "data": {"children": [{"kind": "t1", "data": _c("b", "t1_a", "inner")}]}})}]
    lines = research_reddit.render(POST, wrapped).splitlines()
    assert any(l == "- u/bob (score 5): outer" for l in lines)
    assert any(l == "  - u/bob (score 5): inner" for l in lines)


# ---- reader through the chain ---------------------------------------------

def test_disabled_calls_nothing(fake, env):
    env()
    calls = []
    _routes(fake, calls=calls)
    fake.routes["GET old.reddit.com/r/houseplants/comments/abc123/monstera_help/"] = lambda r: httpx.Response(403)
    text, why, reader = _read()
    assert reader == "" and "reddit_archive" not in why
    assert calls == [] and not any("archive.example" in str(c.url) for c in fake.calls)


def test_enabled_reads_post_and_comments(fake, env):
    _on(env)
    calls = []
    _routes(fake, calls=calls)
    text, why, reader = _read()
    assert (why, reader) == ("", "reddit_archive")
    assert "UNOFFICIAL ARCHIVE SNAPSHOT" in text and "Let it dry out" in text
    p, t = calls
    assert p.url.params["ids"] == "abc123" and "title" in p.url.params["fields"]
    assert t.url.params["link_id"] == "t3_abc123" and t.url.params["limit"] == "500"
    assert "Mozilla" not in p.headers["user-agent"] and "eri" in p.headers["user-agent"].lower()


def test_default_url_used_when_not_overridden(fake, env, monkeypatch):
    env(REDDIT_ARCHIVE="arctic_shift")
    seen = []
    fake.routes["GET arctic-shift.photon-reddit.com/api/posts/ids"] = (
        lambda r: (seen.append(r), httpx.Response(200, json={"data": [POST]}))[1])
    fake.routes["GET arctic-shift.photon-reddit.com/api/comments/tree"] = lambda r: httpx.Response(200, json={"data": TREE})
    monkeypatch.setattr(netguard, "RESOLVER", lambda host, port: ["93.184.216.34"])
    assert _read()[2] == "reddit_archive" and seen


def test_non_thread_reddit_url_does_not_call_archive(fake, env):
    _on(env)
    calls = []
    _routes(fake, calls=calls)
    _read("https://www.reddit.com/r/houseplants/")
    assert calls == []


def test_non_reddit_url_does_not_call_archive(fake, env):
    _on(env)
    calls = []
    _routes(fake, calls=calls)
    fake.routes["GET one.example/a"] = lambda r: httpx.Response(403)
    _read("https://one.example/a")
    assert calls == []


def test_limit_and_terms(fake, env):
    _on(env)
    many = [_c(f"k{i}", "t3_abc123", f"filler comment number {i} " * 6) for i in range(60)]
    many.append(_c("hit", "t3_abc123", "The needle about drainage holes is here."))
    _routes(fake, tree=many)
    text, _, reader = _read(limit=1200, terms=("drainage",))
    assert reader == "reddit_archive" and 0 < len(text) <= 1200
    assert "UNOFFICIAL ARCHIVE SNAPSHOT" in text and "needle about drainage" in text


@pytest.mark.parametrize("status", [400, 403, 404, 500, 503])
def test_post_error_falls_through_to_next_reader(fake, env, status):
    _on(env, FIRECRAWL_URL="http://fc")
    _routes(fake, post=lambda r: httpx.Response(status))
    fake.routes["GET old.reddit.com/r/houseplants/comments/abc123/monstera_help/"] = lambda r: httpx.Response(403)
    fake.routes["POST fc/v1/scrape"] = lambda r: httpx.Response(200, json={"data": {"markdown": LONG}})
    text, why, reader = _read()
    assert reader == "firecrawl" and text


def test_failure_reason_is_reported(fake, env):
    _on(env)
    _routes(fake, post=lambda r: httpx.Response(404))
    text, why, reader = _read()
    assert text == "" and "reddit_archive_404" in why


def test_post_timeout_falls_through(fake, env):
    _on(env, FIRECRAWL_URL="http://fc")

    def boom(r):
        raise httpx.TimeoutException("t")
    _routes(fake, post=boom)
    fake.routes["POST fc/v1/scrape"] = lambda r: httpx.Response(200, json={"data": {"markdown": LONG}})
    assert _read()[2] == "firecrawl"


def test_transient_error_retried_once(fake, env):
    _on(env)
    it = iter([httpx.Response(503), httpx.Response(200, json={"data": [POST]})])
    _routes(fake, post=lambda r: next(it))
    assert _read()[2] == "reddit_archive"


def test_archive_timeout_422_is_retried(fake, env):
    _on(env)
    it = iter([httpx.Response(422, json={"data": None, "error": "Timeout. Maybe slow down a bit"}),
               httpx.Response(200, json={"data": [POST]})])
    _routes(fake, post=lambda r: next(it))
    assert _read()[2] == "reddit_archive"


def test_rate_limited_long_wait_gives_up(fake, env):
    _on(env)
    n = []
    _routes(fake, post=lambda r: (n.append(1), httpx.Response(429, headers={"x-ratelimit-reset": "300"}))[1])
    text, why, _ = _read()
    assert text == "" and "reddit_archive_429" in why and len(n) == 1


def test_comments_failure_still_returns_the_post(fake, env):
    _on(env)
    _routes(fake, tree=lambda r: httpx.Response(500))
    text, why, reader = _read()
    assert reader == "reddit_archive" and "My monstera has yellow leaves." in text and "## Comments" not in text
    assert "Comments could not be retrieved" in text      # the reader must say so, not stay silent


def test_post_not_found_falls_through(fake, env):
    _on(env)
    _routes(fake, post=[])
    text, why, _ = _read()
    assert text == "" and "reddit_archive_not_found" in why


def test_removed_post_without_comments_is_empty(fake, env):
    _on(env)
    _routes(fake, post=[{**POST, "selftext": "[removed]"}], tree=[])
    text, why, _ = _read()
    assert text == "" and "reddit_archive_empty" in why


def test_bad_json_falls_through(fake, env):
    _on(env)
    _routes(fake, post=lambda r: httpx.Response(200, content=b"<html>nope</html>"))
    text, why, _ = _read()
    assert text == "" and "reddit_archive_" in why


# ---- order and SSRF -------------------------------------------------------

def test_archive_runs_before_direct_and_browser_readers(fake, env):
    _on(env, FIRECRAWL_URL="http://fc", CRAWL4AI_URL="http://c4")
    _routes(fake)
    fake.routes["GET old.reddit.com/r/houseplants/comments/abc123/monstera_help/"] = lambda r: pytest.fail("direct")
    fake.routes["POST fc/v1/scrape"] = lambda r: pytest.fail("firecrawl")
    fake.routes["POST c4/md"] = lambda r: pytest.fail("crawl4ai")
    assert _read()[2] == "reddit_archive"


def test_ssrf_guard_runs_first(fake, env, monkeypatch):
    _on(env)
    monkeypatch.setattr(netguard, "RESOLVER", lambda host, port: ["127.0.0.1"])   # reddit.com "resolves" to loopback
    calls = []
    _routes(fake, calls=calls)
    assert asyncio.run(research._read({"url": URL})) is None
    assert calls == []


def test_research_read_reports_reader_name(fake, env):
    _on(env)
    _routes(fake)
    item = asyncio.run(research._read({"url": URL, "title": "t"}))
    assert item["read"] and item["reader"] == "reddit_archive"
