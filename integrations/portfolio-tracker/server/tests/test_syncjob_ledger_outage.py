# SPDX-License-Identifier: MPL-2.0
"""A raw-ledger outage fails the daily pass (non-zero exit, failed>0, no bank call) instead of reporting failed=0; the call budget
counts on the bank's day, not the UTC day. Invented data."""
import asyncio
from datetime import date, datetime, timedelta, timezone

import pytest

from finance_agent.native import budget, syncjob
from finance_agent.native.budget import MemoryLedger
from finance_agent.native.providers import ConnectionPolicy
from finance_agent.native.store import MemoryStore, StoreError


def run(c):
    return asyncio.run(c)


def test_the_pass_fails_and_makes_no_bank_call_when_the_ledger_cannot_start(monkeypatch, capsys):
    monkeypatch.setenv("FINANCE_NATIVE_ENABLED", "1")
    monkeypatch.setenv("FINANCE_RAW_ENABLED", "1")
    import finance_agent.native.store as S
    import finance_agent.native.rawledger as RL
    import finance_agent.native.person_setting as PS

    class St(MemoryStore):
        def __init__(self, dsn=None):
            super().__init__()

    class Down:
        def __init__(self, dsn=None):
            pass

        async def ensure_schema(self):
            raise StoreError("raw store down")

    class Led(MemoryLedger):
        def __init__(self, dsn=None):
            super().__init__()

    async def noop(*a, **k):
        return None
    monkeypatch.setattr(S, "PgStore", St)
    monkeypatch.setattr(budget, "PgLedger", Led)
    monkeypatch.setattr(RL, "PgRawStore", Down)
    monkeypatch.setattr(PS, "warm", noop)
    monkeypatch.setattr(syncjob, "status_from_env", lambda *a, **k: syncjob.MemorySyncStatus())
    called = []
    monkeypatch.setattr(syncjob, "run_pass", lambda *a, **k: called.append(1))
    rc = run(syncjob._main(["run"]))
    out = capsys.readouterr().out
    assert rc == 1 and called == [] and "failed=1" in out and "raw ledger" in out


def test_a_second_run_on_the_same_paris_day_is_refused_even_across_the_utc_midnight():
    policy = ConnectionPolicy(max_calls_per_day=1)
    late = datetime(2026, 12, 26, 23, 5, tzinfo=timezone.utc)        # 00:05 on 27/12 in Paris, still 26/12 in UTC
    morning = datetime(2026, 12, 27, 5, 17, tzinfo=timezone.utc)     # 06:17 in Paris
    assert budget.day_of(late) == budget.day_of(morning) == date(2026, 12, 27)

    async def go():
        led = MemoryLedger()
        ok1 = await led.reserve("c1", "u1", budget.day_of(late), "transactions", 1, late)
        v = await budget.assess(led, policy, "c1", "u1", morning)
        return ok1, v
    ok1, v = run(go())
    assert ok1 and v.code == "daily_budget"


def test_the_budget_day_zone_is_configurable_and_falls_back_to_the_default(monkeypatch):
    t = datetime(2026, 12, 26, 23, 5, tzinfo=timezone.utc)
    monkeypatch.setenv("FINANCE_BUDGET_TZ", "UTC")
    assert budget.day_of(t) == date(2026, 12, 26)
    monkeypatch.setenv("FINANCE_BUDGET_TZ", "Not/AZone")
    assert budget.day_of(t) == date(2026, 12, 27)
    monkeypatch.delenv("FINANCE_BUDGET_TZ")
    assert budget.day_end(t) == datetime(2026, 12, 27, 23, 0, tzinfo=timezone.utc)
