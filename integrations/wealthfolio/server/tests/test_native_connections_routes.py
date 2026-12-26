# SPDX-License-Identifier: MPL-2.0
"""The Connections page's server side: the read-only state of each bank connection and the removal of one. Invented data only."""
import asyncio
import json
from datetime import timedelta

import pytest
from native_fixtures import CAROL, NOW, TODAY, seed

from finance_agent import scopes
from finance_agent.native.budget import ConnectionPolicy, MemoryLedger
from finance_agent.native.model import Connection, StoredAccount
from finance_agent.native.store import MemoryStore
from finance_agent.native.syncjob import MemorySyncStatus

P = "/app/view/v1/native/connections"
DAVE = {"X-Brain-User": "dave", "X-Brain-Connectors": ""}


def run(c):
    return asyncio.run(c)


async def more(store):
    """A second bank that ends in 10 days (Powens style id), a third whose consent is over, and one of Dave's."""
    for cid, prov, inst, name, days, state in (("sess-2", "powens", "FR:uuid-9", "Sample Credit", 10, "ok"),
                                              ("sess-3", "enable_banking", "XX:Old Bank", "Old Bank", -3, "expired")):
        await store.save_connection(Connection(id=cid, provider=prov, institution_id=inst, institution_name=name, person="carol",
                                               consent_expires_at=NOW + timedelta(days=days), state=state, last_ok_at=NOW - timedelta(days=9)))
        await store.save_account(StoredAccount(id="acc-" + cid[-1], person="carol", name="Card " + cid[-1], kind="bank", titolari=("carol",),
                                               connection_id=cid, source_uid="uu-" + cid[-1], mask="FR76 0000 9876", institution=name))
    await store.save_connection(Connection(id="sess-d", provider="powens", institution_id="FR:x", institution_name="Dave Bank", person="dave",
                                           consent_expires_at=NOW + timedelta(days=50)))
    await store.save_account(StoredAccount(id="acc-d", person="dave", name="Dave current", titolari=("dave",), connection_id="sess-d", source_uid="d1"))
    return store


@pytest.fixture
def w(client, monkeypatch):
    from finance_agent import app as appmod
    store = run(more(run(seed(MemoryStore()))))
    monkeypatch.setenv("FINANCE_VIEW_ENABLED", "1")
    monkeypatch.setenv("FINANCE_NATIVE_ENABLED", "1")
    monkeypatch.setenv("FINANCE_SCOPES", json.dumps({}))
    monkeypatch.setenv("FINANCE_TODAY", TODAY.isoformat())
    monkeypatch.delenv("FINANCE_PLAN_STALE_DAYS", raising=False)
    appmod.app.state.native_store = store
    appmod.app.state.call_ledger = MemoryLedger()
    appmod.app.state.sync_status = MemorySyncStatus()
    appmod.app.state.clock = lambda: NOW
    yield client, store, appmod.app.state
    for k in ("native_store", "call_ledger", "sync_status", "clock"):
        setattr(appmod.app.state, k, None)
    scopes.bind({})


def by_bank(d):
    return {c["bank"]: c for c in d["connections"]}


def test_each_connection_says_its_provider_consent_and_stale_state(w):
    c, *_ = w
    d = c.get(P, headers=CAROL).json()
    banks = by_bank(d)
    assert set(banks) == {"Example Bank", "Sample Credit", "Old Bank"}                      # never Dave's, never a pending request
    ex, sc, old = banks["Example Bank"], banks["Sample Credit"], banks["Old Bank"]
    assert (ex["provider"], sc["provider"], old["provider"]) == ("fake", "powens", "enable_banking")
    assert ex["consent"]["state"] == "ok" and ex["consent"]["days_left"] == 60 and not ex["stale"]
    assert sc["consent"]["state"] == "expiring" and sc["consent"]["days_left"] == 10 and sc["stale"] is True      # last ok 9 days ago, limit 3
    assert old["consent"]["state"] == "expired" and old["last_error"]["code"] == "consent_expired" and old["sync"]["can"] is False
    assert sc["country"] == "FR" and sc["institution_id"] == "FR:uuid-9" and old["country"] == "XX"
    assert d["stale_days"] == 3 and d["warn_days"] == 14


def test_stale_days_follow_the_plan_setting_and_a_per_account_flag(w, monkeypatch):
    c, *_ = w
    acc = {a["id"]: a for a in by_bank(c.get(P, headers=CAROL).json())["Example Bank"]["accounts"]}
    assert acc["acc-main"]["days_behind"] == 2 and acc["acc-main"]["stale"] is False
    monkeypatch.setenv("FINANCE_PLAN_STALE_DAYS", "1")
    acc = {a["id"]: a for a in by_bank(c.get(P, headers=CAROL).json())["Example Bank"]["accounts"]}
    assert acc["acc-main"]["stale"] is True


def test_the_answer_never_carries_a_session_id_an_account_number_or_a_secret(w):
    c, *_ = w
    text = c.get(P, headers=CAROL).text
    for bad in ("sess-1", "sess-2", "sess-3", "9876 ", "FR76", "uid-main", "uu-"):
        assert bad not in text, bad
    accs = [a for x in c.get(P, headers=CAROL).json()["connections"] for a in x["accounts"]]
    assert {a["mask"] for a in accs} <= {"", "•••• 1234", "•••• 9876"} and "•••• 9876" in {a["mask"] for a in accs}


def test_calls_used_today_a_block_and_an_exhausted_budget_are_shown_honestly(w):
    c, st, state = w
    led = state.call_ledger
    run(led.save_policy("sess-1", ConnectionPolicy(max_calls_per_day=4, runs_per_day=2)))
    for _ in range(4):
        assert run(led.reserve("sess-1", "uid-main", TODAY, "transactions", 4, NOW))
    ex = by_bank(c.get(P, headers=CAROL).json())["Example Bank"]
    assert ex["budget"] == {"used_today": 4, "allowed_today": 4, "remaining": 0}
    assert ex["sync"]["can"] is False and ex["sync"]["code"] == "daily_budget" and ex["sync"]["next_allowed"]
    run(led.block("sess-2", NOW + timedelta(hours=6), "429"))
    sc = by_bank(c.get(P, headers=CAROL).json())["Sample Credit"]
    assert sc["paused"]["code"] == "blocked" and sc["paused"]["until"] and sc["sync"]["can"] is False


def test_a_healthy_connection_can_sync_and_shows_what_remains(w):
    c, *_ = w
    ex = by_bank(c.get(P, headers=CAROL).json())["Example Bank"]
    assert ex["sync"] == {"can": True, "code": "", "message": ""} and ex["paused"] is None
    assert ex["budget"]["remaining"] == ex["budget"]["allowed_today"] - ex["budget"]["used_today"] > 0


def test_the_scheduled_sync_state_is_shown_and_a_missing_log_does_not_blank_the_page(w):
    c, st, state = w
    run(state.sync_status.put({"connection_id": "sess-2", "person": "carol", "provider": "powens", "last_run_at": NOW, "last_success_at": NOW - timedelta(hours=2),
                               "last_result": "provider_error", "last_error_class": "provider_error", "failure_streak": 2, "next_run_at": NOW + timedelta(hours=12)}))
    sc = by_bank(c.get(P, headers=CAROL).json())["Sample Credit"]
    assert sc["last_error"]["code"] == "provider_error" and "bank" in sc["last_error"]["message"] and sc["failure_streak"] == 2
    assert sc["next_run_at"].startswith("2026-10-12T20:00") and not sc["stale"]
    state.sync_status = None                                                      # no log, no DSN: the connections are still listed
    assert len(c.get(P, headers=CAROL).json()["connections"]) == 3


def test_without_the_call_counter_the_budget_is_unknown_and_sync_is_refused(w):
    c, st, state = w
    state.call_ledger = None
    ex = by_bank(c.get(P, headers=CAROL).json())["Example Bank"]
    assert ex["budget"] is None and ex["sync"]["code"] == "ledger_unavailable" and ex["sync"]["can"] is False


def test_remove_stops_the_feed_keeps_the_accounts_and_is_only_for_the_owner(w):
    c, st, _ = w
    ref = by_bank(c.get(P, headers=CAROL).json())["Sample Credit"]["ref"]
    assert c.post(P + "/remove", headers=DAVE, json={"ref": ref}).status_code == 404          # somebody else's connection is just as unknown
    assert c.post(P + "/remove", headers=CAROL, json={"ref": "0" * 12}).status_code == 404
    assert c.post(P + "/remove", headers=CAROL, json={"ref": ref, "x": 1}).status_code == 422
    assert c.post(P + "/remove", headers=CAROL, json={"ref": "sess-2"}).status_code == 422     # a session id is not a handle
    r = c.post(P + "/remove", headers=CAROL, json={"ref": ref})
    assert r.status_code == 200 and r.json() == {"removed": True, "bank": "Sample Credit", "provider": "powens", "accounts_kept": 1}
    left = run(st.accounts("carol"))
    kept = next(a for a in left if a.id == "acc-2")
    assert kept.connection_id == "" and {x.connection_id for x in left if x.id != "acc-2"} >= {"sess-1"}
    assert "Sample Credit" not in by_bank(c.get(P, headers=CAROL).json())
    assert [x.id for x in run(st.connections("dave"))] == ["sess-d"]                         # Dave's is untouched


def test_the_routes_are_off_with_the_view_flag_and_hidden_from_the_agent_document(w, monkeypatch):
    c, *_ = w
    assert P not in json.dumps(c.get("/openapi.json").json())
    monkeypatch.delenv("FINANCE_VIEW_ENABLED")
    assert c.get(P, headers=CAROL).status_code == 404
    assert c.post(P + "/remove", headers=CAROL, json={"ref": "0" * 12}).status_code == 404


def test_renew_is_not_offered_for_a_one_session_bank_or_a_connection_another_feed_reads(w):
    c, st, state = w
    d = c.get(P, headers=CAROL).json()
    ex = by_bank(d)["Example Bank"]
    assert ex["renew"]["can"] in (True, False)
    run(state.call_ledger.save_policy("sess-1", ConnectionPolicy(external_consumer=True)))
    ex = by_bank(c.get(P, headers=CAROL).json())["Example Bank"]
    assert ex["renew"]["can"] is False and ex["renew"]["code"] == "external_consumer"
    run(state.call_ledger.save_policy("sess-1", ConnectionPolicy()))
    ex = by_bank(c.get(P, headers=CAROL).json())["Example Bank"]
    assert ex["renew"] == {"can": True, "code": "", "message": ""}
    conn = next(x for x in run(st.connections("carol")) if x.id == "sess-1")
    run(state.call_ledger.set_one_session(conn.provider, conn.institution_id, True))
    ex = by_bank(c.get(P, headers=CAROL).json())["Example Bank"]
    assert ex["renew"]["can"] is False and ex["renew"]["code"] == "new_consent_blocked"
    state.call_ledger = None
    ex = by_bank(c.get(P, headers=CAROL).json())["Example Bank"]
    assert ex["renew"]["can"] is False and ex["renew"]["code"] == "ledger_unavailable"
