# SPDX-License-Identifier: MPL-2.0
"""B3/B4 routes on a mini app: 404 with flags or the person's switch off, scoping per person, visible agent reads, lookup privacy."""
import asyncio
from datetime import date

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from finance_agent import cashflow
from finance_agent.cashflow import Tx
from finance_agent.identity import Caller
from finance_agent.plan import ops_rules  # noqa: F401
from finance_agent.plan.settings import MemorySettings
from finance_agent.plan.store_rules import MemoryRuleStore
from finance_agent.plan.store_subs import MemorySubsStore
from finance_agent.view import plan_rules_routes as P
from finance_agent.view import routes as R

TODAY = date(2026, 6, 20)
FLAGS = ("FINANCE_VIEW_ENABLED", "FINANCE_NATIVE_ENABLED", "FINANCE_PLAN_ENABLED", "FINANCE_PLAN_RULES", "FINANCE_PLAN_SUBSCRIPTIONS",
         "FINANCE_PLAN_WEB_LOOKUP")


def gym(m):
    d = "PRLV SEPA ACME GYM"
    return Tx(date(2026, m, 5), -30.0, "a1", d, "src", cashflow.merchant(d), "Other", "uscita")


class FakeA:
    class identity:
        @staticmethod
        def identify(request):
            return Caller(request.headers.get("x-user", "alice"))

    @staticmethod
    def oggi():
        return TODAY

    @staticmethod
    def _month_start(d, back=0):
        return date(2025, 1, 1)

    @staticmethod
    async def _load_txs(request, who, d, a):
        return ([gym(m) for m in range(1, 7)] if who.user == "alice" else []), {}, {}


@pytest.fixture
def env(monkeypatch):
    for k in FLAGS:
        monkeypatch.setenv(k, "1")
    app = FastAPI()
    app.include_router(P.router)
    P.install_visible(app)
    rules, subs, sets = MemoryRuleStore(), MemorySubsStore(), MemorySettings()
    asyncio.run(rules.add_rule("alice", "SecretCategory", {"merchant": "ACME GYM"}, 100, "person", "apply"))
    pid = asyncio.run(subs.add_profile("alice", {"name": "Alice Private Gym", "kind": "subscription"}))
    asyncio.run(subs.add_alias("alice", "ACME GYM", {}, pid))
    asyncio.run(sets.put("alice", {"enabled": True, "lookup_allowed": True}))
    asyncio.run(sets.put("bob", {"enabled": True}))
    st = app.state
    st.plan_rules, st.plan_rules_ready, st.plan_subs, st.plan_subs_ready, st.plan_settings, st.plan_settings_ready = rules, True, subs, True, sets, True
    monkeypatch.setattr(R, "_A", lambda: FakeA)
    return TestClient(app), app, monkeypatch


def get(c, path, user="alice"):
    return c.get("/app/view/v1" + path, headers={"x-user": user})


def test_rules_and_subscriptions_for_the_person_switched_on(env):
    c, app, _ = env
    r = get(c, "/rules").json()
    assert r["rules"][0]["category"] == "SecretCategory" and r["rules"][0]["matches_now"] == 6
    s = get(c, "/subscriptions").json()
    assert s["items"][0]["merchant"] == "Alice Private Gym" and s["items"][0]["origin"] == "person" and s["yearly_total"] == 360.0
    assert get(c, "/subscriptions?state=bogus").status_code == 422


def test_off_means_404_for_every_reason(env):
    c, app, mp = env
    asyncio.run(app.state.plan_settings.put("alice", {"enabled": False}))
    for p in ("/rules", "/subscriptions"):
        assert get(c, p).status_code == 404                                      # the person's switch is off
    assert c.post("/app/view/v1/merchants/lookup", json={"name": "X"}, headers={"x-user": "alice"}).status_code == 404
    asyncio.run(app.state.plan_settings.put("alice", {"enabled": True}))
    for flag in ("FINANCE_PLAN_RULES", "FINANCE_PLAN_ENABLED", "FINANCE_VIEW_ENABLED"):
        mp.delenv(flag)
        assert get(c, "/rules").status_code == 404, flag
        mp.setenv(flag, "1")
    mp.delenv("FINANCE_PLAN_SUBSCRIPTIONS")
    assert get(c, "/subscriptions").status_code == 404 and c.get("/native/subscriptions", headers={"x-user": "alice"}).status_code == 404
    assert get(c, "/rules").status_code == 200                                    # a slice flag only switches its own routes


def test_nobody_reads_another_persons_rules_or_definitions(env):
    c, *_ = env
    for p in ("/rules", "/subscriptions"):
        body = get(c, p, "bob").text
        assert "SecretCategory" not in body and "Alice Private Gym" not in body
    assert get(c, "/subscriptions", "bob").json()["items"] == []
    assert "Alice Private Gym" not in c.get("/native/subscriptions", headers={"x-user": "bob"}).text


def test_visible_agent_reads_are_text_and_in_openapi(env):
    c, app, _ = env
    t = c.get("/native/subscriptions", headers={"x-user": "alice"})
    assert t.status_code == 200 and "Alice Private Gym" in t.text and "[" in t.text and "nothing here cancels" in t.text
    paths = app.openapi()["paths"]
    assert paths["/native/subscriptions"]["get"]["operationId"] == "native_subscriptions"
    assert paths["/native/merchant-lookup"]["get"]["operationId"] == "native_merchant_lookup"
    assert not [p for p in paths if p.startswith("/app/view")]                 # the screens' routes stay hidden


def test_merchant_lookup_privacy_and_consent(env):
    c, app, _ = env
    sent = []

    async def search(q):
        sent.append(q)
        return [{"title": "About", "url": "https://example.com/a"}]

    async def summarise(name, res):
        return {"kind": "retail", "claims": [{"text": "Sells things.", "source_url": "https://example.com/a"}]}
    app.state.plan_search, app.state.plan_summarise = search, summarise
    r = c.post("/app/view/v1/merchants/lookup", json={"name": "FACTURE CARTE DU 010326 EXAMPLEMART PARIS 99 CARTE 4000XXXX"}, headers={"x-user": "alice"}).json()
    assert r["status"] == "web" and sent == ["EXAMPLEMART subscription"]
    # bob never opted in to web lookups: no outgoing call
    r = c.post("/app/view/v1/merchants/lookup", json={"name": "OTHERNAME"}, headers={"x-user": "bob"}).json()
    assert r["status"] == "unknown" and sent == ["EXAMPLEMART subscription"]
    txt = c.get("/native/merchant-lookup?name=EXAMPLEMART", headers={"x-user": "bob"}).text           # the cache is global but holds only the name
    assert "Sells things" in txt and "example.com" in txt
    assert c.post("/app/view/v1/merchants/lookup", json={"name": "X", "extra": 1}, headers={"x-user": "alice"}).status_code == 422


def test_no_search_wired_means_unknown_never_a_live_call(env):
    c, app, _ = env
    app.state.plan_search = app.state.plan_summarise = None
    assert c.post("/app/view/v1/merchants/lookup", json={"name": "EXAMPLEMART"}, headers={"x-user": "alice"}).json()["status"] == "unknown"
    assert "Unknown" in c.get("/native/merchant-lookup?name=ZZZSHOP", headers={"x-user": "alice"}).text
