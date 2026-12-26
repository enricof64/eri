# SPDX-License-Identifier: MPL-2.0
"""The manual lot matches of a sale (docs/dev/eri-finance-settings.md 3.2.1) in the portfolio store, on BOTH backends (memory twin and Postgres through the
fake driver): round trip, revival of a pair, the two caps, undo, the watermark, per-person isolation, and a recompute that reads them. Invented data."""
from datetime import date
from decimal import Decimal

import pytest
from portfolio_store_support import D, make_backend, run

from finance_agent.native.portfolio import store as PS
from finance_agent.native.portfolio.matching import LotMatch, OverMatched
from finance_agent.native.portfolio.recompute import recompute_account
from finance_agent.native.portfolio.store import PortfolioError

CAROL, DAVE = "carol", "dave"


@pytest.fixture(params=["memory", "pg"])
def be(request, monkeypatch):
    return make_backend(request.param, monkeypatch)


def m(sell="S1", lot="B1", opened=date(2026, 1, 5), units="6", day=date(2026, 4, 10), person=CAROL, account="acc-1"):
    return LotMatch(0, person, account, sell, lot, opened, D(units), day)


def test_round_trip_revival_and_the_two_caps(be):
    run(be.account(CAROL, "acc-1"))
    s = be.store
    a = run(s.match_lot(CAROL, m(units="6"), D("10"), D("10")))
    assert a.id and a.units == D("6") and a.state == "confirmed" and a.decided_by == "person" and a.pair == ("S1", "B1", date(2026, 1, 5))
    again = run(s.match_lot(CAROL, m(units="6"), D("10"), D("10")))
    assert again.id == a.id and len(run(s.lot_matches(CAROL))) == 1                     # the same pair is one row
    run(s.match_lot(CAROL, m(units="4", lot="B2", opened=date(2026, 2, 5)), D("10"), D("10")))      # a second lot for the same sale: 6 + 4
    with pytest.raises(OverMatched):
        run(s.match_lot(CAROL, m(units="1", lot="B3", opened=date(2026, 3, 5)), D("10"), D("10")))  # the sale has no unit left to match
    with pytest.raises(OverMatched):
        run(s.match_lot(CAROL, m(sell="S2", units="5", day=date(2026, 4, 20)), D("10"), D("10")))    # B1 would be relieved for 11 > 10
    run(s.match_lot(CAROL, m(sell="S2", units="4", day=date(2026, 4, 20)), D("10"), D("10")))        # 6 + 4: exactly what B1 opened with
    run(s.match_lot(CAROL, m(units="5", lot="B1"), D("10"), D("10")))                               # lowering one's own pair frees room: it is replaced, not added
    with pytest.raises(OverMatched):
        run(s.match_lot(CAROL, m(units="7"), D("10"), D("10")))                                      # 7 + S2's 4 > 10 on B1


def test_undo_keeps_the_row_frees_the_room_and_a_pair_can_be_revived(be):
    run(be.account(CAROL, "acc-1"))
    s = be.store
    a = run(s.match_lot(CAROL, m(units="10"), D("10"), D("10")))
    with pytest.raises(OverMatched):
        run(s.match_lot(CAROL, m(sell="S2", units="1", day=date(2026, 4, 20)), D("10"), D("10")))
    u = run(s.undo_match(CAROL, a.id))
    assert u.state == "undone" and [x.state for x in run(s.lot_matches(CAROL))] == ["undone"] and run(s.lot_matches(CAROL, "acc-1", ("confirmed",))) == []
    run(s.match_lot(CAROL, m(sell="S2", units="1", day=date(2026, 4, 20)), D("10"), D("10")))
    back = run(s.match_lot(CAROL, m(units="9"), D("10"), D("10")))
    assert back.id == a.id and back.state == "confirmed" and back.units == D("9")           # revived, not duplicated
    assert run(s.undo_match(CAROL, 999)) is None


def test_a_write_moves_the_recompute_watermark_to_the_sale_day_and_nothing_else_is_derived_here(be):
    run(be.account(CAROL, "acc-1"))
    s = be.store
    assert run(s.account(CAROL, "acc-1")).dirty_from is None
    run(s.match_lot(CAROL, m(day=date(2026, 4, 10)), D("10"), D("10")))
    assert run(s.account(CAROL, "acc-1")).dirty_from == date(2026, 4, 10)
    run(s.clear_dirty(CAROL, "acc-1"))
    run(s.undo_match(CAROL, 1))
    assert run(s.account(CAROL, "acc-1")).dirty_from == date(2026, 4, 10)
    run(s.drop_derived(CAROL, "acc-1"))                                                      # dropping the derived rows keeps the facts
    assert len(run(s.lot_matches(CAROL))) == 1


def test_one_person_never_reads_writes_or_undoes_anothers(be):
    run(be.account(CAROL, "acc-1"))
    run(be.account(DAVE, "acc-2"))
    s = be.store
    a = run(s.match_lot(CAROL, m(), D("10"), D("10")))
    assert run(s.lot_matches(DAVE)) == [] and run(s.undo_match(DAVE, a.id)) is None
    with pytest.raises(PortfolioError):
        run(s.match_lot(DAVE, m(person=DAVE, account="acc-1"), D("10"), D("10")))             # acc-1 is carol's
    run(s.match_lot(DAVE, m(person=DAVE, account="acc-2"), D("10"), D("10")))                  # the same ids for another person do not collide with carol's caps
    assert [x.person for x in run(s.lot_matches(CAROL))] == [CAROL]


def test_a_recompute_reads_the_matches_not_only_the_op(be, monkeypatch):
    monkeypatch.setenv("FINANCE_NATIVE_ENABLED", "1")
    monkeypatch.setenv("FINANCE_PORTFOLIO_ENABLED", "1")
    run(be.account(CAROL, "acc-1"))
    s = be.store
    inst = "ins-tst1"
    run(s.save_instrument(PS.Instrument(inst, CAROL, "Test fund", "equity", "EUR", ticker="TST1")))
    from finance_agent.native.portfolio import entry
    ids = [run(entry.create_activity(s, CAROL, entry.ActivityArgs(account_id="acc-1", day=d, type=t, instrument=inst, quantity=D("10"), amount=D(a), currency="EUR")))["activity_id"]
           for d, t, a in ((date(2026, 1, 5), "BUY", "100"), (date(2026, 3, 5), "BUY", "200"), (date(2026, 4, 10), "SELL", "300"))]
    run(recompute_account(s, CAROL, "acc-1", date(2026, 12, 15), full=True))
    assert sum(d.realised for d in run(s.disposals(CAROL, "acc-1"))) == D("200")             # FIFO: 300 - 100
    run(s.match_lot(CAROL, m(sell=ids[2], lot=ids[1], opened=date(2026, 3, 5), units="10"), D("10"), D("10")))
    run(recompute_account(s, CAROL, "acc-1", date(2026, 12, 15)))                              # the plain incremental recompute, as a job would run it
    assert sum(d.realised for d in run(s.disposals(CAROL, "acc-1"))) == D("100")             # the matched lot: 300 - 200
    run(s.undo_match(CAROL, 1))
    run(recompute_account(s, CAROL, "acc-1", date(2026, 12, 15)))
    assert sum(d.realised for d in run(s.disposals(CAROL, "acc-1"))) == D("200")             # back to the default
