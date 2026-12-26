# SPDX-License-Identifier: MPL-2.0
"""Manual lot matching of a sale (docs/dev/eri-finance-settings.md 3.2.1): the pure rules, hand-worked, invented data (TST1, round amounts).
Three buys of 10 units: B1 @ 10 (cost 100), B2 @ 12 (120), B3 @ 20 (200). The method alone relieves them oldest first."""
from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest

from finance_agent.native.portfolio import lots as L
from finance_agent.native.portfolio import matching as M
from finance_agent.native.portfolio.types import CostMethod, DisposalKind

from test_portfolio_engine_support import act, config

D = Decimal
Z = D(0)


def buys():
    return [act("B1", "2026-01-05", "BUY", instrument="TST1", quantity=10, amount=100, currency="EUR"),
            act("B2", "2026-02-05", "BUY", instrument="TST1", quantity=10, amount=120, currency="EUR"),
            act("B3", "2026-03-05", "BUY", instrument="TST1", quantity=10, amount=200, currency="EUR")]


def sell(id, day, qty, amount):
    return act(id, day, "SELL", instrument="TST1", quantity=qty, amount=amount, currency="EUR")


def match(sell_root, lot_root, opened, units, sale_day="2026-04-10", id=1, state="confirmed"):
    return M.LotMatch(id, "alice", "A", sell_root, lot_root, date.fromisoformat(opened), D(units), date.fromisoformat(sale_day), state)


def pieces(res, sale_id):
    return [(d.lot_id, d.quantity, d.cost_relieved, d.realised) for d in res.disposals if d.activity_id == sale_id and d.kind == DisposalKind.SALE]


def by_origin(res, sale_id):
    lot = {l.id: l.origin_activity_id for l in res.all_lots}
    return [(lot[d.lot_id], d.quantity, d.cost_relieved, d.realised) for d in res.disposals if d.activity_id == sale_id]


def replay(acts, matches=(), **kw):
    cfg = config(**kw)
    return L.replay(acts, replace(cfg, lot_matches=M.engine_matches(matches), roots=L.root_map(acts)) if matches else cfg)


def test_no_match_is_byte_identical_to_the_default():
    acts = buys() + [sell("S1", "2026-04-10", 15, 300)]
    plain = L.replay(acts, config())
    with_empty = L.replay(acts, replace(config(), lot_matches={}, roots={}))
    assert repr(plain.disposals) == repr(with_empty.disposals) and repr(plain.all_lots) == repr(with_empty.all_lots)
    assert by_origin(plain, "S1") == [("B1", 10, 100, 100), ("B2", 5, 60, 40)]           # FIFO: 300 proceeds split by units (20 each)


def test_a_full_match_relieves_the_named_lot_not_the_oldest():
    acts = buys() + [sell("S1", "2026-04-10", 10, 300)]
    r = replay(acts, [match("S1", "B3", "2026-03-05", 10)])
    assert by_origin(r, "S1") == [("B3", 10, 200, 100)]                                   # realised 300 - 200, not 300 - 100
    assert {l.origin_activity_id for l in r.open_lots()} == {"B1", "B2"}


def test_a_partial_match_takes_the_named_units_first_and_the_method_does_the_rest():
    acts = buys() + [sell("S1", "2026-04-10", 15, 300)]
    r = replay(acts, [match("S1", "B3", "2026-03-05", 4)])
    got = by_origin(r, "S1")
    assert got[0] == ("B3", 4, 80, 0)                                                      # 4 of B3: cost 80, proceeds 300*4/15 = 80
    assert [(o, q) for o, q, _, _ in got[1:]] == [("B1", 10), ("B2", 1)]                  # FIFO for the other 11
    assert sum(g[1] for g in got) == 15 and sum(g[2] for g in got) == 80 + 100 + 12
    assert sum(g[3] for g in got) == 300 - (80 + 100 + 12) == 108                           # realised = proceeds - cost relieved, exactly


def test_the_method_is_not_hardcoded_lifo_and_hifo_relieve_the_rest_their_own_way():
    acts = buys() + [sell("S1", "2026-04-10", 15, 300)]
    ms = [match("S1", "B1", "2026-01-05", 3)]
    lifo = by_origin(replay(acts, ms, method="lifo"), "S1")
    assert [(o, q) for o, q, _, _ in lifo] == [("B1", 3), ("B3", 10), ("B2", 2)]
    hifo = by_origin(replay(acts, ms, method="hifo"), "S1")
    assert [(o, q) for o, q, _, _ in hifo] == [("B1", 3), ("B3", 10), ("B2", 2)]


def test_two_lots_matched_to_one_sale_and_one_lot_relieved_by_two_sales():
    acts = buys() + [sell("S1", "2026-04-10", 10, 250), sell("S2", "2026-04-20", 10, 260)]
    ms = [match("S1", "B2", "2026-02-05", 6, id=1), match("S1", "B3", "2026-03-05", 4, id=2),
          match("S2", "B3", "2026-03-05", 6, id=3, sale_day="2026-04-20"), match("S2", "B2", "2026-02-05", 4, id=4, sale_day="2026-04-20")]
    r = replay(acts, ms)
    assert sorted(by_origin(r, "S1")) == [("B2", 6, 72, 250 * 6 / 10 - 72), ("B3", 4, 80, 250 * 4 / 10 - 80)]
    assert sorted((o, q) for o, q, _, _ in by_origin(r, "S2")) == [("B2", 4), ("B3", 6)]
    assert {l.origin_activity_id for l in r.open_lots()} == {"B1"}                         # B2 and B3 are used up between the two sales


def test_cost_is_conserved_with_a_match_and_a_split_between_buy_and_sell():
    acts = buys() + [act("SP", "2026-03-20", "SPLIT", instrument="TST1", split_ratio=2),
                     sell("S1", "2026-04-10", 12, 300)]
    # after the split B1 and B2 hold 20 units each (B3 opened after the split day: 10)
    r = replay(acts, [match("S1", "B2", "2026-02-05", 12)])
    assert by_origin(r, "S1") == [("B2", 12, 72, 300 - 72)]                                # 120 * 12/20 of cost
    total_cost = sum(l.cost_total for l in r.open_lots()) + sum(d.cost_relieved for d in r.disposals)
    assert total_cost == 420                                                               # 100 + 120 + 200: nothing created or lost


def test_a_match_to_a_lot_not_open_that_day_is_an_issue_and_the_sale_falls_back_to_the_method():
    acts = buys() + [sell("S0", "2026-02-20", 5, 70), sell("S1", "2026-02-25", 5, 100)]
    r = replay(acts, [match("S1", "B3", "2026-03-05", 5, sale_day="2026-02-25")])           # B3 opens AFTER this sale
    assert [i.code for i in r.issues] == [L.MATCH_UNUSABLE]
    assert by_origin(r, "S1") == [("B1", 5, 50, 50)]                                        # FIFO took over; the sale itself is not refused


def test_a_match_on_a_used_up_lot_falls_back_and_reports():
    acts = buys() + [sell("S0", "2026-04-01", 10, 150), sell("S1", "2026-04-10", 5, 100)]
    r = replay(acts, [match("S0", "B1", "2026-01-05", 10, id=1, sale_day="2026-04-01"), match("S1", "B1", "2026-01-05", 5, id=2)])
    assert [(i.code, i.activity_id) for i in r.issues] == [(L.MATCH_UNUSABLE, "S1")]
    assert by_origin(r, "S1") == [("B2", 5, 60, 40)]


def test_matched_units_above_the_sale_are_clipped_with_an_issue():
    acts = buys() + [sell("S1", "2026-04-10", 4, 100)]
    r = replay(acts, [match("S1", "B2", "2026-02-05", 6)])
    assert L.MATCH_UNUSABLE in {i.code for i in r.issues} and by_origin(r, "S1") == [("B2", 4, 48, 52)]


def test_the_average_method_ignores_matches_and_says_so():
    acts = buys() + [sell("S1", "2026-04-10", 10, 300)]
    r = replay(acts, [match("S1", "B3", "2026-03-05", 10)], method="average")
    assert [i.code for i in r.issues] == [L.MATCH_UNUSABLE]
    assert [(d.quantity, d.cost_relieved, d.realised) for d in r.disposals] == \
        [(d.quantity, d.cost_relieved, d.realised) for d in L.replay(acts, config(method="average")).disposals]


def test_an_account_transfer_or_closing_adjustment_never_reads_matches():
    acts = buys() + [act("TO", "2026-04-10", "TRANSFER_OUT", instrument="TST1", quantity=10, currency="EUR", flow="external")]
    r = replay(acts, [match("TO", "B3", "2026-03-05", 10)])
    assert [i.code for i in r.issues] == [] and by_origin(r, "TO")[0][0] == "B1"           # FIFO, no gain


def test_a_match_follows_the_sale_through_its_corrections():
    # S1 is corrected (a new row that supersedes it): the match names the FIRST row and still applies
    s1 = sell("S1", "2026-04-10", 10, 300)
    fixed = act("S1b", "2026-04-10", "SELL", instrument="TST1", quantity=10, amount=310, currency="EUR", supersedes="S1")
    r = replay(buys() + [s1, fixed], [match("S1", "B3", "2026-03-05", 10)])
    assert by_origin(r, "S1b") == [("B3", 10, 200, 110)]


def test_outcomes_reports_both_replays_and_the_realised_difference():
    acts = buys() + [sell("S1", "2026-04-10", 10, 300)]
    cfg = config()
    before = M.outcome(acts, cfg, "S1", [])
    after = M.outcome(acts, cfg, "S1", [match("S1", "B3", "2026-03-05", 10)])
    assert (before.realised, after.realised) == (200, 100) and not before.pieces[0].manual and after.pieces[0].manual
    assert before.method == "fifo" and after.cost == 200 and after.proceeds == 300
    assert M.outcome(acts, cfg, "nope", []) is None


def test_open_lots_on_lists_what_is_left_for_a_sale_to_name():
    acts = buys() + [sell("S0", "2026-04-01", 4, 80), sell("S1", "2026-04-10", 10, 300)]
    cfg = config()
    left = M.open_lots_on(acts, cfg, date(2026, 4, 10), "TST1", "A", [], exclude_sell="S1")
    assert [(r, u) for r, _, u, _ in left] == [("B1", 6), ("B2", 10), ("B3", 10)]          # S0 took 4 of B1 by FIFO; S1 itself is left out
    left = M.open_lots_on(acts, cfg, date(2026, 4, 10), "TST1", "A", [match("S0", "B3", "2026-03-05", 4, sale_day="2026-04-01")], exclude_sell="S1")
    assert [(r, u) for r, _, u, _ in left] == [("B1", 10), ("B2", 10), ("B3", 6)]


def test_caps_a_sale_never_exceeds_its_quantity_and_a_lot_never_its_opening_units():
    live = [match("S1", "B1", "2026-01-05", 6, id=1)]
    M.check_caps(live, match("S1", "B2", "2026-02-05", 4, id=2), D(10), D(10))
    with pytest.raises(M.OverMatched):
        M.check_caps(live, match("S1", "B2", "2026-02-05", 5, id=2), D(10), D(10))
    with pytest.raises(M.OverMatched):
        M.check_caps(live, match("S2", "B1", "2026-01-05", 5, id=2), D(10), D(10))        # B1 would be relieved for 11 > 10
    M.check_caps(live, match("S2", "B1", "2026-01-05", 4, id=2), D(10), D(10))
    # an undone match counts for nothing
    assert M.engine_matches([match("S1", "B1", "2026-01-05", 6, state="undone")]) == {}


def test_realised_total_moves_between_sales_when_a_match_changes_what_a_later_sale_takes():
    acts = buys() + [sell("S1", "2026-04-10", 10, 300), sell("S2", "2026-04-20", 10, 300)]
    cfg = config()
    base = M.realised_total(acts, cfg, [], "TST1")
    swapped = M.realised_total(acts, cfg, [match("S1", "B3", "2026-03-05", 10)], "TST1")
    assert base == 600 - 220 == 380 and swapped == 600 - 300 == 300      # S1 takes B3 (cost 200), so S2 gets B1 (100) instead of B2 (120)
