# SPDX-License-Identifier: MPL-2.0
"""Shared ownership, who sees what: a golden matrix over the projection (the one place that decides visibility) plus planted-marker leak scans.
Invented people; the planted external label must reach the owner and nobody else."""
import json
from datetime import timedelta
from fractions import Fraction as F

import pytest
from shares_support import LABEL, T0, T1, world

from finance_agent.shares import machine, project as P

# person -> (access level, has a total, number of own rows shown, others_percent, flows shown, names that must NOT appear in their body)
MATRIX = {
    "alice": ("author", True, None, None, 1, []),
    "bob": ("own", True, 1, 60.0, 1, ["carol", "frank", "erin", LABEL, "audit", "unlisted"]),
    "carol": ("invitation", False, 1, None, 0, ["bob", "frank", "erin", LABEL, "200000", "audit", "others_percent"]),
    "erin": ("ended", False, 1, None, 0, ["bob", "carol", "frank", LABEL, "200000", "audit"]),
    "frank": (None, None, None, None, None, []),
    "gina": (None, None, None, None, None, []),
}


@pytest.mark.parametrize("who", sorted(MATRIX))
def test_golden_who_sees_what(who):
    lvl, has_total, mine, others, flows, banned = MATRIX[who]
    b = world()
    got = P.project(b, who, T1)
    if lvl is None:
        assert got is None                                         # a declined proposal and a stranger are the same: nothing, so the route says 404
        return
    assert got["access"] == lvl
    assert (got["total"] is not None) == has_total
    if mine is not None:
        assert len(got["my_shares"]) == mine
    assert got.get("others_percent") == others
    assert len(got["flows"]) == flows
    body = json.dumps(got).lower()
    for name in banned:
        assert name.lower() not in body, (who, name)


def test_the_owner_reads_everything_and_the_external_label_is_flagged_third_party():
    got = P.project(world(), "alice", T1)
    ext = next(s for s in got["shares"] if s.get("label") == LABEL)
    assert ext["third_party"] is True and ext["state"] == "asserted"
    assert {s["state"] for s in got["shares"]} == {"accepted", "revoked", "declined", "proposed", "asserted"}
    assert got["flags"]["has_external"] is True and got["flags"]["counterpart_left"] is True and got["flags"]["pending"] == 1
    assert got["unlisted_percent"] == 10.0                                      # 50 + 30 + 10 hold; carol's proposal does not
    assert got["flows"][0]["parts"] == {"p:alice": 500.0, "p:bob": 300.0, "unlisted": 100.0, "x:sh_ext": 100.0}
    assert got["audit"] and all(set(a) == {"actor", "action", "on"} for a in got["audit"])


def test_a_holder_sees_the_total_their_own_share_and_only_their_own_part_of_a_flow():
    got = P.project(world(), "bob", T1)
    assert got["total"] == {"amount": 200000.0, "as_of": T0.isoformat()}
    assert got["my_value"]["amount"] == 60000.0 and got["my_value"]["percent"] == 30.0
    assert got["flows"] == [{"id": "fl_1", "on_date": (T0 + timedelta(days=3)).isoformat(), "kind": "repayment", "my_part": 300.0}]
    assert "shares" not in got and "audit" not in got and "rules" not in got


def test_a_pending_invitation_shows_the_name_the_owner_and_the_proposed_share_and_nothing_of_the_items_life():
    got = P.project(world(), "carol", T1)
    assert got["label"] == "Family mortgage" and got["proposed_by"] == "alice"
    assert got["my_shares"][0]["percent"] == 10.0 and got["my_shares"][0]["state"] == "proposed"
    assert got["total"] is None and got["flows"] == [] and got["status"] == ""


def test_a_holder_who_left_keeps_their_own_rows_but_the_item_no_longer_talks_to_them():
    b = world()
    machine.add_value(b, "alice", T1, 19000000, T1)                            # a later total
    got = P.project(b, "erin", T1)
    assert got["access"] == "ended" and got["series"] == [] and got["my_value"] is None
    b2 = world()
    machine.revoke(b2, "bob", "sh_bob", T0 + timedelta(days=5))
    machine.add_value(b2, "alice", T0 + timedelta(days=10), 19000000, T1)
    got2 = P.project(b2, "bob", T1)
    assert got2["access"] == "ended" and [s["amount"] for s in got2["series"]] == [200000.0]     # nothing after the day it ended
    assert [f["id"] for f in got2["flows"]] == ["fl_1"]                         # the flow of T0+3 was his; later ones are not


def test_the_owner_can_grant_a_holder_the_full_picture_and_nothing_else_changes():
    b = world()
    machine.set_visibility(b, "alice", "sh_bob", "all", T1)
    got = P.project(b, "bob", T1)
    assert got["access"] == "full"
    assert any(s.get("label") == LABEL and s["third_party"] for s in got["shares"])      # the owner chose to show it
    assert "audit" not in got and all(f["my_part"] is not None for f in got["flows"]) and "rules" not in got


def test_a_departed_member_is_a_former_member_and_their_name_is_gone():
    b = world()
    machine.person_left(b, "bob", T1)
    got = P.project(b, "alice", T1)
    assert any(s.get("person") == "former member" for s in got["shares"])
    assert all(s.get("person") != "bob" for s in got["shares"])                  # (a share id of the test builder carries the name; real ids are random)
    assert P.project(b, "bob", T1) is None


def test_the_summary_counts_only_my_share_per_currency_and_never_a_missing_total_as_zero():
    b = world()
    s = P.summary("bob", [b], T1)
    assert s["lines"] == [{"item_id": "si_mortgage", "label": "Family mortgage", "kind": "liability", "currency": "EUR", "side": "liability", "amount": 60000.0,
                           "as_of": T0.isoformat(), "percent": 30.0, "frozen": False}]
    assert s["totals"] == [{"currency": "EUR", "assets": 0.0, "liabilities": 60000.0, "net": -60000.0}]
    assert P.summary("carol", [b], T1)["lines"] == [] and P.summary("carol", [b], T1)["totals"] == []     # not holding: nothing, not a zero line
    from shares_support import mortgage
    empty = mortgage("alice", "100")
    assert P.summary("alice", [empty], T1)["missing"] == ["si_mortgage"] and P.summary("alice", [empty], T1)["totals"] == []


def test_a_line_already_in_my_own_books_is_scaled_not_added_so_nothing_counts_twice():
    b = world()
    machine.link_local(b, "bob", "sh_bob", "account", "bob-mortgage-account", T1)
    s = P.summary("bob", [b], T1)
    assert s["lines"] == [] and s["totals"] == []
    assert s["adjustments"] == [{"item_id": "si_mortgage", "ref_kind": "account", "ref_id": "bob-mortgage-account", "keep_percent": 30.0, "frozen": False}]


def test_the_parts_of_an_item_across_all_holders_add_up_to_the_item_once():
    b = world()
    got = [P.summary(p, [b], T1)["lines"] for p in ("alice", "bob")]
    held = sum(l[0]["amount"] for l in got)
    assert held == 160000.0                                                     # 50% + 30%; the external 10% and the unlisted 10% belong to nobody here
    assert held + 20000.0 + 20000.0 == 200000.0


def _personal(cur="EUR", a=1000.0, l=0.0, f=400.0):
    return {"currency": cur, "assets": a, "liabilities": l, "financial": f, "as_of": "2026-12-20"}


def test_the_consolidated_family_view_has_no_figure_for_a_member_who_did_not_opt_in_and_never_a_zero():
    b = world()
    per = {"alice": P.summary("alice", [b], T1), "bob": P.summary("bob", [b], T1)}
    fam = P.family(["alice", "bob", "carol"], ["alice"], {"alice": per["alice"]}, {"alice": _personal()})
    assert fam["members"][1] == {"person": "bob", "shared": False, "personal": None, "shared_items": None}          # None, not 0
    assert fam["members"][2]["personal"] is None and fam["excludes"] == ["bob", "carol"]
    c = fam["consolidated"]
    assert c["totals"] == [{"currency": "EUR", "assets": 1000.0, "liabilities": 100000.0, "net": -99000.0, "financial": 400.0}]
    assert {(x["class"], x["amount"]) for x in c["allocation"]["by_class"]} == {("financial", 400.0), ("other_assets", 600.0), ("shared_liabilities", 100000.0)}
    both = P.family(["alice", "bob"], ["alice", "bob"], per, {"alice": _personal(), "bob": _personal(a=500.0, f=0.0)})
    assert both["consolidated"]["totals"][0]["liabilities"] == 160000.0 and both["consolidated"]["totals"][0]["assets"] == 1500.0 and both["excludes"] == []
    raw = json.dumps(both)
    assert "Family mortgage" not in raw and "si_mortgage" not in raw and LABEL not in raw             # consolidated figures only


def test_the_family_trend_adds_each_members_own_part_so_an_item_counts_once():
    b = world()
    machine.add_value(b, "alice", T0 + timedelta(days=10), 10000000, T0 + timedelta(days=10))
    tr = P.trend(["alice", "bob"], {"alice": [b], "bob": [b]}, T1)
    assert [(r["on_date"], r["liabilities"]) for r in tr] == [(T0.isoformat(), 160000.0), ((T0 + timedelta(days=10)).isoformat(), 80000.0), (T1.isoformat(), 80000.0)]
    assert P.trend(["alice"], {"alice": [b]}, T1)[0]["liabilities"] == 100000.0                      # a member who did not opt in is simply not passed: nothing of theirs


def test_a_holder_proposes_a_total_the_accepted_one_stays_until_the_author_accepts():
    b = world()
    p = machine.propose_value(b, "bob", T0 + timedelta(days=5), 18000000, T1, "vp_1")
    assert machine.propose_value(b, "bob", T0 + timedelta(days=5), 18000000, T1, "vp_1") is p            # idempotent
    assert P.project(b, "bob", T1)["total"]["amount"] == 200000.0                                       # unchanged
    assert [x["amount"] for x in P.project(b, "alice", T1)["pending_total"]] == [180000.0]              # the author sees the disagreement
    assert [x["amount"] for x in P.project(b, "bob", T1)["pending_total"]] == [180000.0]                # and so does the proposer, nobody else
    with pytest.raises(machine.ShareError):
        machine.respond_value(b, "bob", "vp_1", True, T1)                                               # the proposer cannot accept their own
    machine.respond_value(b, "alice", "vp_1", True, T1)
    assert P.project(b, "bob", T1)["total"]["amount"] == 180000.0 and P.project(b, "bob", T1)["pending_total"] == []
    q = machine.propose_value(b, "bob", T0 + timedelta(days=6), 1, T1)
    machine.respond_value(b, "alice", q.id, False, T1)
    assert P.project(b, "alice", T1)["total"]["amount"] == 180000.0 and q.state == "rejected"


def test_a_holder_proposes_a_change_of_their_own_share_and_the_author_answers():
    b = world()
    new = machine.request_change(b, "bob", T1, T1 + timedelta(days=1), percent=F(20), share_id="sh_req")
    assert machine.weights_at(b, T1 + timedelta(days=2)) == [("p:alice", F(50)), ("p:bob", F(30)), ("x:sh_ext", F(10))]      # not accepted: the old share holds
    with pytest.raises(machine.ShareError):
        machine.respond(b, "bob", new.id, True, T1)                                                     # not by the proposer
    machine.respond(b, "alice", new.id, True, T1)
    assert dict(machine.weights_at(b, T1 + timedelta(days=2)))["p:bob"] == F(20)
    with pytest.raises(machine.ShareError):
        machine.request_change(b, "alice", T1, T1 + timedelta(days=5), percent=F(5))                    # the author changes their own share directly
