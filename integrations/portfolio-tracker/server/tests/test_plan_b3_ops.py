# SPDX-License-Identifier: MPL-2.0
"""Ops rule_add / rule_update / rule_delete / category_set / category_apply_batch: validation, preview, rev staleness, idempotence."""
import pytest
from plan_b34_support import apply, cf_tx, make_ctx, run

from finance_agent.plan import ops_rules  # noqa: F401
from finance_agent.plan.opsbase import OpError, StaleRequest
from finance_agent.plan.registry import OPS
from finance_agent.plan.types import to_plan_txs

ROWS = [cf_tx("2026-03-0%d" % i, -10.0, "FACTURE CARTE DU 010326 EXAMPLEMART PARIS 99 CARTE 4000XXXX", cat="Other") for i in range(1, 4)] + [cf_tx("2026-03-09", -7.0, "ACME GYM")]


def test_registered_ops_are_exactly_the_documented_names():
    assert set(ops_rules.RULE_OPS) <= set(OPS)
    assert set(ops_rules.RULE_OPS) == {"rule_add", "rule_update", "rule_delete", "category_set", "category_apply_batch", "merchant_define",
                                       "merchant_alias_delete", "subscription_set"}


def test_rule_add_preview_is_the_dry_run_and_execute_is_idempotent():
    ctx = make_ctx(ROWS)
    prev, done = run(apply("rule_add", ctx, "alice", {"category": "Food", "merchant": "EXAMPLEMART"}))
    assert "3 match" in prev and "3 would change" in prev and "saved" in done
    rs = run(run(ctx.get("rules")).rules("alice"))
    assert len(rs) == 1 and rs[0].origin == "person"
    _, again = run(apply("rule_add", ctx, "alice", {"category": "Food", "merchant": "EXAMPLEMART"}))
    assert "already" in again and len(run(run(ctx.get("rules")).rules("alice"))) == 1


def test_stale_frozen_arguments_are_refused_not_applied_blind():
    ctx = make_ctx(ROWS)
    op = OPS["rule_add"]
    a = op.validate({"category": "Food", "merchant": "EXAMPLEMART"})
    p = run(op.prepare(ctx, "alice", a))
    run(run(ctx.get("rules")).add_rule("alice", "Other", {"merchant": "ACME GYM"}, 100, "person", "apply"))      # the data moved
    with pytest.raises(StaleRequest):
        run(op.execute(ctx, "alice", {**a, "rev": p.rev}))
    assert len(run(run(ctx.get("rules")).rules("alice"))) == 1
    with pytest.raises(OpError):                                    # no revision at all: refused too
        run(op.execute(ctx, "alice", a))


def test_validation_messages_are_safe_and_strict():
    for bad in ({}, {"category": "Food"}, {"category": "Food", "merchant": "X", "extra": 1}, {"category": "Food", "conditions": {"text": {"regex": "^(a+)+$"}}},
                {"category": "", "merchant": "X"}, {"category": "Food", "merchant": "X", "priority": 0}):
        with pytest.raises(OpError):
            OPS["rule_add"].validate(bad)


def test_update_and_delete_roundtrip_and_scoping():
    ctx = make_ctx(ROWS)
    run(apply("rule_add", ctx, "alice", {"category": "Food", "merchant": "EXAMPLEMART"}))
    rid = run(run(ctx.get("rules")).rules("alice"))[0].id
    prev, done = run(apply("rule_update", ctx, "alice", {"rule_id": rid, "category": "Groceries"}))
    assert "Change a rule" in prev and run(run(ctx.get("rules")).rules("alice"))[0].category == "Groceries"
    _, same = run(apply("rule_update", ctx, "alice", {"rule_id": rid, "category": "Groceries"}))
    assert "already" in same
    with pytest.raises(OpError):
        run(OPS["rule_update"].prepare(ctx, "bob", OPS["rule_update"].validate({"rule_id": rid, "enabled": False})))          # bob cannot see it
    run(apply("rule_delete", ctx, "alice", {"rule_id": rid}))
    assert run(run(ctx.get("rules")).rules("alice")) == []
    a = OPS["rule_delete"].validate({"rule_id": rid})
    assert "already gone" in run(OPS["rule_delete"].execute(ctx, "alice", a))


def test_category_set_is_an_overlay_records_a_correction_and_can_make_a_rule():
    ctx = make_ctx(ROWS)
    tid = to_plan_txs(ROWS)[0].id
    prev, _ = run(apply("category_set", ctx, "alice", {"tx_id": tid, "category": "Food", "always": True}))
    assert "rule" in prev and "3 past movements match" in prev
    st = run(ctx.get("rules"))
    assert run(st.overrides("alice")) == {tid: "Food"} and len(run(st.corrections("alice"))) == 1
    rs = run(st.rules("alice"))
    assert len(rs) == 1 and rs[0].origin == "learned"
    _, again = run(apply("category_set", ctx, "alice", {"tx_id": tid, "category": "Food"}))
    assert "already" in again and len(run(st.corrections("alice"))) == 1
    with pytest.raises(OpError):
        run(OPS["category_set"].prepare(ctx, "bob", OPS["category_set"].validate({"tx_id": tid, "category": "Food"})))


def test_batch_cap_and_idempotence():
    ctx = make_ctx(ROWS)
    ids = [t.id for t in to_plan_txs(ROWS)]
    with pytest.raises(OpError):
        OPS["category_apply_batch"].validate({"items": [{"tx_id": f"x{i}", "category": "A"} for i in range(26)]})
    items = [{"tx_id": i, "category": "Food"} for i in ids[:3]]
    _, done = run(apply("category_apply_batch", ctx, "alice", {"items": items}))
    assert "3 categories" in done
    _, again = run(apply("category_apply_batch", ctx, "alice", {"items": items}))
    assert "already" in again
    with pytest.raises(OpError):
        run(OPS["category_apply_batch"].prepare(ctx, "alice", OPS["category_apply_batch"].validate({"items": [{"tx_id": "nope", "category": "A"}]})))
