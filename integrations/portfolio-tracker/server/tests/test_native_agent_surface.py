# SPDX-License-Identifier: MPL-2.0
"""SPEC §936: the finance-agent side of the agent surface: the visible read-only status and bank listing, and sync-now through the
call guard. Fake provider, memory store and ledger, invented data; nothing here reaches a bank."""
import asyncio
import json
from datetime import timedelta

import pytest
from native_fixtures import CAROL, NOW, TODAY, seed

from finance_agent import scopes
from finance_agent.native.budget import MemoryLedger
from finance_agent.native.model import ConsentStart, FeedTransaction, Institution
from finance_agent.native.providers import BankFeedProvider, RateLimited
from finance_agent.native.store import MemoryStore

P = "/app/view/v1/native"
SECRET_BITS = ("uid-main", "1234", "sess-1")      # a provider uid, a mask, a session id: never in an answer meant for the model


def run(c):
    return asyncio.run(c)


class Fake(BankFeedProvider):
    id = "fake"
    asked = []
    limit = False

    async def institutions(self, country):
        return [Institution(id="XX:Bank A", name="Bank A", country=country, provider=self.id, max_consent_days=90),
                Institution(id="XX:Bank B", name="Bank B", country=country, provider=self.id)]

    async def start_consent(self, institution_id, country, redirect_url, state, valid_days):
        return ConsentStart(url="https://bank.example/c", state=state, valid_until=NOW + timedelta(days=90))

    async def complete_consent(self, code, person):
        raise NotImplementedError

    async def balances(self, connection, account_uid):
        return []

    async def transactions(self, connection, account_uid, since, until):
        Fake.asked.append(account_uid)
        if Fake.limit:
            raise RateLimited(retry_after=60)
        return [FeedTransaction(account_uid=account_uid, booked_at=TODAY, amount=-2.0, description="fresh coffee")]


@pytest.fixture
def w(client, monkeypatch):
    from finance_agent import app as appmod
    store = run(seed(MemoryStore()))
    monkeypatch.setenv("FINANCE_VIEW_ENABLED", "1")
    monkeypatch.setenv("FINANCE_NATIVE_ENABLED", "1")
    monkeypatch.setenv("FINANCE_SCOPES", json.dumps({}))
    monkeypatch.setenv("FINANCE_NATIVE_USERS", "carol")
    monkeypatch.delenv("FINANCE_BANK_PROVIDER", raising=False)
    monkeypatch.delenv("FINANCE_RAW_ENABLED", raising=False)
    Fake.asked, Fake.limit = [], False
    ledger = MemoryLedger()
    appmod.app.state.native_store = store
    appmod.app.state.bank_providers = {"fake": Fake}
    appmod.app.state.call_ledger = ledger
    appmod.app.state.clock = lambda: NOW
    yield client, store, ledger
    for k in ("native_store", "bank_providers", "call_ledger", "clock"):
        setattr(appmod.app.state, k, None)
    scopes.bind({})


def get(c, path, who=CAROL, **kw):
    return c.get(P + path, headers=who, **kw)


def post(c, path, who=CAROL, **kw):
    return c.post(P + path, headers=who, **kw)


# ── status (visible, read-only) ────────────────────────────────────────────

def test_status_and_institutions_are_visible_agent_reads(w):
    c, *_ = w
    paths = c.get("/openapi.json").json()["paths"]
    ops = {op["operationId"]: m for item in paths.values() for m, op in item.items()}
    assert ops["native_status"] == "get" and ops["native_institutions"] == "get"
    optional = {op["operationId"] for item in paths.values() for op in item.values() if op.get("x-second-brain") == {"connector": "optional"}}
    assert {"native_status", "native_institutions"} <= optional      # usable by a person with no Wealthfolio (native mode on its own)
    assert not any("/sync" in p or "/app/view" in p for p in paths)       # the writes and the screens' routes stay hidden


def test_status_says_mode_banks_freshness_and_budget_without_identifiers(w):
    c, *_ = w
    t = c.get("/native/status", headers=CAROL).text
    assert "Mode for carol: native" in t and "Native store: on" in t
    assert "Example Bank" in t and "fake (ready" in t and "bank feed" in t and "statements / manual" in t
    assert "acc-main" in t and "acc-sav" in t                  # the ids the import and sync tools take
    assert "0/" in t                                           # calls used / allowed today
    assert not any(b in t for b in SECRET_BITS)
    assert "http" not in t


def test_status_after_the_budget_is_used_says_when_it_may_run_again(w):
    c, *_ = w
    assert post(c, "/sync", json={}).status_code == 200
    t = c.get("/native/status", headers=CAROL).text
    assert "already synced today" in t or "allowance" in t
    assert "again after 2026-10-13 00:00 UTC" in t


def test_status_with_the_native_store_off_still_answers_in_both_modes(client, monkeypatch):
    monkeypatch.delenv("FINANCE_NATIVE_ENABLED", raising=False)
    t = client.get("/native/status").text                      # the default test caller has a Wealthfolio: wrapper
    assert "Mode for" in t and "wrapper" in t and "Native store: off" in t and "cannot trigger" in t


def test_status_for_a_person_in_wrapper_mode_while_native_is_on(w, monkeypatch):
    c, *_ = w
    monkeypatch.setenv("FINANCE_NATIVE_USERS", "somebody-else")
    t = c.get("/native/status").text                           # alice has Wealthfolio and is not listed: wrapper
    assert "wrapper" in t and "Native store: on" in t
    assert "external workflow" in t and "conti_bancari" in t and "second bank consent" in t     # steered to adopt, never to a new consent
    assert "No bank connection is linked yet" not in t and "Example Bank" not in t           # nothing of carol's is shown to her


def test_institutions_lists_ids_and_filters_by_name(w):
    c, *_ = w
    t = c.get("/native/institutions?country=xx", headers=CAROL).text
    assert "XX:Bank A" in t and "XX:Bank B" in t and "2 bank(s) via fake" in t
    t = c.get("/native/institutions?country=XX&q=bank b", headers=CAROL).text
    assert "XX:Bank B" in t and "XX:Bank A" not in t
    assert c.get("/native/institutions?country=XX&provider=nope", headers=CAROL).status_code == 404
    assert c.get("/native/institutions?country=X1", headers=CAROL).status_code == 422


# ── sync now, under the guard ──────────────────────────────────────────────

def test_check_plans_and_calls_nobody(w):
    c, _st, ledger = w
    d = post(c, "/sync/check", json={}).json()
    assert d["dry_run"] and d["planned_calls"] >= 1 and d["calls"] == 0 and not d["deferred"]
    assert Fake.asked == [] and run(ledger.used("sess-1", "uid-main", NOW.date())) == 0
    assert d["planned"][0]["allowed_today"] >= 1


def test_sync_runs_once_then_the_guard_defers_with_a_time(w):
    c, st, ledger = w
    d = post(c, "/sync", json={"account": "acc-main"}).json()
    assert d["inserted"] == 1 and d["calls"] >= 1 and "whole" in d["scope"] and Fake.asked == ["uid-main"]
    again = post(c, "/sync", json={}).json()
    assert again["calls"] == 0 and again["inserted"] == 0 and len(Fake.asked) == 1
    f = again["deferred"][0]
    assert f["code"] == "already_synced_today" and f["next_allowed"] == "2026-10-13 00:00 UTC" and "already synced today" in f["message"]
    chk = post(c, "/sync/check", json={}).json()
    assert chk["planned_calls"] == 0 and chk["deferred"][0]["code"] == "already_synced_today"


def test_a_rate_limit_blocks_the_connection_and_the_next_run_makes_no_call(w):
    c, *_ = w
    Fake.limit = True
    first = post(c, "/sync", json={}).json()
    assert any(f["code"] == "rate_limited" for f in first["deferred"])
    n = len(Fake.asked)
    Fake.limit = False
    second = post(c, "/sync", json={}).json()
    assert len(Fake.asked) == n and second["calls"] == 0
    b = second["deferred"][0]
    assert b["code"] == "blocked" and b["next_allowed"] and b["next_allowed"] > "2026-10-12 08:00 UTC"


def test_no_ledger_means_no_bank_call(w):
    from finance_agent import app as appmod
    c, *_ = w
    appmod.app.state.call_ledger = None
    d = post(c, "/sync", json={}).json()
    assert d["calls"] == 0 and d["deferred"][0]["code"] == "ledger_unavailable" and Fake.asked == []


def test_sync_refuses_foreign_manual_and_empty(w):
    c, st, _ = w
    assert post(c, "/sync", json={"account": "acc-nope"}).status_code == 404
    assert post(c, "/sync", json={"account": "acc-sav"}).status_code == 422          # a manual account has no feed
    assert post(c, "/sync", json={"account": "acc-main"}, who={"X-Brain-User": "dave", "X-Brain-Connectors": ""}).status_code == 404
    assert post(c, "/sync", json={}, who={"X-Brain-User": "dave", "X-Brain-Connectors": ""}).status_code == 422
    assert post(c, "/sync", json={"junk": 1}).status_code == 422
    assert Fake.asked == []


def test_sync_routes_need_the_native_store(client, monkeypatch):
    monkeypatch.setenv("FINANCE_VIEW_ENABLED", "1")
    monkeypatch.delenv("FINANCE_NATIVE_ENABLED", raising=False)
    assert client.post(P + "/sync", json={}).status_code == 404
    assert client.post(P + "/sync/check", json={}).status_code == 404


def test_sync_for_a_person_whose_bank_data_comes_from_the_external_workflow(w, monkeypatch):
    c, *_ = w
    monkeypatch.setenv("FINANCE_NATIVE_USERS", "somebody-else")
    for path in ("/sync/check", "/sync"):
        r = c.post(P + path, json={})                           # alice: Wealthfolio linked, not listed: wrapper, nothing linked natively
        assert r.status_code == 404 and "external workflow" in r.json()["detail"] and "cannot trigger" in r.json()["detail"]
    assert Fake.asked == []


def test_sync_now_in_derive_mode_without_a_working_deriver_writes_nothing(w, monkeypatch):
    c, st, _ledger = w
    for k in ("FINANCE_DERIVE_ENABLED", "FINANCE_RAW_ENABLED"):
        monkeypatch.setenv(k, "1")
    d = post(c, "/sync", json={}).json()
    assert d["inserted"] == 0 and Fake.asked == [] and any("derive_required" in e for e in d["errors"])
