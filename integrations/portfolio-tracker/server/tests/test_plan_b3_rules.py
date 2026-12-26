# SPDX-License-Identifier: MPL-2.0
"""SPEC 943.6.1-2: grouped conditions, priority, the person's category on top, the regex guard, dry run, legacy rows."""
import pytest
from plan_b34_support import ptx, vectors

from finance_agent import cashflow
from finance_agent.plan import rules as R

V = vectors("golden_vectors_plan_b3.json")


def rule(i, cat, cond, origin="person", prio=100, mode="apply", enabled=True):
    return R.Rule(i, "alice", cat, R.validate(cond), prio, origin, mode, enabled)


@pytest.mark.parametrize("case", V["conditions"], ids=lambda c: c["name"])
def test_golden_conditions(case):
    i, day, amt, acc, merch, desc = case["tx"]
    assert R.matches(rule(1, "X", case["conditions"]), ptx(i, day, amt, desc, acc, merch)) is case["match"]


@pytest.mark.parametrize("pat", V["refused_regex"])
def test_catastrophic_or_unanchored_regex_is_refused(pat):
    with pytest.raises(R.RuleError):
        R.validate({"text": {"regex": pat}})


def test_regex_cannot_hang_on_long_text():
    r = rule(1, "X", {"text": {"regex": "^a.*a.*a.*b$"}})
    assert R.matches(r, ptx(1, "2026-03-01", -1, "a" * 5000)) is False      # text is truncated: bounded work


def test_validation_is_strict():
    for bad in ({}, {"all": []}, {"foo": 1}, {"direction": "sideways"}, {"amount": {"min": 5, "max": 1}}, {"day_of_month": 40},
                {"all": [{"direction": "in"}], "any": []}):
        with pytest.raises(R.RuleError):
            R.validate(bad)
    deep = {"direction": "in"}
    for _ in range(6):
        deep = {"all": [deep]}
    with pytest.raises(R.RuleError):
        R.validate(deep)


def test_priority_person_above_learned_then_priority_then_id():
    t = ptx(1, "2026-03-05", -5, "EXAMPLEMART", merchant="EXAMPLEMART")
    c = {"merchant": "EXAMPLEMART"}
    rs = [rule(1, "Learned", c, "learned", 1), rule(2, "PersonLow", c, "person", 500), rule(3, "PersonHigh", c, "person", 10)]
    assert R.first_match(t, rs).category == "PersonHigh"
    assert R.first_match(t, [rs[0], rs[1]]).category == "PersonLow"
    assert R.first_match(t, [rule(9, "B", c), rule(8, "A", c)]).category == "A"          # tie by id


def test_ask_rules_never_apply():
    t = ptx(1, "2026-03-05", -5, merchant="EXAMPLEMART")
    r = rule(1, "Food", {"merchant": "EXAMPLEMART"}, "learned", mode="ask")
    assert R.first_match(t, [r]) is None and R.ask_match(t, [r]).id == 1
    assert R.first_match(t, [rule(2, "Food", {"merchant": "EXAMPLEMART"}, enabled=False)]) is None


def test_order_of_categorisation():
    t = ptx("t", "2026-03-05", -5, merchant="EXAMPLEMART")
    c = {"merchant": "EXAMPLEMART"}
    p, l = rule(1, "P", c), rule(2, "L", c, "learned")
    assert R.categorise(t, [p, l], own={"t": "Mine"}).source == "own"
    assert R.categorise(t, [p, l]).category == "P"
    assert R.categorise(t, [l], profile_category="Prof").category == "L"
    assert R.categorise(t, [], profile_category="Prof").source == "profile"
    assert R.categorise(t, []).category == R.UNCATEGORISED
    assert R.categorise(t, [p], own={"t": "Mine"}, linked=["t"]).category == R.TRANSFER_CATEGORY      # transfers are decided first


def test_dry_run_counts_changes_and_keeps_the_persons_own():
    txs = [ptx(i, "2026-03-05", -5, merchant="EXAMPLEMART", category="Other") for i in range(3)] + [ptx(9, "2026-03-05", -5, merchant="ELSE", category="Other")]
    r = rule(0, "Food", {"merchant": "EXAMPLEMART"})
    assert R.dry_run(r, txs) == {"matched": 3, "changed": 3, "kept": 0}
    assert R.dry_run(r, txs, own={"1": "Mine"}) == {"matched": 3, "changed": 2, "kept": 1}
    assert R.dry_run(rule(0, "Other", {"merchant": "EXAMPLEMART"}), txs)["changed"] == 0


def test_legacy_row_is_a_contains_match_like_cashflow_categorize():
    legacy = R.Rule(1, "alice", "Fuel", R.from_pattern("EXAMPLEFUEL"))
    t = ptx(1, "2026-03-05", -40, "CARTE EXAMPLEFUEL 12")
    assert R.matches(legacy, t)
    old = cashflow.parse_rules({"regole": [{"categoria": "Fuel", "parole": ["EXAMPLEFUEL"]}]})
    assert cashflow.categorize(t.desc, -40, old)[0] == "Fuel"          # the old engine still answers the same
