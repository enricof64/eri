# SPDX-License-Identifier: AGPL-3.0-only
"""Basemap of the dashboard Map tab (SPEC section 825): provider validation, the sealed key, the SSRF guard,
the per-person choice, the tile / style proxy. Fictional people (alice the administrator, bob); a generic
provider host `tiles.example.net` answered by httpx.MockTransport; the key is made up and every test checks
that it never comes back."""
import json

import httpx
import pytest

from assist import map_basemap as mb
from assist.errors import ApiError
from assist.mcp_client import netguard

SECRET = "s" * 40
KEY = "FAKEKEY0123456789abcdef"
EMAILS = {"alice@example.org": {"user_id": "alice", "scopes": ["alice"]}, "bob@example.org": {"user_id": "bob", "scopes": ["bob"]}}
ALICE = {"X-Brain-Proxy-Secret": SECRET, "X-Forwarded-Email": "alice@example.org"}
BOB = {"X-Brain-Proxy-Secret": SECRET, "X-Forwarded-Email": "bob@example.org"}
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 40
RASTER = "https://{s}.tiles.example.net/styles/basic/{z}/{x}/{y}.png?key={key}"
STYLE = "https://tiles.example.net/styles/basic/style.json"


@pytest.fixture
def env(fake, tmp_path, monkeypatch):
    for k, v in {"MAP_BASEMAP_STORE": str(tmp_path / "map.json"), "ASSIST_PROXY_SECRET": SECRET, "MCP_SECRET_KEY": "k" * 40,
                 "MAP_TILES_URL": "http://pmtiles:8080/region/{z}/{x}/{y}.mvt"}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("MCP_SECRET_KEY_FILE", raising=False)
    monkeypatch.setattr(netguard, "RESOLVER", lambda host, port: ["93.184.216.34"])
    fake.users = [{"user_id": "alice", "display_name": "Alice", "kind": "human", "is_admin": True},
                  {"user_id": "bob", "display_name": "Bob", "kind": "human"}]
    for e in EMAILS:
        fake.routes[f"GET mem0/v1/users/by-email/{e}"] = (lambda e: lambda req: httpx.Response(200, json=EMAILS[e]))(e)
    fake.routes["GET pmtiles/region/0/0/0.mvt"] = lambda r: httpx.Response(200, content=b"x")
    mb.reset()
    return fake


def provider(client, kind="raster_url", url=RASTER, **kw):
    body = {"kind": kind, "url": url, "key": KEY, "attribution": "(c) Example Maps", "max_zoom": 18, **kw}
    return client.put("/v1/map/basemap/provider", json=body, headers=ALICE)


def no_key(text):
    assert KEY not in text and KEY[:8] not in text


# ── validation (pure) ───────────────────────────────────────────────────────

@pytest.mark.parametrize("url", [
    "http://tiles.example.net/{z}/{x}/{y}.png",                    # not https
    "https://tiles.example.net/{z}/{x}.png",                        # {y} missing
    "https://tiles.example.net/{z}/{x}/{x}/{y}.png",                # {x} twice
    "https://tiles.example.net/{z}/{x}/{y}/{evil}.png",             # unknown placeholder
    "https://tiles.example.net/{z}/{x}/{y.png",                     # unbalanced
    "https://user:pw@tiles.example.net/{z}/{x}/{y}.png",            # credentials
    "https://tiles.{s}.example.net/{z}/{x}/{y}.png",                # {s} not the first label
    "https://{key}.example.net/{z}/{x}/{y}.png",                    # placeholder in the host
    "https://tiles.example.net:{z}/{z}/{x}/{y}.png",                # placeholder in the port
    "https://tiles.example.net/{z}/{x}/{y}.png#frag",
    "https://tiles.example.net/ {z}/{x}/{y}.png",
    "", "javascript:alert(1)",
])
def test_bad_raster_templates(url):
    with pytest.raises(ApiError) as e:
        mb.check_template(url, "raster_url")
    assert e.value.status_code == 422


def test_good_templates_and_style_rules():
    assert mb.check_template(RASTER, "raster_url") == RASTER
    assert mb.check_template("https://tiles.example.net/{z}/{x}/{y}{r}.png", "raster_url")
    assert mb.check_template(STYLE + "?key={key}", "style_url")
    with pytest.raises(ApiError):
        mb.check_template("https://tiles.example.net/{z}/{x}/{y}.json", "style_url")     # tile numbers in a style URL
    with pytest.raises(ApiError):
        mb.check_template(STYLE, "vector")                                                # unknown kind


def test_attribution_is_required_and_plain():
    assert mb.check_attribution("  (c) Example   Maps ") == "(c) Example Maps"
    for bad in ("", "   ", "<a href=x>x</a>", "x" * 201):
        with pytest.raises(ApiError):
            mb.check_attribution(bad)


def test_expand():
    assert mb.expand(RASTER, 3, 4, 5, "a b") == "https://a.tiles.example.net/styles/basic/3/4/5.png?key=a%20b"


def test_effective_mode_fallbacks():
    d = {"prefs": {"default_mode": "provider"}, "people": {"bob": "none"}}
    assert mb.effective_mode(d, "alice", True, True) == ("provider", None)
    assert mb.effective_mode(d, "alice", False, True) == ("self", "provider_missing")
    assert mb.effective_mode(d, "alice", False, False) == ("none", "provider_missing")
    assert mb.effective_mode({}, "alice", False, False) == ("none", "self_unavailable")
    assert mb.effective_mode(d, "bob", True, True)[0] == "none"
    d["prefs"]["allow_person_choice"] = False
    assert mb.effective_mode(d, "bob", True, True)[0] == "provider"                      # locked: the default wins


# ── the API ─────────────────────────────────────────────────────────────────

def test_default_is_self_when_the_tile_service_answers(client, env):
    r = client.get("/v1/map/basemap", headers=BOB).json()
    assert r["mode"] == "self" and r["self_available"] and r["provider"] is None and "admin" not in r
    assert r["choices"] == ["none", "self"]


def test_self_unavailable_falls_back_to_none(client, env, monkeypatch):
    monkeypatch.delenv("MAP_TILES_URL")
    mb.reset()
    r = client.get("/v1/map/basemap", headers=BOB).json()
    assert r["mode"] == "none" and r["fallback"] == "self_unavailable" and not r["self_available"]


def test_provider_saved_sealed_and_never_returned(client, env):
    r = provider(client)
    assert r.status_code == 200, r.text
    no_key(r.text)
    admin = r.json()["admin"]["provider"]
    assert admin["has_key"] and admin["url"] == RASTER and admin["attribution"] == "(c) Example Maps"
    stored = open(mb._path()).read()
    no_key(stored)                                                                        # sealed at rest too
    bob = client.get("/v1/map/basemap", headers=BOB)
    no_key(bob.text)
    pub = bob.json()["provider"]
    assert pub == {"kind": "raster_url", "label": "", "attribution": "(c) Example Maps", "max_zoom": 18}   # no URL, no host
    assert "admin" not in bob.json() and "tiles.example.net" not in bob.text
    assert bob.json()["choices"] == ["none", "self", "provider"]


def test_keeping_and_removing_the_key(client, env):
    provider(client)
    again = client.put("/v1/map/basemap/provider", headers=ALICE, json={
        "kind": "raster_url", "url": RASTER, "attribution": "(c) Example Maps"})        # key omitted: kept
    assert again.json()["admin"]["provider"]["has_key"]
    gone = client.put("/v1/map/basemap/provider", headers=ALICE, json={
        "kind": "raster_url", "url": "https://tiles.example.net/{z}/{x}/{y}.png", "key": "", "attribution": "(c) Example Maps"})
    assert not gone.json()["admin"]["provider"]["has_key"]
    nokey = client.put("/v1/map/basemap/provider", headers=ALICE, json={
        "kind": "raster_url", "url": RASTER, "key": "", "attribution": "(c) Example Maps"})
    assert nokey.status_code == 422 and nokey.json()["error"]["code"] == "map.key_required"


def test_only_an_admin_from_the_dashboard_sets_the_provider(client, env):
    assert provider(client).status_code == 200
    body = {"kind": "raster_url", "url": RASTER, "key": KEY, "attribution": "x"}
    assert client.put("/v1/map/basemap/provider", json=body, headers=BOB).status_code == 403
    assert client.put("/v1/map/basemap/provider", json=body).status_code in (401, 403)
    assert client.post("/v1/map/basemap/test", headers=BOB).status_code == 403
    assert client.delete("/v1/map/basemap/provider", headers=BOB).status_code == 403
    assert client.put("/v1/map/basemap/prefs", json={"default_mode": "none"}, headers=BOB).status_code == 403


@pytest.mark.parametrize("resolved", [["10.0.0.5"], ["127.0.0.1"], ["192.168.1.9"], ["169.254.169.254"], ["93.184.216.34", "10.0.0.5"], ["100.64.0.7"]])
def test_private_addresses_are_refused(client, env, monkeypatch, resolved):
    monkeypatch.setattr(netguard, "RESOLVER", lambda host, port: resolved)
    r = provider(client)
    assert r.status_code == 422 and r.json()["error"]["code"] == "map.private_address"
    no_key(r.text)


def test_ip_literal_provider_is_refused(client, env):
    r = provider(client, url="https://127.0.0.1/{z}/{x}/{y}.png")
    assert r.status_code == 422


def test_a_private_address_at_fetch_time_is_refused_too(client, env, monkeypatch):
    provider(client)
    monkeypatch.setattr(netguard, "RESOLVER", lambda host, port: ["10.1.2.3"])            # DNS changed after the save
    r = client.get("/v1/map/basemap/tile/3/4/5", headers=BOB)
    assert r.status_code == 403 and r.json()["error"]["code"] == "map.blocked"
    no_key(r.text)


def test_person_choice(client, env):
    provider(client)
    assert client.put("/v1/map/basemap/me", json={"mode": "provider"}, headers=BOB).json()["mode"] == "provider"
    assert client.put("/v1/map/basemap/me", json={"mode": "none"}, headers=BOB).json()["mode"] == "none"
    assert client.get("/v1/map/basemap", headers=ALICE).json()["mode"] == "self"          # alice did not choose
    assert client.put("/v1/map/basemap/me", json={"mode": None}, headers=BOB).json()["mode"] == "self"
    assert client.put("/v1/map/basemap/me", json={"mode": "fancy"}, headers=BOB).status_code == 422
    client.put("/v1/map/basemap/prefs", json={"allow_person_choice": False, "default_mode": "provider"}, headers=ALICE)
    assert client.put("/v1/map/basemap/me", json={"mode": "none"}, headers=BOB).status_code == 403
    assert client.get("/v1/map/basemap", headers=BOB).json()["mode"] == "provider"
    assert client.get("/v1/map/basemap", headers=BOB).json()["choices"] == []


def test_provider_choice_without_provider_conflicts(client, env):
    assert client.put("/v1/map/basemap/me", json={"mode": "provider"}, headers=BOB).status_code == 409


def test_deleting_the_provider_resets_who_used_it(client, env):
    provider(client)
    client.put("/v1/map/basemap/me", json={"mode": "provider"}, headers=BOB)
    client.put("/v1/map/basemap/prefs", json={"default_mode": "provider"}, headers=ALICE)
    r = client.delete("/v1/map/basemap/provider", headers=ALICE).json()
    assert r["provider"] is None and r["mode"] == "self"
    assert client.get("/v1/map/basemap", headers=BOB).json()["mode"] == "self"


# ── the raster proxy ────────────────────────────────────────────────────────

def test_raster_tile_is_fetched_server_side_with_the_key(client, env):
    seen = []

    def tile(req):
        seen.append(req)
        return httpx.Response(200, content=PNG, headers={"content-type": "image/png"})
    env.routes["GET a.tiles.example.net/styles/basic/3/4/5.png"] = tile
    provider(client)
    r = client.get("/v1/map/basemap/tile/3/4/5", headers=BOB)
    assert r.status_code == 200 and r.content == PNG and r.headers["content-type"] == "image/png"
    assert r.headers["cache-control"].startswith("private") and r.headers["x-content-type-options"] == "nosniff"
    assert seen[0].url.params["key"] == KEY                                               # the provider got it ...
    no_key(r.text if r.headers["content-type"].startswith("text") else "")
    assert KEY not in json.dumps(dict(r.headers))                                         # ... the browser did not
    assert "cookie" not in seen[0].headers and "authorization" not in seen[0].headers and "x-forwarded-email" not in seen[0].headers


def test_raster_tile_needs_a_login_and_a_provider(client, env):
    assert client.get("/v1/map/basemap/tile/3/4/5", headers=BOB).status_code == 404       # no provider yet
    provider(client)
    assert client.get("/v1/map/basemap/tile/3/4/5").status_code in (401, 403)


@pytest.mark.parametrize("path", ["/v1/map/basemap/tile/19/0/0", "/v1/map/basemap/tile/3/8/0", "/v1/map/basemap/tile/3/0/-1", "/v1/map/basemap/tile/-1/0/0"])
def test_raster_tile_out_of_range(client, env, path):
    provider(client)                                                                      # max zoom 18
    assert client.get(path, headers=BOB).status_code == 404


def test_raster_tile_errors_never_carry_the_key(client, env):
    provider(client)
    env.routes["GET a.tiles.example.net/styles/basic/3/4/5.png"] = lambda r: (_ for _ in ()).throw(httpx.ConnectError("boom " + str(r.url)))
    r = client.get("/v1/map/basemap/tile/3/4/5", headers=BOB)
    assert r.status_code == 502
    no_key(r.text)
    assert "tiles.example.net" not in r.text


def test_raster_tile_rejects_non_images_redirects_and_big_answers(client, env):
    provider(client)
    route = "GET a.tiles.example.net/styles/basic/3/4/5.png"
    env.routes[route] = lambda r: httpx.Response(200, content=b"<html>", headers={"content-type": "text/html"})
    assert client.get("/v1/map/basemap/tile/3/4/5", headers=BOB).json()["error"]["code"] == "map.not_an_image"
    env.routes[route] = lambda r: httpx.Response(302, headers={"location": "http://169.254.169.254/"})
    assert client.get("/v1/map/basemap/tile/3/4/5", headers=BOB).status_code == 502
    env.routes[route] = lambda r: httpx.Response(200, content=b"0" * (mb.TILE_CAP + 1), headers={"content-type": "image/png"})
    assert client.get("/v1/map/basemap/tile/3/4/5", headers=BOB).json()["error"]["code"] == "map.too_large"
    env.routes[route] = lambda r: httpx.Response(404)
    assert client.get("/v1/map/basemap/tile/3/4/5", headers=BOB).status_code == 204


def test_test_button(client, env):
    provider(client)
    env.routes[f"GET a.tiles.example.net/styles/basic/{mb.SAMPLE[0]}/{mb.SAMPLE[1]}/{mb.SAMPLE[2]}.png"] = \
        lambda r: httpx.Response(200, content=PNG, headers={"content-type": "image/png"})
    r = client.post("/v1/map/basemap/test", headers=ALICE)
    assert r.json() == {"ok": True, "status": 200, "content_type": "image/png", "bytes": len(PNG), "error": None}
    env.routes[f"GET a.tiles.example.net/styles/basic/{mb.SAMPLE[0]}/{mb.SAMPLE[1]}/{mb.SAMPLE[2]}.png"] = lambda r: httpx.Response(403)
    bad = client.post("/v1/map/basemap/test", headers=ALICE)
    assert bad.json()["ok"] is False and bad.json()["error"] == "map.http_403"
    no_key(bad.text)


# ── the style proxy ─────────────────────────────────────────────────────────

STYLE_DOC = {"version": 8, "name": "basic",
             "sources": {"v": {"type": "vector", "url": "https://tiles.example.net/data/v3.json?key=" + KEY},
                         "r": {"type": "raster", "tiles": ["https://tiles.example.net/r/{z}/{x}/{y}.png"], "tileSize": 256},
                         "other": {"type": "vector", "tiles": ["https://cdn.other.example/{z}/{x}/{y}.pbf"]}},
             "glyphs": "https://tiles.example.net/fonts/{fontstack}/{range}.pbf",
             "sprite": "https://tiles.example.net/sprites/basic", "layers": [{"id": "bg", "type": "background"}]}


def style_provider(client, env):
    seen = []

    def doc(req):
        seen.append(req)
        return httpx.Response(200, json=STYLE_DOC)
    env.routes["GET tiles.example.net/styles/basic/style.json"] = doc
    r = provider(client, kind="style_url", url=STYLE + "?key={key}")
    assert r.status_code == 200, r.text
    return seen


def test_style_is_rewritten_to_the_proxy_and_the_key_stripped(client, env):
    seen = style_provider(client, env)
    r = client.get("/v1/map/basemap/style", headers=BOB)
    assert r.status_code == 200
    no_key(r.text)
    d = r.json()
    assert d["sources"]["v"]["url"] == "/assist/v1/map/basemap/p/data/v3.json"
    assert d["sources"]["r"]["tiles"] == ["/assist/v1/map/basemap/p/r/{z}/{x}/{y}.png"]
    assert d["glyphs"] == "/assist/v1/map/basemap/p/fonts/{fontstack}/{range}.pbf"
    assert d["sprite"] == "/assist/v1/map/basemap/p/sprites/basic"
    assert d["sources"]["other"]["tiles"] == ["https://cdn.other.example/{z}/{x}/{y}.pbf"]   # another host: left alone (the CSP refuses it)
    assert seen[0].url.params["key"] == KEY


def test_resource_proxy_goes_to_the_configured_host_only_and_adds_the_key(client, env):
    style_provider(client, env)
    seen = []

    def res(req):
        seen.append(req)
        return httpx.Response(200, content=b"\x0a\x00", headers={"content-type": "application/x-protobuf"})
    env.routes["GET tiles.example.net/fonts/Noto Sans/0-255.pbf"] = res
    r = client.get("/v1/map/basemap/p/fonts/Noto%20Sans/0-255.pbf?key=ATTACKER", headers=BOB)
    assert r.status_code == 200 and r.content == b"\x0a\x00"
    assert seen[0].url.params["key"] == KEY and "ATTACKER" not in str(seen[0].url)         # the client cannot choose the key
    for bad in ("/v1/map/basemap/p/../etc/passwd", "/v1/map/basemap/p//evil.example/x", "/v1/map/basemap/p/%2e%2e/x"):
        assert client.get(bad, headers=BOB).status_code in (400, 404, 422)
    assert all("evil.example" not in str(c.url) for c in env.calls)


def test_resource_json_is_rewritten_and_svg_refused(client, env):
    style_provider(client, env)
    env.routes["GET tiles.example.net/data/v3.json"] = lambda r: httpx.Response(
        200, json={"tiles": ["https://tiles.example.net/t/{z}/{x}/{y}.pbf?key=" + KEY]}, headers={"content-type": "application/json"})
    r = client.get("/v1/map/basemap/p/data/v3.json", headers=BOB)
    no_key(r.text)
    assert r.json()["tiles"] == ["/assist/v1/map/basemap/p/t/{z}/{x}/{y}.pbf"]
    env.routes["GET tiles.example.net/x.svg"] = lambda r: httpx.Response(200, content=b"<svg/>", headers={"content-type": "image/svg+xml"})
    assert client.get("/v1/map/basemap/p/x.svg", headers=BOB).status_code == 502
    env.routes["GET tiles.example.net/x.html"] = lambda r: httpx.Response(200, content=b"<html>", headers={"content-type": "text/html"})
    assert client.get("/v1/map/basemap/p/x.html", headers=BOB).status_code == 502


def test_style_routes_need_a_style_provider(client, env):
    provider(client)                                                                      # a raster one
    assert client.get("/v1/map/basemap/style", headers=BOB).status_code == 404
    assert client.get("/v1/map/basemap/p/a/b", headers=BOB).status_code == 404


def test_the_stored_key_is_unreadable_without_the_secret(client, env, monkeypatch):
    provider(client)
    monkeypatch.setenv("MCP_SECRET_KEY", "z" * 40)
    r = client.get("/v1/map/basemap/tile/3/4/5", headers=BOB)
    assert r.status_code == 500 and r.json()["error"]["code"] == "map.key_unreadable"
    no_key(r.text)


def test_no_encryption_key_means_no_key_stored(client, env, monkeypatch):
    monkeypatch.setenv("MCP_SECRET_KEY", "")
    r = provider(client)
    assert r.status_code == 503
    no_key(r.text)
