# SPDX-License-Identifier: MPL-2.0
"""A first sync that needs more pages than one day's allowance finishes across days: the continuation key is kept and the next run resumes there instead of
paying for the first pages again. A fake aggregator pages the list; money, names and ids are invented."""
import asyncio
from datetime import timedelta

import httpx
from test_native_budget import NOW, Bank, entry, go, world

from finance_agent.native import budget
from finance_agent.native.providers import ConnectionPolicy


def run(c):
    return asyncio.run(c)


async def rows_of(st):
    from datetime import date
    return await st.transactions(["acc-0"], date(2025, 1, 1), date(2027, 12, 31))


def tx_requests(bank):
    return [c for c in bank.calls if c[1].endswith("/transactions") and c[2] == "BOOK"]


def test_a_one_call_a_day_bank_completes_a_five_page_first_sync_in_five_days_with_five_calls():
    async def case():
        st, bank, ledger = await world(("u1",)), Bank(("u1",), pages=5), budget.MemoryLedger()
        await ledger.save_policy("sess-1", ConnectionPolicy.restricted())
        reps, totals = [], []
        for day in range(5):
            reps.append(await go(st, bank, ledger, now=NOW + timedelta(days=day)))
            totals.append((len(tx_requests(bank)), len(await rows_of(st))))
        return reps, totals, ledger, bank
    reps, totals, ledger, bank = run(case())
    assert totals == [(1, 1), (2, 2), (3, 3), (4, 4), (5, 5)]                           # one page a day, never the first pages again
    assert [bool(r.deferred and "partial_first_sync" in r.deferred[0]) for r in reps] == [True] * 4 + [False] and reps[4].accounts == 1
    assert not any(r.errors for r in reps)
    assert run(budget.load_cursor(ledger, "sess-1", "u1")) is None                      # finished: the cursor is gone


def test_a_two_call_bank_takes_two_pages_a_day_and_the_window_stays_the_first_runs():
    async def case():
        st, bank, ledger = await world(("u1",)), Bank(("u1",), pages=5), budget.MemoryLedger()
        await ledger.save_policy("sess-1", ConnectionPolicy(max_calls_per_day=2, endpoints=("transactions",)))
        seen = []
        for day in range(3):
            await go(st, bank, ledger, now=NOW + timedelta(days=day))
            seen.append(len(await rows_of(st)))
            cur = await budget.load_cursor(ledger, "sess-1", "u1")
            seen.append((cur.since, cur.until) if cur else None)
        return seen, bank
    seen, bank = run(case())
    assert seen[0] == 2 and seen[2] == 4 and seen[4] == 5
    assert seen[1] is not None and seen[1] == seen[3]                                    # the same window, fixed by the first run
    assert seen[5] is None
    pages_asked = [c for c in bank.calls if c[1].endswith("/transactions")]
    assert len(pages_asked) == 5


def test_the_first_fetch_is_planned_at_the_pages_its_window_needs_when_the_page_size_is_known():
    async def case(page_days):
        st, bank, ledger = await world(("u1",)), Bank(("u1",), pages=3), budget.MemoryLedger()
        await ledger.save_policy("sess-1", ConnectionPolicy(page_days=page_days))
        rep = await go(st, bank, ledger, dry_run=True)
        return rep.planned[0]["calls"]
    assert run(case(30)) == ["transactions", "transactions", "transactions", "balances"]       # 90 days at 30 a page: three pages, and the balance still fits
    assert run(case(0)) == ["transactions", "balances"]                                       # unknown page size: one page planned, a stop mid-way resumes anyway
    assert budget.estimate_pages(NOW.date() - timedelta(days=90), NOW.date(), 30) == 3 and budget.estimate_pages(NOW.date(), NOW.date(), 30) == 1
    p, _ = budget.plan_calls(ConnectionPolicy(max_calls_per_day=2), False, pages=5)
    assert p == ["transactions", "transactions"]                                              # never more pages than calls, never fewer than one
    assert budget.plan_calls(ConnectionPolicy.restricted(), False, pages=5)[0] == ["transactions"]


def test_a_429_in_the_middle_keeps_what_arrived_blocks_the_connection_and_resumes_after_the_block():
    async def case():
        st, bank, ledger = await world(("u1",)), Bank(("u1",), pages=4), budget.MemoryLedger()
        orig = bank.handler

        def handler(req):
            if req.url.params.get("continuation_key") == "3":
                return httpx.Response(429, json={"error": "rate"}, headers={"retry-after": "60"})
            return orig(req)
        bank.handler = handler
        r1 = await go(st, bank, ledger)
        n1 = len(await rows_of(st))
        bank.handler = orig
        r_blocked = await go(st, bank, ledger, now=NOW + timedelta(hours=1))
        r2 = await go(st, bank, ledger, now=NOW + timedelta(days=1))
        return r1, n1, r_blocked, r2, len(await rows_of(st)), bank
    r1, n1, r_blocked, r2, total, bank = run(case())
    assert n1 == 2 and any("partial_first_sync" in d for d in r1.deferred) and not r1.errors
    assert r_blocked.calls == 0 and total == 4                                              # blocked for six hours, then the last pages arrive
    assert [c for c in bank.calls if c[1].endswith("/transactions")][-1][1].endswith("/transactions")


def test_a_continuation_key_the_bank_no_longer_knows_starts_the_window_again_without_duplicates():
    async def case():
        st, bank, ledger = await world(("u1",)), Bank(("u1",), pages=3), budget.MemoryLedger()
        await ledger.save_policy("sess-1", ConnectionPolicy.restricted())
        await go(st, bank, ledger)
        orig = bank.handler
        bank.handler = lambda req: httpx.Response(400, json={"error": "bad key"}) if req.url.params.get("continuation_key") else orig(req)
        r2 = await go(st, bank, ledger, now=NOW + timedelta(days=1))
        cur_after_fail = await budget.load_cursor(ledger, "sess-1", "u1")
        bank.handler = orig
        await go(st, bank, ledger, now=NOW + timedelta(days=2))
        return r2, cur_after_fail, len(await rows_of(st))
    r2, cur, n = run(case())
    assert r2.errors and cur is None and n == 1                                             # the old key is forgotten; page one again adds no second copy


def test_a_provider_that_cannot_resume_keeps_the_older_behaviour():
    from finance_agent.native.providers import BankFeedProvider

    class Plain(BankFeedProvider):
        id = "plain"
        async def institutions(self, c): return []
        async def start_consent(self, *a): ...
        async def complete_consent(self, *a): ...
        async def balances(self, c, u): return []
        async def transactions(self, c, u, s, e): return []
    w = budget.BudgetedProvider(Plain(), budget.MemoryLedger(), ConnectionPolicy(), "sess-1")
    assert w.supports_resume is False and run(w.transactions(None, "u1", NOW.date(), NOW.date())) == [] and w.partial is False
