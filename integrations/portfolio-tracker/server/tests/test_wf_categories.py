# SPDX-License-Identifier: MPL-2.0
"""Wrapper categories as learner examples: invented merchants, a throw-away sqlite copy, in-memory stores. No real data."""
import asyncio
import sqlite3
from datetime import date

import pytest

from finance_agent.books import learn
from finance_agent.native import history as H
from finance_agent.native import wf_categories as W
from finance_agent.plan.store_rules import MemoryRuleStore

SECRET = ("NOVA MARKET", "LUNA CAFE", "ORION GARAGE")


def run(c):
    return asyncio.run(c)


class FakeStore:
    def __init__(self, rows):
        self.rows = rows

    async def transactions(self, accounts, dal, al):
        return [r for r in self.rows if r["wealthfolio_account_id"] in accounts]


def nrow(acct, day, amount, desc):
    return {"wealthfolio_account_id": acct, "date": day, "amount": amount, "description": desc}


def wf_db(path, activities):
    """activities: (id, account, type, day, amount, taxonomy, category key, name, source)"""
    con = sqlite3.connect(path)
    con.executescript("""
        CREATE TABLE activities (id TEXT, account_id TEXT, activity_type TEXT, activity_date TEXT, amount TEXT);
        CREATE TABLE taxonomy_categories (id TEXT PRIMARY KEY, name TEXT, key TEXT);
        CREATE TABLE activity_taxonomy_assignments (activity_id TEXT, taxonomy_id TEXT, category_id TEXT, source TEXT);""")
    for i, (aid, acc, typ, day, amt, tax, key, name, src) in enumerate(activities):
        con.execute("INSERT INTO activities VALUES (?,?,?,?,?)", (aid, acc, typ, day + "T00:00:00Z", amt))
        con.execute("INSERT OR IGNORE INTO taxonomy_categories VALUES (?,?,?)", (key, name, key))
        con.execute("INSERT INTO activity_taxonomy_assignments VALUES (?,?,?,?)", (aid, tax, key, src))
    con.commit()
    con.close()
    return str(path)


ACTS = [
    ("a1", "W1", "WITHDRAWAL", "2026-05-02", "12.50", "spending_categories", "groceries", "Groceries", "manual"),
    ("a2", "W1", "WITHDRAWAL", "2026-05-09", "30.00", "spending_categories", "groceries", "Groceries", "manual"),
    ("a3", "W1", "WITHDRAWAL", "2026-05-10", "8.00", "spending_categories", "food_coffee", "Coffee Shops", "rule"),     # machine
    ("a4", "W1", "TRANSFER_OUT", "2026-05-11", "100.00", "spending_categories", "internal_transfer", "Internal Transfer", "manual"),
    ("a5", "W1", "DEPOSIT", "2026-05-12", "2000.00", "income_sources", "income_salary", "Salary", "manual"),
    ("a6", "W1", "WITHDRAWAL", "2026-05-13", "45.00", "spending_categories", "transport", "Transportation", "manual"),           # no movement
    ("a7", "W9", "WITHDRAWAL", "2026-05-14", "5.00", "spending_categories", "groceries", "Groceries", "manual"),                # no alias
    ("a8", "W1", "WITHDRAWAL", "2026-05-15", "9.99", "spending_categories", "groceries", "Groceries", "manual"),                # no merchant key
]
NATIVE = [
    nrow("n1", date(2026, 5, 2), -12.5, "CARTE 0205 NOVA MARKET PARIS"),
    nrow("n1", date(2026, 5, 9), -30.0, "CARTE 0905 NOVA MARKET PARIS"),
    nrow("n1", date(2026, 5, 10), -8.0, "CARTE 1005 LUNA CAFE PARIS"),
    nrow("n1", date(2026, 5, 11), -100.0, "VIREMENT VERS EPARGNE"),
    nrow("n1", date(2026, 5, 12), 2000.0, "VIREMENT SALAIRE EXAMPLE SARL"),
    nrow("n1", date(2026, 5, 15), -9.99, ""),
]


def setup(tmp_path, acts=ACTS, native=NATIVE):
    aliases = H.MemoryAliasStore()
    run(aliases.set("carol", "W1", "n1"))
    return wf_db(tmp_path / "wf.db", acts), FakeStore(native), MemoryRuleStore(), aliases


def plan_of(tmp_path, **kw):
    db, store, rules, aliases = setup(tmp_path, **kw)
    return run(W._plan(W.read_labels(db), store, rules, aliases, "carol")), store, rules, aliases, db


def test_counts_and_reasons(tmp_path):
    p, *_ = plan_of(tmp_path)
    assert p.labels == 8 and p.matched == 3 and p.new == 3 and p.present == 0
    assert p.skipped == {"machine_assigned": 1, "internal_transfer_category": 1, "no_matching_movement": 1,
                         "account_without_alias": 1, "no_merchant_key": 1}


def test_only_manual_non_internal_become_examples(tmp_path):
    p, *_ = plan_of(tmp_path)
    cats = sorted(c for _, c, _ in p.examples)
    assert cats == ["Groceries", "Groceries", "Salary"]


def test_commit_feeds_the_learner_and_is_idempotent(tmp_path):
    p, store, rules, aliases, db = plan_of(tmp_path)
    assert run(W.commit(p, rules, "carol", p.new)) == 3
    corr = run(rules.corrections("carol"))
    ex = [learn.Example(c.key, c.category, "", frozenset(), str(c.at)) for c in corr]
    from finance_agent.plan.types import PlanTx
    guess = learn.propose(PlanTx(id="x", day=date(2026, 6, 1), cents=-1000, account="n1", desc="CARTE NOVA MARKET PARIS",
                                 merchant="NOVA MARKET"), ex)
    assert guess is not None and guess.category == "Groceries" and guess.tier == 1
    p2 = run(W._plan(W.read_labels(db), store, rules, aliases, "carol"))
    assert p2.new == 0 and p2.present == 3
    assert run(W.commit(p2, rules, "carol", 0)) == 0
    assert len(run(rules.corrections("carol"))) == 3


def test_commit_refuses_a_different_number(tmp_path):
    p, _, rules, *_ = plan_of(tmp_path)
    with pytest.raises(W.WfCategoryError):
        run(W.commit(p, rules, "carol", p.new + 1))
    with pytest.raises(W.WfCategoryError):
        run(W.commit(p, rules, "carol", None))
    assert run(rules.corrections("carol")) == []


def test_identical_movements_pair_one_to_one(tmp_path):
    acts = [("b1", "W1", "WITHDRAWAL", "2026-05-02", "4.00", "spending_categories", "food_coffee", "Coffee Shops", "manual"),
            ("b2", "W1", "WITHDRAWAL", "2026-05-02", "4.00", "spending_categories", "food_coffee", "Coffee Shops", "manual")]
    nat = [nrow("n1", date(2026, 5, 2), -4.0, "CARTE LUNA CAFE PARIS")]
    p, *_ = plan_of(tmp_path, acts=acts, native=nat)
    assert p.matched == 1 and p.skipped == {"no_matching_movement": 1}


def test_read_labels_is_read_only_and_refuses_a_missing_file(tmp_path):
    db, *_ = setup(tmp_path)
    before = open(db, "rb").read()
    W.read_labels(db)
    assert open(db, "rb").read() == before
    with pytest.raises(W.WfCategoryError):
        W.read_labels(str(tmp_path / "nope.db"))


def test_off_by_default_and_report_has_no_content(tmp_path, capsys):
    db, store, rules, aliases = setup(tmp_path)
    lines = []
    assert run(W.run(["preview", "--person", "carol", "--wf-db", db], store=store, rules=rules, aliases=aliases, env={}, out=lines.append)) == 2
    on = {"FINANCE_WF_CATEGORY_IMPORT": "1", "FINANCE_NATIVE_ENABLED": "1"}
    assert W.enabled(on) and not W.enabled({"FINANCE_WF_CATEGORY_IMPORT": "1"}) and not W.enabled({})
    lines.clear()
    assert run(W.run(["preview", "--person", "carol", "--wf-db", db], store=store, rules=rules, aliases=aliases, env=on, out=lines.append)) == 0
    text = " ".join(lines)
    assert "matched=3" in text and "new=3" in text
    assert not any(s in text for s in SECRET) and "Groceries" not in text
    lines.clear()
    assert run(W.run(["commit", "--person", "carol", "--wf-db", db, "--expect-new", "3"], store=store, rules=rules, aliases=aliases, env=on,
                     out=lines.append)) == 0
    assert lines == [f"added=3 plan_sha={run(W._plan(W.read_labels(db), store, rules, aliases, 'carol')).sha}"]
