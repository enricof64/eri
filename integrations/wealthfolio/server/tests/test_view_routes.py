# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §900: `/app/view/v1/*` over the fake Wealthfolio and the in-memory bank feed (people are fictional)."""
import pytest
from conftest import BOB

from finance_agent.view import contract as C
from finance_agent.view.adapters import ReadOnlyWealthfolio

PREFIX = "/app/view/v1"
ROUTES = ["/status", "/schema", "/net-worth", "/allocation", "/accounts", "/accounts/a-pea/investment", "/movers",
          "/goals", "/accounts/acc-alice/bank", "/cashflow", "/categories", "/sankey", "/recurring", "/budget",
          "/attention", "/overview"]


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setenv("FINANCE_VIEW_ENABLED", "1")


def get(client, path, model=None, **kw):
    r = client.get(PREFIX + path, **kw)
    assert r.status_code == 200, (path, r.status_code, r.text[:300])
    if model is not None:
        model.model_validate(r.json())
    return r.json()


def test_every_route_is_off_by_default(client, monkeypatch):
    monkeypatch.delenv("FINANCE_VIEW_ENABLED", raising=False)
    for p in ROUTES:
        assert client.get(PREFIX + p).status_code == 404, p


def test_the_routes_are_not_agent_tools(client):
    """Hidden from the OpenAPI document: the agent's tool list does not grow by a single operation."""
    doc = client.get("/openapi.json").json()
    assert not any("/app/view" in p for p in doc.get("paths", {}))


def test_status_says_what_the_person_can_see(client, on):
    d = get(client, "/status")
    assert d["enabled"] and d["contract_version"] == "1" and d["provider"] == "wealthfolio"
    assert d["capabilities"]["net_worth"] and d["capabilities"]["bank_feed"] and not d["capabilities"]["lots"]
    assert d["periods"][0] == "1D" and d["periods"][-1] == "ALL"


def test_net_worth_three_views_each_with_its_basis(client, on):
    d = get(client, "/net-worth?period=3M", C.NetWorth)
    by = {t["view"]: t for t in d["totals"]}
    assert by["total"]["value"] == 329000 and by["net"]["value"] == 229000 and by["financial"]["value"] == 20000
    for t in d["totals"]:
        assert t["basis"]["includes"] and t["basis"]["source"] == "Wealthfolio" and t["basis"]["as_of"]
    assert "Mortgage" in by["total"]["basis"]["excludes"]
    assert any(c["manual"] and c["label"] == "Properties" for c in d["components"])
    assert d["stale"] == [{"label": "World ETF", "days": 94}]
    assert d["history"] and d["history"][0]["date"] < d["history"][-1]["date"]
    assert d["change_abs"] is not None and d["meta"]["warnings"]


def test_net_worth_rejects_a_bad_period(client, on):
    assert client.get(PREFIX + "/net-worth?period=2W").status_code == 400


def test_allocation_dimensions(client, on):
    cls = get(client, "/allocation?dimension=class", C.Allocation)
    assert [s["label"] for s in cls["slices"]] == ["Equity", "Cash"]
    assert abs(sum(s["ratio"] for s in cls["slices"]) - 1.0) < 1e-6
    asset = get(client, "/allocation?dimension=asset", C.Allocation)
    assert {s["key"] for s in asset["slices"]} == {"WRLD", "LUX", "TECH"}
    cur = get(client, "/allocation?dimension=currency", C.Allocation)
    assert {s["key"] for s in cur["slices"]} == {"EUR", "USD"}
    assert client.get(PREFIX + "/allocation?dimension=mood").status_code == 400


def test_accounts_and_the_investment_detail(client, on):
    acc = get(client, "/accounts", C.Accounts)
    assert {a["id"]: a["kind"] for a in acc["accounts"]} == {"a-pea": "investment", "a-cto": "investment", "a-cash": "bank"}
    d = get(client, "/accounts/a-pea/investment", C.InvestmentAccount)
    assert d["account"]["id"] == "a-pea" and {p["symbol"] for p in d["positions"]} == {"WRLD", "LUX"}
    assert abs(sum(p["weight"] for p in d["positions"]) - 1.0) < 1e-6
    r = d["returns"]
    assert r["twr"] == 0.21 and r["twr_annualised"] == 0.07 and r["mwr_annualised"] == 0.065 and r["source"] == "provider"
    assert r["twr_label"] != r["mwr_label"]
    assert d["dividends"] == [{"date": "2025-06-10", "symbol": "LUX", "amount": 120.0}]
    assert {m["type"] for m in d["movements"]} == {"DEPOSIT", "BUY", "DIVIDEND"}
    assert d["meta"]["capabilities"]["lots"] is False and d["lots"] == []
    assert client.get(PREFIX + "/accounts/nope/investment").status_code == 404


def test_returns_fall_back_to_a_computed_money_weighted_rate(client, on):
    d = get(client, "/accounts/a-cto/investment", C.InvestmentAccount)         # the fake has no performance for it
    assert d["returns"]["twr"] is None
    assert d["returns"]["source"] in ("computed", "none")
    if d["returns"]["source"] == "computed":
        assert d["returns"]["mwr_annualised"] is not None and any("computed" in n for n in d["returns"]["notes"])


def test_movers_and_goals(client, on):
    m = get(client, "/movers?period=1M", C.Movers)
    assert m["period"] == "ALL" and any("since purchase" in w for w in m["meta"]["warnings"])
    assert [x["symbol"] for x in m["best"]][0] == "TECH" and [x["symbol"] for x in m["worst"]] == ["LUX"]
    g = get(client, "/goals", C.Goals)
    assert g["goals"][0]["name"] == "Emergency fund" and g["goals"][0]["progress"] == 0.45
    assert g["goals"][0]["on_track"] is None            # no start date to test against


def test_bank_account_detail_is_searchable_and_grouped_by_day(client, on):
    d = get(client, "/accounts/acc-card/bank?q=netflix&dal=2026-01", C.BankAccount)
    assert d["matched"] >= 9 and all("NETFLIX" in i["description"].upper() for g in d["days"] for i in g["items"])
    days = [g["date"] for g in d["days"]]
    assert days == sorted(days, reverse=True)
    assert all(abs(g["total"] - sum(i["amount"] for i in g["items"])) < 0.01 for g in d["days"])
    assert d["basis"]["source"] == "bank feed" and "Abbonamenti digitali" in d["categories"]
    out = get(client, "/accounts/acc-card/bank?direction=out&category=Abbonamenti digitali&dal=2026-01", C.BankAccount)
    assert out["total_in"] == 0 and out["total_out"] > 0


def test_cashflow_categories_sankey_recurring_budget(client, on):
    cf = get(client, "/cashflow?dal=2026-01&al=2026-09", C.Cashflow)
    assert [m["month"] for m in cf["months"]][0] == "2026-01" and cf["income"] > 0 and cf["average_income"] > 0
    cat = get(client, "/categories?dal=2026-09-01&al=2026-09-30", C.Categories)
    assert cat["total"] > 0 and abs(sum(c["ratio"] for c in cat["categories"]) - 1.0) < 1e-3
    assert all(len(c["trend"]) == 6 for c in cat["categories"])
    sk = get(client, "/sankey?dal=2026-09-01&al=2026-09-30", C.Sankey)
    inflow, outflow = {}, {}
    for ln in sk["links"]:
        outflow[ln["source"]] = outflow.get(ln["source"], 0) + ln["value"]
        inflow[ln["target"]] = inflow.get(ln["target"], 0) + ln["value"]
    assert abs(inflow["hub"] - outflow["hub"]) < 0.05
    rec = get(client, "/recurring", C.Recurring)
    assert any("NETFLIX" in i["merchant"].upper() for i in rec["items"]) and rec["yearly_active"] > 0
    b = get(client, "/budget?month=2026-09", C.Budget)
    assert b["money_in"] > 0 and b["envelopes"] == [] and b["meta"]["capabilities"]["bank_feed"]
    assert get(client, "/budget", C.Budget)["month"] == "2026-10"


def test_attention_and_overview(client, on):
    a = get(client, "/attention", C.Attention)
    kinds = {c["kind"] for c in a["cards"]}
    assert "stale_prices" in kinds
    o = get(client, "/overview", C.Overview)
    assert o["net_worth"]["totals"] and o["goals"] and o["movers"]["period"] == "ALL"


def test_a_person_sees_only_their_own_bank_accounts(client, on):
    assert client.get(PREFIX + "/accounts/acc-bob/bank").status_code == 404        # bob's personal account
    for p in ("/cashflow", "/categories?dal=2026-09-01&al=2026-09-30", "/sankey?dal=2026-09-01&al=2026-09-30",
              "/recurring", "/accounts/acc-card/bank"):
        assert "SECRET SHOP" not in client.get(PREFIX + p).text.upper(), p


def test_without_wealthfolio_the_bank_side_still_works(client, on):
    r = client.get(PREFIX + "/net-worth", headers=BOB)
    assert r.status_code == 401 and "not linked" in r.text
    assert client.get(PREFIX + "/cashflow?dal=2026-01&al=2026-09", headers=BOB).status_code == 200
    d = client.get(PREFIX + "/status", headers=BOB).json()
    assert d["provider"] is None and d["capabilities"]["bank_feed"]


def test_the_adapter_cannot_write_and_the_views_never_did(client, on, fake):
    for p in ROUTES:
        client.get(PREFIX + p)
    assert not [1 for m, path, _ in fake.calls if m in ("PUT", "DELETE") or "import" in path or "backup" in path
                or "/quotes" in path or "convert" in path]
    ro = ReadOnlyWealthfolio(object())
    for name in ("do_import", "update_activity", "delete_activity", "put_manual_quote", "set_quote_mode", "backup", "req"):
        with pytest.raises(AttributeError):
            getattr(ro, name)
    with pytest.raises(AttributeError):
        ro.anything = 1
