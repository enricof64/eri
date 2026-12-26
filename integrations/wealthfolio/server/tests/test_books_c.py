# SPDX-License-Identifier: MPL-2.0
"""Books slice C: attribution of joint-account spending. AGREED between Brain holders (proposed, accepted by the other, visible to both, a change is a
new proposal and the old value holds until accepted), PRIVATE to the author when the counterpart is not on the server. Exact maths whose parts add up,
resolution order, history, idempotency, undo, and the golden authz matrix. Invented people and amounts only."""
import json
import random
from datetime import date
from fractions import Fraction as F

import pytest

import finance_agent.books.attribution as A
from books_support import TODAY, World, do, run
from finance_agent.books import registry
from finance_agent.books.ctx import Joint
from finance_agent.books.store_c import Agreement, MemoryAttribution, Param
from finance_agent.plan.opsbase import OpError, StaleRequest
from finance_agent.plan.types import PlanTx

MARK = "61.23"          # alice's private percentage, planted to scan every response bob can get


@pytest.fixture
def w():
    return World()


# ── the maths ───────────────────────────────────────────────────────────────────────────────────────────────────────────

def test_split_adds_up_for_any_holders_and_either_sign():
    rnd = random.Random(20261223)
    for _ in range(3000):
        n = rnd.randint(1, 5)
        order = [f"p{i}" for i in range(n)] + ([A.EXT] if rnd.random() < .3 else [])
        cuts = sorted(rnd.randint(0, A.BP) for _ in range(len(order) - 1))
        bp = {p: b - a for p, a, b in zip(order, [0] + cuts, cuts + [A.BP])}
        c = rnd.randint(-900000, 900000)
        parts = A.split(c, bp, order)
        assert sum(parts.values()) == c                                                         # always adds up to the movement
        for p in order:
            assert abs(parts[p] - F(c * bp[p], A.BP)) < 1                                       # each part within a cent of its exact share
            assert (bp[p] > 0) or parts[p] == 0                                                 # a zero share never gets a cent
        assert A.split(-c, bp, order) == {p: -v for p, v in parts.items()}                      # an inflow and an outflow are cut alike


def test_equal_default_and_ties_go_to_the_earlier_holder():
    assert A._equal(["a", "b"]) == {"a": 5000, "b": 5000}
    assert A._equal(["a", "b", "c"]) == {"a": 3334, "b": 3333, "c": 3333}
    assert A.split(1, {"a": 5000, "b": 5000}, ["a", "b"]) == {"a": 1, "b": 0} and A.split(-1, {"a": 5000, "b": 5000}, ["a", "b"]) == {"a": -1, "b": 0}
    assert A.split(10001, {"a": 6000, "b": 4000}, ["a", "b"]) == {"a": 6001, "b": 4000}


# ── resolution ──────────────────────────────────────────────────────────────────────────────────────────────────────────

def ag(i, parts, state="accepted", cat="", vf=date(2026, 1, 1), vt=None, by="alice", acc=None):
    return Agreement(i, "j", cat, parts, by, state, tuple(acc or sorted(parts)), vf, vt)


def test_resolution_order_and_dated_boundaries():
    J = {"j": Joint(("alice", "bob"))}
    old, new = ag(1, {"alice": 6000, "bob": 4000}, vt=date(2026, 7, 1)), ag(2, {"alice": 7000, "bob": 3000}, vf=date(2026, 7, 1))
    gro = ag(3, {"alice": 2000, "bob": 8000}, cat="Groceries", vf=date(2026, 7, 1))
    pend = ag(4, {"alice": 1000, "bob": 9000}, state="proposed", vf=date(2026, 8, 1), acc=["alice"])
    r = A.Resolver("alice", J, [old, new, gro, pend])
    assert r.my_percent("j", "Fuel", date(2026, 6, 30)) == (F(60), "agreed") and r.my_percent("j", "Fuel", date(2026, 7, 1)) == (F(70), "agreed")
    assert r.my_percent("j", "groceries", date(2026, 7, 5)) == (F(20), "agreed")                    # a category agreement beats the account one
    assert r.my_percent("j", "Fuel", date(2026, 8, 5)) == (F(70), "agreed")                         # a PROPOSAL changes nothing until accepted
    assert A.Resolver("alice", J).my_percent("j", "Fuel", date(2026, 7, 5)) == (F(50), "default")
    assert A.Resolver("bob", J, [old]).my_percent("j", "x", date(2026, 6, 1)) == (F(40), "agreed")  # the other side reads the same agreement
    p = Param(1, "e", "", F(61), date(2026, 1, 1))
    ext = A.Resolver("alice", {"e": Joint(("alice",), True)}, private=[p])
    assert ext.my_percent("e", "x", date(2026, 3, 1)) == (F(61), "private") and ext.my_percent("e", "x", date(2025, 3, 1)) == (F(50), "default")
    # a private row is ignored once another Brain holder exists (it is not an agreement)
    assert A.Resolver("alice", {"e": Joint(("alice", "bob"))}, private=[p]).my_percent("e", "x", date(2026, 3, 1)) == (F(50), "default")
    tri = A.Resolver("alice", {"t": Joint(("alice", "bob", "dave"))})
    assert tri.shares("t", "", date(2026, 3, 1))[0] == {"alice": 3334, "bob": 3333, "dave": 3333}


def _tx(i, acct, cents, cat="Food", day=date(2026, 12, 10)):
    return PlanTx(f"{i:012x}", day, cents, acct, "d", "m", cat)


def test_the_two_holders_views_of_an_account_add_up_to_the_account():
    J = {"j": Joint(("alice", "bob"))}
    rows = [ag(1, {"alice": 6123, "bob": 3877})]
    ra, rb = A.Resolver("alice", J, rows), A.Resolver("bob", J, rows)
    rnd = random.Random(7)
    txs = [_tx(i, "j", rnd.randint(-99999, 99999)) for i in range(500)] + [_tx(999, "mine", -777)]
    a, b = A.apply_plan(txs, ra), A.apply_plan(txs, rb)
    assert sum(t.cents for t in a if t.account == "j") + sum(t.cents for t in b if t.account == "j") == sum(t.cents for t in txs if t.account == "j")
    assert all((x.id, x.day, x.category) == (t.id, t.day, t.category) for x, t in zip(a, txs))
    assert [t for t in a if t.account == "mine"] == [t for t in txs if t.account == "mine"]    # an account that is not joint is untouched
    assert A.apply_plan(txs, A.Resolver("alice", {})) == txs


# ── agreed: the bilateral state machine ─────────────────────────────────────────────────────────────────────────────────

def test_propose_accept_is_bilateral_visible_to_both_and_changes_nothing_until_accepted(w):
    ca, cb = w.ctx("alice"), w.ctx("bob")
    prev, m = do("attribution_propose", ca, "alice", {"account_id": "a-joint", "percent": "60", "valid_from": "2026-12-01"})
    assert "bob accepts" in prev and "60%" in prev and "sent" in m
    va = run(A.attribution_view(ca, "alice"))["accounts"]
    joint = next(a for a in va if a["account_id"] == "a-joint")
    assert joint["mode"] == "agreed" and joint["now"] == {"percent": 50.0, "source": "default"}          # nothing changes before the acceptance
    assert joint["agreements"][0]["state"] == "proposed" and joint["agreements"][0]["waiting_for"] == ["bob"] and joint["agreements"][0]["proposed_by_me"]
    jb = next(a for a in run(A.attribution_view(cb, "bob"))["accounts"] if a["account_id"] == "a-joint")
    assert jb["agreements"][0]["parts"] == [{"person": "alice", "percent": 60.0}, {"person": "bob", "percent": 40.0}] and not jb["agreements"][0]["proposed_by_me"]
    aid = jb["agreements"][0]["id"]
    with pytest.raises(OpError, match="you proposed it"):
        do("attribution_respond", ca, "alice", {"agreement_id": aid, "accept": True})                   # the proposer cannot answer for the other
    _, ok = do("attribution_respond", cb, "bob", {"agreement_id": aid, "accept": True})
    assert "agreed" in ok
    _, again = do("attribution_respond", cb, "bob", {"agreement_id": aid, "accept": True}, rev=False)
    assert "Already answered" in again
    for who, ctx, want in (("alice", ca, 60.0), ("bob", cb, 40.0)):
        a = next(x for x in run(A.attribution_view(ctx, who))["accounts"] if x["account_id"] == "a-joint")
        assert a["now"] == {"percent": want, "source": "agreed"} and a["agreements"][0]["state"] == "accepted"


def test_a_change_is_a_new_proposal_the_old_value_holds_until_accepted_and_history_stays(w):
    ca, cb = w.ctx("alice"), w.ctx("bob")
    do("attribution_propose", ca, "alice", {"account_id": "a-joint", "percent": "60", "valid_from": "2026-12-01"})
    first = run(w.attribution.agreements("bob"))[0].id
    do("attribution_respond", cb, "bob", {"agreement_id": first, "accept": True})
    do("attribution_propose", cb, "bob", {"account_id": "a-joint", "percent": "50", "valid_from": "2026-12-10"})        # bob counter-proposes
    r = A.Resolver("alice", {"a-joint": Joint(("alice", "bob"))}, run(w.attribution.agreements("alice")))
    assert r.my_percent("a-joint", "", date(2026, 12, 12))[0] == F(60)                                               # the old value holds
    second = [a for a in run(w.attribution.agreements("alice")) if a.state == "proposed"][0].id
    do("attribution_respond", ca, "alice", {"agreement_id": second, "accept": False})                                # declined: nothing moves
    assert A.Resolver("alice", {"a-joint": Joint(("alice", "bob"))}, run(w.attribution.agreements("alice"))).my_percent("a-joint", "", date(2026, 12, 12))[0] == F(60)
    do("attribution_propose", cb, "bob", {"account_id": "a-joint", "percent": "45", "valid_from": "2026-12-10"})
    third = [a for a in run(w.attribution.agreements("alice")) if a.state == "proposed"][0].id
    do("attribution_respond", ca, "alice", {"agreement_id": third, "accept": True})
    rows = run(w.attribution.agreements("alice"))
    r = A.Resolver("alice", {"a-joint": Joint(("alice", "bob"))}, rows)
    assert r.my_percent("a-joint", "", date(2026, 12, 9))[0] == F(60) and r.my_percent("a-joint", "", date(2026, 12, 10))[0] == F(55)   # bob proposed 45 for himself
    assert [a.state for a in rows] == ["accepted", "declined", "accepted"] and rows[0].valid_to == date(2026, 12, 10)                 # the past keeps its value
    # a new proposal supersedes a pending one of the same key
    do("attribution_propose", ca, "alice", {"account_id": "a-joint", "percent": "10", "valid_from": "2026-12-20"})
    do("attribution_propose", ca, "alice", {"account_id": "a-joint", "percent": "20", "valid_from": "2026-12-20"})
    st = [a.state for a in run(w.attribution.agreements("alice"))]
    assert st.count("proposed") == 1 and st.count("superseded") == 1


def test_propose_is_idempotent_validated_and_bounded(w):
    ca = w.ctx("alice")
    do("attribution_propose", ca, "alice", {"account_id": "a-joint", "percent": "60"})
    _, again = do("attribution_propose", ca, "alice", {"account_id": "a-joint", "percent": "60"}, rev=False)
    assert "already proposed or agreed" in again and len(run(w.attribution.agreements("alice"))) == 1
    for bad in ({"percent": 60.0}, {"percent": "101"}, {"percent": "12.345"}, {"percent": "x"}, {"percent": "60", "parts": {"alice": "60", "bob": "40"}}, {}, {"percent": "60", "bogus": 1}):
        with pytest.raises(OpError):
            registry.OPS["attribution_propose"].validate({"account_id": "a-joint", **bad})
    with pytest.raises(OpError, match="first day of this month"):
        do("attribution_propose", ca, "alice", {"account_id": "a-joint", "percent": "60", "valid_from": "2026-11-30"})
    with pytest.raises(OpError, match="one year"):
        do("attribution_propose", ca, "alice", {"account_id": "a-joint", "percent": "60", "valid_from": "2028-01-01"})
    with pytest.raises(OpError, match="more holders"):
        do("attribution_propose", ca, "alice", {"account_id": "a-trio", "percent": "60"})              # three Brain holders: give every part
    with pytest.raises(OpError, match="add up to 100"):
        do("attribution_propose", ca, "alice", {"account_id": "a-trio", "parts": {"alice": "50", "bob": "20", "dave": "20"}})
    with pytest.raises(OpError, match="every holder"):
        do("attribution_propose", ca, "alice", {"account_id": "a-trio", "parts": {"alice": "50", "bob": "50"}})
    do("attribution_propose", ca, "alice", {"account_id": "a-trio", "parts": {"alice": "50", "bob": "30", "dave": "20"}})
    tri = [a for a in run(w.attribution.agreements("alice")) if a.account_id == "a-trio"][0]
    assert tri.waiting_for == ("bob", "dave") and tri.parts == {"alice": 5000, "bob": 3000, "dave": 2000}


def test_revoke_by_either_party_ends_it_from_a_day_and_keeps_the_past(w):
    ca, cb = w.ctx("alice"), w.ctx("bob")
    do("attribution_propose", ca, "alice", {"account_id": "a-joint", "percent": "60", "valid_from": "2026-12-01"})
    aid = run(w.attribution.agreements("bob"))[0].id
    do("attribution_respond", cb, "bob", {"agreement_id": aid, "accept": True})
    _, m = do("attribution_revoke", cb, "bob", {"agreement_id": aid, "valid_from": "2026-12-20"})
    _, again = do("attribution_revoke", ca, "alice", {"agreement_id": aid}, rev=False)
    assert "ended" in m and "not in force" in again
    r = A.Resolver("alice", {"a-joint": Joint(("alice", "bob"))}, run(w.attribution.agreements("alice")))
    assert r.my_percent("a-joint", "", date(2026, 12, 19)) == (F(60), "agreed") and r.my_percent("a-joint", "", date(2026, 12, 20)) == (F(50), "default")


# ── private: an external counterpart ────────────────────────────────────────────────────────────────────────────────────

def test_private_percentage_only_with_an_external_holder_with_history_and_reset(w):
    c = w.ctx()
    do("attribution_set", c, "alice", {"account_id": "a-ext", "percent": MARK, "valid_from": "2026-12-01"})
    _, again = do("attribution_set", c, "alice", {"account_id": "a-ext", "percent": MARK, "valid_from": "2026-12-01"}, rev=False)
    assert "already your percentage" in again
    do("attribution_set", c, "alice", {"account_id": "a-ext", "percent": "55", "valid_from": "2026-12-20"})
    rows = run(w.attribution.rows("alice", "a-ext"))
    assert [(r.percent, r.valid_to) for r in rows] == [(F("61.23"), date(2026, 12, 20)), (F(55), None)]
    v = next(a for a in run(A.attribution_view(c, "alice"))["accounts"] if a["account_id"] == "a-ext")
    assert v["mode"] == "private" and v["external_holder"] and v["now"] == {"percent": 61.23, "source": "private"} and len(v["private_rows"]) == 2
    sh, src = A.Resolver("alice", {"a-ext": Joint(("alice",), True)}, private=rows).shares("a-ext", "", date(2026, 12, 25))
    assert sh == {"alice": 5500, A.EXT: 4500}
    _, r1 = do("attribution_reset", c, "alice", {"account_id": "a-ext", "valid_from": "2026-12-25"})
    assert "default share" in r1 and run(w.attribution.rows("alice", "a-ext"))[-1].valid_to == date(2026, 12, 25)
    with pytest.raises(OpError, match="agreed split"):
        do("attribution_set", c, "alice", {"account_id": "a-joint", "percent": "60"})                # the other holder is on the server: it must be agreed
    with pytest.raises(OpError, match="external|other holder"):
        do("attribution_propose", c, "alice", {"account_id": "a-ext", "percent": "60"})              # nobody to agree with
    for bad in ({"percent": 60.5}, {"percent": "12.345"}, {"percent": "NaN"}, {"percent": "-1"}):
        with pytest.raises(OpError):
            registry.OPS["attribution_set"].validate({"account_id": "a-ext", **bad})


def test_stale_revision_is_refused(w):
    c = w.ctx()
    o = registry.OPS["attribution_set"]
    clean = o.validate({"account_id": "a-ext", "percent": "60"})
    rev = run(o.prepare(c, "alice", clean)).rev
    do("attribution_set", c, "alice", {"account_id": "a-ext", "percent": "55"})
    with pytest.raises(StaleRequest):
        run(o.execute(c, "alice", {**clean, "rev": rev}))
    assert [r.percent for r in run(w.attribution.rows("alice"))] == [F(55)]


# ── the golden authz matrix: nobody reads what is not theirs ─────────────────────────────────────────────────────────────

def test_private_never_leaks_and_agreements_are_for_their_parties_only(w):
    ca, cb, cc = w.ctx("alice"), w.ctx("bob"), w.ctx("carol")
    do("attribution_set", ca, "alice", {"account_id": "a-ext", "percent": MARK, "valid_from": "2026-12-01"})
    do("attribution_set", ca, "alice", {"account_id": "a-ext", "category": "Groceries", "percent": "20"})
    do("attribution_propose", ca, "alice", {"account_id": "a-joint", "percent": "70", "valid_from": "2026-12-01"})
    for who, ctx in (("bob", cb), ("carol", cc)):
        blob = json.dumps(run(A.attribution_view(ctx, who))) + json.dumps([r.__dict__ for r in run(w.attribution.rows(who))], default=str)
        for secret in (MARK, "61.2", "Groceries", "a-ext"):
            assert secret not in blob                                                                    # alice's private choices never reach anybody
    assert run(A.attribution_view(cc, "carol"))["accounts"] == [] and run(w.attribution.agreements("carol")) == []     # a stranger sees no agreement
    aid = run(w.attribution.agreements("alice"))[0].id
    with pytest.raises(StaleRequest, match="does not exist"):
        do("attribution_respond", cc, "carol", {"agreement_id": aid, "accept": True})
    with pytest.raises(StaleRequest, match="does not exist"):
        do("attribution_revoke", cc, "carol", {"agreement_id": aid})
    with pytest.raises(OpError, match="not found among your joint accounts"):
        do("attribution_propose", cc, "carol", {"account_id": "a-joint", "percent": "10"})
    with pytest.raises(OpError, match="not found among your joint accounts"):
        do("attribution_set", cb, "bob", {"account_id": "a-ext", "percent": "10"})                      # bob does not hold a-ext
    with pytest.raises(OpError, match="not found among your joint accounts"):
        do("attribution_propose", ca, "alice", {"account_id": "a-bank", "percent": "10"})               # not a joint account
    # bob answers: the agreed percentage is then visible to both, and still nothing private
    do("attribution_respond", cb, "bob", {"agreement_id": aid, "accept": True})
    vb = next(a for a in run(A.attribution_view(cb, "bob"))["accounts"] if a["account_id"] == "a-joint")
    assert vb["now"] == {"percent": 30.0, "source": "agreed"} and MARK not in json.dumps(run(A.attribution_view(cb, "bob")))
