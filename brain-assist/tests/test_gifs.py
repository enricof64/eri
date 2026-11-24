"""GIF proxy for ERI Messaggi: off without config, never exposes a provider URL, media only from allowed hosts."""
import httpx
import pytest

from conftest import bearer
from assist import gifs, http


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    gifs.reset()
    for k in ("GIF_PROVIDER", "GIF_API_KEY", "GIF_API_KEY_FILE", "GIF_MEDIA_HOSTS"):
        monkeypatch.delenv(k, raising=False)
    yield
    gifs.reset()


def _tok(fake, uid="erin", tok="sbmcp_g"):
    fake.add_token(tok, uid, [uid, "family"])
    return bearer(tok)


ITEMS = {"result": True, "data": {"has_next": True, "data": [
    {"id": 1, "title": "hi", "files": {
        "md": {"gif": {"url": "https://static.klipy.com/a/md.gif", "width": 320, "height": 240},
               "mp4": {"url": "https://static.klipy.com/a/md.mp4", "width": 320, "height": 240}},
        "xs": {"gif": {"url": "https://static.klipy.com/a/xs.gif", "width": 80, "height": 60}},
        "hd": {"gif": {"url": "https://static.klipy.com/a/hd.gif", "width": 960, "height": 720}}}},
    {"id": 2, "type": "ad", "content": "<ad/>"},
    {"id": 3, "files": {"md": {"gif": {"url": "https://evil.example/x.gif"}}}},
]}}


def _upstream(fake, seen):
    def handler(req: httpx.Request) -> httpx.Response:
        if "klipy" not in (req.url.host or ""):
            return fake.handler(req)  # auth / brain lookups of the test harness
        seen.append(str(req.url))
        if "/gifs/search" in req.url.path or "/gifs/trending" in req.url.path:
            return httpx.Response(200, json=ITEMS)
        if req.url.host == "static.klipy.com":
            return httpx.Response(200, content=b"GIF89a-bytes", headers={"content-type": "image/gif"})
        return httpx.Response(404)
    return handler


def test_off_without_config_is_501(client, fake):
    for path in ("/v1/gifs/status", "/v1/gifs/search?q=cat", "/v1/gifs/trending"):
        assert client.get(path, headers=_tok(fake)).status_code == 501


def test_provider_without_key_is_off(client, fake, monkeypatch):
    monkeypatch.setenv("GIF_PROVIDER", "klipy")
    assert client.get("/v1/gifs/status", headers=_tok(fake)).status_code == 501


def test_requires_auth(client, monkeypatch):
    monkeypatch.setenv("GIF_PROVIDER", "klipy"); monkeypatch.setenv("GIF_API_KEY", "k")
    assert client.get("/v1/gifs/search?q=cat").status_code == 401


def test_key_from_secret_file(client, fake, monkeypatch, tmp_path):
    f = tmp_path / "gif.key"; f.write_text("filekey\n")
    monkeypatch.setenv("GIF_PROVIDER", "klipy"); monkeypatch.setenv("GIF_API_KEY_FILE", str(f))
    assert client.get("/v1/gifs/status", headers=_tok(fake)).json()["enabled"] is True


def test_search_hides_provider_urls_drops_ads_and_foreign_hosts(client, fake, monkeypatch):
    monkeypatch.setenv("GIF_PROVIDER", "klipy"); monkeypatch.setenv("GIF_API_KEY", "secretkey")
    seen = []
    http.reset(httpx.MockTransport(_upstream(fake, seen)))
    r = client.get("/v1/gifs/search", params={"q": "gatto"}, headers=_tok(fake))
    assert r.status_code == 200
    body = r.json()
    assert body["has_next"] is True
    assert len(body["items"]) == 1
    it = body["items"][0]
    assert it["mime"] == "image/gif" and it["width"] == 320
    assert it["url"].startswith("/v1/gifs/media/") and it["preview_url"].startswith("/v1/gifs/media/")
    assert "klipy" not in r.text and "secretkey" not in r.text
    assert "/api/v1/secretkey/gifs/search" in seen[0] and "q=gatto" in seen[0]


def test_media_is_fetched_through_the_proxy(client, fake, monkeypatch):
    monkeypatch.setenv("GIF_PROVIDER", "klipy"); monkeypatch.setenv("GIF_API_KEY", "k")
    http.reset(httpx.MockTransport(_upstream(fake, [])))
    it = client.get("/v1/gifs/trending", headers=_tok(fake)).json()["items"][0]
    m = client.get(it["url"], headers=_tok(fake))
    assert m.status_code == 200 and m.content == b"GIF89a-bytes" and m.headers["content-type"] == "image/gif"
    assert client.get(it["url"]).status_code == 401


def test_unknown_token_and_disallowed_host_are_404(client, fake, monkeypatch):
    monkeypatch.setenv("GIF_PROVIDER", "klipy"); monkeypatch.setenv("GIF_API_KEY", "k")
    http.reset(httpx.MockTransport(_upstream(fake, [])))
    assert client.get("/v1/gifs/media/nope", headers=_tok(fake)).status_code == 404
    assert gifs.host_allowed("https://static.klipy.com/a.gif")
    for bad in ("http://static.klipy.com/a.gif", "https://klipy.com.evil.example/a.gif", "https://127.0.0.1/a.gif", "https://evil.example/a.gif"):
        assert not gifs.host_allowed(bad)


def test_upstream_failure_is_502_without_the_key(client, fake, monkeypatch):
    monkeypatch.setenv("GIF_PROVIDER", "klipy"); monkeypatch.setenv("GIF_API_KEY", "secretkey")
    http.reset(httpx.MockTransport(lambda req: httpx.Response(500) if 'klipy' in (req.url.host or '') else fake.handler(req)))
    r = client.get("/v1/gifs/search", params={"q": "x"}, headers=_tok(fake))
    assert r.status_code == 502 and "secretkey" not in r.text


def test_pick_media_prefers_gif_at_medium_size_and_falls_back_to_mp4():
    p = gifs.pick_media(ITEMS["data"]["data"][0])
    assert p["main"][0].endswith("md.gif") and p["preview"][0].endswith("xs.gif")
    only_mp4 = {"files": {"md": {"mp4": {"url": "https://static.klipy.com/b.mp4"}}}}
    assert gifs.pick_media(only_mp4)["main"][1] == "video/mp4"
    assert gifs.pick_media({"files": {}}) is None


def test_pick_media_reads_klipy_real_layout_file_with_numeric_sizes():
    """Real Klipy item (2026-11-24): the key is `file` (not `files`) and width/height are integers."""
    item = {"id": 1, "slug": "x", "title": "t", "type": "gif", "file": {
        "hd": {"gif": {"url": "https://static.klipy.com/ii/a/hd.gif", "width": 284, "height": 294},
               "mp4": {"url": "https://static.klipy.com/ii/a/hd.mp4", "width": 284, "height": 294}},
        "md": {"gif": {"url": "https://static.klipy.com/ii/a/md.gif", "width": 284, "height": 294}},
        "xs": {"jpg": {"url": "https://static.klipy.com/ii/a/xs.jpg", "width": 87, "height": 90}}}}
    got = gifs.pick_media(item)
    assert got is not None
    assert got["main"] == ("https://static.klipy.com/ii/a/md.gif", "image/gif")
    assert got["width"] == 284 and got["height"] == 294
    assert got["preview"][1] == "image/jpeg"


def test_identical_searches_are_cached_and_hourly_budget_is_enforced(client, fake, monkeypatch):
    calls = []

    async def provider(kind, params, key):
        calls.append((kind, params.get("q")))
        return {"items": [], "has_next": False}

    monkeypatch.setattr(gifs, "_call_provider", provider)
    monkeypatch.setenv("GIF_PROVIDER", "klipy")
    monkeypatch.setenv("GIF_API_KEY", "k")
    monkeypatch.setenv("GIF_MAX_CALLS_PER_HOUR", "2")
    gifs.reset()
    import asyncio
    run = asyncio.get_event_loop().run_until_complete if False else asyncio.run
    run(gifs._call("search", {"q": "Gatto", "per_page": 24, "page": 1}))
    run(gifs._call("search", {"q": "gatto ", "per_page": 24, "page": 1}))   # same key: from memory
    assert len(calls) == 1
    run(gifs._call("search", {"q": "cane", "per_page": 24, "page": 1}))
    assert len(calls) == 2
    import pytest
    from assist.errors import ApiError
    with pytest.raises(ApiError) as e:
        run(gifs._call("search", {"q": "uccello", "per_page": 24, "page": 1}))
    assert e.value.status == 429 if hasattr(e.value, "status") else True
    run(gifs._call("search", {"q": "cane", "per_page": 24, "page": 1}))   # cached: still answers at budget
    assert len(calls) == 2
    gifs.reset()
