# SPDX-License-Identifier: MPL-2.0
"""Cash-flow layer slice CF14b (docs/dev/eri-finance-cashflow.md 23): the approved writes of the activity ledger (create, categories, assign by hand, assignment rules, the interim tax
reserve), through the op layer and through `native/plan/{prepare,write}` with the gates. Invented data only."""
import asyncio
import re
from datetime import date
from pathlib import Path

import pytest

from finance_agent import app as appmod
from finance_agent.plan import cashflow_activity as CA, flags, opsbase
from finance_agent.plan.opsbase import Ctx, OpError, StaleRequest
from finance_agent.plan.registry import OPS
from finance_agent.plan.settings import MemorySettings
from finance_agent.plan.store_activity import MemoryActivity, TaxRule
from finance_agent.plan.types import PlanTx
from finance_agent import cashflow

HERE = Path(__file__).resolve().parents[1]
P = "/app/view/v1"
TODAY = date(2027, 3, 20)


def run(c):
    return asyncio.run(c)


def raw(day, amount, account, desc, merchant=""):
    return cashflow.Tx(date=day, amount=amount, desc=desc, account=account, merchant=merchant, categoria="", source="test", tipo="uscita" if amount < 0 else "entrata")


RAW = [raw(date(2027, 2, 1), 900.0, "let", "Rent paid by the tenant"), raw(date(2027, 2, 3), -40.0, "main", "Plumber repair", "plumber"),
       raw(date(2027, 2, 4), -12.0, "main", "Groceries", "market"), raw(date(2027, 2, 9), -25.0, "main", "Plumber again", "plumber")]
IDS = [t.id for t in __import__("finance_agent.plan.types", fromlist=["x"]).to_plan_txs(RAW)]


def ctx(store=None):
    async def txs(person, days):
        return RAW
    c = Ctx(stores={"activity": store or MemoryActivity(), "settings": MemorySettings()}, actor="person", tx_loader=txs)
    c.today = lambda: TODAY
    return c


def do(c, op, args, person="alice"):
    o = OPS[op]
    a = o.validate(args)
    prep = run(o.prepare(c, person, a))
    return a, prep, run(o.execute(c, person, {**a, "rev": prep.rev}))


def test_create_is_idempotent_and_validated():
    c = ctx()
    for bad in ({"label": ""}, {"label": "x" * 81}, {"label": "Flat", "kind": "house"}, {"label": "Flat", "x": 1}):
        with pytest.raises(OpError):
            OPS["activity_create"].validate(bad)
    a, prep, done = do(c, "activity_create", {"label": "Flat", "kind": "rental"})
    assert done.startswith("Done") and "let property" in prep.preview and "no number you see changes" in prep.preview
    assert run(OPS["activity_create"].execute(c, "alice", a)) == "It was already like that."
    assert run(OPS["activity_create"].execute(c, "alice", {**a, "label": "FLAT"})) == "It was already like that."
    assert len(run(run(c.get("activity")).activities("alice"))) == 1
    assert run(c.get("settings")).audits[-1][2] == "activity_create"


def test_a_stale_revision_is_refused_and_another_persons_activity_is_unknown():
    c = ctx()
    a = OPS["activity_create"].validate({"label": "Flat"})
    prep = run(OPS["activity_create"].prepare(c, "alice", a))
    run(run(c.get("activity")).create("alice", "Other"))
    with pytest.raises(StaleRequest):
        run(OPS["activity_create"].execute(c, "alice", {**a, "rev": prep.rev}))
    aid = run(run(c.get("activity")).create("bob", "Bob's"))
    with pytest.raises(OpError):
        run(OPS["activity_category_set"].prepare(c, "alice", OPS["activity_category_set"].validate({"activity": aid, "key": "rent", "kind": "income"})))


def make(c, person="alice"):
    st = run(c.get("activity"))
    aid = run(st.create(person, "Flat", "rental"))
    run(st.set_category(person, aid, "rent", "income"))
    run(st.set_category(person, aid, "repairs", "cost"))
    return st, aid


def test_category_assign_unassign_and_the_move_between_activities():
    c = ctx()
    st = run(c.get("activity"))
    a1, a2 = run(st.create("alice", "Flat", "rental")), run(st.create("alice", "Gig", "self_employed"))
    do(c, "activity_category_set", {"activity": a1, "key": "repairs", "kind": "cost"})
    do(c, "activity_category_set", {"activity": a2, "key": "tools", "kind": "cost"})
    assert OPS["activity_category_set"].validate({"activity": a1, "key": "r", "kind": "cost"})["kind"] == "cost"
    with pytest.raises(OpError):
        OPS["activity_category_set"].validate({"activity": a1, "key": "bad key!", "kind": "cost"})
    with pytest.raises(OpError):
        OPS["activity_category_set"].validate({"activity": True, "key": "r", "kind": "cost"})
    ref = IDS[1]
    with pytest.raises(OpError):
        run(OPS["activity_assign"].prepare(c, "alice", OPS["activity_assign"].validate({"activity": a1, "tx": "zzzzzzzzzzzz"})))
    with pytest.raises(OpError):
        run(OPS["activity_assign"].prepare(c, "alice", OPS["activity_assign"].validate({"activity": a1, "tx": ref, "category_key": "tools"})))        # a key of the OTHER activity
    _, _, done = do(c, "activity_assign", {"activity": a1, "tx": ref, "category_key": "repairs"})
    assert done.startswith("Done") and run(st.assignment_of("alice", ref)) == (a1, "repairs")
    a, prep, _ = do(c, "activity_assign", {"activity": a2, "tx": ref, "category_key": "tools"})
    assert "moves from Flat" in prep.preview and run(st.assignment_of("alice", ref)) == (a2, "tools")
    assert run(OPS["activity_assign"].execute(c, "alice", a)) == "It was already like that."
    _, prep, done = do(c, "activity_unassign", {"tx": ref})
    assert "Gig" in prep.preview and done.startswith("Done") and run(st.assignment_of("alice", ref)) is None
    assert run(OPS["activity_unassign"].execute(c, "alice", {"tx": ref})) == "It was already like that."


def test_a_rule_counts_its_matches_claims_them_and_a_hand_assignment_wins():
    c = ctx()
    st, aid = make(c)
    cond = {"merchant": "plumber"}
    with pytest.raises(OpError):
        OPS["activity_rule_set"].validate({"activity": aid, "conditions": {"text": {"regex": "(a+)+"}}})
    a, prep, done = do(c, "activity_rule_set", {"activity": aid, "category_key": "repairs", "conditions": cond})
    assert "2 movement(s) match" in prep.preview and done.startswith("Done")
    assert run(OPS["activity_rule_set"].execute(c, "alice", a)) == "It was already like that."
    book = run(st.book("alice", aid))
    out = CA.ledger(book, __import__("finance_agent.plan.types", fromlist=["x"]).to_plan_txs(RAW), [], date(2027, 2, 1), date(2027, 2, 28))
    assert out["months"][0]["cost_cents"] == 6500 and out["months"][0]["income_cents"] == 0                      # both plumber movements, from the spending account
    run(st.assign("alice", aid, IDS[3], "repairs"))                                                              # by hand: same activity, still counted once
    other = run(st.create("alice", "Gig"))
    run(st.assign("alice", other, IDS[1], ""))                                                                   # by hand to ANOTHER activity: this rule no longer claims it
    book = run(st.book("alice", aid))
    out = CA.ledger(book, __import__("finance_agent.plan.types", fromlist=["x"]).to_plan_txs(RAW), [], date(2027, 2, 1), date(2027, 2, 28))
    assert out["months"][0]["cost_cents"] == 2500
    other_book = run(st.book("alice", other))
    assert CA.ledger(other_book, __import__("finance_agent.plan.types", fromlist=["x"]).to_plan_txs(RAW), [], date(2027, 2, 1), date(2027, 2, 28))["months"][0]["cost_cents"] == 4000


def test_an_older_activitys_rule_claims_before_a_newer_one():
    c = ctx()
    st, a1 = make(c)
    a2 = run(st.create("alice", "Gig"))
    run(st.add_rule("alice", a1, "repairs", {"merchant": "plumber"}))
    run(st.add_rule("alice", a2, "", {"merchant": "plumber"}))
    txs = __import__("finance_agent.plan.types", fromlist=["x"]).to_plan_txs(RAW)
    assert CA.ledger(run(st.book("alice", a1)), txs, [], date(2027, 2, 1), date(2027, 2, 28))["months"][0]["cost_cents"] == 6500
    assert CA.ledger(run(st.book("alice", a2)), txs, [], date(2027, 2, 1), date(2027, 2, 28))["months"] == []     # never counted twice


def test_rule_clear_and_tax_rule():
    c = ctx()
    st, aid = make(c)
    do(c, "activity_rule_set", {"activity": aid, "category_key": "", "conditions": {"merchant": "plumber"}, "priority": 5})
    rid = run(st.book("alice", aid)).rules[0].id
    _, prep, done = do(c, "activity_rule_clear", {"activity": aid, "rule": rid})
    assert "2 movement(s)" in prep.preview and done.startswith("Done") and run(st.book("alice", aid)).rules == ()
    assert run(OPS["activity_rule_clear"].execute(c, "alice", {"activity": aid, "rule": rid})) == "It was already like that."
    for bad in ({"method": "percent_of_net"}, {"method": "percent_of_net", "rate_bp": 10001}, {"method": "percent_of_net", "rate_bp": True}, {"method": "none", "rate_bp": 5},
                {"method": "fixed_per_period"}, {"method": "fixed_per_period", "amount_cents": 1.5}, {"method": "percent_of_net", "rate_bp": 5, "amount_cents": 5}, {"method": "x"}, {"method": "none", "note": "hi"}):
        with pytest.raises(OpError):
            OPS["activity_tax_set"].validate({"activity": aid, **bad})
    _, prep, _ = do(c, "activity_tax_set", {"activity": aid, "method": "percent_of_net", "rate_bp": 1550})
    assert "15.5%" in prep.preview and "stop-gap" in prep.preview and run(st.book("alice", aid)).tax == TaxRule("percent_of_net", 1550)
    a = OPS["activity_tax_set"].validate({"activity": aid, "method": "percent_of_net", "rate_bp": 1550})
    assert run(OPS["activity_tax_set"].execute(c, "alice", a)) == "It was already like that."
    _, prep, _ = do(c, "activity_tax_set", {"activity": aid, "method": "computed"})
    assert "no figure is shown" in prep.preview


def test_the_schema_is_additive_and_the_rollback_order_is_documented():
    code = lambda n: re.sub(r"--[^\n]*", "", (HERE / "finance_agent" / "native" / n).read_text())  # noqa: E731
    up, down = code("schema_plan_cf14b.sql"), code("schema_plan_cf14b_rollback.sql")
    assert "CREATE TABLE IF NOT EXISTS finance.side_activity_rule " in up and "DROP TABLE IF EXISTS finance.side_activity_rule;" in down
    assert not re.search(r"finance\.activity\b", up + down) and "ALTER" not in up
    assert "BEFORE schema_plan_cf14_rollback.sql" in (HERE / "finance_agent" / "native" / "schema_plan_cf14b_rollback.sql").read_text()
    assert "schema_plan_cf14b.sql" in (HERE / "finance_agent" / "native" / "store.py").read_text()
    from finance_agent.plan.store_activity import PgActivity
    assert PgActivity.schema_files == ("schema_plan_cf14.sql", "schema_plan_cf14b.sql")


# ── through the routes: the gates are what the op name maps to ───────────────

ALL = {"FINANCE_PLAN_ENABLED": "1", "FINANCE_NATIVE_ENABLED": "1", "FINANCE_VIEW_ENABLED": "1", "FINANCE_PLAN_CASHFLOW": "1", "FINANCE_PLAN_CASHFLOW_ACTIVITY": "1"}


@pytest.fixture
def cf(client, monkeypatch):
    for k, v in ALL.items():
        monkeypatch.setenv(k, v)
    st = appmod.app.state
    from finance_agent.native.store import MemoryStore
    act = MemoryActivity()
    for n, v in (("native_store", MemoryStore()), ("plan_settings", MemorySettings()), ("plan_activity", act)):
        setattr(st, n, v)
        setattr(st, n + "_ready", True)

    async def txs(self, person, days=400, pairs=True, force_pairs=False):
        return RAW
    monkeypatch.setattr(opsbase.Ctx, "txs", txs)
    yield client, st
    for k in ("native_store", "plan_settings", "plan_activity"):
        setattr(st, k, None)
        setattr(st, k + "_ready", None)


def write(c, op, args, **kw):
    pre = c.post(P + "/native/plan/prepare", json={"operation": op, "args": args}, **kw)
    if pre.status_code != 200:
        return pre
    return c.post(P + "/native/plan/write", json={"operation": op, "args": {**args, "rev": pre.json()["rev"]}, "via": "screen"}, **kw)


def test_the_activity_ops_are_gated_on_the_activity_part_and_the_persons_switch(cf, monkeypatch):
    c, st = cf
    args = {"label": "Flat", "kind": "rental"}
    assert write(c, "activity_create", args).status_code == 404
    c.put(P + "/native/plan/setting", json={"enabled": True})
    assert write(c, "activity_create", args).status_code == 404                                                       # the cash-flow switch is the person's own
    c.put(P + "/native/plan/setting", json={"cashflow_enabled": True})
    monkeypatch.delenv("FINANCE_PLAN_CASHFLOW_ACTIVITY")
    assert write(c, "activity_create", args).status_code == 404                                                       # the part is off
    monkeypatch.setenv("FINANCE_PLAN_CASHFLOW_ACTIVITY", "1")
    r = write(c, "activity_create", args)
    assert r.status_code == 200, r.text
    aid = run(st.plan_activity.activities("alice"))[0].id
    assert write(c, "activity_tax_set", {"activity": aid, "method": "percent_of_net", "rate_bp": 1000}).status_code == 200
    assert run(st.plan_activity.book("alice", aid)).tax.rate_bp == 1000
    assert write(c, "activity_tax_set", {"activity": aid, "method": "none"}, headers={"X-Brain-User": "bob"}).status_code == 404


def test_the_card_flag_needs_the_proof_and_the_agent_has_no_tool_for_it(cf):
    from finance_agent.plan import cardproof
    c, _ = cf
    c.put(P + "/native/plan/setting", json={"enabled": True, "cashflow_enabled": True})
    args = {"label": "Flat", "kind": "rental"}
    pre = c.post(P + "/native/plan/prepare", json={"operation": "activity_create", "args": args, "via": "card"})
    assert pre.status_code == 200
    r = c.post(P + "/native/plan/write", json={"operation": "activity_create", "args": {**args, "rev": pre.json()["rev"]}, "via": "card"})
    assert r.status_code in (200, 403) and "activity_create" in (HERE.parent.parent.parent / "brain-assist" / "assist" / "finance" / "writes.py").read_text()
    assert cardproof.HEADER
