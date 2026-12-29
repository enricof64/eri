# SPDX-License-Identifier: MPL-2.0
"""Sezioni «servizi» (app_routes_services): Finanza, Salute, Wiki, Meteo.
Scope, sola lettura, chiavi che restano sul server, forma delle risposte."""
import json

import httpx
import pytest

from conftest import bearer
from assist import services_app


@pytest.fixture(autouse=True)
def _reset(fake):
    services_app.reset_cache()
    services_app._WX.clear()
    yield
    services_app.reset_cache()


def _tok(fake, scope="erin+family", allowed=("erin", "family"), tok="sbmcp_e"):
    fake.add_token(tok, scope, list(allowed))
    return bearer(tok)


# ── Finanza ─────────────────────────────────────────────────────────────────
OVERVIEW = {"user_id": "erin", "totale": 1500.0, "as_of": "2026-10-06", "as_of_piu_vecchia": "2026-10-01",
            "conti": [{"id": "a1", "nome": "Conto", "gruppo": "Liquidità", "valuta": "EUR", "valore": 1000.0, "as_of": "2026-10-06"},
                      {"id": "a2", "nome": "PEA", "gruppo": "Investimenti", "valuta": "EUR", "valore": 500.0, "as_of": "2026-10-01"}],
            "per_gruppo": [{"gruppo": "Liquidità", "valore": 1000.0}, {"gruppo": "Investimenti", "valore": 500.0}]}


def _wealthfolio(fake, hist_a2_status=200):
    seen = {"login": 0, "hist": []}
    fake.routes["GET mem0/v1/finance/overview"] = lambda r: httpx.Response(200, json=OVERVIEW)
    fake.routes["GET mem0/v1/internal/connections/wealthfolio"] = lambda r: httpx.Response(
        200, json={"scope": "per_user", "users": {"erin": {"url": "http://wf:8088", "password": "PWD"}}})

    def login(r):
        seen["login"] += 1
        assert json.loads(r.content) == {"password": "PWD"}
        return httpx.Response(200, headers={"set-cookie": "wf_session=abc; Path=/"})
    fake.routes["POST wf/api/v1/auth/login"] = login

    def hist(r):
        aid = r.url.params["accountId"]
        seen["hist"].append(aid)
        assert r.headers["cookie"] == "wf_session=abc"
        if aid == "a2" and hist_a2_status != 200:
            return httpx.Response(hist_a2_status)
        rows = {"a1": [("2026-01-01", 800), ("2026-09-01", 900), ("2026-10-06", 1000)],
                "a2": [("2025-12-01", 400), ("2026-10-01", 500)]}[aid]
        return httpx.Response(200, json=[{"valuationDate": d, "totalValue": v, "fxRateToBase": 1.0} for d, v in rows])
    fake.routes["GET wf/api/v1/valuations/history"] = hist
    return seen


def test_finance_overview_and_history(client, fake):
    h = _tok(fake)
    seen = _wealthfolio(fake)
    d = client.get("/v1/app/finance?history_days=400", headers=h).json()
    assert d["total"] == 1500.0 and d["as_of_oldest"] == "2026-10-01"
    assert [a["name"] for a in d["accounts"]] == ["Conto", "PEA"]
    # riporto in avanti: il 2026-01-01 a2 vale ancora 400 (ultima nota)
    pts = {p["date"]: p["value"] for p in d["history"]}
    assert pts["2026-01-01"] == 1200 and pts["2026-09-01"] == 1300 and pts["2026-10-06"] == 1500
    assert d["change_30d"]["delta"] == 200
    assert sorted(seen["hist"]) == ["a1", "a2"]
    # nessuna credenziale nella risposta
    assert "PWD" not in json.dumps(d)
    # seconda chiamata: storia in cache, nessun nuovo login
    client.get("/v1/app/finance?history_days=400", headers=h)
    assert seen["login"] == 1 and len(seen["hist"]) == 2


def test_finance_history_failure_is_isolated(client, fake):
    h = _tok(fake)
    fake.routes["GET mem0/v1/finance/overview"] = lambda r: httpx.Response(200, json=OVERVIEW)
    fake.routes["GET mem0/v1/internal/connections/wealthfolio"] = lambda r: httpx.Response(
        200, json={"users": {}})
    d = client.get("/v1/app/finance", headers=h).json()
    assert d["total"] == 1500.0 and d["history"] == [] and "history_error" in d


def test_finance_partial_history_still_ok(client, fake):
    h = _tok(fake)
    _wealthfolio(fake, hist_a2_status=500)
    d = client.get("/v1/app/finance?history_days=400", headers=h).json()
    assert d["history"] and "history_error" not in d


def test_finance_out_of_scope_not_forwarded(client, fake):
    h = _tok(fake)
    _wealthfolio(fake)
    r = client.get("/v1/app/finance?user_id=cleo", headers=h)
    assert r.status_code == 403
    assert not any("finance" in p for p in fake.paths())


def test_finance_not_configured_is_404(client, fake):
    h = _tok(fake)
    fake.routes["GET mem0/v1/finance/overview"] = lambda r: httpx.Response(404, json={"detail": "x"})
    r = client.get("/v1/app/finance", headers=h)
    assert r.status_code == 404 and r.json()["error"]["code"] == "finance.not_configured"


def test_finance_wrapper_switched_off_says_so_and_calls_nothing(client, fake, monkeypatch):
    monkeypatch.setenv("FINANCE_WEALTHFOLIO_ENABLED", "0")
    h = _tok(fake)
    _wealthfolio(fake)
    r = client.get("/v1/app/finance", headers=h)
    assert r.status_code == 404 and r.json()["error"]["code"] == "finance.source_off"
    assert not any("finance" in p or "connections/wealthfolio" in p for p in fake.paths())


def test_net_worth_series_downsample_keeps_last():
    pts = [{"date": f"2026-01-{i:02d}", "value": i} for i in range(1, 32)]
    out = services_app._downsample(pts, 10)
    assert len(out) == 10 and out[-1] == pts[-1] and out[0] == pts[0]


# ── Salute ──────────────────────────────────────────────────────────────────
def test_health_shape_and_scope(client, fake):
    h = _tok(fake)
    got = []

    def wear(r):
        got.append(dict(r.url.params))
        return httpx.Response(200, json={"user_id": "erin", "categorie": ["recovery"],
                                         "ultimi": {"recovery": {"valore": 76, "quando": "2026-10-07T07:00:00Z", "provider": "whoop",
                                                                 "componenti": {"hrv_rmssd_milli": 34.4}}},
                                         "serie": {"recovery": [{"valore": 76, "quando": "2026-10-07T07:00:00Z", "componenti": {}}]}})
    fake.routes["GET mem0/v1/health/wearables"] = wear
    d = client.get("/v1/app/health?limit=7", headers=h).json()
    assert d["latest"]["recovery"]["value"] == 76
    assert d["latest"]["recovery"]["components"]["hrv_rmssd_milli"] == 34.4
    assert got[0] == {"user_id": "erin", "limit": "7"}
    assert client.get("/v1/app/health?user_id=assistant", headers=h).status_code == 403


# ── Wiki ────────────────────────────────────────────────────────────────────
def _siyuan(fake):
    sent = []
    fake.routes["GET mem0/v1/internal/connections/siyuan"] = lambda r: httpx.Response(
        200, json={"scope": "shared", "config": {"url": "http://siyuan:6806", "token": "SYTOK"}})
    fake.routes["GET mem0/v1/siyuan/notebooks"] = lambda r: httpx.Response(200, json={"notebooks": [
        {"id": "20260101000000-aaaaaaa", "name": "Casa", "owner_id": None},
        {"id": "20260101000000-bbbbbbb", "name": "Projects", "owner_id": "family"},
        {"id": "20260101000000-ccccccc", "name": "Cleo", "owner_id": "cleo"},
        {"id": "20260101000000-ddddddd", "name": "Assistant", "owner_id": "assistant"}]})

    def sy(name):
        def f(r):
            assert r.headers["authorization"] == "Token SYTOK"
            sent.append((name, json.loads(r.content)))
            return httpx.Response(200, json={"code": 0, "data": DATA[name]})
        return f
    DATA = {
        "ls": {"files": [{"id": "20260101000001-xxxxxxx", "name": "Manuale", "path": "/20260101000001-xxxxxxx.sy", "subFileCount": 3}]},
        "search": {"blocks": [
            {"box": "20260101000000-aaaaaaa", "rootID": "20260101000001-xxxxxxx", "content": "<mark>Olio</mark> motore",
             "hPath": "/Manuale/Olio motore", "children": [{"type": "NodeParagraph", "content": "cambiare l'<mark>olio</mark>"}]},
            {"box": "20260101000000-ccccccc", "rootID": "20260101000002-yyyyyyy", "content": "Segreto di Cleo", "hPath": "/x"}]},
        "info": {"box": "20260101000000-ccccccc", "rootTitle": "Segreto"},
    }
    for path, name in (("filetree/listDocsByPath", "ls"), ("search/fullTextSearchBlock", "search"),
                       ("block/getBlockInfo", "info")):
        fake.routes[f"POST siyuan/api/{path}"] = sy(name)
    fake.routes["POST siyuan/api/export/exportMdContent"] = lambda r: httpx.Response(
        200, json={"code": 0, "data": {"hPath": "/x", "content": "# testo"}})
    return sent, DATA


def test_wiki_notebooks_filtered_by_owner(client, fake):
    _siyuan(fake)
    h = _tok(fake)
    names = [n["name"] for n in client.get("/v1/app/wiki/notebooks", headers=h).json()["notebooks"]]
    assert names == ["Assistant", "Casa", "Projects"]          # niente taccuino di Cleo
    # Cleo (scope senza il primario): solo il suo e quello di famiglia
    hc = _tok(fake, "cleo+family", ("cleo", "family"), tok="sbmcp_c")
    names = [n["name"] for n in client.get("/v1/app/wiki/notebooks", headers=hc).json()["notebooks"]]
    assert names == ["Cleo", "Projects"]


def test_wiki_search_drops_foreign_notebooks_and_cleans_marks(client, fake):
    _siyuan(fake)
    h = _tok(fake)
    res = client.get("/v1/app/wiki/search?q=olio", headers=h).json()["results"]
    assert len(res) == 1
    assert res[0]["title"] == "Olio motore" and res[0]["snippet"] == "cambiare l'olio"


def test_wiki_doc_of_foreign_notebook_is_404(client, fake):
    sent, _ = _siyuan(fake)
    h = _tok(fake)
    r = client.get("/v1/app/wiki/doc/20260101000002-yyyyyyy", headers=h)
    assert r.status_code == 404
    assert not any(n == "export" for n, _ in sent)


def test_wiki_docs_listing_and_validation(client, fake):
    sent, _ = _siyuan(fake)
    h = _tok(fake)
    d = client.get("/v1/app/wiki/docs?notebook=20260101000000-aaaaaaa", headers=h).json()
    assert d["docs"][0]["name"] == "Manuale" and d["docs"][0]["children"] == 3
    assert client.get("/v1/app/wiki/docs?notebook=20260101000000-ccccccc", headers=h).status_code == 404
    assert client.get("/v1/app/wiki/docs?notebook=20260101000000-aaaaaaa&path=/../etc", headers=h).status_code == 422
    assert client.get("/v1/app/wiki/doc/not-an-id", headers=h).status_code == 422
    # sola lettura: nessuna API di scrittura chiamata
    assert all(not p.endswith(("updateBlock", "appendBlock", "createDocWithMd", "removeDocByID")) for p in fake.paths())


# ── Meteo ───────────────────────────────────────────────────────────────────
def _meteo(fake):
    seen = []

    def f(r):
        seen.append(dict(r.url.params))
        return httpx.Response(200, json={
            "current": {"temperature_2m": 14.2, "apparent_temperature": 12.0, "weather_code": 3, "wind_speed_10m": 9, "is_day": 1},
            "daily": {"time": ["2026-10-07"], "weather_code": [61], "temperature_2m_max": [16],
                      "temperature_2m_min": [9], "precipitation_probability_max": [70]}})
    fake.routes["GET api.open-meteo.com/v1/forecast"] = f
    return seen


def test_weather_uses_recent_location(client, fake):
    h = _tok(fake)
    seen = _meteo(fake)
    fake.routes["GET mem0/v1/location/current"] = lambda r: httpx.Response(200, json={
        "found": True, "lat": 48.87, "lon": 2.31, "place": "Paris, Île-de-France", "age_seconds": 600})
    d = client.get("/v1/app/weather", headers=h).json()
    assert d["source"] == "location" and d["place"] == "Paris"
    assert d["current"]["text"] == "coperto" and d["daily"][0]["rain_pct"] == 70
    assert seen[0]["latitude"] == "48.87"


def test_weather_falls_back_home_when_location_old(client, fake):
    h = _tok(fake)
    _meteo(fake)
    fake.routes["GET mem0/v1/location/current"] = lambda r: httpx.Response(200, json={
        "found": True, "lat": 1, "lon": 1, "age_seconds": 3 * 86400})
    d = client.get("/v1/app/weather", headers=h).json()
    assert d["source"] == "home" and d["place"] == "Springfield"


def test_downsample_has_no_duplicates():
    pts = [{"date": f"d{i:03d}", "value": i} for i in range(179)]
    out = services_app._downsample(pts, 120)
    assert len({p["date"] for p in out}) == len(out) <= 120 and out[-1] == pts[-1]


def test_wiki_siyuan_source_off_advertises_nothing_and_never_calls_siyuan(client, fake, monkeypatch):
    sent, _ = _siyuan(fake)
    monkeypatch.setenv("WIKI_SIYUAN_SOURCE", "off")
    h = _tok(fake)
    assert client.get("/v1/app/wiki/notebooks", headers=h).json() == {"notebooks": []}
    assert client.get("/v1/app/wiki/docs?notebook=20260101000000-aaaaaaa", headers=h).json()["docs"] == []
    assert client.get("/v1/app/wiki/search?q=olio", headers=h).json()["results"] == []
    assert client.get("/v1/app/wiki/doc/20260101000001-xxxxxxx", headers=h).status_code == 404
    assert sent == []


def test_wiki_siyuan_source_defaults_on(client, fake, monkeypatch):
    monkeypatch.delenv("WIKI_SIYUAN_SOURCE", raising=False)
    _siyuan(fake)
    assert client.get("/v1/app/wiki/notebooks", headers=_tok(fake)).json()["notebooks"]


# ── V2-C3: a `reader` grant never reaches the grantor's LIVE personal services ──
LIVE_ROUTES = ["/v1/app/finance", "/v1/app/health", "/v1/app/photos/days",
               "/v1/app/photos/day/2026-10-05",
               "/v1/app/photos/thumb/0f0e5c3e-1111-2222-3333-444455556666",
               "/v1/app/birthdays", "/v1/app/calendar", "/v1/app/contacts",
               "/v1/app/contacts/1", "/v1/app/today"]


@pytest.mark.parametrize("path", LIVE_ROUTES)
def test_reader_grant_does_not_reach_live_services(client, fake, path):
    # bob holds a reader grant on alice: alice is in his scope, so `ensure` passes
    h = _tok(fake, scope="bob+alice", allowed=("bob", "alice"), tok="sbmcp_bob")
    n = len(fake.calls)
    r = client.get(path + "?user_id=alice", headers=h)
    assert r.status_code == 403 and r.json()["error"]["code"] == "scope.own_service"
    assert len(fake.calls) == n or all("alice" not in str(c.url) for c in fake.calls[n:])
    # the unfiltered call still addresses bob himself, never alice
    fake.calls.clear()
    client.get(path, headers=h)
    assert all(c.url.params.get("user_id") in (None, "bob") for c in fake.calls
               if c.url.path.startswith("/v1/") and "user_id" in c.url.params)


def test_shared_group_calendar_and_own_calendar_still_work(client, fake):
    # erin is a member of `family` (default registry): the shared calendar and her own stay reachable
    fake.routes["GET mem0/v1/calendar/events"] = lambda r: httpx.Response(
        200, json={"events": [], "user_id": r.url.params["user_id"]})
    h = _tok(fake)
    assert client.get("/v1/app/calendar?user_id=family", headers=h).status_code == 200
    assert client.get("/v1/app/calendar", headers=h).status_code == 200
    # a reader grant on another person (cleo is in scope) is NOT enough for her live calendar
    r = client.get("/v1/app/calendar?user_id=cleo", headers=_tok(fake, scope="erin+cleo", allowed=("erin", "cleo"), tok="sbmcp_g"))
    assert r.status_code == 403 and r.json()["error"]["code"] == "scope.own_service"
