# SPDX-License-Identifier: MPL-2.0
"""SPEC §925 C8-a, sync side: in derive mode the bank's rows go to the RAW LEDGER and finance.transaction is COPIED from it.
Invented data; memory stores; the fake bank of test_raw_enable_banking."""
import asyncio

from finance_agent.native import derive as D
from finance_agent.native.store import MemoryStore
from finance_agent.native.sync import sync_all
from finance_agent.native.rawsync import RawFeed
from finance_agent.native.rawledger import RawSink, MemoryRawStore
from finance_agent.native import rawcrypto

from test_raw_enable_banking import Bank, NOW, TODAY, entry, feed, world


def run(c):
    return asyncio.run(c)


async def go_sync(st, bank, raw, deriver=None):
    p = bank.provider()
    return await sync_all(st, lambda _id: p, TODAY, now=NOW, raw=raw, deriver=deriver)


def rows(st, acc="acc-1"):
    return run(st.transactions([acc], TODAY.replace(year=2000), TODAY))


def test_in_derive_mode_the_native_store_is_copied_from_the_ledger_and_a_second_run_adds_nothing(tmp_path):
    bank = Bank()
    bank.booked["u1"] = [entry("e1", "2026-10-02", -12.5), entry("e2", "2026-10-09", -3.0, name="Bakery")]
    bank.pending["u1"] = [entry("", "2026-10-10", -9.0, status="PDNG")]

    async def go():
        st, (raw, store) = await world(), feed(tmp_path)
        d = D.derive_callable(st, D.MemoryDeriveStore(st), raw.sink)
        r1 = await go_sync(st, bank, raw, d)
        r2 = await go_sync(st, bank, raw, d)
        return st, store, r1, r2
    st, store, r1, r2 = run(go())
    assert (r1.derived_inserted, r2.derived_inserted, r1.errors, r2.errors) == (2, 0, [], [])
    assert len(store.records) == 3 and sorted(r["amount"] for r in rows(st)) == [-12.5, -3.0]          # pending is in the ledger, not native
    assert all(r["transaction_id"].startswith("raw:") for r in rows(st))


def test_dual_write_rows_already_there_are_attached_when_derive_mode_starts(tmp_path):
    bank = Bank()
    bank.booked["u1"] = [entry("e1", "2026-10-02", -12.5), entry("e2", "2026-10-09", -3.0, name="Bakery")]

    async def go():
        st, (raw, store) = await world(), feed(tmp_path)
        await go_sync(st, bank, raw)                                          # the dual write of R3: native rows without raw_id
        d = D.derive_callable(st, D.MemoryDeriveStore(st), raw.sink)
        return st, await go_sync(st, bank, raw, d)
    st, r = run(go())
    assert (r.derived_attached, r.derived_inserted) == (2, 0) and len(rows(st)) == 2


def test_a_failing_ledger_still_saves_the_download_the_old_way_and_derive_attaches_it_later(tmp_path):
    bank = Bank()
    bank.booked["u1"] = [entry("e1", "2026-10-02", -12.5)]

    async def go():
        st = await world()
        broken = RawFeed(RawSink(MemoryRawStore(), master=lambda: rawcrypto.load_master({})))          # no key file
        d = D.derive_callable(st, D.MemoryDeriveStore(st), broken.sink)
        r1 = await go_sync(st, bank, broken, d)
        good, store = feed(tmp_path)
        d2 = D.derive_callable(st, D.MemoryDeriveStore(st), good.sink)
        r2 = await go_sync(st, bank, good, d2)
        return st, r1, r2
    st, r1, r2 = run(go())
    assert any("raw_key_missing" in e for e in r1.errors) and r1.inserted == 1                      # not lost
    assert (r2.derived_attached, r2.derived_inserted) == (1, 0) and len(rows(st)) == 1               # attached, not duplicated


def test_an_ambiguous_ledger_account_is_reported_and_nothing_is_duplicated(tmp_path):
    bank = Bank()
    bank.booked["u1"] = [entry("e1", "2026-10-02", -12.5)]

    async def go():
        st, (raw, store) = await world(), feed(tmp_path)
        from finance_agent.native.model import StoredAccount
        await st.save_account(StoredAccount(id="acc-2", person="carol", name="Main again", titolari=("carol",), connection_id="sess-1", source_uid="u1"))
        d = D.derive_callable(st, D.MemoryDeriveStore(st), raw.sink)
        return st, await go_sync(st, bank, raw, d)
    st, r = run(go())
    assert any("ambiguous_account_ref" in e for e in r.errors) and rows(st) == []
