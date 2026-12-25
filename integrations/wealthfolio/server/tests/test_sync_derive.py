# SPDX-License-Identifier: MPL-2.0
"""SPEC §925 C8-a, sync side: in derive mode the bank's rows go to the RAW LEDGER and finance.transaction is COPIED from it.
Invented data; memory stores; the fake bank of test_raw_enable_banking."""
import asyncio
from datetime import date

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


# -- attach tiers and the fail-closed gate ---------------------------------------------------------------------------

def test_pending_then_booked_with_other_day_and_text_is_attached_not_duplicated(tmp_path):
    bank = Bank()
    bank.pending["u1"] = [entry("", "2026-10-09", -120.0, name="Hotel", note="HOTEL EXAMPLE pre-authorisation", status="PDNG")]

    async def go():
        st, (raw, store) = await world(), feed(tmp_path)
        await go_sync(st, bank, raw)                                          # no native row yet: pending is not native
        bank.pending["u1"] = []
        bank.booked["u1"] = [entry("e77", "2026-10-11", -120.0, name="Hotel", note="HOTEL EXAMPLE")]
        await go_sync(st, bank, raw)                                          # dual write: the native row carries the BOOKED day and text
        ds = D.MemoryDeriveStore(st)
        rep = await D.derive_person(st, ds, raw.sink, "carol")
        return st, raw, ds, rep
    st, raw, ds, rep = run(go())
    t = rep.totals()
    assert (t["attach"], t["shifted"], t["insert"], t["legacy_only"], t["needs_review"]) == (1, 1, 0, 0, 0)
    rep2 = run(D.derive_person(st, ds, raw.sink, "carol", apply=True))
    assert len(rows(st)) == 1 and rep2.totals()["insert"] == 0


def test_a_history_row_with_the_n8n_text_is_attached_to_its_migrated_record(tmp_path):
    from finance_agent.native import dedup
    from finance_agent.native.model import with_fingerprints
    from finance_agent.native.rawledger import BatchSpec, RawInput
    from native_fixtures import tx

    async def go():
        st, (raw, store) = await world(), feed(tmp_path)
        await st.add_transactions("acc-1", "legacy:n8n", with_fingerprints("acc-1", [tx("u1", date(2026, 9, 3), -40.0, "CARD PAYMENT MARKET 0903")]))
        ref = await raw.sink.account_ref("carol", "eri-account:acc-1")
        await raw.sink.append("carol", BatchSpec("migration:n8n", "migration"), [RawInput(
            dedup.Row(ref, date(2026, 9, 4), -40.0, "EUR", "market purchase", provider="migration:n8n", txn_id="m1"), payload=None)])
        ds = D.MemoryDeriveStore(st)
        return st, await D.derive_person(st, ds, raw.sink, "carol", apply=True)
    st, rep = run(go())
    assert (rep.totals()["attach"], rep.totals()["insert"]) == (1, 0) and len(rows(st)) == 1


def test_two_candidates_are_not_guessed_apply_refuses_the_account_until_a_person_looks(tmp_path):
    from finance_agent.native import dedup
    from finance_agent.native.model import with_fingerprints
    from finance_agent.native.rawledger import BatchSpec, RawInput
    from native_fixtures import tx

    async def go():
        st, (raw, store) = await world(), feed(tmp_path)
        await st.add_transactions("acc-1", "legacy:n8n", with_fingerprints("acc-1", [
            tx("u1", date(2026, 9, 3), -40.0, "AAA"), tx("u1", date(2026, 9, 5), -40.0, "BBB")]))
        ref = await raw.sink.account_ref("carol", "eri-account:acc-1")
        await raw.sink.append("carol", BatchSpec("migration:n8n", "migration"), [RawInput(
            dedup.Row(ref, date(2026, 9, 4), -40.0, "EUR", "other words", provider="migration:n8n", txn_id="m1"), payload=None)])
        ds = D.MemoryDeriveStore(st)
        refused = await D.derive_person(st, ds, raw.sink, "carol", apply=True)
        n_before = len(await st.transactions(["acc-1"], date(2000, 1, 1), TODAY))
        deriver = D.derive_callable(st, ds, raw.sink)
        try:
            await deriver("carol", "acc-1")
            gate = "wrote"
        except Exception as e:  # noqa: BLE001
            gate = str(e)
        forced = await D.derive_person(st, ds, raw.sink, "carol", apply=True, allow_needs_review=True)
        return refused, n_before, gate, forced, len(await st.transactions(["acc-1"], date(2000, 1, 1), TODAY))
    refused, n_before, gate, forced, n_after = run(go())
    assert refused.accounts[0].refused and refused.accounts[0].needs_review == 1 and n_before == 2
    assert gate == "derive: needs_review" and forced.totals()["insert"] == 1 and n_after == 3


def test_a_confirmed_mapping_lets_a_one_call_a_day_bank_feed_the_ledger_without_a_details_call(tmp_path):
    from finance_agent.native import budget
    from finance_agent.native.providers import ConnectionPolicy
    bank = Bank()
    bank.booked["u1"] = [entry("e1", "2026-10-02", -12.5)]

    async def go():
        st, (raw, store) = await world(), feed(tmp_path)
        ref = await raw.sink.account_ref("carol", "eri-account:acc-1")
        await raw.sink.map_account("carol", "enable_banking", "u1", ref, "owner")       # the migration runbook's confirmation
        ledger = budget.MemoryLedger()
        await ledger.save_policy("sess-1", ConnectionPolicy.restricted())
        p = bank.provider()
        rep = await sync_all(st, lambda _id: p, TODAY, now=NOW, raw=raw, ledger=ledger)
        return rep, store, await ledger.account_ref("sess-1", "u1", budget.KIND_RAW_REF), ref
    rep, store, saved, ref = run(go())
    assert [c[0].rsplit("/", 1)[1] for c in bank.calls] == ["transactions"] and rep.raw_inserted == 1 and saved == ref and not rep.errors
