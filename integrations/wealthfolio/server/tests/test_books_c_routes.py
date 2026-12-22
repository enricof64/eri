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
MARK = "61.2345"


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


def test_affordability_stays_whole_so_spending_and_cash_agree(env):
    c, mp = env
    mp.setenv("FINANCE_PLAN_AFFORD", "1")
    off = c.get("/app/view/v1/affordability?amount=100", headers={"x-user": "alice"})
    assert off.status_code == 200
    mp.setenv("FINANCE_BOOKS_ATTRIBUTION", "1")
    on = c.get("/app/view/v1/affordability?amount=100", headers={"x-user": "alice"})
    assert on.content == off.content                          # the cash side counts the joint account whole: the spending side must too


def test_a_holders_percentage_changes_only_their_own_budget(env):
    c, mp = env
    mp.setenv("FINANCE_BOOKS_ATTRIBUTION", "1")
    r = write(c, "alice", "attribution_set", {"account_id": "j1", "percent": MARK, "valid_from": "2026-03-01"})
    assert r.status_code == 200
    assert spent(c, "alice")[0] == 222.47                                                    # -20000 cents x 61.2345% = -12246.9 -> -12247, plus the 100.00 on her own account
    assert spent(c, "bob")[0] == 200.0                                                       # bob still has the default
    day = c.get("/app/view/v1/daily-spend/day?month=2026-03&day=2026-03-03", headers={"x-user": "alice"})
    assert day.status_code == 200 and "20000" in json.dumps(day.json()) and "12247" not in json.dumps(day.json())     # the movement itself keeps its real amount


def test_the_read_is_the_callers_own_and_never_leaks_the_other_holders_figure(env):
    c, mp = env
    write(c, "alice", "attribution_set", {"account_id": "j1", "percent": MARK, "valid_from": "2026-03-01"})
    write(c, "alice", "attribution_set", {"account_id": "j1", "category": "food", "percent": "20", "valid_from": "2026-03-05"})
    va = c.get("/app/view/v1/books/attribution", headers={"x-user": "alice"}).json()
    assert va["accounts"][0]["now"]["percent"] == 61.2345 and len(va["accounts"][0]["rows"]) == 2 and va["accounts"][0]["holders"] == 2
    for who in ("bob", "carol"):
        r = c.get("/app/view/v1/books/attribution", headers={"x-user": who})
        assert r.status_code == 200
        assert MARK not in r.text and "61.2" not in r.text and "alice" not in r.text and "food" not in r.text
    vb = c.get("/app/view/v1/books/attribution", headers={"x-user": "bob"}).json()["accounts"][0]
    assert vb["now"] == {"percent": 50.0, "source": "default"} and vb["rows"] == []
    assert c.get("/app/view/v1/books/attribution", headers={"x-user": "carol"}).json()["accounts"] == []
    # a stranger and a non-joint account are just as unknown; the write never names another person
    assert write(c, "carol", "attribution_set", {"account_id": "j1", "percent": "10"}).status_code == 422
    assert write(c, "alice", "attribution_set", {"account_id": "a1", "percent": "10"}).status_code == 422
    assert c.post("/app/view/v1/books/write", headers={"x-user": "alice"},
                  json={"operation": "attribution_set", "args": {"account_id": "j1", "percent": "10"}, "person": "bob"}).status_code == 422
    audits = [a[2] for a in c.app.state.plan_settings.audits]
    assert audits and set(audits) == {"books:attribution_set"} and not any(MARK in a for a in audits)       # the op name only


def test_off_is_404(env):
    c, mp = env
    mp.delenv("FINANCE_BOOKS_ENABLED")
    assert c.get("/app/view/v1/books/attribution").status_code == 404
