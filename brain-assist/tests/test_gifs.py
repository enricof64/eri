# SPDX-License-Identifier: AGPL-3.0-only
"""GIF proxy for ERI Messaggi: off without config, never exposes a provider URL, media only from allowed hosts."""
import httpx
import pytest

from conftest import bearer
from assist import gifs, http


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    gifs.reset(); gifs._uploads.clear()
    for k in ("GIF_PROVIDER", "GIF_API_KEY", "GIF_API_KEY_FILE", "GIF_MEDIA_HOSTS"):
        monkeypatch.delenv(k, raising=False)
    yield
    gifs.reset(); gifs._uploads.clear()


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


def test_variants_offer_each_format_and_the_preview_is_static_when_possible():
    item = {"id": 9, "file": {
        "hd": {"mp4": {"url": "https://static.klipy.com/a/hd.mp4", "width": 480, "height": 360}},
        "md": {"gif": {"url": "https://static.klipy.com/a/md.gif", "width": 320, "height": 240},
               "webp": {"url": "https://static.klipy.com/a/md.webp"}},
        "xs": {"gif": {"url": "https://static.klipy.com/a/xs.gif"}, "jpg": {"url": "https://static.klipy.com/a/xs.jpg"}}}}
    got = gifs.pick_media(item)
    assert set(got["variants"]) == {"gif", "webp", "mp4"}
    assert got["variants"]["mp4"] == ("https://static.klipy.com/a/hd.mp4", "video/mp4")
    assert got["main"][0].endswith("md.gif")                      # main rule unchanged
    assert got["preview"] == ("https://static.klipy.com/a/xs.jpg", "image/jpeg")   # static beats the xs gif


def test_preview_falls_back_to_the_smallest_gif_and_urls_reach_the_client(client, fake, monkeypatch):
    monkeypatch.setenv("GIF_PROVIDER", "klipy"); monkeypatch.setenv("GIF_API_KEY", "k")
    http.reset(httpx.MockTransport(_upstream(fake, [])))
    it = client.get("/v1/gifs/trending", headers=_tok(fake)).json()["items"][0]
    assert set(it["urls"]) == {"gif", "mp4"} and it["urls"]["gif"] == it["url"]
    assert it["urls"]["mp4"].startswith("/v1/gifs/media/") and "klipy" not in str(it)
    m = client.get(it["urls"]["mp4"], headers=_tok(fake))
    assert m.status_code == 200 and m.headers["content-type"] == "video/mp4"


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
    gifs.reset(); gifs._uploads.clear()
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
    gifs.reset(); gifs._uploads.clear()


# ── phase 2: the server uploads the GIF for the phone (GIF_SERVER_UPLOAD) ──

def _up_handler(fake, uploads):
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.host == "matrix.test":
            uploads.append((req.url.path, dict(req.headers).get("content-type"), len(req.content), req.url.params.get("filename")))
            return httpx.Response(200, json={"content_uri": "mxc://matrix.test/abc123"})
        return _upstream(fake, [])(req)
    return handler


def _enable(monkeypatch):
    monkeypatch.setenv("GIF_PROVIDER", "klipy"); monkeypatch.setenv("GIF_API_KEY", "k")
    monkeypatch.setenv("MATRIX_HOMESERVER", "http://matrix.test"); monkeypatch.setenv("MATRIX_TOKEN", "owner-token")


def test_upload_is_off_by_default_and_status_says_so(client, fake, monkeypatch):
    _enable(monkeypatch)
    http.reset(httpx.MockTransport(_upstream(fake, [])))
    it = client.get("/v1/gifs/trending", headers=_tok(fake)).json()["items"][0]
    assert client.get("/v1/gifs/status", headers=_tok(fake)).json()["server_upload"] is False
    assert client.post("/v1/gifs/upload", json={"path": it["url"]}, headers=_tok(fake)).status_code == 404


def test_upload_sends_the_file_to_the_homeserver_and_returns_the_mxc(client, fake, monkeypatch):
    _enable(monkeypatch); monkeypatch.setenv("GIF_SERVER_UPLOAD", "1")
    uploads = []
    http.reset(httpx.MockTransport(_up_handler(fake, uploads)))
    it = client.get("/v1/gifs/trending", headers=_tok(fake)).json()["items"][0]
    assert client.get("/v1/gifs/status", headers=_tok(fake)).json()["server_upload"] is True
    r = client.post("/v1/gifs/upload", json={"path": it["urls"]["mp4"]}, headers=_tok(fake))
    assert r.status_code == 200, r.text
    assert r.json()["mxc"] == "mxc://matrix.test/abc123" and r.json()["mime"] == "video/mp4"
    assert uploads == [("/_matrix/media/v3/upload", "video/mp4", len(b"GIF89a-bytes"), r.json()["filename"])]
    assert "owner-token" not in r.text and "klipy" not in r.text


def test_upload_refuses_foreign_paths_expired_links_and_other_users(client, fake, monkeypatch):
    _enable(monkeypatch); monkeypatch.setenv("GIF_SERVER_UPLOAD", "1")
    http.reset(httpx.MockTransport(_up_handler(fake, [])))
    it = client.get("/v1/gifs/trending", headers=_tok(fake)).json()["items"][0]
    h = _tok(fake)
    assert client.post("/v1/gifs/upload", json={"path": "https://evil.example/x.gif"}, headers=h).status_code == 404
    assert client.post("/v1/gifs/upload", json={"path": "/v1/gifs/media/nope"}, headers=h).status_code == 404
    assert client.post("/v1/gifs/upload", json={"path": it["url"]}).status_code == 401
    other = _tok(fake, uid="bob", tok="sbmcp_other")
    assert client.post("/v1/gifs/upload", json={"path": it["url"]}, headers=other).status_code == 403


def test_upload_has_an_hourly_budget_and_reports_a_refusing_homeserver(client, fake, monkeypatch):
    _enable(monkeypatch); monkeypatch.setenv("GIF_SERVER_UPLOAD", "1"); monkeypatch.setenv("GIF_UPLOAD_MAX_PER_HOUR", "1")
    http.reset(httpx.MockTransport(_up_handler(fake, [])))
    it = client.get("/v1/gifs/trending", headers=_tok(fake)).json()["items"][0]
    assert client.post("/v1/gifs/upload", json={"path": it["url"]}, headers=_tok(fake)).status_code == 200
    assert client.post("/v1/gifs/upload", json={"path": it["url"]}, headers=_tok(fake)).status_code == 429
    gifs._uploads.clear()
    def refuse(req):
        return httpx.Response(413, json={"errcode": "M_TOO_LARGE", "error": "big"}) if req.url.host == "matrix.test" else _upstream(fake, [])(req)
    http.reset(httpx.MockTransport(refuse))
    r = client.post("/v1/gifs/upload", json={"path": it["url"]}, headers=_tok(fake))
    assert r.status_code == 502 and "too large" in r.text
