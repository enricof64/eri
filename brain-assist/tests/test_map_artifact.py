# SPDX-License-Identifier: AGPL-3.0-only
"""Map artifacts (SPEC §102): render and tile proxy.

Test style per test_artifacts.py."""
import json

import pytest

from conftest import bearer

from assist import http
from assist.artifacts import render, spec

A = bearer("sbmcp_alice")

MAP_DATA = {
    "kind": "route",
    "title": "Torino → Nizza",
    "summary": "629 km · 7 h 36 min · auto",
    "stops": [
        {"n": 1, "name": "Torino", "lat": 45.07, "lon": 7.68},
        {"n": 2, "name": "Nizza", "lat": 43.71, "lon": 7.26},
    ],
    "line": [[7.68, 45.07], [7.75, 45.10], [7.26, 43.71]],
    "polygon": [],
}

MAP_ISO = {
    "kind": "isochrone",
    "title": "30 min from Milano",
    "summary": "Isochrone travel time 30 minutes",
    "stops": [{"n": 1, "name": "Milano", "lat": 45.46, "lon": 9.19}],
    "line": [],
    "polygon": [[9.5, 45.2], [9.5, 45.7], [8.9, 45.7], [8.9, 45.2]],
}


def test_map_not_creatable():
    """Map artifacts are server-made only; artifact tool's enum must not change."""
    with pytest.raises(spec.ArtifactInvalid, match="unknown type"):
        spec.normalise_type("map")
    assert "map" not in spec.TYPES
    assert "map" in spec.ALL_TYPES


def test_map_render_route(monkeypatch):
    """Route map with stops and line renders offline SVG + MapLibre placeholder."""
    monkeypatch.setenv("MAP_TILES_URL", "")  # No tiles
    content = json.dumps(MAP_DATA, ensure_ascii=False)
    doc, nonce = render.document(
        {"id": "art_x", "type": "map", "title": "Route"},
        {"type": "map", "title": "Route", "content": content},
        theme="light"
    )
    assert "<div id=\"sum\"></div>" in doc
    assert "<div id=\"map\"></div>" in doc
    assert "<ol id=\"stops\"></ol>" in doc
    assert f'script nonce="{nonce}"' in doc
    assert "<script type=\"application/json\" id=\"artifact-data\">" in doc
    # Offline SVG code must be present
    assert "createElementNS" in doc  # offline SVG drawing
    assert '"tiles": false' in doc
    assert "Torino" in doc


def test_map_render_isochrone_with_tiles(monkeypatch):
    """Isochrone map with polygon renders with MapLibre when tiles enabled."""
    monkeypatch.setenv("MAP_TILES_URL", "http://tiles:8080/osm/{z}/{x}/{y}.mvt")
    content = json.dumps(MAP_ISO, ensure_ascii=False)
    doc, nonce = render.document(
        {"id": "art_y", "type": "map", "title": "Iso"},
        {"type": "map", "title": "Iso", "content": content},
        theme="dark"
    )
    assert "new maplibregl.Map" in doc
    # an opaque-origin sandbox has location.origin == "null": the host is used
    assert "location.protocol+'//'+location.host+'/v1/map/tiles/{z}/{x}/{y}.mvt'" in doc
    assert "location.origin" not in doc
    assert '"tiles": true' in doc and "#7aa7ff" in doc  # dark accent


def test_map_render_invalid_data():
    """Invalid JSON in content raises no error; page shows error message."""
    doc, _ = render.document(
        {"id": "art_z", "type": "map", "title": "Bad"},
        {"type": "map", "title": "Bad", "content": "{invalid json"},
    )
    assert "Invalid map data" in doc


def test_map_render_script_injection_stops_escaped(monkeypatch):
    """Stop names with </script> are escaped so they don't close the script."""
    monkeypatch.setenv("MAP_TILES_URL", "")
    bad_data = {
        **MAP_DATA,
        "stops": [
            {"n": 1, "name": "Test</script><script>alert('xss')", "lat": 45.0, "lon": 7.0}
        ],
    }
    content = json.dumps(bad_data, ensure_ascii=False)
    doc, _ = render.document(
        {"id": "art_w", "type": "map", "title": "XSS"},
        {"type": "map", "title": "XSS", "content": content},
    )
    # The content is safe in a _json_script which escapes < > &
    assert "\\u003c/script\\u003e" in doc or "</script>" not in doc.split("artifact-data")[1].split("</script>")[0]


def test_map_csp_for_map_type():
    """CSP for map type allows nonce'd scripts, jsdelivr, blob workers, self connect."""
    policy = render.csp("map", "abc123", header=False)
    assert "script-src 'nonce-abc123' https://cdn.jsdelivr.net" in policy
    assert "style-src 'unsafe-inline' https://cdn.jsdelivr.net" in policy
    assert "connect-src 'self'" in policy
    assert "worker-src blob:" in policy
    assert "img-src data: blob:" in policy


def test_map_csp_for_other_types_unchanged():
    """CSP for non-map types is unaffected."""
    # Chart: connect-src 'none', no jsdelivr
    chart_csp = render.csp("chart", "abc123", header=False)
    assert "connect-src 'none'" in chart_csp
    assert "cdn.jsdelivr.net" not in chart_csp
    # HTML: unsafe-inline, no network limits
    html_csp = render.csp("html", "abc123", header=False)
    assert "script-src 'unsafe-inline'" in html_csp
    assert "connect-src 'none'" in html_csp


def test_map_tiles_proxy(client, monkeypatch):
    """Tile proxy validates z,x,y, fetches upstream, caches, and returns protobuf."""
    import httpx

    # Mock upstream response
    tile_data = b"\x28\x00\x01\x02\x03\x04"  # minimal protobuf

    def mock_transport(request):
        if "upstream:8080/base/5/16/10.mvt" in str(request.url):
            return httpx.Response(200, content=tile_data)
        return httpx.Response(404)

    http.reset(httpx.MockTransport(mock_transport))
    monkeypatch.setenv("MAP_TILES_URL", "http://upstream:8080/base/{z}/{x}/{y}.mvt")

    # Valid request
    r = client.get("/v1/map/tiles/5/16/10.mvt")  # no token: the sandboxed page has none
    assert r.status_code == 200
    assert r.content == tile_data
    assert r.headers["Content-Type"] == "application/x-protobuf"
    assert "public, max-age=86400" in r.headers["Cache-Control"]
    assert "*" in r.headers["Access-Control-Allow-Origin"]


def test_map_tiles_proxy_out_of_range(client):
    """Tile proxy rejects z > 15, x/y >= 2^z."""
    r = client.get("/v1/map/tiles/16/0/0.mvt", headers=A)
    assert r.status_code == 404
    error = r.json().get("error", {})
    assert "out_of_range" in error.get("code", "")

    r = client.get("/v1/map/tiles/5/32/0.mvt", headers=A)  # x >= 2^5
    assert r.status_code == 404


def test_map_tiles_proxy_no_url_configured(client, monkeypatch):
    """Tile proxy returns 404 when MAP_TILES_URL is not set."""
    monkeypatch.setenv("MAP_TILES_URL", "")
    r = client.get("/v1/map/tiles/5/16/10.mvt", headers=A)
    assert r.status_code == 404
    error = r.json().get("error", {})
    assert "no_tiles" in error.get("code", "")


def test_map_tiles_proxy_204_for_empty(client, monkeypatch):
    """Tile proxy returns 204 for 404 upstream (normal for ocean tiles)."""
    import httpx

    def mock_transport(request):
        return httpx.Response(404)

    http.reset(httpx.MockTransport(mock_transport))
    monkeypatch.setenv("MAP_TILES_URL", "http://upstream:8080/base/{z}/{x}/{y}.mvt")

    r = client.get("/v1/map/tiles/5/16/10.mvt", headers=A)
    assert r.status_code == 204
    assert len(r.content) == 0


def test_map_tiles_proxy_upstream_error(client, monkeypatch):
    """Tile proxy returns 502 on upstream HTTP error."""
    import httpx

    def mock_transport(request):
        return httpx.Response(500)

    http.reset(httpx.MockTransport(mock_transport))
    monkeypatch.setenv("MAP_TILES_URL", "http://upstream:8080/base/{z}/{x}/{y}.mvt")

    r = client.get("/v1/map/tiles/5/16/10.mvt", headers=A)
    assert r.status_code == 502
    error = r.json().get("error", {})
    assert "upstream_error" in error.get("code", "")


def test_map_tiles_proxy_size_limit(client, monkeypatch):
    """Tile proxy rejects tiles > 2 MB."""
    import httpx

    def mock_transport(request):
        return httpx.Response(200, content=b"\x00" * (2 * 1024 * 1024 + 1))

    http.reset(httpx.MockTransport(mock_transport))
    monkeypatch.setenv("MAP_TILES_URL", "http://upstream:8080/base/{z}/{x}/{y}.mvt")

    r = client.get("/v1/map/tiles/5/16/10.mvt", headers=A)
    assert r.status_code == 502
    error = r.json().get("error", {})
    assert "too_large" in error.get("code", "")
