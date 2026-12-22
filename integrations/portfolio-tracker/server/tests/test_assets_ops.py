# SPDX-License-Identifier: MPL-2.0
"""SPEC 922.8 ops on the in-memory store: values, estimates, loans, movements, rules, privacy. Everything invented."""
from datetime import date

import pytest
from assets_support import LOAN, LOAN2, TODAY, apply, make_asset, make_ctx, mtx, run

from finance_agent.assets import service
from finance_agent.assets.ops_assets import ASSET_OPS
from finance_agent.plan.opsbase import OpError, StaleRequest


def test_create_with_a_first_value_and_owners_default_to_the_caller():
    ctx = make_ctx()
    a = run(make_asset(ctx, value="250000", value_date="2026-09-30", subtype="residence_primary"))
    assert a.owners[0].person == "alice" and a.owners[0].share_percent == 100 and a.scope == "person:alice"
    vs = run(run(ctx.get("assets")).valuations("alice", a.id))
    assert [(v.amount, v.source, v.kind, v.accepted) for v in vs] == [(250000.0, "manual", "declared", True)]


def test_previews_never_carry_the_name():
    ctx = make_ctx()
    pv, _ = run(apply("asset_create", ctx, "alice", {"name": "Grandma's pearls", "category": "jewellery", "currency": "EUR", "value": 900}))
    assert "pearls" not in pv and "Grandma" not in pv and "jewellery" in pv


def test_set_value_is_idempotent_and_a_stale_revision_is_refused():
    ctx = make_ctx()
    a = run(make_asset(ctx))
    run(apply("asset_set_value", ctx, "alice", {"asset": a.id, "amount": 100000, "date": "2026-10-01"}))
    _, again = run(apply("asset_set_value", ctx, "alice", {"asset": a.id, "amount": 100000, "date": "2026-10-01"}))
    assert "already" in again and len(run(run(ctx.get("assets")).valuations("alice", a.id))) == 1
    op = ASSET_OPS["asset_set_value"]
    args = op.validate({"asset": a.id, "amount": 110000, "date": "2026-10-05"})
    prep = run(op.prepare(ctx, "alice", args))
    run(apply("asset_set_value", ctx, "alice", {"asset": a.id, "amount": 105000, "date": "2026-10-03"}))      # the data moves
    with pytest.raises(StaleRequest):
        run(op.execute(ctx, "alice", {**args, "rev": prep.rev}))


def test_a_pending_estimate_never_changes_the_value_until_approved():
    ctx = make_ctx()
    a = run(make_asset(ctx, value=100000, value_date="2026-09-01"))
    s = run(ctx.get("assets"))
    from finance_agent.assets.model import Valuation
    est = run(s.add_valuation("alice", Valuation(a.id, date(2026, 10, 1), 120000.0, "EUR", "provider:metals", "estimate", False)))
    old = run(s.add_valuation("alice", Valuation(a.id, date(2026, 8, 1), 90000.0, "EUR", "provider:metals", "estimate", False)))
    vals = run(s.valuations("alice", a.id))
    c = service.compose(a, vals, [], {}, {}, "alice", TODAY)
    assert c.value == 100000.0 and c.pending_estimate.amount == 120000.0          # the older estimate is ignored altogether
    run(apply("asset_accept_estimate", ctx, "alice", {"asset": a.id, "valuation_id": est.id}))
    c = service.compose(a, run(s.valuations("alice", a.id)), [], {}, {}, "alice", TODAY)
    assert c.value == 120000.0 and c.value_kind == "estimate" and c.pending_estimate is None
    # a manual value dated after the estimate wins
    run(apply("asset_set_value", ctx, "alice", {"asset": a.id, "amount": 111000, "date": "2026-10-10"}))
    assert service.compose(a, run(s.valuations("alice", a.id)), [], {}, {}, "alice", TODAY).value == 111000.0
    run(apply("asset_ignore_estimate", ctx, "alice", {"asset": a.id, "valuation_id": old.id}))
    assert old.id not in [v.id for v in run(s.valuations("alice", a.id))]


def test_equity_ltv_and_a_split_loan_that_cannot_exceed_one_hundred_percent():
    ctx = make_ctx(loans={"loan-1": LOAN, "loan-2": LOAN2})
    a = run(make_asset(ctx, value=300000, value_date="2026-10-01"))
    b = run(make_asset(ctx, name="Garage", value=40000, value_date="2026-10-01"))
    run(apply("asset_link_liability", ctx, "alice", {"asset": a.id, "liability": "loan-1", "allocation_percent": 75}))
    with pytest.raises(OpError):
        run(apply("asset_link_liability", ctx, "alice", {"asset": b.id, "liability": "loan-1", "allocation_percent": 30}))
    run(apply("asset_link_liability", ctx, "alice", {"asset": b.id, "liability": "loan-1", "allocation_percent": 25}))
    with pytest.raises(OpError):
        run(apply("asset_link_liability", ctx, "alice", {"asset": a.id, "liability": "nope"}))
    s = run(ctx.get("assets"))
    links = run(s.links("alice"))
    ca = service.compose(a, run(s.valuations("alice", a.id)), [l for l in links if l.asset_id == a.id], {}, {"loan-1": LOAN}, "alice", TODAY)
    assert ca.debt == 75000.0 and ca.equity == 225000.0 and ca.ltv == 25.0
    # the person's own terms beat the account balance
    run(apply("asset_liability_terms", ctx, "alice", {"liability": "loan-1", "principal_residual": 80000, "rate_annual": 3.5, "rate_kind": "fixed",
                                                       "instalment": 700, "instalment_every": "month"}))
    terms = run(s.terms("alice"))
    cb = service.compose(a, run(s.valuations("alice", a.id)), [l for l in links if l.asset_id == a.id], terms, {"loan-1": LOAN}, "alice", TODAY)
    assert cb.debt == 60000.0
    lv = service.liabilities({"loan-1": LOAN}, terms, links, TODAY)[0]
    assert lv.rate_annual == 3.5 and lv.instalment == 700 and len(lv.asset_ids) == 2


def test_rental_block_only_with_the_subtype_and_it_survives_a_subtype_change():
    ctx = make_ctx()
    with pytest.raises(OpError):
        run(make_asset(ctx, rental={"rent_expected_monthly": 900}))
    a = run(make_asset(ctx, subtype="rental", rental={"rent_expected_monthly": "900", "lease_start": "2026-01-01", "tenant": "Mx Tenant"}))
    assert a.rental["rent_expected_monthly"] == 900.0
    run(apply("asset_update", ctx, "alice", {"asset": a.id, "subtype": "residence_primary"}))
    s = run(ctx.get("assets"))
    b = run(s.asset("alice", a.id))
    assert b.rental and service.compose(b, [], [], {}, {}, "alice", TODAY).rental is None            # kept, but a residence reads none of it
    with pytest.raises(OpError):
        run(apply("asset_update", ctx, "alice", {"asset": a.id, "rental": {"bogus": 1}}))


def test_shares_cannot_exceed_one_hundred_and_a_foreign_asset_is_not_found():
    ctx = make_ctx()
    with pytest.raises(OpError):
        run(make_asset(ctx, owners=[{"person": "alice", "share_percent": 70}, {"person": "bob", "share_percent": 40}]))
    a = run(make_asset(ctx))
    with pytest.raises(OpError, match="asset_not_found"):
        run(apply("asset_set_value", ctx, "bob", {"asset": a.id, "amount": 5}))                       # never reveals it exists
    with pytest.raises(OpError, match="asset_not_found"):
        run(apply("asset_set_value", ctx, "alice", {"asset": "ast_nope", "amount": 5}))


ROWS = [mtx("2026-03-05", 900.0, "RENT FROM TENANT", "a1"), mtx("2026-03-10", -120.0, "CONDO FEES SPRING", "a1"),
        mtx("2026-04-05", 900.0, "RENT FROM TENANT", "a1"), mtx("2026-04-12", -75.0, "GROCERY MARKET", "a1"),
        mtx("2026-05-05", 900.0, "RENT FROM TENANT", "a2")]


def _ids(rows):
    from finance_agent.plan.types import tx_ids
    return dict(zip([r.desc + r.date.isoformat() for r in rows], tx_ids(rows)))


def test_movement_links_rules_and_unconfirmed_are_left_out_of_the_figures():
    ctx = make_ctx(rows=ROWS)
    a = run(make_asset(ctx, subtype="rental"))
    ids = _ids(ROWS)
    rent = ids["RENT FROM TENANT2026-03-05"]
    run(apply("asset_link_transaction", ctx, "alice", {"asset": a.id, "transactions": [rent], "cost_kind": "rent"}))
    with pytest.raises(OpError):                                                       # rent is incoming
        run(apply("asset_link_transaction", ctx, "alice", {"asset": a.id, "transactions": [ids["CONDO FEES SPRING2026-03-10"]], "cost_kind": "rent"}))
    with pytest.raises(OpError):                                                       # not one of the caller's movements
        run(apply("asset_link_transaction", ctx, "alice", {"asset": a.id, "transactions": ["ffffffffffff"], "cost_kind": "other"}))
    pv, done = run(apply("asset_rule_set", ctx, "alice", {"asset": a.id, "contains": "rent from tenant", "cost_kind": "rent"}))
    assert "2 existing" in pv and "2 movement" in done
    s = run(ctx.get("assets"))
    links = run(s.links("alice", a.id, "transaction"))
    assert sorted((l.confirmed, l.origin) for l in links) == [(False, "rule"), (False, "rule"), (True, "manual")]
    _, again = run(apply("asset_rule_set", ctx, "alice", {"asset": a.id, "contains": "rent from tenant", "cost_kind": "rent"}))
    assert len(run(s.rules("alice", a.id))) == 1 and len(run(s.links("alice", a.id, "transaction"))) == 3          # idempotent
    run(apply("asset_confirm_links", ctx, "alice", {"asset": a.id}))
    assert all(l.confirmed for l in run(s.links("alice", a.id, "transaction")))


def test_a_movement_belongs_to_one_asset_and_removing_an_asset_keeps_the_movements():
    ctx = make_ctx(rows=ROWS)
    a, b = run(make_asset(ctx)), run(make_asset(ctx, name="Garage"))
    rent = _ids(ROWS)["RENT FROM TENANT2026-03-05"]
    run(apply("asset_link_transaction", ctx, "alice", {"asset": a.id, "transactions": [rent], "cost_kind": "rent"}))
    with pytest.raises(OpError):
        run(apply("asset_link_transaction", ctx, "alice", {"asset": b.id, "transactions": [rent], "cost_kind": "rent"}))
    run(apply("asset_delete", ctx, "alice", {"asset": a.id}))
    s = run(ctx.get("assets"))
    assert run(s.links("alice")) == [] and run(s.asset("alice", a.id)) is None


def test_a_joint_asset_takes_only_joint_account_movements_and_a_rule_never_reaches_a_personal_one():
    ctx = make_ctx(rows=ROWS, joint=["a2"])
    j = run(make_asset(ctx, name="Family flat", owners=[{"person": "alice", "share_percent": 50}, {"person": "bob", "share_percent": 50}]))
    assert j.scope == "joint:alice+bob"
    ids = _ids(ROWS)
    with pytest.raises(OpError, match="joint"):
        run(apply("asset_link_transaction", ctx, "alice", {"asset": j.id, "transactions": [ids["RENT FROM TENANT2026-03-05"]], "cost_kind": "rent"}))
    run(apply("asset_link_transaction", ctx, "alice", {"asset": j.id, "transactions": [ids["RENT FROM TENANT2026-05-05"]], "cost_kind": "rent"}))
    run(apply("asset_rule_set", ctx, "alice", {"asset": j.id, "contains": "rent from tenant", "cost_kind": "rent"}))
    s = run(ctx.get("assets"))
    got = {l.target_id for l in run(s.links("alice", j.id, "transaction"))}
    assert got == {ids["RENT FROM TENANT2026-05-05"]}                                 # the personal account's rent was never touched
    with pytest.raises(OpError):
        run(apply("asset_account_default", ctx, "alice", {"asset": j.id, "account": "a1", "cost_kind": "rent"}))
    # bob co-owns it: he sees it, and the movement link, but a stranger sees nothing
    assert run(s.asset("bob", j.id)) is not None and run(s.asset("carol", j.id)) is None
    assert run(s.links("carol")) == []


def test_account_default_proposes_unconfirmed_links_for_an_account():
    ctx = make_ctx(rows=ROWS)
    a = run(make_asset(ctx))
    _, done = run(apply("asset_account_default", ctx, "alice", {"asset": a.id, "account": "a2", "cost_kind": "rent"}))
    assert "1 movement" in done
    with pytest.raises(OpError):
        run(apply("asset_account_default", ctx, "alice", {"asset": a.id, "account": "zz", "cost_kind": "rent"}))
    s = run(ctx.get("assets"))
    assert [(l.origin, l.confirmed) for l in run(s.links("alice", a.id, "transaction"))] == [("account_default", False)]


def test_documents_projects_and_provider_settings():
    ctx = make_ctx()
    a = run(make_asset(ctx))
    run(apply("asset_link_document", ctx, "alice", {"asset": a.id, "document": "paperless:42", "role": "deed"}))
    run(apply("asset_link_document", ctx, "alice", {"asset": a.id, "document": "paperless:42", "role": "deed"}))
    run(apply("asset_link_project", ctx, "alice", {"asset": a.id, "project": "proj-1"}))
    run(apply("asset_estimate_setting", ctx, "alice", {"asset": a.id, "provider": "metals"}))
    s = run(ctx.get("assets"))
    assert [(l.kind, l.target_id) for l in run(s.links("alice", a.id))] == [("document", "paperless:42"), ("project", "proj-1")]
    st = run(s.val_settings("alice", a.id))
    assert st[0]["enabled"] is True and st[0]["auto_accept"] is False                    # auto-accept is an explicit choice, off by default
    with pytest.raises(OpError):
        run(apply("asset_link_document", ctx, "alice", {"asset": a.id, "document": "x y", "role": "deed"}))


def test_validation_is_strict():
    for name, args in (("asset_create", {"name": "x", "category": "boat", "currency": "EUR"}), ("asset_create", {"name": "x", "category": "other", "currency": "EURO"}),
                       ("asset_create", {"name": "", "category": "other", "currency": "EUR"}), ("asset_set_value", {"asset": "a", "amount": -5}),
                       ("asset_set_value", {"asset": "a", "amount": 5, "date": "13/13/2026"}), ("asset_create", {"name": "x", "category": "other", "currency": "EUR", "junk": 1}),
                       ("asset_link_transaction", {"asset": "a", "transactions": [], "cost_kind": "rent"}),
                       ("asset_rule_set", {"asset": "a", "contains": "ab", "cost_kind": "rent"})):
        with pytest.raises(OpError):
            run(apply(name, make_ctx(), "alice", args))


def test_every_agent_op_exists_and_the_screen_only_ops_are_not_proposed():
    from finance_agent.assets.ops_assets import AGENT_OPS
    assert set(AGENT_OPS) <= set(ASSET_OPS) and "asset_delete" not in AGENT_OPS and "asset_liability_terms" not in AGENT_OPS


def test_a_replayed_create_card_adds_nothing_and_a_card_body_has_no_figure_or_name():
    from finance_agent.assets.ops_assets import CARD_TEXT
    ctx = make_ctx()
    op = ASSET_OPS["asset_create"]
    a = op.validate({"name": "Grandma's pearls", "category": "jewellery", "currency": "EUR", "value": 900})
    p = run(op.prepare(ctx, "alice", a))
    assert p.rev.startswith("new:ast_")
    first = run(op.execute(ctx, "alice", {**a, "rev": p.rev}))
    again = run(op.execute(ctx, "alice", {**a, "rev": p.rev}))
    s = run(ctx.get("assets"))
    assert first == "Asset added." and "already" in again and len(run(s.assets("alice"))) == 1 and run(s.assets("alice"))[0].id == p.rev[4:]
    assert len(run(s.valuations("alice", p.rev[4:]))) == 1
    for text in CARD_TEXT.values():
        assert not any(ch.isdigit() for ch in text) and "pearls" not in text
