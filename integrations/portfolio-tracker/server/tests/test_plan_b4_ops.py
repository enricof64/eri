# SPDX-License-Identifier: MPL-2.0
"""Ops merchant_define / merchant_alias_delete / subscription_set: preview equals applied, past and future recognised, idempotent, scoped."""
from datetime import date

import pytest
from plan_b34_support import apply, cf_tx, make_ctx, run

from finance_agent.plan import merchants as M, ops_rules  # noqa: F401
from finance_agent.plan.opsbase import OpError, StaleRequest
from finance_agent.plan.read_subs import subscriptions_view
from finance_agent.plan.registry import OPS
from finance_agent.plan.types import to_plan_txs

TODAY = date(2026, 6, 20)
GYM = [cf_tx(f"2026-0{m}-05", -30.0, "PRLV SEPA ACME GYM") for m in range(1, 7)]
ROWS = GYM + [cf_tx("2026-02-06", -4.0, "PRLV SEPA ACME GYM", "a2"), cf_tx("2026-03-01", -9.0, "PRLV SEPA OTHERSHOP")]


def test_define_preview_equals_applied_and_recognises_everything():
    ctx = make_ctx(ROWS, today=TODAY)
    prev, done = run(apply("merchant_define", ctx, "alice", {"name": "My Gym", "kind": "subscription", "key": "ACME GYM", "service_group": "fitness"}))
    assert "matches 7 past payments" in prev and "web" in prev and "recognise" in done
    st = run(ctx.get("subs"))
    ids = M.recognise(to_plan_txs(ROWS), run(st.aliases("alice")))
    assert len(ids) == 7                                                                # preview count == applied count
    v = run(subscriptions_view(st, "alice", to_plan_txs(ROWS), TODAY))
    gym = [i for i in v["items"] if i["merchant"] == "My Gym"]
    assert gym and gym[0]["origin"] == "person" and gym[0]["kind"] == "subscription" and v["profiles"][0]["name"] == "My Gym"
    _, again = run(apply("merchant_define", ctx, "alice", {"name": "My Gym", "kind": "subscription", "key": "ACME GYM", "service_group": "fitness"}))
    assert "already" in again and len(run(st.aliases("alice"))) == 1


def test_narrowing_by_account_and_amount_and_by_transaction_id():
    ctx = make_ctx(ROWS, today=TODAY)
    tid = [t.id for t in to_plan_txs(ROWS) if t.account == "a1" and "GYM" in t.desc][0]
    prev, _ = run(apply("merchant_define", ctx, "alice", {"name": "Gym", "kind": "other", "tx_id": tid, "account": "a1", "amount_min": 20, "amount_max": 40}))
    assert "matches 6 past payments" in prev and "within the account and amount range" in prev
    with pytest.raises(OpError):
        OPS["merchant_define"].validate({"name": "Gym", "kind": "other"})                         # key or tx_id
    with pytest.raises(OpError):
        OPS["merchant_define"].validate({"name": "G", "kind": "bogus", "key": "K"})


def test_a_person_transfer_cannot_be_defined_as_a_merchant():
    rows = [cf_tx("2026-03-01", -50.0, "VIR SEPA INST EMIS /MOTIF dinner")]
    ctx = make_ctx(rows)
    tid = to_plan_txs(rows)[0].id
    with pytest.raises(OpError):
        run(OPS["merchant_define"].prepare(ctx, "alice", OPS["merchant_define"].validate({"name": "Friend", "kind": "other", "tx_id": tid})))


def test_alias_delete_restores_the_generic_key_and_is_scoped():
    ctx = make_ctx(ROWS, today=TODAY)
    run(apply("merchant_define", ctx, "alice", {"name": "My Gym", "kind": "subscription", "key": "ACME GYM"}))
    st = run(ctx.get("subs"))
    aid = run(st.aliases("alice"))[0].id
    with pytest.raises(OpError):
        run(OPS["merchant_alias_delete"].prepare(ctx, "bob", OPS["merchant_alias_delete"].validate({"alias_id": aid})))
    prev, done = run(apply("merchant_alias_delete", ctx, "alice", {"alias_id": aid}))
    assert "7 past payments" in prev and run(st.aliases("alice")) == []
    assert M.recognise(to_plan_txs(ROWS), run(st.aliases("alice"))) == {}
    a = OPS["merchant_alias_delete"].validate({"alias_id": aid})
    assert "already gone" in run(OPS["merchant_alias_delete"].execute(ctx, "alice", a))


def test_staleness_is_refused():
    ctx = make_ctx(ROWS, today=TODAY)
    op = OPS["merchant_define"]
    a = op.validate({"name": "My Gym", "kind": "subscription", "key": "ACME GYM"})
    p = run(op.prepare(ctx, "alice", a))
    run(run(ctx.get("subs")).add_profile("alice", {"name": "Other", "kind": "other"}))
    with pytest.raises(StaleRequest):
        run(op.execute(ctx, "alice", {**a, "rev": p.rev}))


def test_subscription_set_states_and_dismiss_hides_it():
    ctx = make_ctx(ROWS, today=TODAY)
    st = run(ctx.get("subs"))
    v = run(subscriptions_view(st, "alice", to_plan_txs(ROWS), TODAY))
    sid = (v["items"] + v["maybe"])[0]["sid"]
    prev, _ = run(apply("subscription_set", ctx, "alice", {"sid": sid, "action": "rename", "label": "Gym fees"}))
    assert "Nothing is changed at the merchant" in prev
    v = run(subscriptions_view(st, "alice", to_plan_txs(ROWS), TODAY))
    assert "Gym fees" in [i["name"] for i in v["items"] + v["maybe"]]
    run(apply("subscription_set", ctx, "alice", {"sid": sid, "action": "pause"}))
    _, same = run(apply("subscription_set", ctx, "alice", {"sid": sid, "action": "pause"}))
    assert "already" in same
    run(apply("subscription_set", ctx, "alice", {"sid": sid, "action": "dismiss"}))
    v = run(subscriptions_view(st, "alice", to_plan_txs(ROWS), TODAY))
    assert sid not in [i["sid"] for i in v["items"] + v["maybe"]]
    run(apply("subscription_set", ctx, "alice", {"sid": sid, "action": "cadence_hint", "cadence": "monthly"}))
    with pytest.raises(OpError):
        OPS["subscription_set"].validate({"sid": sid, "action": "cadence_hint", "cadence": "hourly"})
    with pytest.raises(OpError):
        run(OPS["subscription_set"].prepare(ctx, "alice", OPS["subscription_set"].validate({"sid": "nope", "action": "pause"})))
    assert run(subscriptions_view(st, "bob", [], TODAY))["items"] == []
