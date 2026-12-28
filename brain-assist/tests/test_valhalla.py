# SPDX-License-Identifier: MPL-2.0
"""Tests for Valhalla offline routing tools (percorso, isocrona)."""
import asyncio
import json

import httpx
import pytest

from assist import config, http
from assist.auth import Principal
from assist.tools import REGISTRY, ToolContext


ALICE = Principal(user_id="alice", scopes=("alice",), token_name="t", declared_scope="alice",
                  display_name="Alice")


@pytest.fixture
def valhalla_reset(monkeypatch):
    """Install the opt-in tools for the test, remove them afterwards."""
    from assist.tools import valhalla

    monkeypatch.setenv("VALHALLA_URL", "http://valhalla.test:8002")
    config.reset()
    valhalla.install()
    yield
    monkeypatch.delenv("VALHALLA_URL")
    valhalla.install()
    config.reset()
    http.reset(None)


def _polyline6_encode(points: list) -> str:
    """Encode a list of [lon, lat] points to Google polyline format (precision 1e6)."""
    encoded = []
    prev_lat = prev_lon = 0
    for lon, lat in points:
        curr_lat = int(round(lat * 1e6))
        curr_lon = int(round(lon * 1e6))
        dlat = curr_lat - prev_lat
        dlon = curr_lon - prev_lon

        for v in (dlat, dlon):
            v = ~(v << 1) if v < 0 else v << 1
            while v >= 0x20:
                encoded.append(chr((0x20 | (v & 0x1f)) + 63))
                v >>= 5
            encoded.append(chr(v + 63))

        prev_lat = curr_lat
        prev_lon = curr_lon

    return "".join(encoded)


class MockHandler:
    """Mock HTTP handler for Valhalla requests."""

    def __init__(self):
        self.requests = []
        self.down = False
        self.error_code = None
        self.response = {}

    def __call__(self, req: httpx.Request) -> httpx.Response:
        self.requests.append(req)

        if self.down:
            raise httpx.ConnectError("test error")

        if self.error_code:
            return httpx.Response(400, json={"error": "Error message"})

        return httpx.Response(200, json=self.response)


@pytest.fixture
def handler():
    """Provide a mock HTTP handler."""
    return MockHandler()


@pytest.fixture
def mock_http(handler, monkeypatch, valhalla_reset):
    """Setup mock HTTP for Valhalla requests."""
    monkeypatch.setenv("VALHALLA_URL", "http://valhalla.test:8002")
    config.reset()
    http.reset(httpx.MockTransport(handler))
    yield handler
    http.reset(None)


# ── Pure helper tests ────────────────────────────────────────────────────────

def test_parse_latlon_valid():
    from assist.tools.valhalla import parse_latlon

    assert parse_latlon("45.07,7.68") == (45.07, 7.68)
    assert parse_latlon("45.07; 7.68") == (45.07, 7.68)
    assert parse_latlon("45.07   7.68") == (45.07, 7.68)
    assert parse_latlon(" 45.07 , 7.68 ") == (45.07, 7.68)


def test_parse_latlon_invalid():
    from assist.tools.valhalla import parse_latlon

    assert parse_latlon("") is None
    assert parse_latlon("invalid") is None
    assert parse_latlon("91,0") is None  # lat > 90
    assert parse_latlon("0,181") is None  # lon > 180
    assert parse_latlon("45.07") is None  # no lon


def test_costing_mapping():
    from assist.tools.valhalla import costing

    assert costing("auto") == "auto"
    assert costing("macchina") == "auto"
    assert costing("car") == "auto"
    assert costing("bici") == "bicycle"
    assert costing("bicicletta") == "bicycle"
    assert costing("piedi") == "pedestrian"
    assert costing("a piedi") == "pedestrian"
    assert costing("moto") == "motorcycle"
    assert costing(None) == "auto"
    assert costing("") == "auto"
    assert costing("unknown") is None


def test_decode_polyline6():
    from assist.tools.valhalla import decode_polyline6

    # Test with a known polyline
    # Using a tiny 2-point line
    points = [[7.68, 45.07], [9.19, 45.46]]
    encoded = _polyline6_encode(points)
    decoded = decode_polyline6(encoded)

    # Check approximate equality (within rounding)
    assert len(decoded) == 2
    for orig, dec in zip(points, decoded):
        assert abs(orig[0] - dec[0]) < 1e-6
        assert abs(orig[1] - dec[1]) < 1e-6


def test_thin_points():
    from assist.tools.valhalla import thin

    points = list(range(100))

    # Thin to 10 points
    thinned = thin(points, 10)
    assert len(thinned) == 10
    assert thinned[0] == 0  # First point always included
    assert thinned[-1] == 99  # Last point always included

    # Already small list
    small = list(range(5))
    assert thin(small, 10) == small


def test_fmt_km():
    from assist.tools.valhalla import fmt_km

    assert fmt_km(5.2) == "5,2 km"
    assert fmt_km(15.7) == "16 km"
    assert fmt_km(0.5) == "0,5 km"


def test_fmt_time():
    from assist.tools.valhalla import fmt_time

    assert fmt_time(60) == "1 min"
    assert fmt_time(3600) == "1 h"
    assert fmt_time(3660) == "1 h 1 min"
    assert fmt_time(7320) == "2 h 2 min"
    assert fmt_time(7200) == "2 h"


def test_haversine_km():
    from assist.tools.valhalla import haversine_km

    # Turin to Milan, approximately 125 km
    dist = haversine_km(45.07, 7.68, 45.46, 9.19)
    assert 120 < dist < 130


# ── Integration tests with mocked HTTP ──────────────────────────────────────

def test_tools_absent_without_valhalla_url(monkeypatch):
    """Optional add-on: no VALHALLA_URL = the tools are not registered at all."""
    from assist.tools import valhalla
    monkeypatch.delenv("VALHALLA_URL", raising=False)
    assert valhalla.install() is False
    assert "percorso" not in REGISTRY and "isocrona" not in REGISTRY
    monkeypatch.setenv("VALHALLA_URL", "  ")
    assert valhalla.install() is False
    assert "percorso" not in REGISTRY


def test_tools_present_with_valhalla_url(valhalla_reset):
    """VALHALLA_URL set = both tools registered and offered."""
    from assist.tools import CANONICAL, enabled
    assert "percorso" in REGISTRY and "isocrona" in REGISTRY
    names = [n for n in CANONICAL if n in REGISTRY]
    tail = [n for n in asyncio.run(enabled(names, ALICE))
           if n not in ("piano_lavoro", "github_repo", "elenca_documenti", "conta_documenti",
                         "estrai_da_documenti", "save_skill",
                             "leggi_documento", "camera_privacy",
                             "hub_search", "hub_describe", "hub_propose_install", "server_files",
                             "send_whatsapp_to_contact")]
    assert tail[-2:] == ["percorso", "isocrona"]


def test_percorso_disabled(monkeypatch, valhalla_reset):
    """percorso: disabled when VALHALLA_URL is empty."""
    async def run():
        monkeypatch.setenv("VALHALLA_URL", "")
        config.reset()

        handler = REGISTRY["percorso"].handler
        ctx = ToolContext(principal=ALICE)
        result = await handler(ctx, {"tappe": ["Torino", "Milano"]})

        assert "non è configurato" in result

    asyncio.run(run())


def test_percorso_minimum_stops(mock_http):
    """percorso: needs at least 2 stops."""
    async def run():
        handler = REGISTRY["percorso"].handler
        ctx = ToolContext(principal=ALICE)

        # Too few
        result = await handler(ctx, {"tappe": ["Torino"]})
        assert "almeno due tappe" in result

        # Empty
        result = await handler(ctx, {"tappe": []})
        assert "almeno due tappe" in result

    asyncio.run(run())


def test_percorso_maximum_stops(mock_http):
    """percorso: maximum MAX_TAPPE stops."""
    async def run():
        handler = REGISTRY["percorso"].handler
        ctx = ToolContext(principal=ALICE)

        from assist.tools.valhalla import MAX_TAPPE
        result = await handler(ctx, {"tappe": ["A"] * (MAX_TAPPE + 1)})
        assert "Massimo" in result

    asyncio.run(run())


def test_percorso_unknown_vehicle(mock_http):
    """percorso: unknown vehicle type."""
    async def run():
        handler = REGISTRY["percorso"].handler
        ctx = ToolContext(principal=ALICE)
        result = await handler(ctx, {
            "tappe": ["45.07,7.68", "45.46,9.19"],
            "mezzo": "aereo"
        })

        assert "sconosciuto" in result

    asyncio.run(run())


def test_percorso_route_payload(mock_http):
    """percorso: correct route request payload sent."""
    async def run():
        # Mock the route response
        mock_http.response = {
            "trip": {
                "summary": {"length": 125.0, "time": 7200},
                "legs": [{"summary": {"length": 125.0, "time": 7200}, "shape": ""}],
                "locations": [
                    {"original_index": 0},
                    {"original_index": 1},
                ],
            }
        }

        handler = REGISTRY["percorso"].handler
        ctx = ToolContext(principal=ALICE)
        result = await handler(ctx, {
            "tappe": ["45.07,7.68", "45.46,9.19"],
            "mezzo": "bici"
        })

        # Check request
        assert len(mock_http.requests) == 1
        req = mock_http.requests[0]
        data = json.loads(req.content)
        assert data["costing"] == "bicycle"
        assert data["units"] == "km"
        assert len(data["locations"]) == 2
        assert "125" in result and "km" in result

    asyncio.run(run())


def test_percorso_unreachable(mock_http):
    """percorso: unreachable server."""
    async def run():
        mock_http.down = True

        handler = REGISTRY["percorso"].handler
        ctx = ToolContext(principal=ALICE)
        result = await handler(ctx, {"tappe": ["45.07,7.68", "45.46,9.19"]})

        assert "non raggiungibile" in result

    asyncio.run(run())


def test_isocrona_basic(mock_http):
    """isocrona: basic isochrone request and response."""
    async def run():
        # Mock isochrone response
        mock_http.response = {
            "features": [
                {
                    "geometry": {
                        "type": "Polygon",
                        "coordinates": [
                            [
                                [7.68, 45.07],
                                [7.7, 45.08],
                                [7.7, 45.06],
                                [7.68, 45.07],
                            ]
                        ]
                    }
                }
            ]
        }

        handler = REGISTRY["isocrona"].handler
        ctx = ToolContext(principal=ALICE)
        result = await handler(ctx, {
            "luogo": "45.07,7.68",
            "minuti": 30,
        })

        assert "30 min" in result
        assert "km" in result

    asyncio.run(run())


def test_isocrona_clamps_minuti(mock_http):
    """isocrona: clamps minuti to 5..120."""
    async def run():
        from assist.tools.valhalla import MAX_MINUTI

        mock_http.response = {
            "features": [
                {
                    "geometry": {
                        "type": "Polygon",
                        "coordinates": [[[0, 0], [1, 0], [1, 1], [0, 0]]]
                    }
                }
            ]
        }

        handler = REGISTRY["isocrona"].handler
        ctx = ToolContext(principal=ALICE)

        # Too high
        result = await handler(ctx, {
            "luogo": "0,0",
            "minuti": 300,
        })
        assert str(MAX_MINUTI) in result or f"{MAX_MINUTI}" in result

    asyncio.run(run())


def test_isocrona_multipolygon(mock_http):
    """isocrona: handles MultiPolygon by taking the largest ring."""
    async def run():
        # MultiPolygon with 2 rings
        mock_http.response = {
            "features": [
                {
                    "geometry": {
                        "type": "MultiPolygon",
                        "coordinates": [
                            [[[0, 0], [0.1, 0], [0.1, 0.1], [0, 0]]],  # Small ring
                            [[[7.6, 45.0], [7.8, 45.0], [7.8, 45.2], [7.6, 45.2], [7.6, 45.0]]],  # Larger ring
                        ]
                    }
                }
            ]
        }

        handler = REGISTRY["isocrona"].handler
        ctx = ToolContext(principal=ALICE)
        result = await handler(ctx, {
            "luogo": "45.1,7.7",
            "minuti": 60,
        })

        # Should return result from larger ring
        assert "60 min" in result

    asyncio.run(run())


def test_isocrona_no_polygon(mock_http):
    """isocrona: no polygon in response."""
    async def run():
        mock_http.response = {"features": []}

        handler = REGISTRY["isocrona"].handler
        ctx = ToolContext(principal=ALICE)
        result = await handler(ctx, {
            "luogo": "0,0",
            "minuti": 30,
        })

        assert "nessuna area" in result.lower()

    asyncio.run(run())


def test_percorso_with_geocoding(mock_http, monkeypatch):
    """percorso: geocodes place names via osm.search."""
    async def run():
        # Mock osm.search
        async def mock_search(query: str):
            return {
                "lat": 45.07,
                "lon": 7.68,
                "label": "Torino",
                "country_code": "it",
            }

        monkeypatch.setattr("assist.osm.search", mock_search)

        # Mock route response
        mock_http.response = {
            "trip": {
                "summary": {"length": 125.0, "time": 7200},
                "legs": [{"summary": {"length": 125.0, "time": 7200}, "shape": ""}],
                "locations": [
                    {"original_index": 0},
                    {"original_index": 1},
                ],
            }
        }

        handler = REGISTRY["percorso"].handler
        ctx = ToolContext(principal=ALICE)
        result = await handler(ctx, {
            "tappe": ["Torino", "Milano"],
        })

        # Should succeed
        assert "125" in result

    asyncio.run(run())


def test_percorso_unresolved_stops(mock_http, monkeypatch):
    """percorso: reports unresolved place names."""
    async def run():
        async def mock_search(query: str):
            return None  # All lookups fail

        monkeypatch.setattr("assist.osm.search", mock_search)

        handler = REGISTRY["percorso"].handler
        ctx = ToolContext(principal=ALICE)
        result = await handler(ctx, {
            "tappe": ["Unknownville", "Fakecity"],
        })

        assert "Non trovo" in result
        assert "Unknownville" in result or "Fakecity" in result

    asyncio.run(run())


def test_percorso_with_mappa(mock_http):
    """percorso: includes map when mappa=true."""
    async def run():
        # Mock route response
        mock_http.response = {
            "trip": {
                "summary": {"length": 125.0, "time": 7200},
                "legs": [{"summary": {"length": 125.0, "time": 7200}, "shape": _polyline6_encode([[7.68, 45.07], [9.19, 45.46]])}],
                "locations": [
                    {"original_index": 0},
                    {"original_index": 1},
                ],
            }
        }

        # Mock _store_new to capture artifact content
        stored_artifacts = []

        async def mock_store_new(ctx, cid, owner, kind, title, content, _):
            stored_artifacts.append({
                "kind": kind,
                "title": title,
                "content": json.loads(content),
            })
            return " https://artifact.test/123"

        from assist.artifacts import tool as artifact_tool
        original_store = artifact_tool._store_new
        artifact_tool._store_new = mock_store_new

        try:
            handler = REGISTRY["percorso"].handler
            ctx = ToolContext(
                principal=ALICE,
                conversation={"id": "conv_test", "owner": "alice"}
            )
            result = await handler(ctx, {
                "tappe": ["45.07,7.68", "45.46,9.19"],
                "mappa": True,
            })

            assert len(stored_artifacts) == 1
            art = stored_artifacts[0]
            assert art["kind"] == "map"
            assert art["content"]["kind"] == "route"
            assert len(art["content"]["stops"]) == 2
            assert len(art["content"]["line"]) > 0
            assert "https://artifact.test/123" in result
        finally:
            artifact_tool._store_new = original_store

    asyncio.run(run())


def test_isocrona_with_mappa(mock_http):
    """isocrona: includes map when mappa=true."""
    async def run():
        mock_http.response = {
            "features": [
                {
                    "geometry": {
                        "type": "Polygon",
                        "coordinates": [[[7.6, 45.0], [7.8, 45.0], [7.8, 45.2], [7.6, 45.2], [7.6, 45.0]]]
                    }
                }
            ]
        }

        # Mock _store_new
        stored_artifacts = []

        async def mock_store_new(ctx, cid, owner, kind, title, content, _):
            stored_artifacts.append({
                "kind": kind,
                "content": json.loads(content),
            })
            return " https://artifact.test/124"

        from assist.artifacts import tool as artifact_tool
        original_store = artifact_tool._store_new
        artifact_tool._store_new = mock_store_new

        try:
            handler = REGISTRY["isocrona"].handler
            ctx = ToolContext(
                principal=ALICE,
                conversation={"id": "conv_test", "owner": "alice"}
            )
            result = await handler(ctx, {
                "luogo": "45.1,7.7",
                "minuti": 30,
                "mappa": True,
            })

            assert len(stored_artifacts) == 1
            art = stored_artifacts[0]
            assert art["kind"] == "map"
            assert art["content"]["kind"] == "isochrone"
            assert len(art["content"]["polygon"]) > 0
            assert "https://artifact.test/124" in result
        finally:
            artifact_tool._store_new = original_store

    asyncio.run(run())


TO, MI, GE, NI = "45.07,7.68", "45.46,9.19", "44.40,8.94", "43.71,7.26"


def _trip(order):
    shape = _polyline6_encode([[7.68, 45.07], [9.19, 45.46]])
    return {"trip": {"summary": {"length": 499.1, "time": 23034},
                     "locations": [{"original_index": i} for i in order],
                     "legs": [{"summary": {"length": 100.0, "time": 3600}, "shape": shape}
                              for _ in order[1:]]}}


def test_percorso_ordina_reorders_middle_stops(mock_http):
    async def run():
        mock_http.response = _trip([0, 2, 1, 3])
        out = await REGISTRY["percorso"].handler(ToolContext(principal=ALICE),
                                                 {"tappe": [TO, GE, MI, NI], "ordina": True})
        assert mock_http.requests[-1].url.path == "/optimized_route"
        assert f"Ordine migliore (partenza e arrivo fissi): {TO} → {MI} → {GE} → {NI}." in out
        assert f"1. {TO} → {MI}" in out and f"3. {GE} → {NI}" in out
    asyncio.run(run())


def test_percorso_ordina_with_three_stops_is_a_plain_route(mock_http):
    async def run():
        mock_http.response = _trip([0, 1, 2])
        out = await REGISTRY["percorso"].handler(ToolContext(principal=ALICE),
                                                 {"tappe": [TO, GE, NI], "ordina": True})
        assert mock_http.requests[-1].url.path == "/route"
        assert "Ordine migliore" not in out
    asyncio.run(run())


def test_percorso_invalid_json_is_a_short_error(mock_http, monkeypatch):
    async def run():
        http.reset(httpx.MockTransport(lambda req: httpx.Response(200, content=b"<html>")))
        out = await REGISTRY["percorso"].handler(ToolContext(principal=ALICE), {"tappe": [TO, MI]})
        assert out.startswith("Valhalla:")
    asyncio.run(run())


def test_thin_spans_the_whole_line():
    from assist.tools import valhalla
    pts = [[i, i] for i in range(2106)]
    out = valhalla.thin(pts, 800)
    assert len(out) <= 800 and out[0] == [0, 0] and out[-1] == [2105, 2105]
    # evenly spread: no gap larger than the stride
    assert max(b[0] - a[0] for a, b in zip(out, out[1:])) <= 3


# ── SPEC §160: «casa» / «qui» as stops, the matrix for nearby_places ───────

HOME_LAT, HOME_LON = "45.1", "7.7"


def _home(monkeypatch):
    monkeypatch.setenv("WEATHER_HOME_LAT", HOME_LAT)
    monkeypatch.setenv("WEATHER_HOME_LON", HOME_LON)
    monkeypatch.setenv("WEATHER_HOME_NAME", "Testville")


def test_percorso_from_casa_uses_the_configured_home(mock_http, monkeypatch):
    _home(monkeypatch)

    async def run():
        mock_http.response = _trip([0, 1])
        out = await REGISTRY["percorso"].handler(ToolContext(principal=ALICE), {"tappe": ["casa", MI]})
        body = json.loads(mock_http.requests[-1].content)
        assert body["locations"][0]["lat"] == 45.1 and body["locations"][0]["lon"] == 7.7
        assert "Casa → 45.46,9.19" in out
        assert HOME_LAT + "," not in out          # the home is named, not printed
        # only Valhalla was asked: no geocoder saw the word «casa»
        assert all(r.url.host == "valhalla.test" for r in mock_http.requests)
    asyncio.run(run())


def test_percorso_casa_without_home_says_so(mock_http, monkeypatch):
    monkeypatch.delenv("WEATHER_HOME_LAT", raising=False)
    monkeypatch.delenv("WEATHER_HOME_LON", raising=False)

    async def run():
        out = await REGISTRY["percorso"].handler(ToolContext(principal=ALICE), {"tappe": ["Casa", MI]})
        assert "Casa non configurata" in out and mock_http.requests == []
    asyncio.run(run())


def test_percorso_qui_in_a_work_space_is_refused(mock_http, monkeypatch):
    import dataclasses
    _home(monkeypatch)
    worker = dataclasses.replace(ALICE, space=object())

    async def run():
        out = await REGISTRY["percorso"].handler(ToolContext(principal=worker), {"tappe": ["qui", MI]})
        assert "spazio di lavoro" in out and mock_http.requests == []
    asyncio.run(run())


def test_measured_position_never_goes_into_a_stored_map(mock_http, monkeypatch):
    from assist import here
    from assist.tools import valhalla
    stored = []

    async def fake_here(ctx, **kw):
        return here.Here(41.9, 12.5, "phone", 3.0, 10.0)

    async def fake_map(ctx, content):
        stored.append(content)
        return " [mappa](link)"
    monkeypatch.setattr(valhalla.here_mod, "here", fake_here)
    monkeypatch.setattr(valhalla, "_map", fake_map)

    async def run():
        mock_http.response = _trip([0, 1])
        out = await REGISTRY["percorso"].handler(ToolContext(principal=ALICE),
                                                 {"tappe": ["qui", MI], "mappa": True})
        assert "Posizione attuale → 45.46,9.19" in out and "41.9" not in out
        assert "Mappa non salvata" in out and stored == []
        # a named place still gets its map
        await REGISTRY["percorso"].handler(ToolContext(principal=ALICE), {"tappe": [TO, MI], "mappa": True})
        assert len(stored) == 1
    asyncio.run(run())


def test_isocrona_from_casa(mock_http, monkeypatch):
    _home(monkeypatch)

    async def run():
        mock_http.response = {"features": [{"geometry": {"type": "Polygon", "coordinates": [
            [[7.6, 45.0], [7.8, 45.0], [7.8, 45.2], [7.6, 45.2], [7.6, 45.0]]]}}]}
        out = await REGISTRY["isocrona"].handler(ToolContext(principal=ALICE), {"luogo": "a casa"})
        assert "da Casa arrivi" in out
    asyncio.run(run())


def test_matrix_minutes(mock_http):
    from types import SimpleNamespace

    from assist.tools import valhalla
    places = [SimpleNamespace(lat=45.08, lon=7.69), SimpleNamespace(lat=45.06, lon=7.66)]

    async def run():
        mock_http.response = {"sources_to_targets": [[
            {"from_index": 0, "to_index": 1, "time": 1803}, {"from_index": 0, "to_index": 0, "time": 1053}]]}
        assert await valhalla.matrix_minutes(45.07, 7.68, places, "walk") == [18, 30]
        body = json.loads(mock_http.requests[-1].content)
        assert mock_http.requests[-1].url.path == "/sources_to_targets"
        assert body["costing"] == "pedestrian" and len(body["targets"]) == 2
        # a place off the road graph: no number rather than a wrong one
        mock_http.response = {"sources_to_targets": [[
            {"from_index": 0, "to_index": 0, "time": None}, {"from_index": 0, "to_index": 1, "time": 5}]]}
        assert await valhalla.matrix_minutes(45.07, 7.68, places, "drive") is None
        mock_http.down = True
        assert await valhalla.matrix_minutes(45.07, 7.68, places, "walk") is None
    asyncio.run(run())


def test_matrix_minutes_off_without_valhalla(monkeypatch):
    from types import SimpleNamespace

    from assist.tools import valhalla
    monkeypatch.setenv("VALHALLA_URL", "")
    config.reset()
    assert asyncio.run(valhalla.matrix_minutes(1, 2, [SimpleNamespace(lat=1, lon=2)], "walk")) is None
    config.reset()
