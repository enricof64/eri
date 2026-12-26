# SPDX-License-Identifier: MPL-2.0
"""B2/B5/B6 routes on a mini app: 404 with the flags or the person's switch off, scoping per person, the visible agent reads."""
import asyncio
import types
from datetime import date

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from finance_agent.cashflow import Tx
from finance_agent.identity import Caller
from finance_agent.native import wiring as native
from finance_agent.native.model import StoredAccount
from finance_agent.native.store import MemoryStore
from finance_agent.plan import ops_plan  # noqa: F401
from finance_agent.plan.envelopes import EnvDef
from finance_agent.plan.settings import MemorySettings
from finance_agent.plan.store_env import MemoryEnvelopeStore
from finance_agent.view import plan_env_routes as P
from finance_agent.view import routes as R

TODAY = date(2026, 3, 12)


def tx(day, amt, cat="food", tipo="uscita"):
    return Tx(date.fromisoformat(day), amt, "a1", "d", "src", "M", cat, tipo)


class FakeA:
    class identity:
        @staticmethod
        def identify(request):
            return Caller(request.headers.get("x-user", "alice"))

    @staticmethod
    def oggi():
        return TODAY

    @staticmethod
    async def _load_txs(request, who, d, a):
        rows = [tx("2026-02-05", -200.0), tx("2026-03-03", -120.0), tx("2026-03-04", 3000.0, "pay", "entrata")] if who.user == "alice" else []
        return rows, {}, {}

    @staticmethod
    def _source(request):
        class S:
            async def freshness(self, ids):
                return [{"wealthfolio_account_id": i, "last": TODAY} for i in ids]
        return S()


@pytest.fixture
def env(monkeypatch):
    for k in ("FINANCE_VIEW_ENABLED", "FINANCE_NATIVE_ENABLED", "FINANCE_PLAN_ENABLED", "FINANCE_PLAN_ENVELOPES", "FINANCE_PLAN_AFFORD", "FINANCE_PLAN_CHARTS"):
        monkeypatch.setenv(k, "1")
    app = FastAPI()
    app.include_router(P.router)
    P.install_visible(app)
    st = MemoryStore()
    asyncio.run(st.save_account(StoredAccount("a1", "alice", "Main", "bank", balance=1000.0)))
    asyncio.run(st.save_account(StoredAccount("s1", "alice", "Rainy", "savings", balance=50.0)))
    app.state.native_store = st
    envs, sets = MemoryEnvelopeStore(), MemorySettings()
    asyncio.run(envs.save("alice", EnvDef("", "Food", ("food",), 40000)))
    asyncio.run(sets.put("alice", {"enabled": True, "buffer_mode": "amount", "buffer_value": 200}))
    app.state.plan_env, app.state.plan_env_ready = envs, True
    app.state.plan_settings, app.state.plan_settings_ready = sets, True
    monkeypatch.setattr(R, "_A", lambda: FakeA)
    monkeypatch.setattr(native, "mode_for", lambda *a, **k: "native")
    return TestClient(app), monkeypatch


def get(c, path, user="alice"):
    return c.get("/app/view/v1" + path, headers={"x-user": user})


def test_envelopes_charts_affordability_work_for_the_person_switched_on(env):
    c, _ = env
    e = get(c, "/envelopes?month=2026-03").json()
    assert [x["name"] for x in e["envelopes"]] == ["uncategorised", "Food"] and e["envelopes"][1]["spent"] == 120.0
    assert e["envelopes"][1]["available"] == 280.0 and "Budget: ERI plan" in e["basis"]
    d = get(c, "/daily-spend?month=2026-03").json()
    assert d["total"] == 12000 and get(c, "/waterfall?month=2026-03").json()["income"] == 300000
    a = get(c, "/affordability?amount=100").json()
    assert a["verdict"] in ("room", "tight") and a["steps"][0]["term"] == "L" and a["steps"][0]["cents"] == 100000


def test_person_off_is_404_and_somebody_elses_limits_are_invisible(env):
    c, _ = env
    for p in ("/envelopes", "/daily-spend", "/waterfall", "/affordability?amount=1"):
        assert get(c, p, "bob").status_code == 404, p                   # bob never turned the plan on
    asyncio.run(c.app.state.plan_settings.put("bob", {"enabled": True}))
    assert get(c, "/envelopes", "bob").json()["envelopes"][0]["id"] == "_uncategorised" and len(get(c, "/envelopes", "bob").json()["envelopes"]) == 1


def test_flags_off_is_404(env):
    c, mp = env
    for k, p in (("FINANCE_PLAN_ENVELOPES", "/envelopes"), ("FINANCE_PLAN_CHARTS", "/daily-spend"), ("FINANCE_PLAN_AFFORD", "/affordability?amount=1")):
        mp.delenv(k)
        assert get(c, p).status_code == 404, p
    mp.setenv("FINANCE_PLAN_ENABLED", "0")
    mp.setenv("FINANCE_PLAN_ENVELOPES", "1")
    assert get(c, "/envelopes").status_code == 404
    mp.setenv("FINANCE_PLAN_ENABLED", "1")
    mp.delenv("FINANCE_VIEW_ENABLED")
    assert get(c, "/envelopes").status_code == 404


def test_bad_input_is_422_and_wrapper_balances_are_missing_not_zero(env):
    c, mp = env
    assert get(c, "/affordability?amount=-5").status_code == 422 and get(c, "/affordability?amount=1&date=nope").status_code == 422
    mp.setattr(native, "mode_for", lambda *a, **k: "wrapper")
    mp.setattr(FakeA, "_conti", staticmethod(lambda who: (None, [types.SimpleNamespace(id="a1", nome="Main")])), raising=False)
    a = get(c, "/affordability?amount=10").json()
    assert a["verdict"] == "unknown" and a["missing"]


def test_visible_reads_are_text_and_listed_as_operations(env):
    c, _ = env
    t = c.get("/native/plan/budget-status?month=2026-03", headers={"x-user": "alice"})
    assert t.status_code == 200 and "Food" in t.text and "Budget: ERI plan" in t.text
    t = c.get("/native/plan/can-i-afford?amount=50", headers={"x-user": "alice"})
    assert t.status_code == 200 and "Assumptions:" in t.text
    ops = {o.get("operationId") for p in c.app.openapi()["paths"].values() for o in p.values()}
    assert {"native_budget_status", "native_can_i_afford"} <= ops
    assert not any("/app/view" in p for p in c.app.openapi()["paths"])        # the screens' routes stay hidden
    assert c.get("/native/plan/budget-status", headers={"x-user": "bob"}).status_code == 404


def test_daily_spend_day_lists_the_movements_behind_a_cell_and_validates_the_model(env):
    from finance_agent.view import contract as C
    c, mp = env
    r = get(c, "/daily-spend/day?day=2026-03-03")
    assert r.status_code == 200
    m = C.DayMovements.model_validate(r.json())
    assert m.total == 12000 and m.count == 1 and m.items[0].account == "Main" and m.items[0].amount_cents == 12000
    assert get(c, "/daily-spend/day?day=2026-03-09").json()["count"] == 0
    assert get(c, "/daily-spend/day?day=nope").status_code == 422 and get(c, "/daily-spend/day").status_code == 422
    assert get(c, "/daily-spend/day?day=2026-03-03", "bob").status_code == 404
    mp.delenv("FINANCE_PLAN_CHARTS")
    assert get(c, "/daily-spend/day?day=2026-03-03").status_code == 404
