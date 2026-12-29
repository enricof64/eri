# SPDX-License-Identifier: MPL-2.0
"""SPEC 922 routes: native mode answers (no more 501), the wrapper is completed by the sidecar, flag off is 404, privacy between people."""
import asyncio
import json

import pytest
from conftest import ALICE, BOB, TODAY
from native_fixtures import CAROL, seed

from finance_agent.assets.store import MemoryAssets
from finance_agent.native.store import MemoryStore
from finance_agent.view import contract as C

P = "/app/view/v1"
DAVE = {"X-Brain-User": "dave", "X-Brain-Connectors": ""}


def run(c):
    return asyncio.run(c)


@pytest.fixture
def env(client, monkeypatch):
    from finance_agent import app as appmod
    monkeypatch.setenv("FINANCE_VIEW_ENABLED", "1")
    monkeypatch.setenv("FINANCE_ASSETS_ENABLED", "1")
    monkeypatch.setenv("FINANCE_NATIVE_ENABLED", "1")
    monkeypatch.setenv("FINANCE_NATIVE_USERS", "carol,dave")
    store = run(seed(MemoryStore()))
    appmod.app.state.native_store = store
    appmod.app.state.assets_store = MemoryAssets()
    appmod.app.state.assets_store_ready = True
    yield client
    for k in ("native_store", "assets_store", "assets_store_ready", "assets_documents"):
        if hasattr(appmod.app.state, k):
            delattr(appmod.app.state, k)


def op(c, name, args, headers=CAROL, path="write", status=200):
    r = c.post(f"{P}/assets/{path}", json={"operation": name, "args": args, "via": "screen"}, headers=headers)
    assert r.status_code == status, (name, r.status_code, r.text[:300])
    return r.json()


def make(c, headers=CAROL, **kw):
    op(c, "asset_create", {"name": "Seaside flat", "category": "real_estate", "currency": "EUR", **kw}, headers)
    return next(a for a in c.get(P + "/assets", headers=headers).json()["assets"] if a["name"] == kw.get("name", "Seaside flat"))


def test_native_mode_answers_instead_of_501(env):
    c = env
    d = c.get(P + "/assets", headers=CAROL)
    assert d.status_code == 200 and C.Assets.model_validate(d.json()).assets == []
    a = make(c, value=250000, value_date="2026-09-30", subtype="residence_primary", review_interval_days=180)
    assert a["value"] == 250000 and a["value_source"] == "manual" and a["scope"] == "person:carol" and a["my_share_percent"] == 100
    one = c.get(f"{P}/assets/{a['id']}", headers=CAROL)
    C.AssetDetail.model_validate(one.json())
    assert one.json()["asset"]["subtype"] == "residence_primary"
    tot = c.get(P + "/assets", headers=CAROL).json()
    assert tot["totals"] == [{"currency": "EUR", "value": 250000.0, "count": 1}] and "Seaside flat (2026-09-30)" in tot["basis"]["includes"]
    assert tot["meta"]["capabilities"]["asset_valuations"] is True and tot["meta"]["provider"] == "eri"
    caps = c.get(P + "/status", headers=CAROL).json()["capabilities"]
    assert caps["assets"] is True


def test_valuation_history_equity_and_the_loans_of_the_native_accounts(env):
    c = env
    a = make(c, value=300000, value_date="2026-10-01")
    op(c, "asset_set_value", {"asset": a["id"], "amount": 320000, "date": "2026-10-10", "note": "agent visit"})
    h = c.get(f"{P}/assets/{a['id']}/valuations", headers=CAROL)
    d = C.AssetValuations.model_validate(h.json())
    assert [v.amount for v in d.valuations] == [320000, 300000] and all(v.accepted for v in d.valuations)
    op(c, "asset_link_liability", {"asset": a["id"], "liability": "acc-loan", "allocation_percent": 50})
    got = c.get(f"{P}/assets/{a['id']}", headers=CAROL).json()["asset"]
    assert got["debt"] == 45000.0 and got["equity"] == 275000.0 and got["ltv"] == pytest.approx(14.06, abs=0.01)
    lv = C.Liabilities.model_validate(c.get(P + "/liabilities", headers=CAROL).json())
    assert [(x.name, x.principal_residual, x.source, x.asset_ids) for x in lv.liabilities] == [("Home loan", 90000.0, "manual", [a["id"]])]


def test_prepare_returns_a_preview_and_a_revision_and_write_refuses_a_stale_one(env):
    c = env
    a = make(c)
    p = op(c, "asset_set_value", {"asset": a["id"], "amount": 5000, "date": "2026-10-01"}, path="prepare")
    assert p["rev"] and "5000" in p["preview"] and "Seaside" not in p["preview"]
    op(c, "asset_set_value", {"asset": a["id"], "amount": 6000, "date": "2026-10-02"})
    r = c.post(f"{P}/assets/write", json={"operation": "asset_set_value", "args": {**p["args"], "rev": p["rev"]}, "via": "card"}, headers=CAROL)
    assert r.status_code == 409
    assert c.post(f"{P}/assets/write", json={"operation": "nope", "args": {}}, headers=CAROL).status_code == 422
    assert c.post(f"{P}/assets/write", json={"operation": "asset_set_value", "args": {"asset": "ast_x", "amount": 1}}, headers=CAROL).status_code == 404


def test_a_person_never_sees_or_touches_another_persons_asset(env):
    c = env
    a = make(c)
    assert c.get(f"{P}/assets/{a['id']}", headers=DAVE).status_code == 404
    assert c.get(P + "/assets", headers=DAVE).json()["assets"] == []
    for path in ("valuations", "profitability", "return", "transactions", "documents"):
        assert c.get(f"{P}/assets/{a['id']}/{path}", headers=DAVE).status_code == 404, path
    op(c, "asset_set_value", {"asset": a["id"], "amount": 1}, DAVE, status=404)
    op(c, "asset_delete", {"asset": a["id"]}, DAVE, status=404)
    assert len(c.get(P + "/assets", headers=CAROL).json()["assets"]) == 1


def test_a_co_owned_asset_is_visible_to_both_owners_with_their_own_share(env):
    c = env
    make(c, name="Family flat", value=200000, value_date="2026-10-01", owners=[{"person": "carol", "share_percent": 60}, {"person": "dave", "share_percent": 40}])
    mine = c.get(P + "/assets", headers=CAROL).json()["assets"][0]
    his = c.get(P + "/assets", headers=DAVE).json()["assets"][0]
    assert (mine["value"], mine["my_share_percent"], mine["value_total"]) == (120000.0, 60.0, 200000.0)
    assert (his["value"], his["my_share_percent"]) == (80000.0, 40.0) and mine["scope"] == "joint:carol+dave"


def test_profitability_counts_only_confirmed_movements(env):
    c = env
    a = make(c, subtype="rental", rental={"rent_expected_monthly": 950, "lease_start": "2026-08-01"}, value=100000, value_date="2026-10-01",
             purchase={"price": 90000, "down_payment": 30000})
    rows = c.get(f"{P}/accounts/acc-main/bank", headers=CAROL).json()
    ids = [t["id"] for g in rows["days"] for t in g["items"] if "RENT AGENCY" in t["description"]]
    assert len(ids) == 3
    # the invented «rent agency» outflow is a cost for this test: link two as maintenance, leave the third proposed
    op(c, "asset_link_transaction", {"asset": a["id"], "transactions": ids[:2], "cost_kind": "maintenance"})
    r = c.get(f"{P}/assets/{a['id']}/profitability", params={"from": "2026-01-01", "to": "2026-12-31"}, headers=CAROL)
    d = C.AssetProfitability.model_validate(r.json())
    assert d.costs_by_kind == {"maintenance": 1900.0} and d.rent_received == 0 and d.noi == -1900.0 and d.n_confirmed == 2
    assert d.gross_yield == 0 and d.reference == "value" and d.cash_base == "average_equity" and d.versus_expected == -1.0
    assert c.get(f"{P}/assets/{a['id']}/profitability?from=2026-12-01&to=2026-01-01", headers=CAROL).status_code == 422
    t = C.AssetTransactions.model_validate(c.get(f"{P}/assets/{a['id']}/transactions", headers=CAROL).json())
    assert t.n_confirmed == 2 and t.n_unconfirmed == 0 and all(x.amount == -950.0 for x in t.transactions)
    none = make(c, name="Empty plot")
    e = c.get(f"{P}/assets/{none['id']}/profitability", headers=CAROL).json()
    assert e["rent_received"] is None and e["noi"] is None and e["gross_yield"] is None and e["meta"]["warnings"]       # null, never zero


def test_the_return_route_joins_the_breakdown_the_typed_lines_and_the_movements(env):
    c = env
    a = make(c, subtype="rental", acquired_on="2025-01-01", purchase={"price": 100000, "lines": [{"kind": "notary", "amount": 3000}, {"kind": "furniture", "amount": None}]})
    op(c, "asset_line_set", {"asset": a["id"], "section": "income", "kind": "rent_short", "amount": 400, "date": "2025-01-10", "every": "month", "until": "2025-06-30"})
    op(c, "asset_line_set", {"asset": a["id"], "section": "income", "kind": "rent", "amount": 700, "date": "2025-07-05", "every": "month"})
    op(c, "asset_line_set", {"asset": a["id"], "section": "cost", "kind": "condominium", "amount": 150, "date": "2025-01-15", "every": "quarter"})
    d = C.AssetReturn.model_validate(c.get(f"{P}/assets/{a['id']}/return", headers=CAROL).json())
    assert d.acquisition.total == 103000.0 and d.acquisition.complete is False and d.acquisition.missing == ["furniture"]
    assert d.n_lines == 3 and d.income_by_kind["rent_short"] == 2400.0 and "rent" in d.income_by_kind and d.has_loan is False
    assert d.missing == ["property_tax", "insurance"] and d.avg_gross_yield is not None and d.by_year[0].year == 2025
    assert any("still to add" in w for w in d.meta.warnings)
    assert c.get(f"{P}/assets/{a['id']}/return", headers=DAVE).status_code == 404
    bare = make(c, name="Bare plot")
    e = c.get(f"{P}/assets/{bare['id']}/return", headers=CAROL).json()
    assert e["avg_gross_yield"] is None and e["acquisition"]["total"] is None and e["income"] is None       # nothing known: never a yield


def test_documents_are_unavailable_without_a_reader_and_resolved_with_one(env):
    from finance_agent import app as appmod
    from finance_agent.assets import recon
    c = env
    a = make(c)
    op(c, "asset_link_document", {"asset": a["id"], "document": "paperless:7", "role": "invoice"})
    d = C.AssetDocuments.model_validate(c.get(f"{P}/assets/{a['id']}/documents", headers=CAROL).json())
    assert [(x.id, x.available) for x in d.documents] == [("paperless:7", False)]

    class Reader(recon.DocumentReader):
        async def refs(self, ids):
            return {"paperless:7": recon.DocRef("paperless:7", "Plumber invoice", None, 80.0)}
    appmod.app.state.assets_documents = Reader()
    d = C.AssetDocuments.model_validate(c.get(f"{P}/assets/{a['id']}/documents", headers=CAROL).json())
    assert d.documents[0].available and d.documents[0].amount == 80.0 and d.documents[0].state == "unpaid"
    r = C.Reconciliation.model_validate(c.get(f"{P}/assets/reconciliation", headers=CAROL).json())
    assert r.unpaid_documents == ["paperless:7"] and r.pairs == []


def test_flag_off_means_404_everywhere_and_nothing_new_in_status(client, monkeypatch):
    monkeypatch.setenv("FINANCE_VIEW_ENABLED", "1")
    monkeypatch.delenv("FINANCE_ASSETS_ENABLED", raising=False)
    for path in ("/assets", "/assets/x", "/assets/x/valuations", "/assets/x/profitability", "/assets/x/return", "/assets/x/transactions", "/assets/x/documents",
                 "/assets/reconciliation", "/assets/providers", "/liabilities"):
        r = client.get(P + path)
        assert r.status_code == 404 and "FINANCE_ASSETS_ENABLED" in r.json()["detail"], path
    for path in ("/assets/prepare", "/assets/write"):
        assert client.post(P + path, json={"operation": "asset_create", "args": {}}).status_code == 404
    caps = client.get(P + "/status").json()["capabilities"]
    assert not {"assets", "liabilities", "asset_valuations", "rental_profitability", "valuation_providers"} & set(caps)
    assert client.get("/native/assets").status_code == 404


def test_wrapper_without_a_store_is_exactly_slice_one(client, monkeypatch):
    monkeypatch.setenv("FINANCE_VIEW_ENABLED", "1")
    monkeypatch.setenv("FINANCE_ASSETS_ENABLED", "1")
    monkeypatch.delenv("FINANCE_NATIVE_PG_DSN", raising=False)
    monkeypatch.delenv("FINANCE_NATIVE_PG_DSN_FILE", raising=False)
    caps = client.get(P + "/status").json()["capabilities"]
    assert caps["assets"] is True and "asset_valuations" not in caps
    assert client.post(P + "/assets/write", json={"operation": "asset_create", "args": {}}).status_code == 503
    app_names = {op["operationId"] for item in __import__("finance_agent.app", fromlist=["app"]).app.openapi()["paths"].values() for op in item.values()}
    assert "native_assets" not in app_names


def test_the_visible_read_joins_the_tool_list_only_with_the_flag_and_a_store(client, monkeypatch):
    from finance_agent.app import app
    monkeypatch.setenv("FINANCE_VIEW_ENABLED", "1")

    def names():
        app.openapi_schema = None
        try:
            return {op["operationId"] for item in app.openapi()["paths"].values() for op in item.values()}
        finally:
            app.openapi_schema = None
    base = names()
    monkeypatch.setenv("FINANCE_ASSETS_ENABLED", "1")
    assert names() == base                                        # no store: byte-identical
    monkeypatch.setenv("FINANCE_NATIVE_PG_DSN", "postgresql://ignored")
    assert names() - base == {"native_assets"}


def test_the_visible_read_is_compact_text_and_never_invents(env):
    c = env
    a = make(c, value=1000, value_date="2026-10-01")
    t = c.get("/native/assets", headers=CAROL)
    assert t.status_code == 200 and "Seaside flat" in t.text and "1" in t.text and len(t.text) <= 4000
    assert "Seaside" not in c.get("/native/assets", headers=DAVE).text
    d = c.get("/native/assets", params={"view": "detail", "asset": "seaside"}, headers=CAROL).text
    assert "Seaside flat" in d
    miss = c.get("/native/assets", params={"view": "detail", "asset": "yacht"}, headers=CAROL).text
    assert "never say it does not exist" in miss
    assert c.get("/native/assets", params={"view": "bogus"}, headers=CAROL).status_code == 422
    assert "Home loan" in c.get("/native/assets", params={"view": "liabilities"}, headers=CAROL).text


def test_wrapper_sidecar_completes_the_wealthfolio_asset(client, fake, monkeypatch):
    from datetime import date

    from finance_agent import app as appmod
    from finance_agent.assets.model import AssetRec, Owner, Valuation
    monkeypatch.setenv("FINANCE_VIEW_ENABLED", "1")
    monkeypatch.setenv("FINANCE_ASSETS_ENABLED", "1")
    fake.assets += [{"id": "p1", "kind": "PROPERTY", "name": "Seaside flat", "quoteMode": "MANUAL", "quoteCcy": "EUR", "isActive": True},
                    {"id": "p2", "kind": "PROPERTY", "name": "City garage", "quoteMode": "MANUAL", "quoteCcy": "EUR", "isActive": True},
                    {"id": "l1", "kind": "LIABILITY", "name": "Mortgage Alpha", "quoteMode": "MANUAL", "quoteCcy": "EUR", "isActive": True}]
    fake.latest.update({"p1": {"close": 250000, "timestamp": "2026-09-30T00:00:00Z", "currency": "EUR"},
                        "p2": {"close": 18000, "timestamp": "2026-10-01T00:00:00Z", "currency": "EUR"},
                        "l1": {"close": -80000, "timestamp": "2026-10-10T00:00:00Z", "currency": "EUR"}})
    store = MemoryAssets()
    appmod.app.state.assets_store, appmod.app.state.assets_store_ready = store, True
    try:
        run(store.save_asset("alice", AssetRec("ast_side", "person:alice", "alice", "ignored", "real_estate", "EUR", subtype="rental", provider="wealthfolio",
                                               provider_asset_id="p1", owners=(Owner("alice", 50.0),), review_interval_days=30)))
        run(store.add_valuation("alice", Valuation("ast_side", date(2026, 10, 11), 300000.0, "EUR")))
        run(store.add_link("alice", __import__("finance_agent.assets.model", fromlist=["Link"]).Link("liability", "l1", "ast_side", "", 100.0)))
        run(store.save_asset("alice", AssetRec("ast_own", "person:alice", "alice", "Eri only", "other", "EUR", owners=(Owner("alice", 100.0),))))
        d = C.Assets.model_validate(client.get(P + "/assets", headers=ALICE).json())
        by = {a.name: a for a in d.assets}
        assert set(by) == {"Seaside flat", "City garage", "Eri only"}                    # the name is Wealthfolio's, the ERI-only asset is added
        f = by["Seaside flat"]
        assert (f.id, f.subtype, f.my_share_percent, f.value, f.value_total, f.provider_kind) == ("p1", "rental", 50.0, 150000.0, 300000.0, "PROPERTY")
        assert f.stale is False and f.stale_days == 1 and f.debt == 40000.0 and f.equity == 110000.0     # the sidecar value (11 Oct) beats the older Wealthfolio quote (30 Sep)
        g = by["City garage"]
        assert g.owners == [] and g.value == 18000 and g.debt is None               # no sidecar: slice-1 output untouched
        one = client.get(P + "/assets/p1", headers=ALICE)
        assert one.status_code == 200 and one.json()["asset"]["name"] == "Seaside flat"
        lv = {x.id: x for x in C.Liabilities.model_validate(client.get(P + "/liabilities", headers=ALICE).json()).liabilities}
        assert lv["l1"].asset_ids == ["p1"] and lv["l1"].principal_residual == 80000.0
    finally:
        del appmod.app.state.assets_store
        del appmod.app.state.assets_store_ready


def test_native_net_worth_includes_my_share_of_each_asset_and_names_them(env):
    c = env
    before = {t["view"]: t for t in c.get(P + "/net-worth?period=3M", headers=CAROL).json()["totals"]}
    make(c, value=100000, value_date="2026-10-01", owners=[{"person": "carol", "share_percent": 50}, {"person": "dave", "share_percent": 50}])
    make(c, name="Swiss watch", category="watch", currency="CHF", value=4000, value_date="2026-10-01")
    d = c.get(P + "/net-worth?period=3M", headers=CAROL).json()
    by = {t["view"]: t for t in d["totals"]}
    assert by["total"]["value"] == before["total"]["value"] + 50000 and by["net"]["value"] == before["net"]["value"] + 50000
    assert "Seaside flat" in by["total"]["basis"]["includes"] and "Swiss watch (other currency)" in by["total"]["basis"]["excludes"]
    assert by["financial"]["value"] == before["financial"]["value"]                                    # a flat is not a financial asset
    h = d["history"]
    assert h[-1]["net"] == by["net"]["value"] and h[0]["net"] == pytest.approx(by["net"]["value"] - d["change_abs"], abs=0.01)


def test_native_net_worth_is_unchanged_while_the_flag_is_off(env, monkeypatch):
    c = env
    make(c, value=100000, value_date="2026-10-01")
    on = c.get(P + "/net-worth", headers=CAROL).json()
    monkeypatch.delenv("FINANCE_ASSETS_ENABLED")
    off = c.get(P + "/net-worth", headers=CAROL).json()
    by = {t["view"]: t["value"] for t in off["totals"]}
    assert by["total"] == 17500 and by["net"] == -72500 and all(not x["key"].startswith("asset:") for x in off["components"])
    assert {t["view"]: t["value"] for t in on["totals"]}["total"] == 117500


def test_a_link_to_an_asset_reads_as_unavailable_unless_it_is_yours(env):
    c = env
    a = make(c, value=1000)
    ok = c.get(f"{P}/assets/resolve", params={"ids": f"{a['id']},ast_zzz"}, headers=CAROL).json()["assets"]
    assert ok[a["id"]] == {"available": True, "name": "Seaside flat", "category": "real_estate"} and ok["ast_zzz"] == {"available": False}
    other = c.get(f"{P}/assets/resolve", params={"ids": a["id"]}, headers=DAVE).json()["assets"]
    assert other[a["id"]] == {"available": False} and "Seaside" not in json.dumps(other) and "1000" not in json.dumps(ok)


def test_the_intake_hint_counts_only_the_callers_own_assets_and_never_names_one(env):
    c = env
    make(c, name="Seaside flat", value=1)
    make(c, name="Garage box", value=1)
    r = c.post(f"{P}/assets/intake-hint", json={"subject": "Insurance for the Seaside flat"}, headers=CAROL)
    assert r.json() == {"matches": 1}
    assert c.post(f"{P}/assets/intake-hint", json={"subject": "Insurance for the Seaside flat"}, headers=DAVE).json() == {"matches": 0}
    assert c.post(f"{P}/assets/intake-hint", json={"subject": "x" * 300}, headers=CAROL).status_code == 422


def test_paperless_documents_resolve_through_the_opt_in_adapter(env, tmp_path, monkeypatch):
    from finance_agent import app as appmod
    from finance_agent.assets import paperless
    c = env
    a = make(c)
    op(c, "asset_link_document", {"asset": a["id"], "document": "paperless:11", "role": "invoice"})
    tok = tmp_path / "tok"
    tok.write_text("secret-token")
    monkeypatch.setenv("FINANCE_ASSETS_PAPERLESS_URL", "http://paperless.test")
    monkeypatch.setenv("FINANCE_ASSETS_PAPERLESS_TOKEN_FILE", str(tok))
    assert paperless.from_env() is not None
    paths = []

    def handler(req):
        import httpx
        paths.append((req.url.path, req.headers.get("authorization")))
        if req.url.path == "/api/custom_fields/":
            return httpx.Response(200, json={"results": [{"id": 1, "name": "amount"}, {"id": 2, "name": "due_date"}]})
        return httpx.Response(200, json={"results": [{"id": 11, "title": "Plumber invoice", "created": "2026-10-01", "tags": [3],
                                                      "custom_fields": [{"field": 1, "value": "EUR80.50"}, {"field": 2, "value": "2026-10-20"}]}]})
    import httpx
    real = paperless.PaperlessReader
    monkeypatch.setattr(paperless, "PaperlessReader", lambda *a, **k: real(*a, transport=httpx.MockTransport(handler), **k))
    d = C.AssetDocuments.model_validate(c.get(f"{P}/assets/{a['id']}/documents", headers=CAROL).json())
    assert d.documents[0].available and d.documents[0].amount == 80.5 and str(d.documents[0].due_date) == "2026-10-20" and d.documents[0].title == "Plumber invoice"
    assert [p for p, _ in paths] == ["/api/custom_fields/", "/api/documents/"] and paths[0][1] == "Token secret-token"      # metadata only: no download, no preview
    assert "secret-token" not in json.dumps(d.model_dump(mode="json"))
    delattr(appmod.app.state, "assets_documents")
    monkeypatch.delenv("FINANCE_ASSETS_PAPERLESS_URL")
    assert paperless.from_env() is None
