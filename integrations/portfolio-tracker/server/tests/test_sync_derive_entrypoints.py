# SPDX-License-Identifier: MPL-2.0
"""Every sync entry point (CLI, daily job, in-app sync) runs in derive mode the same way: the ledger first, the native store copied
from it. A pass over an account that already holds derived rows adds nothing, and with derive mode on a pass without a deriver
refuses to write bank rows directly. Invented data; memory stores."""
import asyncio

import pytest

from finance_agent.native import derive as D
from finance_agent.native import syncjob
from finance_agent.native.budget import MemoryLedger
from finance_agent.native.sync import sync_all
from test_raw_enable_banking import Bank, NOW, TODAY, entry, feed, world


def run(c):
    return asyncio.run(c)


async def arows(st):
    return sorted((r["transaction_id"], r["amount"]) for r in await st.transactions(["acc-1"], TODAY.replace(year=2000), TODAY))


def rows(st):
    return run(arows(st))


class Notices:
    async def __call__(self, *a):
        return True


def _d(base, name):
    (base / name).mkdir()
    return base / name


def bank_with_rows():
    bank = Bank()
    bank.booked["u1"] = [entry("e1", "2026-10-02", -12.5), entry("e2", "2026-10-09", -3.0, name="Bakery")]
    return bank


async def cron_pass(st, bank, raw, deriver):
    p = bank.provider()
    return await syncjob.run_pass(st, syncjob.MemorySyncStatus(), lambda _id: p, TODAY, ledger=MemoryLedger(), notifier=Notices(),
                                  now=NOW, raw=raw, raw_planned=True, deriver=deriver, force=True, is_native=lambda person: True)


def test_cron_pass_after_derived_rows_adds_no_row_and_matches_the_cli_path(monkeypatch, tmp_path):
    monkeypatch.setenv("FINANCE_DERIVE_ENABLED", "1")
    monkeypatch.setenv("FINANCE_RAW_ENABLED", "1")
    monkeypatch.setenv("FINANCE_NATIVE_ENABLED", "1")

    async def go():
        bank = bank_with_rows()
        # the CLI path: two passes with the deriver
        st_cli, (raw_cli, _) = await world(), feed(_d(tmp_path, "a"))
        d1 = D.derive_callable(st_cli, D.MemoryDeriveStore(st_cli), raw_cli.sink)
        p = bank.provider()
        await sync_all(st_cli, lambda _i: p, TODAY, now=NOW, raw=raw_cli, deriver=d1)
        # the cron path: first pass, then a second one over the account that already holds derived rows
        st_job, (raw_job, _) = await world(), feed(_d(tmp_path, "b"))
        d2 = D.derive_callable(st_job, D.MemoryDeriveStore(st_job), raw_job.sink)
        r1 = await cron_pass(st_job, bank, raw_job, d2)
        first = await arows(st_job)
        r2 = await cron_pass(st_job, bank, raw_job, d2)
        return st_cli, st_job, first, r1, r2
    st_cli, st_job, first, r1, r2 = run(go())
    assert (r1.failed, r2.failed) == (0, 0)
    assert rows(st_job) == first and len(first) == 2          # second pass: 0 new rows
    assert rows(st_job) == rows(st_cli)                       # same ids and amounts as the CLI path
    assert all(tid.startswith("raw:") for tid, _ in first)


def test_derive_mode_without_a_deriver_refuses_to_write_and_makes_no_bank_call(monkeypatch, tmp_path):
    monkeypatch.setenv("FINANCE_DERIVE_ENABLED", "1")
    monkeypatch.setenv("FINANCE_RAW_ENABLED", "1")
    monkeypatch.setenv("FINANCE_NATIVE_ENABLED", "1")

    async def go():
        bank = bank_with_rows()
        st, (raw, _) = await world(), feed(tmp_path)
        rep = await cron_pass(st, bank, raw, None)
        return st, bank, rep
    st, bank, rep = run(go())
    assert rep.failed == 1 and rows(st) == [] and bank.tx_calls() == []


def test_without_derive_mode_the_direct_write_still_works(monkeypatch, tmp_path):
    for k in ("FINANCE_DERIVE_ENABLED",):
        monkeypatch.delenv(k, raising=False)

    async def go():
        bank = bank_with_rows()
        st, (raw, _) = await world(), feed(tmp_path)
        p = bank.provider()
        return st, await sync_all(st, lambda _i: p, TODAY, now=NOW, raw=raw)
    st, rep = run(go())
    assert rep.errors == [] and len(rows(st)) == 2


def test_deriver_for_is_none_when_the_mode_is_off_or_there_is_no_ledger():
    env_off = {}
    env_on = {"FINANCE_DERIVE_ENABLED": "1", "FINANCE_RAW_ENABLED": "1", "FINANCE_NATIVE_ENABLED": "1"}
    assert run(D.deriver_for(None, object(), "", env_off)) is None
    assert run(D.deriver_for(None, None, "", env_on)) is None
