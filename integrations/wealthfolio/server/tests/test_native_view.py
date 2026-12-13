# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §904: the native mode answers the read contract (§900) over ERI's own store; people and money are invented."""
import asyncio
from datetime import date, timedelta

import pytest
from native_fixtures import CAROL, NOW, TODAY, seed

from finance_agent.native.model import Health
from finance_agent.native.store import MemoryStore, StoreError
from finance_agent.view import contract as C

PREFIX = "/app/view/v1"
ERIN = {"X-Brain-User": "erin", "X-Brain-Connectors": ""}


def run(c):
    return asyncio.run(c)


@pytest.fixture
def native(client, monkeypatch):
    from finance_agent import app as appmod
    from finance_agent import scopes
    store = run(seed(MemoryStore()))
    monkeypatch.setenv("FINANCE_VIEW_ENABLED", "1")
    monkeypatch.setenv("FINANCE_NATIVE_ENABLED", "1")
    appmod.app.state.native_store = store
    yield client, store
    appmod.app.state.native_store = None
    scopes.bind({})


def get(c, path, model=None, headers=CAROL, status=200):
    r = c.get(PREFIX + path, headers=headers)
    assert r.status_code == status, (path, r.status_code, r.text[:300])
    if model is not None and status == 200:
        model.model_validate(r.json())
    return r.json()


def test_native_is_off_unless_its_flag_is_on(client, monkeypatch):
    monkeypatch.setenv("FINANCE_VIEW_ENABLED", "1")
    monkeypatch.delenv("FINANCE_NATIVE_ENABLED", raising=False)
    monkeypatch.setenv("FINANCE_NATIVE_USERS", "*")
    r = client.get(PREFIX + "/net-worth", headers=CAROL)
    assert r.status_code == 401 and "Wealthfolio" in r.text            # no Wealthfolio, no native: the wrapper's answer
    assert client.get(PREFIX + "/status").json()["mode"] == "wrapper"


def test_status_names_the_provider_and_what_the_native_store_cannot_do(native):
    c, _ = native
    d = get(c, "/status")
    assert d["mode"] == "native" and d["provider"] == "eri-native" and d["reason"] is None
    caps = d["capabilities"]
    assert caps["net_worth"] and caps["goals"] and caps["bank_feed"] and caps["consent"]
    assert not caps["lots"] and not caps["movers_period"] and not caps["allocation_look_through"]
    assert get(c, "/status", headers=ERIN)["reason"] == "nothing_linked"


def test_net_worth_three_views_with_a_basis_a_loan_and_a_history_rebuilt_backwards(native):
    c, _ = native
    d = get(c, "/net-worth?period=3M", C.NetWorth)
    by = {t["view"]: t for t in d["totals"]}
    assert by["total"]["value"] == 17500 and by["net"]["value"] == -72500 and by["financial"]["value"] == 10500
    assert "Home loan" in by["total"]["basis"]["excludes"] and "Index fund" in by["financial"]["basis"]["includes"]
    assert all(t["basis"]["source"] == "ERI accounts" and t["basis"]["as_of"] for t in d["totals"])
    assert [x["label"] for x in d["components"] if x["kind"] == "liability"] == ["Home loan"]
    assert any(x["manual"] for x in d["components"])
    h = d["history"]
    assert h[-1]["date"] == "2026-10-12" and h[-1]["net"] == -72500.0
    # the main account was 5480.43 lower three months ago (the booked movements are undone backwards)
    assert h[0]["date"] == "2026-07-12" and h[0]["net"] == pytest.approx(-72500 - 5480.43, abs=0.01)
    assert d["change_abs"] == pytest.approx(5480.43, abs=0.01) and d["meta"]["assumptions"]
    assert d["meta"]["provider"] == "eri-native" and d["meta"]["capabilities"]["lots"] is False
    for code in ("1D", "1M", "1Y", "ALL"):
        assert get(c, "/net-worth?period=" + code, C.NetWorth)["history"]


def test_accounts_allocation_and_the_dimensions_the_store_does_not_have(native):
    c, _ = native
    a = get(c, "/accounts", C.Accounts)
    rows = {x["id"]: x for x in a["accounts"]}
    assert rows["acc-main"]["kind"] == "bank" and rows["acc-main"]["institution"] == "Example Bank"
    assert rows["acc-inv"]["invested"] == 10500 and rows["acc-loan"]["kind"] == "loan" and rows["acc-loan"]["value"] == 90000
    cl = get(c, "/allocation?dimension=class", C.Allocation)
    assert {s["label"]: s["value"] for s in cl["slices"]} == {"Cash": 2000, "Savings": 5000, "Investments": 10500}
    assert cl["total"] == 17500 and sum(s["ratio"] for s in cl["slices"]) == pytest.approx(1, abs=1e-5)
    assert get(c, "/allocation?dimension=currency", C.Allocation)["slices"][0]["label"] == "EUR"
    get(c, "/allocation?dimension=region", status=400)
    get(c, "/allocation?dimension=sector", status=400)


def test_an_investment_or_savings_account_shows_movements_and_a_money_weighted_return_without_positions(native):
    c, _ = native
    d = get(c, "/accounts/acc-inv/investment?period=ALL", C.InvestmentAccount)
    assert d["positions"] == [] and d["returns"]["source"] == "computed" and d["returns"]["mwr_annualised"] > 0
    assert d["returns"]["twr"] is None and [m["type"] for m in d["movements"]] == ["DEPOSIT", "DEPOSIT"]
    assert d["movements"][0]["date"] == "2026-06-15"
    get(c, "/accounts/acc-main/investment", status=404)           # a current account is not an investment account
    get(c, "/accounts/nope/investment", status=404)


def test_goals_read_the_linked_accounts_and_movers_are_honestly_empty(native):
    c, _ = native
    g = get(c, "/goals", C.Goals)["goals"][0]
    assert (g["name"], g["target"], g["current"], g["progress"], g["on_track"]) == ("Emergency fund", 10000, 5000, 0.5, True)
    m = get(c, "/movers", C.Movers)
    assert m["best"] == [] and m["worst"] == [] and m["meta"]["warnings"]


def test_the_bank_views_read_the_native_movements_through_the_same_code(native):
    c, _ = native
    acc = get(c, "/accounts/acc-main/bank", C.BankAccount)
    assert acc["balance"] == 2000 and acc["count"] == 18 and acc["account_name"] == "Main account"
    assert acc["days"][0]["date"] == "2026-10-10" and sum(len(d["items"]) for d in acc["days"]) == 18
    assert get(c, "/accounts/acc-main/bank?q=grocery&dal=2026-10-01", C.BankAccount)["matched"] == 2     # two identical coffees... groceries stay two
    cf = get(c, "/cashflow?dal=2026-08-01&al=2026-10-31", C.Cashflow)
    assert cf["income"] == 9000 and [m["month"] for m in cf["months"]] == ["2026-08", "2026-09", "2026-10"]
    cat = get(c, "/categories?dal=2026-10-01&al=2026-10-31", C.Categories)
    assert cat["total"] > 0 and cat["categories"]
    sk = get(c, "/sankey?dal=2026-10-01&al=2026-10-31", C.Sankey)
    assert sk["income"] == 3000 and sk["links"]
    get(c, "/recurring", C.Recurring)
    b = get(c, "/budget?month=2026-10", C.Budget)
    assert b["money_in"] == 3000 and b["money_out"] > 1000


def test_overview_and_the_consent_cards_of_the_today_screen(native):
    c, store = native
    ov = get(c, "/overview", C.Overview)
    assert ov["net_worth"]["meta"]["provider"] == "eri-native" and ov["goals"][0]["name"] == "Emergency fund"
    assert not [x for x in ov["attention"] if x["kind"] == "consent_expiring"]
    run(store.save_health(Health("acc-main", date(2026, 10, 10), NOW, NOW + timedelta(days=5), "ok", "")))
    cards = get(c, "/attention", C.Attention)["cards"]
    soon = [x for x in cards if x["kind"] == "consent_expiring"]
    assert len(soon) == 1 and soon[0]["severity"] == "warn" and "5 days" in soon[0]["detail"]
    run(store.save_health(Health("acc-main", date(2026, 10, 10), NOW, NOW - timedelta(days=1), "expired", "")))
    assert [x["severity"] for x in get(c, "/attention", C.Attention)["cards"] if x["kind"] == "consent_expiring"] == ["alert"]


def test_nobody_sees_the_accounts_of_somebody_else(native):
    c, _ = native
    assert get(c, "/accounts", C.Accounts, headers=ERIN)["accounts"] == []
    get(c, "/accounts/acc-main/bank", headers=ERIN, status=403)        # no bank account enabled for erin: nothing is read
    get(c, "/accounts/acc-main/investment", headers=ERIN, status=404)
    assert get(c, "/goals", C.Goals, headers=ERIN)["goals"] == []
    assert get(c, "/net-worth", C.NetWorth, headers=ERIN)["totals"][0]["value"] == 0


def test_a_person_with_wealthfolio_stays_on_the_wrapper_unless_listed(native, monkeypatch):
    c, _ = native
    s = c.get(PREFIX + "/status").json()                 # alice: the fixture's default headers
    assert s["mode"] == "wrapper" and s["provider"] == "wealthfolio"
    monkeypatch.setenv("FINANCE_NATIVE_USERS", "alice")
    s = c.get(PREFIX + "/status").json()
    assert s["mode"] == "native" and s["provider"] == "eri-native" and s["reason"] == "nothing_linked"
    monkeypatch.setenv("FINANCE_NATIVE_USERS", "*")
    assert c.get(PREFIX + "/status").json()["mode"] == "native"


def test_a_native_store_that_is_down_answers_503_there_and_never_takes_the_wrapper_down(native):
    c, store = native

    async def boom(*a, **k):
        raise StoreError("down")
    store.accounts = boom
    store.transactions = boom
    assert c.get(PREFIX + "/net-worth", headers=CAROL).status_code == 503
    assert c.get(PREFIX + "/net-worth?period=1M").status_code == 200                      # alice, wrapper mode
    assert c.get(PREFIX + "/accounts/acc-alice/bank").status_code == 200                  # the host's own feed still reads
    assert c.get(PREFIX + "/cashflow").status_code == 200


# ── scopes of the native accounts, per request (not a process global) ───────

def test_the_agents_cash_flow_tools_see_native_accounts_without_any_screen_call(native):
    c, _ = native
    # no /app/view call first: a restart, or the agent being the first caller
    r = c.get("/flussi/mensile", headers=CAROL)
    assert r.status_code == 200, r.text[:300]


def test_a_store_that_is_down_answers_503_to_the_native_person_not_403(native):
    c, store = native

    async def boom(*a, **k):
        raise StoreError("down")
    store.accounts = boom
    assert c.get("/flussi/mensile", headers=CAROL).status_code == 503
    assert c.get(PREFIX + "/cashflow", headers=CAROL).status_code == 503


def test_one_request_never_leaves_scopes_behind_for_the_next(native):
    c, _ = native
    assert c.get("/flussi/mensile", headers=CAROL).status_code == 200
    assert c.get("/flussi/mensile", headers=ERIN).status_code == 403          # erin has no account, whoever came before
