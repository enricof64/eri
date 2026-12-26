# SPDX-License-Identifier: MPL-2.0
"""Shared ownership, the state machine: consent, capacity, history, freeze, departure, flows. Invented people and amounts, no store."""
from datetime import timedelta
from fractions import Fraction as F

import pytest
from shares_support import LABEL, T0, T1, mortgage, pair

from finance_agent.shares import calc, machine
from finance_agent.shares.model import CAPACITY, CONFLICT, FORBIDDEN, FROZEN, INVALID, NOT_FOUND, PENDING, ShareError, live, pct


def code(fn, *a, **k):
    with pytest.raises(ShareError) as e:
        fn(*a, **k)
    return str(e.value)


def test_the_owner_starts_with_their_own_accepted_share():
    b = mortgage()
    assert [(s.person, s.state, s.percent) for s in b.shares] == [("alice", "accepted", F(50))]


def test_an_eri_counterpart_must_accept_before_the_share_holds():
    b = mortgage()
    s = machine.propose(b, "alice", T0, T0, person="bob", percent=F(50))
    assert s.state == "proposed" and not any(x.state == "accepted" and x.person == "bob" for x in b.shares)
    assert machine.weights_at(b, T0) == [("p:alice", F(50))]                    # a proposal does not hold: it only reserves room
    machine.respond(b, "bob", s.id, True, T0)
    assert machine.weights_at(b, T0) == [("p:alice", F(50)), ("p:bob", F(50))]


def test_only_the_named_person_answers_and_a_stranger_gets_not_found():
    b = mortgage()
    s = machine.propose(b, "alice", T0, T0, person="bob", percent=F(50))
    assert code(machine.respond, b, "carol", s.id, True, T0) == NOT_FOUND
    assert code(machine.respond, b, "alice", s.id, True, T0) == NOT_FOUND       # the proposer cannot accept for the other person
    assert code(machine.propose, b, "bob", T0, T0, person="carol", percent=F(5)) == FORBIDDEN
    assert code(machine.propose, b, "carol", T0, T0, person="carol", percent=F(5)) == NOT_FOUND


def test_a_pending_proposal_reserves_room_and_a_decline_frees_it():
    b = mortgage()
    s = machine.propose(b, "alice", T0, T0, person="bob", percent=F(50))
    assert code(machine.propose, b, "alice", T0, T0, person="carol", percent=F(1)) == CAPACITY
    machine.respond(b, "bob", s.id, False, T0)
    machine.propose(b, "alice", T0, T0, person="carol", percent=F(50))
    assert code(machine.propose, b, "alice", T0, T0, person="bob", percent=F(1)) == CAPACITY


def test_less_than_a_hundred_is_allowed_and_more_is_refused_without_rescaling():
    b = mortgage("alice", "40")
    pair(b, "bob", "10")
    assert calc.unlisted(pct(b.item, s) for s in b.shares) == 50
    assert code(machine.propose, b, "alice", T0, T0, label="x", percent=F(51)) == CAPACITY
    assert code(machine.propose, b, "alice", T0, T0, label="x", units=F(1)) == INVALID   # a quota needs the item's denominator
    assert [pct(b.item, s) for s in b.shares] == [F(40), F(10)]


def test_a_change_is_a_new_proposal_the_old_row_holds_until_it_is_accepted():
    b = mortgage()
    pair(b, "bob", "50")
    new = machine.propose(b, "alice", T0, T0 + timedelta(days=30), person="bob", percent=F(40))
    assert new.state == "proposed" and new.supersedes == "sh_bob"
    d = T0 + timedelta(days=40)
    assert machine.weights_at(b, d) == [("p:alice", F(50)), ("p:bob", F(50))]    # not accepted: the old share still holds
    assert code(machine.propose, b, "alice", T0, T0 + timedelta(days=31), person="bob", percent=F(30)) == PENDING
    machine.respond(b, "bob", new.id, True, T0 + timedelta(days=1))
    old = next(s for s in b.shares if s.id == "sh_bob")
    assert old.valid_to == new.valid_from and old.state == "accepted"           # history kept, never edited in place
    assert machine.weights_at(b, T0 + timedelta(days=29)) == [("p:alice", F(50)), ("p:bob", F(50))]
    assert machine.weights_at(b, d) == [("p:alice", F(50)), ("p:bob", F(40))]


def test_a_declined_change_leaves_the_old_share_untouched():
    b = mortgage()
    pair(b, "bob", "50")
    new = machine.propose(b, "alice", T0, T0 + timedelta(days=5), person="bob", percent=F(10))
    machine.respond(b, "bob", new.id, False, T0)
    assert machine.weights_at(b, T0 + timedelta(days=9)) == [("p:alice", F(50)), ("p:bob", F(50))]
    assert next(s for s in b.shares if s.id == "sh_bob").valid_to is None


def test_the_owner_changes_their_own_share_at_once_but_never_above_what_is_left():
    b = mortgage()
    pair(b, "bob", "50")
    assert code(machine.propose, b, "alice", T0, T0 + timedelta(days=2), person="alice", percent=F(60)) == CAPACITY
    machine.propose(b, "alice", T0, T0 + timedelta(days=2), person="alice", percent=F(40))
    assert machine.weights_at(b, T0 + timedelta(days=3)) == [("p:alice", F(40)), ("p:bob", F(50))]
    assert machine.weights_at(b, T0) == [("p:alice", F(50)), ("p:bob", F(50))]


def test_the_capacity_is_checked_at_every_date_a_row_starts():
    b = mortgage()
    pair(b, "bob", "30")
    machine.propose(b, "alice", T0, T0 + timedelta(days=60), label="x", percent=F(20))      # 100 from day 60
    assert code(machine.propose, b, "alice", T0, T0, label="y", percent=F(15)) == CAPACITY   # fits today (95), not on day 60 (115)
    assert code(machine.propose, b, "alice", T0, T0 + timedelta(days=61), label="w", percent=F(1)) == CAPACITY


def test_a_pending_reduction_does_not_free_room_until_accepted():
    b = mortgage()
    pair(b, "bob", "50")
    d = T0 + timedelta(days=30)
    new = machine.propose(b, "alice", T0, d, person="bob", percent=F(10))                   # pending 50 -> 10
    assert code(machine.propose, b, "alice", T0, d, label="x", percent=F(40)) == CAPACITY    # the 40 points are not free yet
    machine.respond(b, "bob", new.id, False, T0)                                            # declined: bob is still at 50, nothing went over 100
    assert sum(pct(b.item, s) for s in b.shares if s.state in ("accepted", "asserted") and live(s, d)) == 100
    new2 = machine.propose(b, "alice", T0, d, person="bob", percent=F(10))
    machine.respond(b, "bob", new2.id, True, T0)                                            # accepted: now the room is free
    machine.propose(b, "alice", T0, d, label="x", percent=F(40))


def test_a_pending_increase_reserves_the_bigger_share():
    b = mortgage("alice", "40")
    pair(b, "bob", "30")
    machine.propose(b, "alice", T0, T0 + timedelta(days=5), person="bob", percent=F(50))    # pending 30 -> 50: 40 + 50 reserved
    assert code(machine.propose, b, "alice", T0, T0 + timedelta(days=6), label="x", percent=F(11)) == CAPACITY
    machine.propose(b, "alice", T0, T0 + timedelta(days=6), label="x", percent=F(10))


def test_a_holder_leaves_at_any_time_the_owner_share_is_unchanged_and_nobody_is_rescaled():
    b = mortgage()
    pair(b, "bob", "50")
    machine.freeze(b, "bob", "dispute", T0)
    machine.revoke(b, "bob", "sh_bob", T0 + timedelta(days=5))                   # a freeze never holds a consent hostage
    s = next(s for s in b.shares if s.id == "sh_bob")
    assert (s.state, s.valid_to) == ("revoked", T0 + timedelta(days=5))
    assert [(k, v) for k, v in machine.weights_at(b, T0 + timedelta(days=6))] == [("p:alice", F(50))]
    assert calc.unlisted(pct(b.item, s) for s in b.shares if s.state == "accepted" and live(s, T0 + timedelta(days=6))) == 50
    assert machine.revoke(b, "bob", "sh_bob", T0 + timedelta(days=9)) is s       # idempotent
    assert code(machine.revoke, b, "bob", "sh_alice", T0) == NOT_FOUND


def test_the_owner_row_cannot_be_revoked_and_a_stranger_cannot_revoke_anything():
    b = mortgage()
    pair(b, "bob", "50")
    own = b.shares[0].id
    assert code(machine.revoke, b, "alice", own, T0) == FORBIDDEN
    assert code(machine.revoke, b, "carol", "sh_bob", T0) == NOT_FOUND
    machine.revoke(b, "alice", "sh_bob", T0)                                   # the owner ends it
    assert next(s for s in b.shares if s.id == "sh_bob").state == "revoked"


def test_an_external_holder_is_asserted_by_the_owner_without_consent_and_changes_in_place_of_history():
    b = mortgage()
    s = machine.propose(b, "alice", T0, T0, label=LABEL, percent=F(25))
    assert (s.state, s.holder_kind, s.person) == ("asserted", "external", None)
    assert machine.weights_at(b, T0) == [("p:alice", F(50)), ("x:" + s.id, F(25))]
    s2 = machine.propose(b, "alice", T0, T0 + timedelta(days=10), holder="x:" + s.id, percent=F(30))
    assert s2.state == "asserted" and s2.label == LABEL and s.valid_to == s2.valid_from
    assert machine.weights_at(b, T0 + timedelta(days=11)) == [("p:alice", F(50)), ("x:" + s.id, F(30))]    # same holder key across versions


def test_only_the_owner_writes_values_flows_rules_and_external_shares():
    b = mortgage()
    pair(b, "bob", "50")
    for fn in (lambda: machine.add_value(b, "bob", T0, 100, T0), lambda: machine.add_flow(b, "bob", "fl", T0, "repayment", 100, T0),
               lambda: machine.propose(b, "bob", T0, T0, label="x", percent=F(1)), lambda: machine.set_visibility(b, "bob", "sh_bob", "all", T0)):
        assert code(fn) == FORBIDDEN


def test_a_total_is_append_only_idempotent_and_never_in_the_future():
    b = mortgage()
    assert machine.add_value(b, "alice", T0, 100000, T0) is True
    assert machine.add_value(b, "alice", T0, 100000, T0) is False
    assert code(machine.add_value, b, "alice", T0, 100001, T0) == CONFLICT
    assert code(machine.add_value, b, "alice", T0 + timedelta(days=1), 5, T0) == INVALID


def test_a_frozen_item_takes_no_writes_until_the_freezer_unfreezes_it():
    b = mortgage()
    pair(b, "bob", "50")
    machine.freeze(b, "bob", "deceased", T0)
    assert b.item.status == "frozen" and b.item.frozen_by == "bob"
    for fn in (lambda: machine.add_value(b, "alice", T0, 1, T0), lambda: machine.add_flow(b, "alice", "f", T0, "cost", 1, T0),
               lambda: machine.propose(b, "alice", T0, T0 + timedelta(days=1), person="alice", percent=F(40))):
        assert code(fn) == FROZEN
    assert code(machine.unfreeze, b, "alice", T0) == FORBIDDEN                  # the owner cannot lift a freeze of an active holder
    assert code(machine.unfreeze, b, "carol", T0) == NOT_FOUND
    machine.unfreeze(b, "bob", T0)
    assert b.item.status == "active"
    machine.add_value(b, "alice", T0, 1, T0)


def test_when_the_freezer_has_left_the_owner_lifts_the_freeze():
    b = mortgage()
    pair(b, "bob", "50")
    machine.freeze(b, "bob", "dispute", T0)
    machine.revoke(b, "bob", "sh_bob", T0)
    machine.unfreeze(b, "alice", T0)
    assert b.item.status == "active"


def test_a_person_who_leaves_the_server_ends_their_shares_and_loses_their_name():
    b = mortgage()
    pair(b, "bob", "50")
    machine.link_local(b, "bob", "sh_bob", "account", "bob-loan", T0)
    assert machine.person_left(b, "bob", T1) is True
    s = next(s for s in b.shares if s.id == "sh_bob")
    assert (s.state, s.person, s.valid_to, s.local_ref_id) == ("left", None, T1, "")
    assert machine.person_left(b, "bob", T1) is False and b.item.status == "active"
    assert all(a.actor != "bob" or a.action != "person_left" for a in b.audit)


def test_when_the_owner_leaves_the_item_freezes_and_the_holders_keep_their_rows():
    b = mortgage()
    pair(b, "bob", "50")
    assert machine.person_left(b, "alice", T1)
    assert (b.item.status, b.item.freeze_reason) == ("frozen", "departed")
    assert next(s for s in b.shares if s.id == "sh_bob").state == "accepted"
    assert code(machine.unfreeze, b, "bob", T1) == FORBIDDEN


def test_a_repayment_is_split_by_the_shares_of_its_day_and_the_parts_are_frozen_in():
    b = mortgage()
    pair(b, "bob", "50")
    f = machine.add_flow(b, "alice", "fl_a", T0, "repayment", 33333, T0)
    assert f.parts == {"p:alice": 16667, "p:bob": 16666} and sum(f.parts.values()) == f.cents
    assert machine.add_flow(b, "alice", "fl_a", T0, "repayment", 33333, T0) is f           # idempotent on the id
    assert code(machine.add_flow, b, "alice", "fl_a", T0, "repayment", 33334, T0) == CONFLICT
    machine.propose(b, "alice", T0, T0 + timedelta(days=3), person="alice", percent=F(40))  # alice goes to 40 (60 unlisted-free? bob 50 + 40 = 90)
    assert b.flows[0].parts == {"p:alice": 16667, "p:bob": 16666}                           # an old flow is never rewritten


def test_a_rule_splits_flows_in_a_way_that_is_not_the_share_and_must_add_up_to_a_hundred():
    b = mortgage()
    pair(b, "bob", "50")
    assert code(machine.set_rule, b, "alice", T0, {"p:alice": F(60), "p:bob": F(30)}, T0) == INVALID
    assert code(machine.set_rule, b, "alice", T0, {"p:alice": F(60), "p:zed": F(40)}, T0) == INVALID
    machine.set_rule(b, "alice", T0, {"p:alice": F(70), "p:bob": F(30)}, T0)
    f = machine.add_flow(b, "alice", "fl_r", T0, "repayment", 1001, T0)
    assert f.parts == {"p:alice": 701, "p:bob": 300}
    assert machine.weights_at(b, T0 - timedelta(days=1)) != machine.weights_at(b, T0)       # the rule starts at its date


def test_a_flow_before_any_share_holds_is_refused():
    b = mortgage(today=T1)
    assert code(machine.add_flow, b, "alice", "f", T0, "cost", 100, T1) == INVALID


def test_the_holder_links_one_line_of_their_own_books_and_a_taken_line_is_refused():
    b = mortgage()
    pair(b, "bob", "50")
    machine.link_local(b, "bob", "sh_bob", "account", "bob-loan", T0)
    assert b.shares[1].local_ref_id == "bob-loan"
    assert code(machine.link_local, b, "bob", "sh_bob", "account", "x", T0, True) == "finance.share_ref_taken"
    assert code(machine.link_local, b, "alice", "sh_bob", "account", "x", T0) == NOT_FOUND
    assert code(machine.link_local, b, "bob", "sh_bob", "account", "", T0) == INVALID


def test_quota_shares_over_a_denominator_are_exact():
    b = machine.create_item("alice", "si_q", "stake", "Holding", "EUR", T0, units=F(1), units_total=F(3))
    for p in ("bob", "carol"):
        machine.propose(b, "alice", T0, T0, person=p, units=F(1), share_id="sh_" + p)
        machine.respond(b, p, "sh_" + p, True, T0)
    assert sum(pct(b.item, s) for s in b.shares) == 100
    assert code(machine.propose, b, "alice", T0, T0, label="x", units=F(1)) == CAPACITY


def test_the_audit_names_who_did_what_and_never_a_value():
    b = mortgage()
    pair(b, "bob", "50")
    machine.revoke(b, "bob", "sh_bob", T0)
    assert [(a.actor, a.action) for a in b.audit] == [("alice", "item_create"), ("alice", "share_proposed"), ("bob", "share_accepted"), ("bob", "share_revoked")]
