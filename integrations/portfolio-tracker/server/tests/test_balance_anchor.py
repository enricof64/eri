# SPDX-License-Identifier: MPL-2.0
"""The balance fallback: anchor + movements after it, shown with its source and date, never a silent zero, and refused while a
suspected duplicate sits among the movements it would count. Invented accounts and amounts."""
import asyncio
from datetime import date, timedelta

import pytest
from native_fixtures import TODAY, seed

from finance_agent.native import balance_anchor as BA
from finance_agent.native.adapter import NativeAdapter
from finance_agent.native.model import FeedTransaction, StoredAccount
from finance_agent.native.store import MemoryStore, StoreError


def run(c):
    return asyncio.run(c)


def mv(day, amount, text="shop", provider="enable_banking", fp="f", cur="EUR"):
    return {"date": day, "amount": amount, "currency": cur, "provider": provider, "transaction_id": fp, "description": text}


A = BA.Anchor("acc-x", 1000.0, date(2026, 10, 1), "typed")


def test_anchor_plus_movements_strictly_after_the_anchor_day():
    rows = [mv(date(2026, 10, 1), -999.0, fp="a"),            # the anchor day: already inside the anchor
            mv(date(2026, 10, 2), -40.5, "rent", fp="b"), mv(date(2026, 10, 5), 200.0, "salary", fp="c")]
    c = BA.compute(A, rows, "EUR", TODAY)
    assert c.ok and c.value == 1159.5 and c.moves == 2 and c.last_move == date(2026, 10, 5)


def test_a_movement_today_counts_and_one_dated_tomorrow_does_not():
    c = BA.compute(A, [mv(TODAY, -10.0, fp="a"), mv(TODAY + timedelta(days=1), -500.0, fp="b")], "EUR", TODAY)
    assert c.value == 990.0 and c.moves == 1


def test_no_movement_after_the_anchor_is_the_anchor_itself():
    c = BA.compute(A, [], "EUR", TODAY)
    assert c.ok and c.value == 1000.0 and c.moves == 0 and c.last_move is None


def test_an_anchor_in_the_future_and_another_currency_are_refused_not_guessed():
    assert BA.compute(BA.Anchor("acc-x", 5.0, TODAY + timedelta(days=1), "typed"), [], "EUR", TODAY).reason == "no_anchor_in_range"
    c = BA.compute(A, [mv(date(2026, 10, 3), -1.0, cur="USD", fp="a")], "EUR", TODAY)
    assert not c.ok and c.reason == "other_currency"


def test_a_duplicated_leg_blocks_the_computed_balance_instead_of_doubling_it():
    """Regression: the same +512000 stored twice (the ledger's copy and a direct feed row worded differently) would have shown ~1.4M."""
    d = date(2026, 10, 3)
    rows = [mv(d, 512000.0, "Transfer in 03/10/2026 ref 55443322 Example Org", provider="migration:enable_banking", fp="raw:99"),
            mv(d, 512000.0, "TRANSFER IN REF Example Org", fp="a1b2c3d4e5f6")]
    c = BA.compute(A, rows, "EUR", TODAY)
    assert not c.ok and c.value is None and c.reason == "suspected_duplicate" and c.suspects == 1
    one = BA.compute(A, rows[:1], "EUR", TODAY)
    assert one.ok and one.value == 513000.0                                # resolved (the direct row annulled): a normal figure


def test_a_similar_pair_counts_as_suspected_and_two_real_identical_lines_do_not():
    d = date(2026, 10, 3)
    sim = [mv(d, -143.21, "payment shop north branch card", provider="migration:enable_banking", fp="raw:100"),
           mv(d, -143.21, "PAYMENT SHOP SOUTH CARD", fp="x1")]
    assert not BA.compute(A, sim, "EUR", TODAY).ok
    two = [mv(d, -4.5, "card cafe", fp="a"), mv(d, -4.5, "card cafe", fp="b")]       # no ledger copy involved: two coffees
    assert BA.compute(A, two, "EUR", TODAY).value == 991.0


def test_a_duplicate_before_the_anchor_does_not_matter():
    d = date(2026, 9, 20)
    rows = [mv(d, 70.0, "x", provider="migration:enable_banking", fp="raw:1"), mv(d, 70.0, "x", fp="y")]
    assert BA.compute(A, rows, "EUR", TODAY).ok


# -- the view -------------------------------------------------------------------------------------------------------------

async def _bank_without_balance(anchor=None, rows=(), balance=None):
    st = await seed(MemoryStore())
    await st.save_account(StoredAccount(id="acc-x", person="carol", name="Second bank", kind="bank", titolari=("carol",), institution="Example Bank 2",
                                        balance=balance, balance_at=TODAY if balance is not None else None))
    if rows:
        await st.add_transactions("acc-x", "enable_banking", list(rows))
    anchors = BA.MemoryAnchorStore()
    if anchor:
        await anchors.put(anchor)
    return NativeAdapter(st, "carol", anchors=anchors)


def ftx(day, amount, text, fp):
    return FeedTransaction(account_uid="u", booked_at=day, amount=amount, description=text, fingerprint=fp)


def worth(ad):
    nw = run(ad.net_worth("1M", TODAY))
    return {t.view: t.value for t in nw.totals}, nw


def test_the_view_shows_the_computed_balance_with_its_source_and_date():
    base, _ = worth(run(_bank_without_balance()))
    ad = run(_bank_without_balance(BA.Anchor("acc-x", 300.0, date(2026, 10, 1), "typed"),
                                   [ftx(date(2026, 10, 3), -50.0, "shop", "k1"), ftx(date(2026, 10, 4), 10.0, "refund", "k2")]))
    tot, nw = worth(ad)
    assert round(tot["total"] - base["total"], 2) == 260.0
    note = next(w for w in nw.meta.warnings if "computed from the ledger" in w)
    assert "2026-10-01" in note and "a typed balance" in note and "2 movement(s)" in note
    assert any(s.kind == "computed" for s in nw.meta.sources)
    acc = next(a for a in run(ad.accounts(TODAY)).accounts if a.id == "acc-x")
    assert acc.value == 260.0 and acc.as_of == date(2026, 10, 4)
    assert any("computed from the ledger" in w for w in run(ad.accounts(TODAY)).meta.warnings)
    assert nw.history[-1].net == tot["net"]


def test_without_an_anchor_it_stays_an_explicit_warning_and_never_a_computed_number():
    ad = run(_bank_without_balance(None, [ftx(date(2026, 10, 3), -50.0, "shop", "k1")]))
    tot, nw = worth(ad)
    base, _ = worth(run(_bank_without_balance()))
    assert tot["total"] == base["total"] and any("Second bank: no balance yet" in w for w in nw.meta.warnings)


def test_a_suspected_duplicate_shows_a_warning_not_a_number_in_the_view():
    d = date(2026, 10, 3)
    ad = run(_bank_without_balance(BA.Anchor("acc-x", 300.0, date(2026, 10, 1), "typed"),
                                   [ftx(d, 512000.0, "Transfer in 03/10/2026 ref 55443322 Example Org", "raw:99"),
                                    ftx(d, 512000.0, "TRANSFER IN REF Example Org", "a1b2c3d4e5f6")]))
    tot, nw = worth(ad)
    base, _ = worth(run(_bank_without_balance()))
    assert tot["total"] == base["total"]                                       # not 1.4M, not the single figure either: nothing is added
    assert any("NOT computed" in w and "duplicate" in w for w in nw.meta.warnings)


def test_a_feed_balance_always_wins_over_an_anchor():
    ad = run(_bank_without_balance(BA.Anchor("acc-x", 300.0, date(2026, 10, 1), "typed"), [ftx(date(2026, 10, 3), -50.0, "shop", "k1")], balance=777.0))
    acc = next(a for a in run(ad.accounts(TODAY)).accounts if a.id == "acc-x")
    assert acc.value == 777.0 and not any("computed from the ledger" in w for w in worth(ad)[1].meta.warnings)


def test_setting_an_anchor_checks_the_account_the_date_and_the_source():
    store = BA.MemoryAnchorStore()
    ok = run(BA.set_anchor(store, ["acc-x"], "acc-x", 12.345, date(2026, 10, 1), "wealthfolio", "x" * 500, TODAY))
    assert ok.amount == 12.35 and len(ok.note) == 200 and run(store.anchors(["acc-x"]))["acc-x"].source == "wealthfolio"
    for bad in (dict(account_id="acc-y"), dict(as_of=TODAY + timedelta(days=1)), dict(source="guess")):
        kw = dict(account_id="acc-x", as_of=date(2026, 10, 1), source="typed")
        kw.update(bad)
        with pytest.raises(StoreError):
            run(BA.set_anchor(store, ["acc-x"], kw["account_id"], 1.0, kw["as_of"], kw["source"], "", TODAY))
    assert run(store.clear("acc-x")) is True and run(store.clear("acc-x")) is False
