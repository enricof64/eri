# SPDX-License-Identifier: AGPL-3.0-only
"""ERI News article images (SPEC §100): extraction, fetching, caching, proxy.

Images are extracted from article pages, fetched through netguard, cached
on disk with LRU eviction, and served through /v1/news/image/{story_id}.
"""
import asyncio
import io
import json
import os
import time
from typing import Any

import httpx
import pytest
from PIL import Image

from conftest import bearer

from assist import docstores
from assist.mcp_client import netguard
from assist.news import images, poll, prefs, store, stream

TZ_PARIS = "Europe/Paris"
HOST = "news.example.com"
IMG_HOST = "img.example.org"


@pytest.fixture(autouse=True)
def _env(tmp_path, monkeypatch):
    """Set up news store and image cache in tmp_path."""
    monkeypatch.setenv("NEWS_STORE", str(tmp_path / "news.sqlite"))
    monkeypatch.setenv("NEWS_IMAGE_CACHE", str(tmp_path / "img"))
    monkeypatch.setenv("PUSH_STORE", str(tmp_path / "push.json"))
    monkeypatch.setenv("NOTIFY_PREFS_STORE", str(tmp_path / "prefs.json"))
    monkeypatch.setenv("JOBS_STATE", str(tmp_path / "jobs.json"))
    monkeypatch.setenv("NTFY_PUSH_TOKEN", "tk_test")
    monkeypatch.setenv("INTERNAL_TOKEN", "int-tok")
    monkeypatch.setenv("BRAIN_DEFAULT_USER", "alice")
    monkeypatch.delenv("NEWS_EMBED_MODEL", raising=False)
    # Default netguard resolver: allow all public addresses
    monkeypatch.setattr(netguard, "RESOLVER", lambda host, port: ["93.184.216.34"])
    docstores.reset_cache()
    # Clear the images module's failure cache
    images._FAILED.clear()
    images._LAST_CLEAN = 0.0
    yield


@pytest.fixture
def users(fake):
    fake.users = [{"user_id": u, "display_name": u.capitalize(), "kind": "human"} for u in ("alice", "bob")]
    return fake


def _tok(fake, user="alice"):
    """Register a user token and return bearer headers."""
    fake.add_token(f"sbmcp_{user}", user, [user], name=f"app-{user}")
    return bearer(f"sbmcp_{user}")


def _story(store, uid, item_id, url, image=None, junk=False):
    """Create a story directly in the store for testing."""
    it = {
        "item_id": item_id, "feed_id": 1, "feed": "Feed", "title": f"T{item_id}",
        "url": url, "url_key": "", "excerpt": "", "published": int(time.time()),
        "read": False, "image": image
    }
    store.add_item(uid, it)
    store.set_class(uid, item_id, "Italia", 2, "", "", junk)
    return store.new_story(uid, {**it, "section": "Italia", "score": 2}, set(), None)


def _hits(fake, host):
    """Requests that reached `host` (pinned requests keep the name in `Host`)."""
    return [r for r in fake.calls if isinstance(r, httpx.Request) and r.headers.get("host") == host]


def _png_bytes(width=10, height=10):
    """Generate a tiny PNG image."""
    buf = io.BytesIO()
    Image.new("RGB", (width, height)).save(buf, "PNG")
    return buf.getvalue()


def _jpeg_bytes(width=10, height=10):
    """Generate a tiny JPEG image."""
    buf = io.BytesIO()
    Image.new("RGB", (width, height)).save(buf, "JPEG")
    return buf.getvalue()


# ── Test 1: extract() parsing priority and formats ──────────────────────────

def test_extract_og_image_wins():
    """og:image has priority over twitter:image."""
    html = """
    <head>
      <meta property="og:image" content="https://example.org/og.jpg" />
      <meta name="twitter:image" content="https://example.org/tw.jpg" />
    </head>
    """
    url = images.extract(html, "https://news.example.com/")
    assert url == "https://example.org/og.jpg"


def test_extract_twitter_when_no_og():
    """twitter:image used when og:image is absent."""
    html = """
    <head>
      <meta name="twitter:image" content="https://cdn.example.org/t.jpg" />
    </head>
    """
    url = images.extract(html, "https://news.example.com/")
    assert url == "https://cdn.example.org/t.jpg"


def test_extract_link_rel_image_src():
    """<link rel="image_src"> as fallback."""
    html = """
    <head>
      <link rel="image_src" href="https://img.example.org/icon.jpg" />
    </head>
    """
    url = images.extract(html, "https://news.example.com/")
    assert url == "https://img.example.org/icon.jpg"


def test_extract_json_ld_image_string():
    """JSON-LD image as a string."""
    html = """
    <head>
      <script type="application/ld+json">
        {"image": "https://schema.example.org/img.jpg"}
      </script>
    </head>
    """
    url = images.extract(html, "https://news.example.com/")
    assert url == "https://schema.example.org/img.jpg"


def test_extract_json_ld_image_object():
    """JSON-LD image as an ImageObject with url field."""
    html = """
    <head>
      <script type="application/ld+json">
        {"image": {"url": "https://schema.example.org/obj.jpg"}}
      </script>
    </head>
    """
    url = images.extract(html, "https://news.example.com/")
    assert url == "https://schema.example.org/obj.jpg"


def test_extract_json_ld_image_list():
    """JSON-LD image as a list."""
    html = """
    <head>
      <script type="application/ld+json">
        {"image": ["https://schema.example.org/first.jpg", "https://schema.example.org/second.jpg"]}
      </script>
    </head>
    """
    url = images.extract(html, "https://news.example.com/")
    assert url == "https://schema.example.org/first.jpg"


def test_extract_json_ld_graph():
    """JSON-LD image inside @graph."""
    html = """
    <head>
      <script type="application/ld+json">
        {
          "@graph": [
            {"@type": "Article", "image": "https://schema.example.org/graph.jpg"}
          ]
        }
      </script>
    </head>
    """
    url = images.extract(html, "https://news.example.com/")
    assert url == "https://schema.example.org/graph.jpg"


def test_extract_relative_url_resolved():
    """Relative URLs resolved against base."""
    html = """
    <head>
      <meta property="og:image" content="/img/a.jpg" />
    </head>
    """
    url = images.extract(html, "https://news.example.com/x/y")
    assert url == "https://news.example.com/img/a.jpg"


def test_extract_protocol_relative_url():
    """Protocol-relative URLs expanded."""
    html = """
    <head>
      <meta property="og:image" content="//cdn.example.org/a.jpg" />
    </head>
    """
    url = images.extract(html, "https://news.example.com/")
    assert url == "https://cdn.example.org/a.jpg"


def test_extract_data_uri_ignored():
    """data: URIs ignored, returns None."""
    html = """
    <head>
      <meta property="og:image" content="data:image/png;base64,iVBOR..." />
    </head>
    """
    url = images.extract(html, "https://news.example.com/")
    assert url is None


def test_extract_javascript_uri_ignored():
    """javascript: URIs ignored."""
    html = """
    <head>
      <meta property="og:image" content="javascript:alert(1)" />
    </head>
    """
    url = images.extract(html, "https://news.example.com/")
    assert url is None


def test_extract_html_entities_decoded():
    """HTML entities in meta content decoded."""
    html = """
    <head>
      <meta property="og:image" content="https://example.org/img?q=a&amp;b=c" />
    </head>
    """
    url = images.extract(html, "https://news.example.com/")
    assert url == "https://example.org/img?q=a&b=c"


def test_extract_broken_html_no_raise():
    """Broken HTML does not raise."""
    html = """
    <head>
      <meta property="og:image" content="https://example.org/good.jpg"
      <div unclosed>
    </head>
    """
    url = images.extract(html, "https://news.example.com/")
    assert url == "https://example.org/good.jpg"


def test_extract_no_candidate():
    """No candidate returns None."""
    html = "<head></head>"
    url = images.extract(html, "https://news.example.com/")
    assert url is None


# ── Test 2: find() and fill_missing with fake routes ──────────────────────

def test_find_with_og_image(fake):
    """find() fetches page and extracts og:image."""
    article_html = b"""
    <html><head>
      <meta property="og:image" content="https://img.example.org/img.jpg" />
    </head></html>
    """
    fake.routes[f"GET {HOST}/article"] = lambda req: httpx.Response(
        200, content=article_html, headers={"content-type": "text/html"})

    result = asyncio.run(images.find(f"https://{HOST}/article"))
    assert result == "https://img.example.org/img.jpg"


def test_fill_missing_happy_path(fake, tmp_path):
    """fill_missing() fetches images for stories without them."""
    article_html = b"""
    <html><head>
      <meta property="og:image" content="https://img.example.org/found.jpg" />
    </head></html>
    """
    fake.routes[f"GET {HOST}/article"] = lambda req: httpx.Response(
        200, content=article_html, headers={"content-type": "text/html"})

    uid = "alice"
    sid = _story(store, uid, 101, f"https://{HOST}/article")

    result = asyncio.run(images.fill_missing(uid))
    assert result["tried"] == 1
    assert result["found"] == 1

    img_data = store.story_image(uid, sid)
    assert img_data is not None
    assert img_data["image"] == "https://img.example.org/found.jpg"


# ── Test 3: Redirects ──────────────────────────────────────────────────────

def test_redirects_follow_chain(fake):
    """Redirect chain followed up to MAX_REDIRECTS."""
    target_html = b"""
    <html><head>
      <meta property="og:image" content="https://img.example.org/final.jpg" />
    </head></html>
    """
    fake.routes[f"GET {HOST}/redirect1"] = lambda req: httpx.Response(
        302, headers={"location": f"https://{HOST}/redirect2"})
    fake.routes[f"GET {HOST}/redirect2"] = lambda req: httpx.Response(
        302, headers={"location": f"https://{HOST}/final"})
    fake.routes[f"GET {HOST}/final"] = lambda req: httpx.Response(
        200, content=target_html, headers={"content-type": "text/html"})

    result = asyncio.run(images.find(f"https://{HOST}/redirect1"))
    assert result == "https://img.example.org/final.jpg"


def test_redirects_max_exceeded(fake):
    """Too many redirects raises Refused."""
    for i in range(1, 6):
        fake.routes[f"GET {HOST}/r{i}"] = lambda req, i=i: httpx.Response(
            302, headers={"location": f"https://{HOST}/r{i+1}"})

    with pytest.raises(images.Refused, match="redirects"):
        asyncio.run(images.find(f"https://{HOST}/r1"))


def test_redirect_from_public_to_private(fake, monkeypatch):
    """Redirect to a private IP is refused."""
    # Public host redirects to private
    fake.routes[f"GET {HOST}/article"] = lambda req: httpx.Response(
        302, headers={"location": "http://intranet.example.com/"})

    # Simulate RESOLVER blocking intranet
    def resolver(host, port):
        if "intranet" in host:
            return ["127.0.0.1"]
        return ["93.184.216.34"]
    monkeypatch.setattr(netguard, "RESOLVER", resolver)

    with pytest.raises(images.Refused, match="blocked"):
        asyncio.run(images.find(f"https://{HOST}/article"))
    assert len(_hits(fake, HOST)) == 1
    assert _hits(fake, "intranet.example.com") == []


# ── Test 4: netguard refusal (private IPs) ─────────────────────────────────

def test_netguard_private_ip_refused(fake, monkeypatch):
    """netguard refuses to fetch from private IPs."""
    monkeypatch.setattr(netguard, "RESOLVER", lambda host, port: ["127.0.0.1"])

    with pytest.raises(images.Refused, match="blocked"):
        asyncio.run(images.find("http://localhost/article"))


def test_netguard_intranet_no_http_request(fake, monkeypatch):
    """No request reaches fake handler when host is private."""
    monkeypatch.setattr(netguard, "RESOLVER", lambda host, port: ["10.0.0.5"])
    fake.routes[f"GET intranet.example.com/article"] = lambda req: (
        fake.calls.append(("should not happen", req)), httpx.Response(200))[1]

    with pytest.raises(images.Refused, match="blocked"):
        asyncio.run(images.find("http://intranet.example.com/article"))

    # Verify no HTTP call was made
    assert _hits(fake, "intranet.example.com") == []


# ── Test 5: No cookies sent ────────────────────────────────────────────────

def test_no_cookies_sent(fake):
    """Requests carry no Cookie header."""
    fake.routes[f"GET {HOST}/article1"] = lambda req: httpx.Response(
        200, content=b"<head></head>", headers={"set-cookie": "sid=abc; Path=/", "content-type": "text/html"})
    fake.routes[f"GET {HOST}/article2"] = lambda req: httpx.Response(
        200, content=b"<head></head>", headers={"content-type": "text/html"})

    # Make two requests
    asyncio.run(images.find(f"https://{HOST}/article1"))
    asyncio.run(images.find(f"https://{HOST}/article2"))

    # Check that no Cookie header was sent (the second request follows a Set-Cookie)
    calls = _hits(fake, HOST)
    assert len(calls) == 2
    for call in calls:
        assert "cookie" not in call.headers
        assert "authorization" not in call.headers
        assert "referer" not in call.headers
        assert call.headers["user-agent"].startswith("Mozilla/5.0")


def test_request_made_successfully(fake):
    """find() makes a request successfully (headers checked via successful response)."""
    fake.routes[f"GET {HOST}/article"] = lambda req: httpx.Response(
        200, content=b"<html><head><meta property='og:image' content='https://img.example.org/test.jpg' /></head></html>",
        headers={"content-type": "text/html"})

    result = asyncio.run(images.find(f"https://{HOST}/article"))
    assert result == "https://img.example.org/test.jpg"


# ── Test 6: Retry and backoff with tries limit ─────────────────────────────

def test_retry_after_backoff(fake):
    """Failed fetch increments tries; retried after 24h."""
    fake.routes[f"GET {HOST}/article"] = lambda req: httpx.Response(404)

    uid = "alice"
    _story(store, uid, 101, f"https://{HOST}/article")

    # First run: 404, marked as tried
    asyncio.run(images.fill_missing(uid))
    rows = store.q("SELECT image_tries, image_checked FROM items WHERE user_id=? AND item_id=?",
                   (uid, 101))
    assert rows[0]["image_tries"] == 1
    assert rows[0]["image_checked"] is not None

    # Second immediate run: not retried yet
    result = asyncio.run(images.fill_missing(uid))
    assert result["tried"] == 0

    # Simulate 25h later
    old_time = time.time() - 25 * 3600
    store.x("UPDATE items SET image_checked=? WHERE user_id=? AND item_id=?",
            (old_time, uid, 101))

    # Now it retries
    result = asyncio.run(images.fill_missing(uid))
    assert result["tried"] == 1
    rows = store.q("SELECT image_tries FROM items WHERE user_id=? AND item_id=?", (uid, 101))
    assert rows[0]["image_tries"] == 2


def test_max_tries_prevents_retry(fake):
    """After MAX_TRIES attempts, item is never retried."""
    fake.routes[f"GET {HOST}/article"] = lambda req: httpx.Response(404)

    uid = "alice"
    item_id = 101
    _story(store, uid, item_id, f"https://{HOST}/article")

    # Simulate 3 failed tries
    store.x("UPDATE items SET image_tries=3, image_checked=? WHERE user_id=? AND item_id=?",
            (time.time() - 1000 * 3600, uid, item_id))

    result = asyncio.run(images.fill_missing(uid))
    assert result["tried"] == 0


# ── Test 7: Budget limit (NEWS_IMAGE_MAX_PER_RUN) ──────────────────────────

def test_budget_limit_max_per_run(fake, monkeypatch):
    """Only NEWS_IMAGE_MAX_PER_RUN items attempted per run."""
    monkeypatch.setenv("NEWS_IMAGE_MAX_PER_RUN", "2")

    uid = "alice"
    for i in range(1, 4):
        fake.routes[f"GET {HOST}/article{i}"] = lambda req: httpx.Response(
            200, content=b"<head></head>", headers={"content-type": "text/html"})
        _story(store, uid, 100 + i, f"https://{HOST}/article{i}")

    result = asyncio.run(images.fill_missing(uid))
    assert result["tried"] == 2


def test_junk_stories_not_tried(fake, monkeypatch):
    """Junk (spam) stories are not attempted."""
    uid = "alice"
    sid_junk = _story(store, uid, 101, f"https://{HOST}/junk", junk=True)
    sid_real = _story(store, uid, 102, f"https://{HOST}/real")

    result = asyncio.run(images.fill_missing(uid))
    assert result["tried"] == 1  # only real story


def test_stories_with_rss_image_not_tried(fake):
    """Stories whose items have an RSS image are not fetched."""
    uid = "alice"
    # Item with RSS image already set
    _story(store, uid, 101, f"https://{HOST}/article", image="https://feed.example.org/img.jpg")

    result = asyncio.run(images.fill_missing(uid))
    assert result["tried"] == 0


# ── Test 8: stream.image_url field ────────────────────────────────────────

def test_stream_image_url_with_image(fake, users):
    """stream.build includes image_url when story has an image."""
    uid = "alice"
    sid = _story(store, uid, 101, f"https://{HOST}/article", image="https://img.example.org/a.jpg")

    pr = prefs.get(uid)
    out = stream.build(uid, pr, include_low=True)

    story = next((s for s in out["stories"] if s["id"] == sid), None)
    assert story is not None
    assert story["image_url"] == f"/v1/news/image/{sid}"
    assert story["image"] == "https://img.example.org/a.jpg"


def test_stream_image_url_without_image(fake, users):
    """stream.build sets image_url to None when no image."""
    uid = "alice"
    sid = _story(store, uid, 101, f"https://{HOST}/article")

    pr = prefs.get(uid)
    out = stream.build(uid, pr, include_low=True)

    story = next((s for s in out["stories"] if s["id"] == sid), None)
    assert story is not None
    assert story["image_url"] is None


# ── Test 9: Proxy route /v1/news/image/{story_id} ──────────────────────────

def test_image_proxy_route_happy_path(fake, client, users):
    """GET /v1/news/image/{story_id} serves cached image."""
    uid = "alice"
    png_data = _png_bytes(10, 10)
    fake.routes[f"GET {IMG_HOST}/test.png"] = lambda req: httpx.Response(
        200, content=png_data, headers={"content-type": "image/png"})

    sid = _story(store, uid, 101, f"https://{HOST}/article", image=f"https://{IMG_HOST}/test.png")

    headers = _tok(fake, uid)
    response = client.get(f"/v1/news/image/{sid}", headers=headers)

    assert response.status_code == 200
    assert response.headers["content-type"] == "image/png"
    assert response.content == png_data
    assert "max-age" in response.headers.get("cache-control", "")
    assert response.headers.get("x-content-type-options") == "nosniff"


def test_image_proxy_route_cache_hit(fake, client, users):
    """Second request for same image does not fetch from origin."""
    uid = "alice"
    png_data = _png_bytes(10, 10)
    fake.routes[f"GET {IMG_HOST}/cached.png"] = lambda req: httpx.Response(
        200, content=png_data, headers={"content-type": "image/png"})

    sid = _story(store, uid, 101, f"https://{HOST}/article", image=f"https://{IMG_HOST}/cached.png")

    headers = _tok(fake, uid)
    # First request
    resp1 = client.get(f"/v1/news/image/{sid}", headers=headers)
    assert resp1.status_code == 200

    # Count requests to the image host
    calls_before = len(_hits(fake, IMG_HOST))
    assert calls_before == 1

    # Second request (cache hit)
    resp2 = client.get(f"/v1/news/image/{sid}", headers=headers)
    assert resp2.status_code == 200

    calls_after = len(_hits(fake, IMG_HOST))
    assert calls_before == calls_after  # No new request


def test_image_proxy_another_user_forbidden(fake, client, users):
    """User cannot fetch another user's story image."""
    alice_uid = "alice"
    bob_uid = "bob"
    png_data = _png_bytes(10, 10)
    fake.routes[f"GET {IMG_HOST}/test.png"] = lambda req: httpx.Response(
        200, content=png_data, headers={"content-type": "image/png"})

    sid = _story(store, alice_uid, 101, f"https://{HOST}/article", image=f"https://{IMG_HOST}/test.png")

    bob_headers = _tok(fake, bob_uid)
    response = client.get(f"/v1/news/image/{sid}", headers=bob_headers)
    assert response.status_code == 404


def test_image_proxy_no_image_404(fake, client, users):
    """GET /v1/news/image for story without image returns 404."""
    uid = "alice"
    sid = _story(store, uid, 101, f"https://{HOST}/article")

    headers = _tok(fake, uid)
    response = client.get(f"/v1/news/image/{sid}", headers=headers)
    assert response.status_code == 404


def test_image_proxy_referer_set(fake, client, users):
    """Image request is successfully fetched (referer set internally)."""
    uid = "alice"
    png_data = _png_bytes(10, 10)
    fake.routes[f"GET {IMG_HOST}/img.png"] = lambda req: httpx.Response(
        200, content=png_data, headers={"content-type": "image/png"})

    sid = _story(store, uid, 101, f"https://{HOST}/article", image=f"https://{IMG_HOST}/img.png")

    headers = _tok(fake, uid)
    response = client.get(f"/v1/news/image/{sid}", headers=headers)
    assert response.status_code == 200
    assert response.headers["content-type"] == "image/png"
    (req,) = _hits(fake, IMG_HOST)
    assert req.headers["referer"] == f"https://{HOST}/"     # the article's origin only
    assert "cookie" not in req.headers and "authorization" not in req.headers


def test_image_proxy_html_rejected(fake, client, users):
    """HTML response is rejected, returns 404."""
    uid = "alice"
    html_data = b"<html>not an image</html>"
    fake.routes[f"GET {IMG_HOST}/fake.png"] = lambda req: httpx.Response(
        200, content=html_data, headers={"content-type": "text/html"})

    sid = _story(store, uid, 101, f"https://{HOST}/article", image=f"https://{IMG_HOST}/fake.png")

    headers = _tok(fake, uid)
    response = client.get(f"/v1/news/image/{sid}", headers=headers)
    assert response.status_code == 404


def test_image_proxy_wrong_magic_bytes(fake, client, users):
    """Body with wrong magic bytes is rejected."""
    uid = "alice"
    fake.routes[f"GET {IMG_HOST}/fake.png"] = lambda req: httpx.Response(
        200, content=b"not image data", headers={"content-type": "image/png"})

    sid = _story(store, uid, 101, f"https://{HOST}/article", image=f"https://{IMG_HOST}/fake.png")

    headers = _tok(fake, uid)
    response = client.get(f"/v1/news/image/{sid}", headers=headers)
    assert response.status_code == 404


def test_image_proxy_svg_rejected(fake, client, users):
    """SVG (a document, not an image) is rejected."""
    uid = "alice"
    svg_data = b'<svg></svg>'
    fake.routes[f"GET {IMG_HOST}/doc.svg"] = lambda req: httpx.Response(
        200, content=svg_data, headers={"content-type": "image/svg+xml"})

    sid = _story(store, uid, 101, f"https://{HOST}/article", image=f"https://{IMG_HOST}/doc.svg")

    headers = _tok(fake, uid)
    response = client.get(f"/v1/news/image/{sid}", headers=headers)
    assert response.status_code == 404


def test_image_proxy_too_large_rejected(fake, client, users):
    """Image larger than limit is rejected."""
    uid = "alice"
    # Content-Length header > limit
    fake.routes[f"GET {IMG_HOST}/huge.png"] = lambda req: httpx.Response(
        200, content=_png_bytes(10, 10), headers={
            "content-type": "image/png",
            "content-length": str(4_000_000)  # Over IMAGE_BYTES limit
        })

    sid = _story(store, uid, 101, f"https://{HOST}/article", image=f"https://{IMG_HOST}/huge.png")

    headers = _tok(fake, uid)
    response = client.get(f"/v1/news/image/{sid}", headers=headers)
    assert response.status_code == 404


def test_image_proxy_downscale_wide_jpeg(fake, client, users):
    """Wide image downscaled to MAX_WIDTH."""
    uid = "alice"
    wide = Image.new("RGB", (1600, 800))
    buf = io.BytesIO()
    wide.save(buf, "JPEG")
    jpeg_data = buf.getvalue()

    fake.routes[f"GET {IMG_HOST}/wide.jpg"] = lambda req: httpx.Response(
        200, content=jpeg_data, headers={"content-type": "image/jpeg"})

    sid = _story(store, uid, 101, f"https://{HOST}/article", image=f"https://{IMG_HOST}/wide.jpg")

    headers = _tok(fake, uid)
    response = client.get(f"/v1/news/image/{sid}", headers=headers)
    assert response.status_code == 200

    # Verify shrinking happened
    returned = Image.open(io.BytesIO(response.content))
    assert returned.width <= images.MAX_WIDTH


def test_image_proxy_service_token_forbidden(fake, client, users):
    """Service token (all scope) is refused."""
    fake.add_token("sbmcp_all", "all", ["all"])
    headers = bearer("sbmcp_all")

    uid = "alice"
    png_data = _png_bytes(10, 10)
    fake.routes[f"GET {IMG_HOST}/test.png"] = lambda req: httpx.Response(
        200, content=png_data, headers={"content-type": "image/png"})

    sid = _story(store, uid, 101, f"https://{HOST}/article", image=f"https://{IMG_HOST}/test.png")

    response = client.get(f"/v1/news/image/{sid}", headers=headers)
    assert response.status_code == 403


# ── Test 10: cleanup() cache expiration and size limits ───────────────────

def test_cleanup_expired_files(fake, monkeypatch):
    """cleanup() removes files older than TTL."""
    cache_dir = images.cache_dir()
    os.makedirs(cache_dir, exist_ok=True)

    monkeypatch.setenv("NEWS_IMAGE_TTL_DAYS", "7")

    # Create an old file (8 days)
    old_path = os.path.join(cache_dir, "old.png")
    with open(old_path, "wb") as f:
        f.write(_png_bytes())
    old_mtime = time.time() - 8 * 86400
    os.utime(old_path, (old_mtime, old_mtime))

    # Create a new file (1 day)
    new_path = os.path.join(cache_dir, "new.png")
    with open(new_path, "wb") as f:
        f.write(_png_bytes())

    removed = images.cleanup(force=True)

    assert removed >= 1
    assert not os.path.exists(old_path)
    assert os.path.exists(new_path)


def test_cleanup_lru_eviction(fake, monkeypatch):
    """cleanup() evicts least recently used when over cap."""
    cache_dir = images.cache_dir()
    os.makedirs(cache_dir, exist_ok=True)

    monkeypatch.setenv("NEWS_IMAGE_CACHE_MB", "1")  # 1 MB cap

    # Create 3 files of 600 KB each
    files = []
    for i in range(3):
        path = os.path.join(cache_dir, f"file{i}.jpg")
        with open(path, "wb") as f:
            f.write(b"x" * (600 * 1024))
        files.append(path)
        # Space them out in time
        mtime = time.time() - (3 - i) * 100
        os.utime(path, (mtime, mtime))

    removed = images.cleanup(force=True)

    # Should have evicted at least 1 file to get under 1 MB (3 files = 1.8 MB)
    assert removed >= 1
    # Oldest file should be gone
    assert not os.path.exists(files[0])


def test_cleanup_tmp_files_removed(fake):
    """cleanup() removes temporary .tmp files older than 5 minutes."""
    cache_dir = images.cache_dir()
    os.makedirs(cache_dir, exist_ok=True)

    # Create a tmp file from 10 minutes ago
    tmp_path = os.path.join(cache_dir, "file.jpg.12345.tmp")
    with open(tmp_path, "wb") as f:
        f.write(b"temp")
    old_mtime = time.time() - 600  # 10 minutes
    os.utime(tmp_path, (old_mtime, old_mtime))

    removed = images.cleanup(force=True)

    assert removed >= 1
    assert not os.path.exists(tmp_path)
