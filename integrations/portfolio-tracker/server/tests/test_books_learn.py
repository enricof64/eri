# SPDX-License-Identifier: MPL-2.0
"""Learning from the person's own categories: the pure suggester, the run, auto-apply, review and undo. Invented people and merchants only."""
from datetime import date

import pytest

import finance_agent.books.categories  # noqa: F401  register
import finance_agent.books.classify  # noqa: F401
from books_support import World, do, run
from finance_agent.books import classify as K, flags, learn as LN
from finance_agent.plan import registry as plan_registry
from finance_agent.plan.opsbase import StaleRequest
from finance_agent.plan.types import PlanTx

D = date(2026, 12, 10)


def tx(i, cents, desc, merchant="", day=D):
    return PlanTx(i, day, cents, "a-bank", desc, merchant)


# ── the pure suggester ───────────────────────────────────────────────────────────────────────────────────────────────────

def corr(key, cat, at):
    return type("C", (), {"key": key, "category": cat, "at": at})()


def test_merchant_confidence_grows_with_agreeing_examples():
    t = tx("x1", -1250, "CARD NOVA MARKET PARIS", "Nova Market")
    one = LN.propose(t, LN.examples_from([corr(LN.key_of(t), "Groceries", "1")], {}, []))
    five = LN.propose(t, LN.examples_from([corr(LN.key_of(t), "Groceries", str(n)) for n in range(5)], {}, []))
    assert one.category == "Groceries" and one.confidence == 0.5 and one.tier == 1
    assert five.confidence > 0.95 and LN.auto_ok(five, 0.95) and not LN.auto_ok(one, 0.95)


def test_a_merchant_labelled_two_ways_never_applies_by_itself():
    t = tx("x1", -900, "LUNA CAFE", "Luna Cafe")
    k = LN.key_of(t)
    mixed = [corr(k, "Eating out", "1"), corr(k, "Eating out", "2"), corr(k, "Eating out", "3"), corr(k, "Groceries", "4")]
    p = LN.propose(t, LN.examples_from(mixed, {}, []))
    assert p.category == "Eating out" and p.confidence <= LN.DISAGREE_CAP and not LN.auto_ok(p, 0.5)       # the latest word disagrees, and 3 of 4 is not unanimous
    tie = [corr(k, "Eating out", "1"), corr(k, "Groceries", "2")]
    assert LN.propose(t, LN.examples_from(tie, {}, [])) is None                                          # a tie suggests nothing


def test_tokens_are_a_capped_fallback_and_direction_must_agree():
    seen = [tx("o1", -500, "PAIEMENT CB LUNA CAFE 1234 LYON"), tx("o2", -700, "CB LUNA CAFE PARIS 99")]
    ex = LN.examples_from([], {"o1": "Eating out", "o2": "Eating out"}, seen)
    p = LN.propose(tx("n1", -300, "LUNA CAFE NICE"), ex)
    assert p.category == "Eating out" and p.tier == 2 and p.confidence <= LN.TOKEN_CAP and not LN.auto_ok(p, 0.8)
    assert LN.propose(tx("n2", 300, "LUNA CAFE NICE"), ex) is None                                       # money in, examples are money out
    assert LN.propose(tx("n3", -300, "SOMEWHERE ELSE"), ex) is None


def test_machine_applied_categories_are_not_examples():
    seen = [tx("o1", -500, "NOVA MARKET PARIS")]
    assert LN.examples_from([], {"o1": "Groceries"}, seen, exclude=["o1"]) == []
    assert len(LN.examples_from([], {"o1": "Groceries"}, seen)) == 1


# ── the run ──────────────────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.fixture
def w():
    return World()


def _history(w, n):
    """n earlier movements of Nova Market the person put in Groceries by hand, plus one new uncategorised one."""
    ids = []
    for i in range(n):
        ids.append(w.add_tx("alice", "a-bank", date(2026, 11, 1 + i), -10.0 - i, "CARD NOVA MARKET PARIS", "Nova Market"))
    new = w.add_tx("alice", "a-bank", date(2026, 12, 9), -19.99, "CARD NOVA MARKET PARIS", "Nova Market")
    other = w.add_tx("alice", "a-bank", date(2026, 12, 9), -4.5, "CARD ZETA GARAGE", "Zeta Garage")
    return ids, new, other


def plan_do(op, ctx, person, args):
    o = plan_registry.OPS[op]
    clean = o.validate(dict(args))
    clean["rev"] = run(o.prepare(ctx, person, clean)).rev
    return run(o.execute(ctx, person, clean))


def _teach(w, c, ids, cat="Groceries"):
    for i in ids:
        plan_do("category_set", c, "alice", {"tx_id": i, "category": cat})


def test_flag_off_changes_nothing(w):
    ids, new, _o = _history(w, 5)
    c = w.ctx()
    c.learn_flag = False
    _teach(w, c, ids)
    prev, msg = do("classify_run", c, "alice", {"days": 90})
    assert "learned" not in prev and "No category changes" in prev and run(w.rules.suggestions("alice")) == []


def test_suggests_from_manual_categories_and_confirmation_is_a_new_example(w):
    ids, new, other = _history(w, 2)
    c = w.ctx()
    c.learn_flag = True
    _teach(w, c, ids)
    prev, msg = do("classify_run", c, "alice", {"days": 90})
    assert "1 get a suggestion learned" in prev and "No category changes" in prev
    s = run(w.rules.suggestions("alice"))
    assert [(x["tx_id"], x["category"], x["model"]) for x in s] == [(new, "Groceries", "examples")]            # Zeta Garage was never labelled: no guess
    assert run(w.rules.overrides("alice")).get(new) is None                                                    # suggest only
    before = len(run(w.rules.corrections("alice")))
    do("suggestion_accept", c, "alice", {"tx_id": new})
    assert run(w.rules.overrides("alice"))[new] == "Groceries" and len(run(w.rules.corrections("alice"))) == before + 1
    view = run(K.classification_view(c, "alice"))
    assert view["learning"]["on"] and not view["learning"]["auto"] and view["queue"] == []


def test_queue_rows_name_the_movement_and_say_who_suggested(w):
    ids, new, _o = _history(w, 2)
    c = w.ctx()
    c.learn_flag = True
    _teach(w, c, ids)
    do("classify_run", c, "alice", {"days": 90})
    row = run(K.classification_view(c, "alice"))["queue"][0]
    assert row["by"] == "learned" and row["merchant"] == "Nova Market" and row["day"] == "2026-12-09" and row["cents"] == -1999


def test_auto_apply_is_off_by_default_and_needs_unanimous_confident_examples(w):
    ids, new, _o = _history(w, 5)
    c = w.ctx()
    c.learn_flag = True                                         # auto stays off
    _teach(w, c, ids)
    do("classify_run", c, "alice", {"days": 90})
    assert run(w.rules.overrides("alice")).get(new) is None and run(w.cats.autos("alice")) == []
    c.learn_auto_flag = True
    c.learn_auto_threshold = 0.95
    prev, msg = do("classify_run", c, "alice", {"days": 90})
    assert "WILL BE CATEGORISED NOW" in prev and "1 were categorised by themselves" in msg
    assert run(w.rules.overrides("alice"))[new] == "Groceries"
    a = run(w.cats.autos("alice"))
    assert [(x["tx_id"], x["category"]) for x in a] == [(new, "Groceries")]
    assert len(run(w.rules.corrections("alice"))) == 5                                                           # the machine wrote no correction


def test_two_examples_are_not_enough_to_apply(w):
    ids, new, _o = _history(w, 2)
    c = w.ctx()
    c.learn_flag = c.learn_auto_flag = True
    c.learn_auto_threshold = 0.8
    _teach(w, c, ids)
    do("classify_run", c, "alice", {"days": 90})
    assert run(w.cats.autos("alice")) == [] and len(run(w.rules.suggestions("alice"))) == 1


def _auto(w):
    ids, new, _o = _history(w, 5)
    c = w.ctx()
    c.learn_flag = c.learn_auto_flag = True
    _teach(w, c, ids)
    do("classify_run", c, "alice", {"days": 90})
    return c, new


def test_undo_clears_the_category_and_it_is_not_applied_again(w):
    c, new = _auto(w)
    view = run(K.classification_view(c, "alice"))
    assert [(r["tx_id"], r["merchant"]) for r in view["auto_applied"]] == [(new, "Nova Market")]
    do("auto_undo", c, "alice", {"tx_id": new})
    assert run(w.rules.overrides("alice")).get(new) is None
    _, again = do("auto_undo", c, "alice", {"tx_id": new}, rev=False)
    assert "Already undone" in again
    do("classify_run", c, "alice", {"days": 90})
    assert run(w.rules.overrides("alice")).get(new) is None and run(w.rules.suggestions("alice")) == []
    assert run(K.classification_view(c, "alice"))["auto_applied"] == []


def test_undo_keeps_a_category_the_person_set_since(w):
    c, new = _auto(w)
    plan_do("category_set", c, "alice", {"tx_id": new, "category": "Gifts"})
    do("auto_undo", c, "alice", {"tx_id": new})
    assert run(w.rules.overrides("alice"))[new] == "Gifts"


def test_keep_turns_it_into_a_human_example(w):
    c, new = _auto(w)
    n = len(run(w.rules.corrections("alice")))
    do("auto_keep", c, "alice", {"tx_id": new})
    assert run(w.rules.overrides("alice"))[new] == "Groceries" and len(run(w.rules.corrections("alice"))) == n + 1
    assert run(w.cats.autos("alice", "confirmed"))[0]["tx_id"] == new and run(w.cats.autos("alice")) == []
    with pytest.raises(StaleRequest):
        do("auto_undo", w.ctx("bob"), "bob", {"tx_id": new})                                                  # somebody else's row is invisible


def test_people_are_isolated(w):
    ids, new, _o = _history(w, 5)
    c = w.ctx()
    c.learn_flag = True
    _teach(w, c, ids)
    w.add_tx("bob", "b-bank", date(2026, 12, 9), -19.99, "CARD NOVA MARKET PARIS", "Nova Market")
    cb = w.ctx("bob")
    cb.learn_flag = True
    do("classify_run", cb, "bob", {"days": 90})
    assert run(w.rules.suggestions("bob")) == []                                                                # alice's labels teach bob nothing


def test_flags_and_thresholds_read_the_environment():
    on = {"FINANCE_BOOKS_ENABLED": "1", "FINANCE_NATIVE_ENABLED": "1", "FINANCE_VIEW_ENABLED": "1"}
    assert not flags.learn(on) and flags.learn({**on, "FINANCE_BOOKS_LEARN": "1"})
    assert not flags.learn_auto({**on, "FINANCE_BOOKS_LEARN_AUTO": "1"})                     # auto needs learn
    assert flags.learn_auto({**on, "FINANCE_BOOKS_LEARN": "1", "FINANCE_BOOKS_LEARN_AUTO": "1"})
    assert flags.learn_auto_min({}) == 0.95 and flags.learn_auto_min({"FINANCE_BOOKS_LEARN_AUTO_MIN": "0.9"}) == 0.9
    assert flags.learn_auto_min({"FINANCE_BOOKS_LEARN_AUTO_MIN": "0.1"}) == 0.95 and flags.learn_min({"FINANCE_BOOKS_LEARN_MIN": "x"}) == 0.5
