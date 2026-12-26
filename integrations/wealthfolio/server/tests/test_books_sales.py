# SPDX-License-Identifier: MPL-2.0
"""Books, the sale side (docs/dev/eri-finance-settings.md 3.2.1): matching a sale to purchase lots by hand. Idempotency, undo, caps, the agent
refused, the sheet, per-person isolation, the recompute, the audit trail. In-memory stores; the same twin on the fake Postgres driver. Invented data."""
from datetime import date
from decimal import Decimal

import pytest

import finance_agent.books.sales  # noqa: F401  register
import finance_agent.books.securities  # noqa: F401
from books_support import World, do, run
from finance_agent.books import registry, sales as SA
from finance_agent.native.portfolio import entry, instruments as ins
from finance_agent.native.portfolio.matching import LotMatch, OverMatched
from finance_agent.native.portfolio.recompute import derived_digest, recompute_account
from finance_agent.native.portfolio.store import PortfolioAccount
from finance_agent.plan.opsbase import OpError, StaleRequest

D = Decimal


@pytest.fixture(autouse=True)
def _flags(monkeypatch):
    monkeypatch.setenv("FINANCE_NATIVE_ENABLED", "1")
    monkeypatch.setenv("FINANCE_PORTFOLIO_ENABLED", "1")


@pytest.fixture
def w():
    return World()


def mk(w, person="alice", account="a-brk"):
    """Three purchases of 10 units (100, 120, 200) and a sale of 15 units for 300 on 2026-04-10: FIFO relieves B1 and 5 of B2."""
    inst = run(ins.create_instrument(w.ps, person, currency="EUR", name="World fund", ticker="WRLD", exchange_mic="XETR"))
    ids = []
    for day, amount in ((date(2026, 1, 5), "100"), (date(2026, 2, 5), "120"), (date(2026, 3, 5), "200")):
        r = run(entry.create_activity(w.ps, person, entry.ActivityArgs(account_id=account, day=day, type="BUY", instrument=inst.id, quantity=D("10"),
                                                                       amount=D(amount), currency="EUR")))
        ids.append(r["activity_id"])
    s = run(entry.create_activity(w.ps, person, entry.ActivityArgs(account_id=account, day=date(2026, 4, 10), type="SELL", instrument=inst.id,
                                                                   quantity=D("15"), amount=D("300"), currency="EUR")))
    return ids, s["activity_id"]


def realised(w, person="alice", account="a-brk"):
    run(recompute_account(w.ps, person, account, date(2026, 12, 15), full=True))
    return sum((d.realised for d in run(w.ps.disposals(person, account))), D(0))


def test_the_default_is_fifo_and_a_match_changes_the_gain_after_the_recompute(w):
    (b1, b2, b3), s = mk(w)
    base = realised(w)
    assert base == D("300") - D("160")                                    # FIFO: 100 + 60 of cost
    _, msg = do("sale_match", w.ctx(), "alice", {"activity_id": s, "lot_activity_id": b3, "units": "4", "ack": ["gain_changes"]})
    assert "saved" in msg
    acct = run(w.ps.account("alice", "a-brk"))
    assert acct.dirty_from == date(2026, 4, 10)                           # only the derived rows from the sale's day are stale
    assert realised(w) == D("300") - D("192")                             # 4 of B3 (80) + B1 (100) + 1 of B2 (12)
    pieces = run(w.ps.disposals("alice", "a-brk"))
    lots = {l.id: l.origin_activity_id for l in run(w.ps.lots("alice", "a-brk", open_only=False))}
    assert sorted((lots[d.lot_id], d.quantity) for d in pieces) == sorted([(b3, D("4")), (b1, D("10")), (b2, D("1"))])


def test_undo_restores_the_default_byte_for_byte(w):
    (b1, b2, b3), s = mk(w)
    run(recompute_account(w.ps, "alice", "a-brk", date(2026, 12, 15), full=True))
    before = run(derived_digest(w.ps, "alice", "a-brk"))
    do("sale_match", w.ctx(), "alice", {"activity_id": s, "lot_activity_id": b3, "ack": ["gain_changes", "later_sales_change"]})
    run(recompute_account(w.ps, "alice", "a-brk", date(2026, 12, 15), full=True))
    assert run(derived_digest(w.ps, "alice", "a-brk")) != before
    (m,) = run(w.ps.lot_matches("alice", "a-brk", ("confirmed",)))
    _, msg = do("sale_unmatch", w.ctx(), "alice", {"match_id": m.id})
    assert "removed" in msg
    run(recompute_account(w.ps, "alice", "a-brk", date(2026, 12, 15), full=True))
    assert run(derived_digest(w.ps, "alice", "a-brk")) == before
    assert [x.state for x in run(w.ps.lot_matches("alice"))] == ["undone"]            # the row stays: the audit of what the person once decided
    _, again = do("sale_unmatch", w.ctx(), "alice", {"match_id": m.id})
    assert "Already" in again


def test_a_match_survives_any_recompute_not_only_the_one_the_op_made(w):
    (b1, b2, b3), s = mk(w)
    do("sale_match", w.ctx(), "alice", {"activity_id": s, "lot_activity_id": b3, "units": "10", "ack": ["gain_changes"]})
    a = realised(w)
    assert a == D("300") - D("200") - D("50")                                           # B3 whole (cost 200), then 5 of B1 by FIFO (cost 50)
    # full rebuilds from scratch are identical (derived rows are rebuilt, the match is an input)
    assert realised(w) == a


def test_the_sheet_shows_both_gains_and_creates_nothing(w):
    (b1, b2, b3), s = mk(w)
    o = registry.OPS["sale_match"]
    clean = o.validate({"activity_id": s, "lot_activity_id": b3, "units": "10"})
    sh = run(registry.SHEETS["sale_match"](w.ctx(), "alice", clean))
    e = sh["effect"]
    assert e["realised_before_cents"] == 14000                                           # 300 - (100 + 60)
    assert e["realised_after_cents"] == 5000                                             # B3 whole: 200 - 200 = 0; the other 5 units follow FIFO: 100 - 50
    assert e["lots_created"] == 0 and e["lots_written"] == 0
    assert [p["by_hand"] for p in e["pieces_after"]][0] is True
    assert {c["code"] for c in sh["checks"]} >= {"gain_changes", "method_rest"}
    assert sh["sale"]["method"] == "fifo" and sh["lot"]["units_open_before_sale"] == "10"
    assert run(w.ps.lot_matches("alice")) == []                                          # a preview writes nothing


def test_a_warning_must_be_acknowledged_and_a_stale_sheet_is_refused(w):
    (b1, b2, b3), s = mk(w)
    c = w.ctx()
    o = registry.OPS["sale_match"]
    clean = o.validate({"activity_id": s, "lot_activity_id": b3, "units": "4"})
    prep = run(o.prepare(c, "alice", clean))
    clean["rev"] = prep.rev
    with pytest.raises(OpError, match="gain_changes"):
        run(o.execute(c, "alice", dict(clean)))
    assert run(w.ps.lot_matches("alice")) == []
    stale = dict(clean, ack=["gain_changes"], rev="0" * 16)
    with pytest.raises(StaleRequest):
        run(o.execute(c, "alice", stale))
    with pytest.raises(OpError, match="confirm the sheet"):
        run(o.execute(c, "alice", o.validate({"activity_id": s, "lot_activity_id": b3, "units": "4", "ack": ["gain_changes"]})))
    run(o.execute(c, "alice", dict(clean, ack=["gain_changes"])))
    assert len(run(w.ps.lot_matches("alice", None, ("confirmed",)))) == 1


def test_a_match_is_idempotent_and_another_amount_needs_an_undo_first(w):
    (b1, b2, b3), s = mk(w)
    a = {"activity_id": s, "lot_activity_id": b3, "units": "4", "ack": ["gain_changes"]}
    do("sale_match", w.ctx(), "alice", a)
    _, again = do("sale_match", w.ctx(), "alice", a)
    assert "Already" in again and len(run(w.ps.lot_matches("alice"))) == 1
    with pytest.raises(StaleRequest):
        do("sale_match", w.ctx(), "alice", dict(a, units="5"))


def test_partial_allocation_one_sale_over_several_purchases_and_the_caps(w):
    (b1, b2, b3), s = mk(w)
    c = w.ctx()
    do("sale_match", c, "alice", {"activity_id": s, "lot_activity_id": b3, "units": "9", "ack": ["gain_changes"]})
    do("sale_match", c, "alice", {"activity_id": s, "lot_activity_id": b2, "units": "5", "ack": ["gain_changes", "later_sales_change"]})
    with pytest.raises(OpError, match="fewer units left to match"):                      # 9 + 5 = 14 of 15: only 1 is left
        do("sale_match", c, "alice", {"activity_id": s, "lot_activity_id": b1, "units": "2", "ack": ["gain_changes"]})
    do("sale_match", c, "alice", {"activity_id": s, "lot_activity_id": b1, "units": "1", "ack": ["gain_changes", "later_sales_change"]})
    assert sum(m.units for m in run(w.ps.lot_matches("alice", None, ("confirmed",)))) == 15
    _, again = do("sale_match", c, "alice", {"activity_id": s, "lot_activity_id": b1, "ack": []})      # the sale is fully matched: asking again changes nothing
    assert "Already" in again
    run(recompute_account(w.ps, "alice", "a-brk", date(2026, 12, 15), full=True))
    assert sorted(d.quantity for d in run(w.ps.disposals("alice", "a-brk"))) == [D("1"), D("5"), D("9")]


def test_one_purchase_relieved_by_two_sales_never_beyond_what_it_opened_with(w):
    (b1, b2, b3), s = mk(w)
    inst = run(w.ps.instruments("alice"))[0].id
    s2 = run(entry.create_activity(w.ps, "alice", entry.ActivityArgs(account_id="a-brk", day=date(2026, 4, 20), type="SELL", instrument=inst,
                                                                     quantity=D("5"), amount=D("100"), currency="EUR")))["activity_id"]
    c = w.ctx()
    do("sale_match", c, "alice", {"activity_id": s, "lot_activity_id": b3, "units": "8", "ack": ["gain_changes", "later_sales_change"]})
    with pytest.raises(OpError):                                                         # 8 + 3 > 10: the second sale sees only 2 open units
        do("sale_match", c, "alice", {"activity_id": s2, "lot_activity_id": b3, "units": "3", "ack": ["gain_changes", "later_sales_change"]})
    do("sale_match", c, "alice", {"activity_id": s2, "lot_activity_id": b3, "units": "2", "ack": ["gain_changes", "later_sales_change"]})
    with pytest.raises(OverMatched):                                                     # the store refuses it too, whatever the op checked
        run(w.ps.match_lot("alice", LotMatch(0, "alice", "a-brk", s2, b3, date(2026, 3, 5), D("3"), date(2026, 4, 20)), D("5"), D("10")))


def test_refusals_the_wrong_kind_the_other_security_the_average_method_and_the_agent(w):
    (b1, b2, b3), s = mk(w)
    c = w.ctx()
    with pytest.raises(OpError, match="only a sale"):
        run(registry.OPS["sale_match"].prepare(c, "alice", {"activity_id": b1, "lot_activity_id": b2, "ack": []}))
    other = run(ins.create_instrument(w.ps, "alice", currency="EUR", name="Other fund", ticker="OTH", exchange_mic="XETR"))
    ob = run(entry.create_activity(w.ps, "alice", entry.ActivityArgs(account_id="a-brk", day=date(2026, 1, 6), type="BUY", instrument=other.id,
                                                                     quantity=D("5"), amount=D("50"), currency="EUR")))["activity_id"]
    with pytest.raises(OpError, match="no units of this security open"):
        run(registry.OPS["sale_match"].prepare(c, "alice", {"activity_id": s, "lot_activity_id": ob, "ack": []}))
    for bad in ({"activity_id": s, "lot_activity_id": b1, "units": 1.5}, {"activity_id": s, "lot_activity_id": b1, "units": "-1"},
                {"activity_id": s, "lot_activity_id": b1, "units": "1.123456789"}, {"activity_id": s, "lot_activity_id": b1, "bogus": 1},
                {"activity_id": "", "lot_activity_id": b1}):
        with pytest.raises(OpError):
            registry.OPS["sale_match"].validate(dict(bad))
    agent = w.ctx(actor="agent_card")
    for op, args in (("sale_match", {"activity_id": s, "lot_activity_id": b3, "ack": []}), ("sale_unmatch", {"match_id": 1})):
        with pytest.raises(OpError, match="agent may only propose"):
            run(registry.OPS[op].prepare(agent, "alice", registry.OPS[op].validate(dict(args))))
        with pytest.raises(OpError, match="agent may only propose"):
            run(registry.OPS[op].execute(agent, "alice", dict(registry.OPS[op].validate(dict(args)), rev="x")))
    run(w.ps.save_account(PortfolioAccount("a-brk", "alice", cost_basis_method=__import__("finance_agent.native.portfolio.types", fromlist=["CostMethod"]).CostMethod.AVERAGE)))
    with pytest.raises(OpError, match="average method"):
        run(registry.OPS["sale_match"].prepare(c, "alice", {"activity_id": s, "lot_activity_id": b3, "ack": []}))


def test_a_match_that_the_replay_cannot_apply_is_refused_before_anything_is_written(w):
    (b1, b2, b3), s = mk(w)
    inst = run(w.ps.instruments("alice"))[0].id
    early = run(entry.create_activity(w.ps, "alice", entry.ActivityArgs(account_id="a-brk", day=date(2026, 2, 20), type="SELL", instrument=inst,
                                                                        quantity=D("2"), amount=D("40"), currency="EUR")))["activity_id"]
    with pytest.raises(OpError, match="no units of this security open"):               # B3 opens on 5 March, after this sale
        run(registry.OPS["sale_match"].prepare(w.ctx(), "alice", {"activity_id": early, "lot_activity_id": b3, "ack": []}))
    assert run(w.ps.lot_matches("alice")) == []


def test_a_correction_of_the_purchase_or_the_sale_keeps_the_match(w):
    (b1, b2, b3), s = mk(w)
    do("sale_match", w.ctx(), "alice", {"activity_id": s, "lot_activity_id": b3, "units": "10", "ack": ["gain_changes"]})
    # the purchase gets a fee corrected (a new row that supersedes it), as the security link does
    acts = run(w.ps.activities("alice", ["a-brk"]))
    old = next(a for a in acts if a.id == b3)
    run(entry.supersede_activity(w.ps, "alice", entry.SupersedeArgs(replaces=old.id, account_id="a-brk", day=old.day, type=old.type, instrument=old.instrument,
                                                                    quantity=old.quantity, unit_price=old.unit_price, amount=D("205"), fee=D("5"),
                                                                    currency="EUR", rank=900), created_by="test"))
    run(recompute_account(w.ps, "alice", "a-brk", date(2026, 12, 15), full=True))
    lots = {l.id: l for l in run(w.ps.lots("alice", "a-brk", open_only=False))}
    (d,) = [x for x in run(w.ps.disposals("alice", "a-brk")) if x.quantity == D("10") and lots[x.lot_id].opened_on == date(2026, 3, 5)]
    assert d.cost_relieved == D("205")                                                   # the corrected cost, relieved through the old name of the lot


def test_each_person_sees_and_edits_only_their_own(w):
    (b1, b2, b3), s = mk(w)
    do("sale_match", w.ctx(), "alice", {"activity_id": s, "lot_activity_id": b3, "units": "4", "ack": ["gain_changes"]})
    assert run(w.ps.lot_matches("bob")) == [] and len(run(w.ps.lot_matches("alice"))) == 1
    (m,) = run(w.ps.lot_matches("alice"))
    assert run(w.ps.undo_match("bob", m.id)) is None and run(w.ps.lot_matches("alice", None, ("confirmed",)))
    with pytest.raises(StaleRequest):
        run(registry.OPS["sale_unmatch"].prepare(w.ctx("bob"), "bob", {"match_id": m.id}))
    with pytest.raises(OpError):
        run(registry.OPS["sale_match"].prepare(w.ctx("bob"), "bob", {"activity_id": s, "lot_activity_id": b3, "ack": []}))
    # a match on an account that is not the person's is refused by the store
    with pytest.raises(Exception):
        run(w.ps.match_lot("bob", LotMatch(0, "bob", "a-brk", s, b3, date(2026, 3, 5), D("1"), date(2026, 4, 10)), D("15"), D("10")))


def test_the_view_lists_sales_with_their_lots_and_marks_the_hand_matched_ones(w):
    (b1, b2, b3), s = mk(w)
    v = run(SA.matches_view(w.ctx(), "alice"))
    (sale,) = v["sales"]
    assert sale["realised_cents"] == 14000 and not any(p["by_hand"] for p in sale["pieces"]) and sale["method"] == "fifo" and sale["matches"] == []
    do("sale_match", w.ctx(), "alice", {"activity_id": s, "lot_activity_id": b3, "units": "4", "ack": ["gain_changes"]})
    (sale,) = run(SA.matches_view(w.ctx(), "alice"))["sales"]
    assert sale["realised_cents"] == 10800 and [p["by_hand"] for p in sale["pieces"]].count(True) == 1
    assert sale["matches"][0]["units"] == "4" and sale["matches"][0]["state"] == "confirmed" and "tax" in v["basis"]
    assert run(SA.matches_view(w.ctx("bob"), "bob"))["sales"] == []


def test_the_wrapper_has_no_native_portfolio_here(w, monkeypatch):
    monkeypatch.delenv("FINANCE_PORTFOLIO_ENABLED")
    with pytest.raises(StaleRequest, match="native portfolio"):
        run(SA.matches_view(w.ctx(), "alice"))


def _sell(w, day, q, amt):
    inst = run(w.ps.instruments("alice"))[0].id
    return run(entry.create_activity(w.ps, "alice", entry.ActivityArgs(account_id="a-brk", day=day, type="SELL", instrument=inst, quantity=D(q),
                                                                       amount=D(amt), currency="EUR")))["activity_id"]


def test_undoing_a_match_that_another_match_depends_on_is_refused(w):
    """FIFO: S0 takes 4 of B1; S2 is matched to B2; S1 is matched to B1 for 6. Undoing S2's match sends S2 to B1 and starves S1's match."""
    (b1, b2, b3), big = mk(w)
    run(w.ps.void("alice", big))
    s0, s2, s1 = _sell(w, date(2026, 4, 1), "4", "80"), _sell(w, date(2026, 4, 5), "4", "80"), _sell(w, date(2026, 4, 10), "6", "120")
    c = w.ctx()
    do("sale_match", c, "alice", {"activity_id": s2, "lot_activity_id": b2, "units": "4", "ack": ["gain_changes", "later_sales_change"]})
    do("sale_match", c, "alice", {"activity_id": s1, "lot_activity_id": b1, "units": "6", "ack": ["gain_changes", "later_sales_change"]})
    (m2,) = [m for m in run(w.ps.lot_matches("alice", None, ("confirmed",))) if m.sell_root == s2]
    with pytest.raises(OpError, match="depends on this one"):
        run(registry.OPS["sale_unmatch"].prepare(c, "alice", {"match_id": m2.id}))
    with pytest.raises(OpError, match="depends on this one"):
        run(registry.OPS["sale_unmatch"].execute(c, "alice", {"match_id": m2.id}))
    assert run(w.ps.lot_matches("alice", None, ("confirmed",))) and m2.id in {m.id for m in run(w.ps.lot_matches("alice", None, ("confirmed",)))}


def test_the_revision_covers_the_whole_account_so_a_new_sale_makes_the_sheet_stale(w):
    (b1, b2, b3), s = mk(w)
    c = w.ctx()
    o = registry.OPS["sale_match"]
    clean = o.validate({"activity_id": s, "lot_activity_id": b3, "units": "4", "ack": ["gain_changes"]})
    clean["rev"] = run(o.prepare(c, "alice", clean)).rev
    _sell(w, date(2026, 4, 20), "2", "40")                               # another sale: the gains on the sheet are no longer the gains
    with pytest.raises(StaleRequest):
        run(o.execute(c, "alice", clean))
    assert run(w.ps.lot_matches("alice")) == []


def test_a_lot_opened_by_an_opening_balance_can_be_matched_and_a_piece_is_named_by_its_day(w):
    inst = run(ins.create_instrument(w.ps, "alice", currency="EUR", name="World fund", ticker="WRLD", exchange_mic="XETR"))
    mkact = lambda day, t, q, amt, **kw: run(entry.create_activity(w.ps, "alice", entry.ActivityArgs(account_id="a-brk", day=day, type=t, instrument=inst.id,
                                                                                                    quantity=D(q), amount=D(amt), currency="EUR", **kw)))["activity_id"]
    b = mkact(date(2026, 1, 5), "BUY", "10", "100")
    opening = mkact(date(2026, 2, 1), "ADJUSTMENT", "10", "150", subtype="open_lot")
    s = mkact(date(2026, 4, 10), "SELL", "10", "300")
    _, msg = do("sale_match", w.ctx(), "alice", {"activity_id": s, "lot_activity_id": opening, "ack": ["gain_changes"],
                                                 "lot_opened_on": "2026-02-01"})
    assert "saved" in msg
    with pytest.raises(OpError, match="lot_opened_on is a day"):
        registry.OPS["sale_match"].validate({"activity_id": s, "lot_activity_id": b, "lot_opened_on": "yesterday"})
    assert realised(w) == D("150")                                       # 300 - 150
