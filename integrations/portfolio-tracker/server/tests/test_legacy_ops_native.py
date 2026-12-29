# SPDX-License-Identifier: MPL-2.0
"""Wrapper source off: the legacy read operations answer from the native ledger, the writes say what replaces them. Invented data."""
import asyncio
from datetime import date

import pytest
from native_fixtures import CAROL, TODAY, seed

from finance_agent import app as appmod
from finance_agent.native import legacy_ops
from finance_agent.native.store import MemoryStore
from finance_agent.view import contract as C


def run(c):
    return asyncio.run(c)


@pytest.fixture
def off(client, fake, monkeypatch):
    store = run(seed(MemoryStore()))
    monkeypatch.setenv("FINANCE_VIEW_ENABLED", "1")
    monkeypatch.setenv("FINANCE_NATIVE_ENABLED", "1")
    monkeypatch.setenv("FINANCE_WEALTHFOLIO_ENABLED", "0")
    appmod.app.state.native_store = store
    yield client, fake
    appmod.app.state.native_store = None


def test_every_read_twin_answers_without_touching_the_wrapper(off):
    c, fake = off
    for path in ("/patrimonio", "/conti", "/obiettivi", "/patrimonio/storico", "/portafoglio/allocazione",
                 "/portafoglio/posizioni", "/portafoglio/rendimento", "/portafoglio/redditi", "/portafoglio/costi", "/operazioni"):
        r = c.get(path, headers=CAROL)
        assert r.status_code == 200, (path, r.status_code, r.text[:200])
    assert fake.calls == []


def test_patrimonio_and_conti_come_from_the_native_accounts(off):
    c, _ = off
    t = c.get("/patrimonio", headers=CAROL).text
    assert "Patrimonio netto" in t and "Categoria" in t
    t = c.get("/conti", headers=CAROL).text
    assert "Main account" in t and "Home loan" in t and "conti; totale" in t


def test_goals_twin_lists_the_native_goal(off):
    assert "Emergency fund" in off[0].get("/obiettivi", headers=CAROL).text


def test_a_person_without_a_native_ledger_gets_the_410_not_a_login_prompt(client, fake, monkeypatch):
    monkeypatch.setenv("FINANCE_WEALTHFOLIO_ENABLED", "0")
    r = client.get("/patrimonio")
    assert r.status_code == 410 and "source is off" in r.text and fake.calls == []


@pytest.mark.parametrize("op", sorted(legacy_ops.OBSOLETE))
def test_every_obsolete_operation_names_its_replacement(op):
    t = legacy_ops.obsolete_text(op)
    assert op in t and "retired" in t and "Use " in t


def test_obsolete_write_is_a_410_with_the_replacement(client, fake, monkeypatch):
    monkeypatch.setenv("FINANCE_WEALTHFOLIO_ENABLED", "0")
    r = client.post("/operazioni/registra", json={"conto": "x", "tipo": "BUY", "data": "2026-10-01", "simbolo": "WRLD",
                                         "quantita": 1, "prezzo": 1})
    assert r.status_code == 410 and "finance_activity_create" in r.text
    assert fake.calls == []


def test_every_wrapper_bound_operation_is_native_or_retired_with_a_reason():
    """Derived from the routes, not listed by hand: an operation that depends on the wrapper client must have a native twin or a
    retirement text, so a new one cannot slip through to the bare 410."""
    from fastapi.routing import APIRoute
    bound = {r.operation_id for r in appmod.app.routes if isinstance(r, APIRoute) and r.operation_id
             and appmod._depends_on(r.dependant, appmod.wf_client)}
    assert len(bound) >= 25
    assert bound <= set(legacy_ops.OBSOLETE) | set(legacy_ops.NATIVE_TWINS), bound - set(legacy_ops.OBSOLETE) - set(legacy_ops.NATIVE_TWINS)
    assert set(legacy_ops.OBSOLETE) | set(legacy_ops.NATIVE_TWINS) <= bound        # nothing stale in the tables
    assert not set(legacy_ops.OBSOLETE) & set(legacy_ops.NATIVE_TWINS)


def test_the_twins_stay_callable_when_the_connector_is_removed():
    """The OpenAPI document declares the 10 twins connector-optional, so brain-assist still calls them once the person's
    wrapper connector is deleted (runbook step 5)."""
    doc = appmod.lean_openapi()
    ops = {op["operationId"]: op for item in doc["paths"].values() for op in item.values() if isinstance(op, dict) and "operationId" in op}
    for name in legacy_ops.NATIVE_TWINS:
        assert ops[name].get("x-second-brain") == {"connector": "optional"}, name


def test_default_inputs_come_from_the_native_ledger_not_from_zero(off):
    c, fake = off
    t = c.get("/scenari/fondo-emergenza", headers=CAROL)
    assert t.status_code in (200, 400) and "Wealthfolio non" not in t.text and "collega Wealthfolio" not in t.text
    if t.status_code == 200:
        assert "ERI Finance" in t.text
    r = c.get("/scenari/ribilanciamento?target=Cash=100", headers=CAROL)
    assert r.status_code == 200 and "ERI Finance" in r.text
    assert fake.calls == []


class _Inv:
    """A fake investment detail: two positions, a dividend, a fee."""

    def __init__(self):
        acc = C.AccountSummary(id="a1", name="Broker A", kind="investment", value=1200.0, wrapper="PEA")
        meta = C.Meta(provider="eri-native", as_of=TODAY)
        basis = C.TotalBasis(includes=[], excludes=[], source="t")
        pos = [C.Position(symbol="AAA", name="Alpha ETF", quantity=10, value=800.0, cost=700.0, gain=100.0, gain_ratio=0.1428, weight=0.66),
               C.Position(symbol="BBB", name="Beta fund", quantity=4, value=400.0, cost=410.0, gain=-10.0, gain_ratio=-0.024, weight=0.33)]
        mv = [C.Movement(id="m1", date=date(2026, 3, 1), type="BUY", symbol="AAA", quantity=10, price=70.0, amount=700.0, fee=2.5),
              C.Movement(id="m2", date=date(2026, 4, 1), type="FEE", amount=1.0)]
        dv = [C.Dividend(date=date(2026, 5, 1), symbol="AAA", amount=12.0)]
        ret = C.Returns(period="ALL", twr_annualised=0.05, mwr_annualised=0.04, source="computed", unrealised_gain=90.0)
        self.inv = C.InvestmentAccount(meta=meta, account=acc, basis=basis, positions=pos, returns=ret, movements=mv, dividends=dv)
        self.acc = acc

    async def accounts(self, today):
        return C.Accounts(meta=self.inv.meta, accounts=[self.acc], basis=self.inv.basis)

    async def investment_account(self, account_id, period, today):
        return self.inv


def test_investment_twins_render_the_same_columns():
    ad = _Inv()
    t = run(legacy_ops.posizioni(ad, TODAY, "", 25))
    assert "2 posizioni" in t and "Alpha ETF" in t and "Concentrazione" in t
    assert "Broker A" in run(legacy_ops.rendimento(ad, TODAY, "")) and "5,0" in run(legacy_ops.rendimento(ad, TODAY, "")).replace(".", ",")
    assert "AAA" in run(legacy_ops.redditi(ad, TODAY, 3)) and "12" in run(legacy_ops.redditi(ad, TODAY, 3))
    assert "Broker A" in run(legacy_ops.costi(ad, TODAY, 3))
    o = run(legacy_ops.cerca_operazioni(ad, TODAY, "", "buy", None, None, "", 10))
    assert "BUY" in o and "AAA" in o and "FEE" not in o
    assert "Nessuna operazione" in run(legacy_ops.cerca_operazioni(ad, TODAY, "", "SELL", None, None, "", 10))
    with pytest.raises(Exception):
        run(legacy_ops.posizioni(ad, TODAY, "nope", 5))
