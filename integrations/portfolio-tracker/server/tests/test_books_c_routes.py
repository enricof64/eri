# SPDX-License-Identifier: MPL-2.0
"""Books slice C through the routes: the budget reads count the caller's part of their joint accounts only while FINANCE_BOOKS_ATTRIBUTION is on
(off, or for a person with no joint account, the numbers are byte-identical to today), the percentage is the caller's alone, and the other holder
never reads it. Mini app over the real routers; invented data."""
import asyncio
import json
from datetime import date

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from finance_agent.books.store_c import MemoryAttribution
from finance_agent.cashflow import Tx
from finance_agent.identity import Caller
from finance_agent.native import wiring as native
from finance_agent.native.store import MemoryStore
from finance_agent.plan import ops_plan  # noqa: F401
from finance_agent.plan.envelopes import EnvDef
from finance_agent.plan.settings import MemorySettings
from finance_agent.plan.store_env import MemoryEnvelopeStore
from finance_agent.scopes import Conto
from finance_agent.view import books_routes as B, plan_env_routes as P, routes as R

TODAY = date(2026, 3, 12)
MARK = "61.23"


def tx(account, day, amt):
    return Tx(date.fromisoformat(day), amt, account, "d", "src", "M", "food", "uscita")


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
        if who.user == "carol":
            return [tx("c1", "2026-03-03", -50.0)], {}, {}
        return [tx("j1", "2026-03-03", -200.0), tx("a1" if who.user == "alice" else "b1", "2026-03-04", -100.0)], {}, {}

    @staticmethod
    def _conti(who):
        if who.user == "carol":
            return None, [Conto("c1", "Carol", "personale", ("carol",))]
        return None, [Conto("j1", "Joint", "cointestato", ("alice", "bob")), Conto("a1" if who.user == "alice" else "b1", "Mine", "personale", (who.user,))]

    @staticmethod
    def _source(request):
        class S:
            async def freshness(self, ids):
                return [{"wealthfolio_account_id": i, "last": TODAY} for i in ids]
        return S()


@pytest.fixture
def env(monkeypatch):
    for k in ("FINANCE_VIEW_ENABLED", "FINANCE_NATIVE_ENABLED", "FINANCE_PLAN_ENABLED", "FINANCE_PLAN_ENVELOPES", "FINANCE_PLAN_CHARTS", "FINANCE_BOOKS_ENABLED"):
        monkeypatch.setenv(k, "1")
    monkeypatch.delenv("FINANCE_BOOKS_ATTRIBUTION", raising=False)
    app = FastAPI()
    app.include_router(P.router)
    app.include_router(B.router)
    st = MemoryStore()
    app.state.native_store = st
    envs, sets = MemoryEnvelopeStore(), MemorySettings()
    for u in ("alice", "bob", "carol"):
        asyncio.run(envs.save(u, EnvDef("", "Food", ("food",), 40000)))
        asyncio.run(sets.put(u, {"enabled": True}))
    app.state.plan_env, app.state.plan_env_ready = envs, True
    app.state.plan_settings, app.state.plan_settings_ready = sets, True
    app.state.plan_books_attribution, app.state.plan_books_attribution_ready = MemoryAttribution(), True
    monkeypatch.setattr(R, "_A", lambda: FakeA)
    monkeypatch.setattr(native, "mode_for", lambda *a, **k: "native")
    return TestClient(app), monkeypatch


def spent(c, user):
    r = c.get("/app/view/v1/envelopes?month=2026-03", headers={"x-user": user})
    assert r.status_code == 200
    return next(e["spent"] for e in r.json()["envelopes"] if e["name"] == "Food"), r.content


def write(c, user, op, args):
    return c.post("/app/view/v1/books/write", headers={"x-user": user}, json={"operation": op, "args": args})


def agree(c, percent, vf="2026-03-01"):
    """alice proposes `percent` for herself, bob accepts."""
    assert write(c, "alice", "attribution_propose", {"account_id": "j1", "percent": percent, "valid_from": vf}).status_code == 200
    aid = asyncio.run(c.app.state.plan_books_attribution.agreements("bob"))[-1].id
    assert write(c, "bob", "attribution_respond", {"agreement_id": aid, "accept": True}).status_code == 200


def test_the_flag_off_is_byte_identical_and_the_default_share_applies_when_on(env):
    c, mp = env
    base = {u: spent(c, u) for u in ("alice", "bob", "carol")}
    assert base["alice"][0] == 300.0 and base["bob"][0] == 300.0
    mp.setenv("FINANCE_BOOKS_ATTRIBUTION", "1")
    assert spent(c, "alice")[0] == 200.0 and spent(c, "bob")[0] == 200.0                     # an equal share of the joint account: 100 + 100
    assert spent(c, "carol")[1] == base["carol"][1]                                          # no joint account: byte-identical
    mp.delenv("FINANCE_BOOKS_ATTRIBUTION")
    assert {u: spent(c, u) for u in ("alice", "bob", "carol")} == base                       # flag off again: exactly today's bytes
    mp.setenv("FINANCE_BOOKS_ENABLED", "0")
    mp.setenv("FINANCE_BOOKS_ATTRIBUTION", "1")
    assert spent(c, "alice")[1] == base["alice"][1]                                          # the attribution flag alone does nothing without the books


def test_an_agreed_split_changes_both_budgets_and_they_add_up(env):
    c, mp = env
    mp.setenv("FINANCE_BOOKS_ATTRIBUTION", "1")
    assert write(c, "alice", "attribution_propose", {"account_id": "j1", "percent": MARK, "valid_from": "2026-03-01"}).status_code == 200
    assert spent(c, "alice")[0] == 200.0 and spent(c, "bob")[0] == 200.0                     # proposed only: nothing moves
    agree_id = asyncio.run(c.app.state.plan_books_attribution.agreements("bob"))[-1].id
    assert write(c, "bob", "attribution_respond", {"agreement_id": agree_id, "accept": True}).status_code == 200
    a, b = spent(c, "alice")[0], spent(c, "bob")[0]
    assert a == 222.46 and b == 177.54                                                        # 200.00 cut 61.23 / 38.77 = 122.46 + 77.54, plus 100.00 each
    assert round((a - 100) + (b - 100), 2) == 200.0
    day = c.get("/app/view/v1/daily-spend/day?month=2026-03&day=2026-03-03", headers={"x-user": "alice"})
    assert day.status_code == 200 and "20000" in json.dumps(day.json())                      # the movement itself keeps its real amount


def test_affordability_counts_the_joint_cash_at_the_persons_share_too(env):
    from finance_agent.books import attribution
    c, mp = env
    mp.setenv("FINANCE_BOOKS_ATTRIBUTION", "1")
    agree(c, "60")
    req = type("R", (), {"app": c.app})()
    got = asyncio.run(attribution.scale_balances(req, "alice", {"j1": 100001, "a1": 5000, "x": None}, TODAY))
    assert got == {"j1": 60001, "a1": 5000, "x": None}                                       # 60% of the joint cash, own accounts whole
    assert asyncio.run(attribution.scale_balances(req, "bob", {"j1": 100001}, TODAY)) == {"j1": 40000}
    mp.delenv("FINANCE_BOOKS_ATTRIBUTION")
    assert asyncio.run(attribution.scale_balances(req, "alice", {"j1": 100001}, TODAY)) == {"j1": 100001}


def test_the_read_is_the_callers_own_and_agreed_is_shown_to_both_parties_only(env):
    c, mp = env
    agree(c, MARK)
    for who, want in (("alice", 61.23), ("bob", 38.77)):
        r = c.get("/app/view/v1/books/attribution", headers={"x-user": who})
        a = r.json()["accounts"][0]
        assert r.status_code == 200 and a["mode"] == "agreed" and a["now"] == {"percent": want, "source": "agreed"} and a["holders"] == 2
        assert a["agreements"][0]["parts"] == [{"person": "alice", "percent": 61.23}, {"person": "bob", "percent": 38.77}]
    carol = c.get("/app/view/v1/books/attribution", headers={"x-user": "carol"})
    assert carol.status_code == 200 and carol.json()["accounts"] == [] and "61.23" not in carol.text and "alice" not in carol.text
    assert write(c, "carol", "attribution_propose", {"account_id": "j1", "percent": "10"}).status_code == 422
    assert write(c, "alice", "attribution_set", {"account_id": "j1", "percent": "10"}).status_code == 422                # the other holder is on the server: agree it
    assert write(c, "alice", "attribution_propose", {"account_id": "a1", "percent": "10"}).status_code == 422
    assert c.post("/app/view/v1/books/write", headers={"x-user": "alice"},
                  json={"operation": "attribution_propose", "args": {"account_id": "j1", "percent": "10"}, "person": "bob"}).status_code == 422
    audits = [a[2] for a in c.app.state.plan_settings.audits]
    assert audits and {x.split(":")[1] for x in audits} <= {"attribution_propose", "attribution_respond"} and not any(MARK in a for a in audits)


def test_off_is_404(env):
    c, mp = env
    mp.delenv("FINANCE_BOOKS_ENABLED")
    assert c.get("/app/view/v1/books/attribution").status_code == 404
