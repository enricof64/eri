# SPDX-License-Identifier: MPL-2.0
"""A direct feed write must not put a second copy of a movement the raw ledger already copied into finance.transaction
(`raw:<id>`), even when the bank words the line differently; a similar-but-not-equal line is held for a person, not copied;
and `history annul-feed-twins` repairs the rows that were already doubled, reversibly. Invented data."""
import asyncio
from datetime import date

import pytest

from finance_agent.native import twin_repair as TR
from finance_agent.native.history_purge import PurgeError
from finance_agent.native.model import FeedTransaction
from finance_agent.native.sync import sync_all

from test_raw_enable_banking import Bank, NOW, TODAY, entry, world


def run(c):
    return asyncio.run(c)


def ledger_copy(raw_id, day, amount, text):
    return FeedTransaction(account_uid="u1", booked_at=day, amount=amount, description=text, fingerprint=f"raw:{raw_id}")


async def synced(existing, booked):
    st = await world()
    await st.add_transactions("acc-1", "migration:enable_banking", existing)
    bank = Bank()
    bank.booked["u1"] = booked
    p = bank.provider()
    rep = await sync_all(st, lambda _id: p, TODAY, now=NOW)
    return st, rep


def rows(st):
    return run(st.transactions(["acc-1"], date(2000, 1, 1), TODAY))


def test_a_line_worded_differently_but_normalising_the_same_is_not_written_twice():
    day = date(2026, 10, 2)
    st, rep = run(synced([ledger_copy(7, day, 512000.0, "Transfer in 02/10/2026 ref 246813579 from Example Org")],
                         [entry("e1", "2026-10-02", 512000.0, name="Example Org", note="TRANSFER IN from  example org", dbit=False)]))
    assert len(rows(st)) == 1 and rows(st)[0]["transaction_id"] == "raw:7" and rep.inserted == 0


def test_two_identical_lines_against_one_ledger_copy_leave_one_to_write():
    day = date(2026, 10, 2)
    st, rep = run(synced([ledger_copy(7, day, -4.5, "card cafe")],
                         [entry("e1", "2026-10-02", -4.5, note="CARD CAFE"), entry("e2", "2026-10-02", -4.5, note="CARD CAFE")]))
    assert len(rows(st)) == 2 and rep.inserted == 1


def test_a_similar_line_is_held_for_review_and_not_copied():
    day = date(2026, 10, 2)
    st, rep = run(synced([ledger_copy(7, day, -143.21, "payment shop north branch card")],
                         [entry("e1", "2026-10-02", -143.21, note="PAYMENT SHOP SOUTH CARD")]))
    assert len(rows(st)) == 1 and rep.inserted == 0
    assert any("needs_review: held_rows=1" in e for e in rep.errors)


def test_a_different_line_on_the_same_day_and_amount_is_still_written():
    day = date(2026, 10, 2)
    st, rep = run(synced([ledger_copy(7, day, -20.0, "rent agency")], [entry("e1", "2026-10-02", -20.0, note="GROCERY MARKET")]))
    assert len(rows(st)) == 2 and rep.inserted == 1 and not rep.errors


def test_an_exact_line_keeps_its_twin_even_when_a_similar_one_comes_first():
    day = date(2026, 10, 2)
    st, rep = run(synced([ledger_copy(7, day, -9.0, "bakery downtown")],
                         [entry("e1", "2026-10-02", -9.0, note="BAKERY DOWNTOWN EAST"), entry("e2", "2026-10-02", -9.0, note="BAKERY DOWNTOWN")]))
    # the exact line takes the copy; the similar one finds no twin left and is a new movement
    assert rep.inserted == 1 and len(rows(st)) == 2


# -- the repair ---------------------------------------------------------------------------------------------------------

_n = [100]


def row(day, cents, text, source, fp=None, raw=None, cat=None):
    _n[0] += 1
    return TR.Row(_n[0], day, cents, "EUR", source, raw, cat, fp or f"{_n[0]:032x}", text)


@pytest.fixture
def dump(tmp_path):
    p = tmp_path / "dump.sql.gz"
    p.write_bytes(b"x" * 4096)
    return str(p)


def doubled():
    """A real +512000 and a small outflow, each stored twice: the ledger copy and a direct row with other wording."""
    d = date(2026, 12, 14)
    return [row(d, 51200000, "Transfer in 14/12/2026 ref 55443322 Example Org", "migration:eb", fp="raw:99", raw=99),
            row(d, 51200000, "TRANSFER IN REF Example Org", "eb"),
            row(date(2026, 12, 15), -14321, "payment shop north branch card", "migration:eb", fp="raw:100", raw=100),
            row(date(2026, 12, 15), -14321, "PAYMENT SHOP SOUTH CARD", "eb")]


def repair(rows_, **kw):
    store = TR.MemoryRepairStore({"a1": rows_}, kw.pop("refs", None))
    batch, res = run(TR.annul_feed_twins(store, "nova", ["a1"], ["a1"], **kw))
    return store, batch, res[0]


def test_dry_run_counts_the_provable_twin_and_the_review_band_and_changes_nothing():
    store, _, r = repair(doubled())
    assert (r.candidates, r.strict, r.review_band, r.annulled, r.value_cents) == (2, 1, 1, 0, 51200000) and len(store.rows["a1"]) == 4


def test_apply_annuls_only_the_strict_twin_keeps_the_ledger_copy_and_a_rerun_does_nothing(dump):
    store, batch, r = repair(doubled(), apply=True, dump_confirmed=dump)
    assert r.annulled == 1 and sorted(x.fingerprint[:4] for x in store.rows["a1"] if x.fingerprint.startswith("raw:")) == ["raw:", "raw:"]
    assert len(store.rows["a1"]) == 3 and sum(x.cents for x in store.rows["a1"] if x.cents > 0) == 51200000      # one +512000 left
    _, _, again = repair(store.rows["a1"], apply=True, dump_confirmed=dump)
    assert again.annulled == 0


def test_the_review_band_goes_only_when_asked(dump):
    store, _, r = repair(doubled(), apply=True, dump_confirmed=dump, include_review_band=True)
    assert r.annulled == 2 and len(store.rows["a1"]) == 2


def test_restore_puts_the_rows_back(dump):
    store, batch, r = repair(doubled(), apply=True, dump_confirmed=dump)
    n = run(TR.restore_batch(store, "nova", ["a1"], ["a1"], batch))
    assert n == 1 and len(store.rows["a1"]) == 4


def test_a_categorised_or_referenced_row_is_never_annulled(dump):
    rows_ = doubled()
    rows_[1] = TR.Row(rows_[1].id, rows_[1].day, rows_[1].cents, "EUR", "eb", None, "income", rows_[1].fingerprint, rows_[1].text)
    _, _, r = repair(rows_, apply=True, dump_confirmed=dump)
    assert r.annulled == 0 and r.skipped == {"category": 1}
    rows_ = doubled()
    _, _, r = repair(rows_, apply=True, dump_confirmed=dump, refs={rows_[1].fingerprint[:12]: ["transfer_link"]})
    assert r.annulled == 0 and r.skipped == {"referenced": 1}


def test_apply_needs_a_dump_a_known_account_and_history_rows_are_not_candidates(dump):
    store = TR.MemoryRepairStore({"a1": doubled()})
    with pytest.raises(PurgeError):
        run(TR.annul_feed_twins(store, "nova", ["a1"], ["a1"], apply=True))
    with pytest.raises(PurgeError):
        run(TR.annul_feed_twins(store, "nova", ["zz"], ["a1"]))
    d = date(2026, 12, 14)
    hist = [row(d, 100, "x coffee", "migration:eb", fp="raw:1", raw=1), row(d, 100, "x coffee", "legacy:wf")]
    _, _, r = repair(hist, apply=True, dump_confirmed=dump)
    assert r.candidates == 0
