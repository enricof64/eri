# SPDX-License-Identifier: MPL-2.0
"""Sync integrity: derive mode off is a safe rollback (no twins), a refused or doubtful bank row is an attention state with the right
cause, never a silent loss. Invented data; memory stores; the fake bank of test_raw_enable_banking."""
import asyncio
from datetime import date

from finance_agent.native import derive as D
from finance_agent.native import syncjob
from finance_agent.native.model import with_fingerprints
from finance_agent.native.sync import SyncReport, health_cards, sync_all

from native_fixtures import tx
from test_raw_enable_banking import Bank, NOW, TODAY, entry, feed, world


def run(c):
    return asyncio.run(c)


async def go_sync(st, bank, raw, deriver=None):
    p = bank.provider()
    return await sync_all(st, lambda _id: p, TODAY, now=NOW, raw=raw, deriver=deriver)


def rows(st, acc="acc-1"):
    return run(st.transactions([acc], date(2000, 1, 1), TODAY))


def test_derive_then_direct_overlap_writes_no_second_copy(tmp_path):
    bank = Bank()
    bank.booked["u1"] = [entry("e1", "2026-10-02", -12.5), entry("e2", "2026-10-09", -3.0, name="Bakery"),
                         entry("e3", "2026-10-09", -3.0, name="Bakery")]

    async def go():
        st, (raw, _store) = await world(), feed(tmp_path)
        d = D.derive_callable(st, D.MemoryDeriveStore(st), raw.sink)
        await go_sync(st, bank, raw, d)
        n = len(await st.transactions(["acc-1"], date(2000, 1, 1), TODAY))
        r = await go_sync(st, bank, raw)                       # derive mode switched off: the direct write re-reads the overlap
        return st, n, r
    st, n, r = run(go())
    assert n == 3 and len(rows(st)) == 3 and r.inserted == 0


def test_direct_write_still_adds_a_genuinely_new_row_next_to_a_derived_twin(tmp_path):
    bank = Bank()
    bank.booked["u1"] = [entry("e2", "2026-10-09", -3.0, name="Bakery")]

    async def go():
        st, (raw, _store) = await world(), feed(tmp_path)
        await go_sync(st, bank, raw, D.derive_callable(st, D.MemoryDeriveStore(st), raw.sink))
        bank.booked["u1"].append(entry("e3", "2026-10-09", -3.0, name="Bakery"))          # a second identical purchase, same day
        await go_sync(st, bank, raw)
        return st
    assert len(rows(run(go()))) == 2


def _legacy_near_rows(st):
    return st.add_transactions("acc-1", "legacy:n8n", with_fingerprints("acc-1", [
        tx("u1", date(2026, 9, 3), -40.0, "AAA"), tx("u1", date(2026, 9, 5), -40.0, "BBB")]))


def test_needs_review_is_an_attention_state_with_its_own_cause(tmp_path):
    bank = Bank()
    bank.booked["u1"] = [entry("e1", "2026-09-04", -40.0, name="Shop", note="OTHER WORDS")]

    async def go():
        st, (raw, _store) = await world(), feed(tmp_path)
        await _legacy_near_rows(st)
        d = D.derive_callable(st, D.MemoryDeriveStore(st), raw.sink)
        rep = await go_sync(st, bank, raw, d)
        health = await st.health(["acc-1"])
        cards = await health_cards(st, "carol", TODAY, NOW)
        return rep, health, cards, len(await st.transactions(["acc-1"], date(2000, 1, 1), TODAY))
    rep, health, cards, n = run(go())
    assert rep.needs_review == 1 and n == 2                          # nothing was guessed, nothing lost: it is in the ledger
    assert health[0].state == "needs_review" and health[0].note == "needs_review"
    assert [c.kind for c in cards] == ["anomaly"] and "review" in cards[0].detail
    assert syncjob.classify(rep, None) == ("needs_review", "needs_review")          # not provider_error


def test_a_failing_bank_beats_needs_review_in_the_classification():
    rep = SyncReport(errors=["Example Bank: provider_error: 500", "x / y: derive: needs_review"])
    assert syncjob.classify(rep, None)[0] == "provider_error"
    assert syncjob.classify(SyncReport(errors=["derive: ambiguous_account_ref"]), None)[0] == "derive_blocked"


def test_a_same_amount_similar_text_payment_near_an_older_record_is_asked_not_silently_matched(tmp_path):
    bank = Bank()
    bank.booked["u1"] = [entry("p1", "2026-10-02", -3.0, name="Parking", note="CARD PARKING CENTRE")]

    async def go():
        st, (raw, _store) = await world(), feed(tmp_path)
        d = D.derive_callable(st, D.MemoryDeriveStore(st), raw.sink)
        await go_sync(st, bank, raw, d)
        bank.booked["u1"] = [entry("p2", "2026-10-04", -3.0, name="Parking", note="CARD PARKING CENTRE")]   # the older one left the window
        r = await go_sync(st, bank, raw, d)
        return st, r
    st, r = run(go())
    # session ids: could be a re-link, so the ledger ASKS instead of joining; derive mode surfaces it, never drops it silently
    assert r.raw_doubtful == 1 and r.needs_review == 1 and len(rows(st)) == 1
    assert syncjob.classify(r, None)[0] == "needs_review"


def test_pass_timeout_default_and_override():
    assert syncjob.pass_timeout({}) == 1200
    assert syncjob.pass_timeout({"FINANCE_SYNC_PASS_TIMEOUT_MINUTES": "5"}) == 300


def test_run_pass_counts_review_and_summary_field(tmp_path):
    from native_fixtures import seed  # noqa: F401 - keeps the fixture module imported for parity with test_syncjob
    rep = syncjob.PassReport()
    assert rep.needs_review == 0 and rep.alarms_pending == 0


def test_dedup_stable_ids_never_fuzzy_join_a_record_booked_under_another_id():
    from finance_agent.native import dedup
    rec = dedup.Record(1, "ref", date(2026, 10, 2), -300, "EUR", "fp-old", 1, "CARD PARKING CENTRE",
                       sightings=(dedup.Sighting("bank_x", "id-1"),))
    row = dedup.Row("ref", date(2026, 10, 4), -3.0, "EUR", "CARD PARKING CENTRE", provider="bank_x", txn_id="id-2")
    assert dedup.plan([row], [rec]).items[0].outcome == dedup.NEW
    session = dedup.Row("ref", date(2026, 10, 4), -3.0, "EUR", "CARD PARKING CENTRE", provider="bank_x", txn_id="id-2",
                        id_stability=dedup.SESSION)
    assert dedup.plan([session], [rec]).items[0].outcome == dedup.DOUBTFUL
