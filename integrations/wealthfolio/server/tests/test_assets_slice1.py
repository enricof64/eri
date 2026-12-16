# SPDX-License-Identifier: MPL-2.0
"""SPEC 922 slice 1: the per-asset read of the wrapper. Read only, flag-gated, a pass-through of Wealthfolio. Everything invented."""
import json

import pytest
from conftest import ALICE, BOB, TODAY

from finance_agent.view import contract as C

P = "/app/view/v1"


def _asset(i, kind, name, mode="MANUAL"):
    return {"id": i, "kind": kind, "name": name, "displayCode": name[:4].upper(), "quoteMode": mode, "quoteCcy": "EUR", "isActive": True}


def _quote(v, day, ccy="EUR"):
    return {"close": v, "timestamp": day + "T00:00:00Z", "currency": ccy}


@pytest.fixture
def world(fake):
    fake.assets += [
        _asset("p1", "PROPERTY", "Seaside flat"), _asset("p2", "PROPERTY", "City garage"),
        _asset("v1", "VEHICLE", "Old van"), _asset("c1", "COLLECTIBLE", "Dive watch"), _asset("c2", "COLLECTIBLE", "Field watch"),
        _asset("l1", "LIABILITY", "Mortgage Alpha"), _asset("n1", "PROPERTY", "Empty plot"),
        {**_asset("c3", "COLLECTIBLE", "Sold chrono"), "isActive": False}]
    fake.latest.update({"p1": _quote(250000, "2026-09-30"), "p2": _quote(18000.5, "2026-10-01"), "v1": _quote(6000, "2026-03-01"),
                        "c1": _quote(4200, "2026-10-05"), "c2": _quote(900, "2026-10-05", "CHF"), "l1": _quote(-80000, "2026-10-10"),
                        "c3": _quote(1000, "2026-10-05")})
    return fake


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setenv("FINANCE_VIEW_ENABLED", "1")
    monkeypatch.setenv("FINANCE_ASSETS_ENABLED", "1")


def test_each_asset_is_listed_apart_with_value_date_and_staleness(client, world, on):
    r = client.get(P + "/assets")
    assert r.status_code == 200, r.text
    d = C.Assets.model_validate(r.json())
    by = {a.name: a for a in d.assets}
    assert set(by) == {"Seaside flat", "City garage", "Empty plot", "Old van", "Dive watch", "Field watch", "Sold chrono"}
    assert by["City garage"].category == "real_estate" and by["City garage"].value == 18000.5
    assert by["City garage"].value_as_of.isoformat() == "2026-10-01" and by["City garage"].provider_kind == "PROPERTY"
    assert by["Old van"].category == "vehicle" and by["Old van"].stale and by["Old van"].stale_days > 90
    assert not by["Dive watch"].stale and by["Dive watch"].value_source == "manual" and by["Dive watch"].value_kind == "declared"
    assert by["Field watch"].currency == "CHF"
    assert by["Sold chrono"].status == "archived"
    assert by["Empty plot"].value is None and by["Empty plot"].stale and by["Empty plot"].value_source is None
    assert all(a.owners == [] and a.my_share_percent is None and a.subtype is None for a in d.assets)   # nothing the provider does not say
    assert "Mortgage Alpha" not in by and "World ETF" not in by          # liabilities and investments are not assets here
    cur = {t.currency: t for t in d.totals}
    assert cur["CHF"].value == 900 and cur["EUR"].count == 5 and len(d.totals) == 2     # currencies never mixed
    assert any("no valuation" in w for w in d.meta.warnings) and d.meta.capabilities["assets"] is True


def test_filters_and_the_one_asset_route(client, world, on):
    r = client.get(P + "/assets", params={"category": "vehicle"})
    assert [a["name"] for a in r.json()["assets"]] == ["Old van"]
    assert [a["name"] for a in client.get(P + "/assets", params={"status": "archived"}).json()["assets"]] == ["Sold chrono"]
    assert client.get(P + "/assets", params={"category": "nonsense"}).status_code == 400
    one = client.get(P + "/assets/p2")
    C.AssetDetail.model_validate(one.json())
    assert one.json()["asset"]["name"] == "City garage"
    assert client.get(P + "/assets/ast-bond").status_code == 404         # an investment is not an asset of this surface
    assert "asset_not_found" in client.get(P + "/assets/zzz").json()["detail"]


def test_liabilities_with_the_residual(client, world, on):
    r = client.get(P + "/liabilities")
    d = C.Liabilities.model_validate(r.json())
    assert [(x.name, x.principal_residual, x.source) for x in d.liabilities] == [("Mortgage Alpha", 80000.0, "wealthfolio")]
    assert d.totals[0].value == 80000.0 and "link to a property" in d.basis.note


def test_flag_off_means_404_no_capability_and_patrimonio_is_unchanged(client, world, monkeypatch):
    monkeypatch.setenv("FINANCE_VIEW_ENABLED", "1")
    monkeypatch.delenv("FINANCE_ASSETS_ENABLED", raising=False)
    for path in ("/assets", "/assets/p1", "/liabilities"):
        r = client.get(P + path)
        assert r.status_code == 404 and "FINANCE_ASSETS_ENABLED" in r.json()["detail"]
    caps = client.get(P + "/status").json()["capabilities"]
    assert "assets" not in caps and "liabilities" not in caps
    off = client.get("/patrimonio").text
    assert "Seaside" not in off and "uno per uno" not in off
    assert client.get("/patrimonio", params={"cerca": "garage"}).text == off          # the filter does nothing while the flag is off


def test_capability_appears_with_the_flag_and_no_tool_name_is_added(client, world, on):
    caps = client.get(P + "/status").json()["capabilities"]
    assert caps["assets"] is True and caps["liabilities"] is True
    from finance_agent.app import app
    app.openapi_schema = None
    try:
        doc = app.openapi()
        names = {op["operationId"] for item in doc["paths"].values() for op in item.values()}
        assert "beni" not in names and len(names) == 53                           # the cap on tool names is not touched
        assert len(doc["paths"]["/patrimonio"]["get"]["summary"]) <= 500
    finally:
        app.openapi_schema = None


def test_not_linked_person_is_refused(client, world, on):
    assert client.get(P + "/assets", headers=BOB).status_code == 401


def test_patrimonio_lists_each_item_when_enabled(client, world, on):
    t = client.get("/patrimonio").text
    assert "Patrimonio netto" in t                                   # the existing answer is still there
    for name in ("Seaside flat", "City garage", "Old van", "Dive watch", "Field watch", "Mortgage Alpha"):
        assert name in t, name
    assert "80.000" in t and "18.000" in t and "⚠ vecchia" in t and len(t) <= 4200
    assert "Sold chrono" in t                                        # archived ones are listed, the row says nothing hidden


def test_cerca_answers_per_item(client, world, on):
    g = client.get("/patrimonio", params={"cerca": "garage"}).text
    assert "City garage" in g and "18.000" in g and "Seaside" not in g and "Mortgage" not in g and "Patrimonio netto" not in g
    m = client.get("/patrimonio", params={"cerca": "mortgage"}).text
    assert "Mortgage Alpha" in m and "80.000" in m and "Old van" not in m
    w = client.get("/patrimonio", params={"cerca": "boat"}).text
    assert "non dire che non esiste" in w
    watches = client.get("/patrimonio", params={"cerca": "watch"}).text
    assert "Dive watch" in watches and "Field watch" in watches


def test_a_refused_read_is_one_line_and_never_breaks_patrimonio(client, world, on, monkeypatch):
    from finance_agent.wealthfolio import Wealthfolio, WealthfolioError

    async def boom(self):
        raise WealthfolioError(500, "x")
    monkeypatch.setattr(Wealthfolio, "assets", boom)
    t = client.get("/patrimonio").text
    assert "Patrimonio netto" in t and "non disponibile" in t


def test_nothing_is_ever_written(client, world, on):
    client.get(P + "/assets"), client.get(P + "/liabilities"), client.get("/patrimonio", params={"cerca": "van"})
    assert not world.quotes and not world.imported and not world.edited and not world.deleted and not world.profile_puts


def test_read_only_wrapper_has_no_write_methods():
    from finance_agent.view.adapters import ReadOnlyWealthfolio
    ro = ReadOnlyWealthfolio(object())
    for name in ("put_manual_quote", "do_import", "put", "delete"):
        with pytest.raises(AttributeError):
            getattr(ro, name)
