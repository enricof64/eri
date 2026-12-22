# SPDX-License-Identifier: MPL-2.0
"""Books slice C: attribution of joint-account spending. The maths (exact, half-even, symmetric), the resolution order, history that never
rewrites a past month, idempotency and undo, and the golden authz matrix of two holders: nobody ever reads the other's percentage.
Invented people and amounts only."""
import json
import random
from datetime import date
from fractions import Fraction as F

import pytest

import finance_agent.books.attribution as A
from books_support import TODAY, World, do, run
from finance_agent.books import registry
from finance_agent.books.store_c import MemoryAttribution, Param
from finance_agent.plan.opsbase import OpError, StaleRequest
from finance_agent.plan.types import PlanTx

MARK = "61.2345"          # alice's private percentage, planted to scan every response bob can get


@pytest.fixture
def w():
    return World()


# ── the maths ───────────────────────────────────────────────────────────────────────────────────────────────────────────

def test_scale_is_half_even_exact_and_symmetric():
    assert A.scale(1005, F(50)) == 502 and A.scale(1015, F(50)) == 508 and A.scale(-1005, F(50)) == -502 and A.scale(-1015, F(50)) == -508
    assert A.scale(1000, A.default_percent(3)) == 333 and A.scale(1000, A.default_percent(1)) == 1000 and A.scale(777, F(0)) == 0
    assert A.scale(10001, F("33.3333")) == 3334                                      # exact 3333.6633: no float involved


def test_property_the_error_is_at_most_half_a_cent_and_two_equal_halves_are_within_one_cent():
    rnd = random.Random(20261222)
    for _ in range(2000):
        c = rnd.randint(-500000, 500000)
        p = F(rnd.randint(0, 1000000), 10000)
        got = A.scale(c, p)
        assert abs(F(got) - F(c) * p / 100) <= F(1, 2)
        assert abs(2 * A.scale(c, F(50)) - c) <= 1                                   # two holders at the default re-add to the movement within a cent
        assert A.scale(-c, p) == -got                                                # an inflow and an outflow are scaled alike


def test_resolution_order_and_dated_boundaries():
    d = date
    rows = [Param(1, "j", "", F(60), d(2026, 1, 1), d(2026, 7, 1)), Param(2, "j", "", F(70), d(2026, 7, 1)), Param(3, "j", "Groceries", F(20), d(2026, 7, 1)),
            Param(4, "other", "", F(10), d(2026, 1, 1))]
    assert A.percent_on(rows, "j", "Fuel", d(2026, 6, 30), 2) == (F(60), "account")
    assert A.percent_on(rows, "j", "Fuel", d(2026, 7, 1), 2) == (F(70), "account")              # valid_to is exclusive, valid_from inclusive
    assert A.percent_on(rows, "j", "groceries", d(2026, 7, 5), 2) == (F(20), "category")        # a category row beats the account row (case ignored)
    assert A.percent_on(rows, "j", "Fuel", d(2025, 12, 31), 2) == (F(50), "default")            # before any row: the equal share
    assert A.percent_on(rows, "j", "Fuel", d(2026, 7, 5), 3)[0] == F(70) and A.percent_on([], "j", "x", d(2026, 7, 5), 3) == (F(100, 3), "default")


def _tx(i, acct, cents, cat="Food", day=date(2026, 12, 10)):
    return PlanTx(f"{i:012x}", day, cents, acct, "d", "m", cat)


def test_apply_scales_only_the_joint_accounts_the_person_holds_and_keeps_everything_else():
    txs = [_tx(1, "j", -9001), _tx(2, "mine", -9001), _tx(3, "j", 5000, "Refund"), _tx(4, "theirs", -300)]
    out = A.apply(txs, [], {"j": 2})
    assert [t.cents for t in out] == [-4500, -9001, 2500, -300]                                  # -9001/2 = -4500.5 -> half-even -4500
    assert [(t.id, t.day, t.account, t.category) for t in out] == [(t.id, t.day, t.account, t.category) for t in txs]
    assert A.apply(txs, [], {}) == txs                                                           # no joint account: byte-identical
    assert A.apply(txs, [Param(1, "j", "", F(100), date(2026, 1, 1))], {"j": 2})[0].cents == -9001


# ── the ops ─────────────────────────────────────────────────────────────────────────────────────────────────────────────

def test_set_is_idempotent_keeps_history_and_resets(w):
    c = w.ctx()
    prev, m1 = do("attribution_set", c, "alice", {"account_id": "a-joint", "percent": "60", "valid_from": "2026-12-01"})
    assert "60%" in prev and "now 50%" in prev and "saved" in m1
    _, again = do("attribution_set", c, "alice", {"account_id": "a-joint", "percent": "60", "valid_from": "2026-12-01"}, rev=False)
    assert "already your percentage" in again and len(run(w.attribution.rows("alice"))) == 1
    do("attribution_set", c, "alice", {"account_id": "a-joint", "percent": "55", "valid_from": "2026-12-20"})
    rows = run(w.attribution.rows("alice", "a-joint"))
    assert [(r.percent, r.valid_from.isoformat(), r.valid_to.isoformat() if r.valid_to else None) for r in rows] == \
        [(F(60), "2026-12-01", "2026-12-20"), (F(55), "2026-12-20", None)]                      # the old row is closed, not edited
    assert rows[0].superseded_by == rows[1].id
    assert A.percent_on(rows, "a-joint", "", date(2026, 12, 19), 2)[0] == F(60) and A.percent_on(rows, "a-joint", "", date(2026, 12, 20), 2)[0] == F(55)
    do("attribution_set", c, "alice", {"account_id": "a-joint", "percent": "40", "valid_from": "2026-12-20"})   # the same day: replaced in place
    assert [r.percent for r in run(w.attribution.rows("alice", "a-joint"))] == [F(60), F(40)]
    do("attribution_set", c, "alice", {"account_id": "a-joint", "category": "Groceries", "percent": "10"})       # a category row beside the account row
    do("attribution_set", c, "alice", {"account_id": "a-joint", "category": "groceries", "percent": "12"})       # the same key: casing is not a second row
    assert len(run(w.attribution.rows("alice", "a-joint"))) == 3 and {r.category for r in run(w.attribution.rows("alice", "a-joint"))} == {"", "Groceries"}
    _, r1 = do("attribution_reset", c, "alice", {"account_id": "a-joint", "valid_from": "2026-12-25"})
    _, r2 = do("attribution_reset", c, "alice", {"account_id": "a-joint", "valid_from": "2026-12-25"}, rev=False)
    assert "default share" in r1 and "already on the default" in r2
    rows = run(w.attribution.rows("alice", "a-joint"))
    assert A.percent_on(rows, "a-joint", "Fuel", date(2026, 12, 24), 2)[0] == F(40) and A.percent_on(rows, "a-joint", "Fuel", date(2026, 12, 25), 2) == (F(50), "default")
    assert A.percent_on(rows, "a-joint", "Groceries", date(2026, 12, 26), 2) == (F(12), "category")          # the category row is untouched by the account reset


def test_the_default_is_derived_from_the_number_of_holders(w):
    v = run(A.attribution_view(w.ctx(), "alice"))
    by = {a["account_id"]: a for a in v["accounts"]}
    assert by["a-joint"]["default_percent"] == 50.0 and by["a-joint"]["now"] == {"percent": 50.0, "source": "default"}
    assert by["a-trio"]["holders"] == 3 and round(by["a-trio"]["default_percent"], 4) == 33.3333 and by["a-trio"]["rows"] == []


@pytest.mark.parametrize("bad", [{"percent": 60.0}, {"percent": True}, {"percent": "-1"}, {"percent": "101"}, {"percent": "12.34567"}, {"percent": "abc"},
                                 {"percent": "NaN"}, {"percent": "60", "valid_from": "01/12/2026"}, {"percent": "60", "bogus": 1}, {}])
def test_set_validation(bad):
    with pytest.raises(OpError):
        registry.OPS["attribution_set"].validate({"account_id": "a-joint", **bad})


def test_the_start_day_is_bounded_and_the_account_must_be_a_joint_one_the_person_holds(w):
    c = w.ctx()
    with pytest.raises(OpError, match="first day of this month"):
        do("attribution_set", c, "alice", {"account_id": "a-joint", "percent": "60", "valid_from": "2026-11-30"})   # closed months keep their percentage
    with pytest.raises(OpError, match="one year"):
        do("attribution_set", c, "alice", {"account_id": "a-joint", "percent": "60", "valid_from": "2028-01-01"})
    for acct in ("a-bank", "nope"):
        with pytest.raises(OpError, match="not found among your joint accounts"):
            do("attribution_set", c, "alice", {"account_id": acct, "percent": "60"})                              # not joint: just as unknown
    with pytest.raises(OpError, match="not found among your joint accounts"):
        do("attribution_set", w.ctx("carol"), "carol", {"account_id": "a-joint", "percent": "60"})              # a stranger holds nothing
    do("attribution_set", c, "alice", {"account_id": "a-joint", "percent": "60", "valid_from": "2026-12-20"})
    with pytest.raises(OpError, match="before the one it follows"):
        do("attribution_set", c, "alice", {"account_id": "a-joint", "percent": "70", "valid_from": "2026-12-16"})


def test_stale_revision_is_refused(w):
    c = w.ctx()
    o = registry.OPS["attribution_set"]
    clean = o.validate({"account_id": "a-joint", "percent": "60"})
    rev = run(o.prepare(c, "alice", clean)).rev
    do("attribution_set", c, "alice", {"account_id": "a-joint", "percent": "55"})
    with pytest.raises(StaleRequest):
        run(o.execute(c, "alice", {**clean, "rev": rev}))
    assert [r.percent for r in run(w.attribution.rows("alice"))] == [F(55)]


# ── the golden authz matrix: two holders of one account, and a stranger ──────────────────────────────────────────────────

def test_each_holder_has_their_own_percentage_and_never_sees_the_others(w):
    ca, cb, cc = w.ctx("alice"), w.ctx("bob"), w.ctx("carol")
    do("attribution_set", ca, "alice", {"account_id": "a-joint", "percent": MARK, "valid_from": "2026-12-01"})
    do("attribution_set", ca, "alice", {"account_id": "a-joint", "category": "Groceries", "percent": "20"})
    before = run(w.attribution.rows("alice"))
    # bob: his own view is the default; none of alice's figures, rows, history or counts reach him
    vb = run(A.attribution_view(cb, "bob"))
    assert vb["accounts"][0]["now"] == {"percent": 50.0, "source": "default"} and vb["accounts"][0]["rows"] == []
    blob = json.dumps(vb) + json.dumps([r.__dict__ for r in run(w.attribution.rows("bob"))], default=str)
    for secret in (MARK, "61.2", "alice", "Groceries", "20.0"):
        assert secret not in blob
    # bob sets his own: independent, may not add up to 100, and alice's rows are not touched
    do("attribution_set", cb, "bob", {"account_id": "a-joint", "percent": "70"})
    assert run(w.attribution.rows("alice")) == before
    assert [r.percent for r in run(w.attribution.rows("bob"))] == [F(70)]
    # the previews and messages carry only the caller's own figures
    pb, _ = do("attribution_set", cb, "bob", {"account_id": "a-joint", "percent": "65"})
    assert MARK not in pb and "61" not in pb
    # bob cannot reset or read alice's category rows: they are not his
    _, msg = do("attribution_reset", cb, "bob", {"account_id": "a-joint", "category": "Groceries"})
    assert "already on the default" in msg and any(r.category == "Groceries" for r in run(w.attribution.rows("alice")))
    # a stranger sees nothing
    assert run(A.attribution_view(cc, "carol"))["accounts"] == [] and run(w.attribution.rows("carol")) == []


def test_undo_by_reset_restores_the_default_and_never_deletes_history(w):
    c = w.ctx()
    do("attribution_set", c, "alice", {"account_id": "a-joint", "percent": "60", "valid_from": "2026-12-01"})
    do("attribution_reset", c, "alice", {"account_id": "a-joint", "valid_from": "2026-12-10"})
    rows = run(w.attribution.rows("alice", "a-joint"))
    assert len(rows) == 1 and rows[0].valid_to == date(2026, 12, 10)                              # history stays: December 1-9 keep 60%
    assert A.percent_on(rows, "a-joint", "", date(2026, 12, 9), 2)[0] == F(60) and A.percent_on(rows, "a-joint", "", date(2026, 12, 10), 2)[0] == F(50)
