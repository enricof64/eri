# SPDX-License-Identifier: MPL-2.0
"""SPEC 926: entities, register, equity stakes, returns, net-equity estimate, held items, shareholder loans, invitations, privacy, flag off.
Invented people, companies and amounts only; stores in memory."""
import json

import pytest
from native_fixtures import CAROL
from test_household import DAVE, ERIN, P, SCOPES, run, world

from finance_agent import scopes
from finance_agent.assets.store import MemoryAssets
from finance_agent.entities.store import MemoryEntities
from finance_agent.native.store import MemoryStore
from finance_agent.view import contract as C

SECRET = "ZORBLAX HOLDINGS LABEL"           # a planted external label: it must reach only members of the entity
LOAN = 777777.0                              # a planted loan amount


@pytest.fixture
def env(client, monkeypatch):
    from finance_agent import app as appmod
    store = run(world(MemoryStore()))
    monkeypatch.setenv("FINANCE_VIEW_ENABLED", "1")
    monkeypatch.setenv("FINANCE_NATIVE_ENABLED", "1")
    monkeypatch.setenv("FINANCE_NATIVE_USERS", "*")
    monkeypatch.setenv("FINANCE_ASSETS_ENABLED", "1")
    monkeypatch.setenv("FINANCE_ENTITIES_ENABLED", "1")
    monkeypatch.setenv("FINANCE_SCOPES", json.dumps(SCOPES))
    assets = MemoryAssets()
    appmod.app.state.native_store = store
    appmod.app.state.assets_store, appmod.app.state.assets_store_ready = assets, True
    appmod.app.state.entities_store, appmod.app.state.entities_store_ready = MemoryEntities(assets), True
    yield client
    appmod.app.state.native_store = None
    for k in ("assets_store", "assets_store_ready", "entities_store", "entities_store_ready"):
        if hasattr(appmod.app.state, k):
            delattr(appmod.app.state, k)
    scopes.bind({})


def op(c, name, args, who=CAROL, status=200, path="write"):
    r = c.post(f"{P}/assets/{path}", json={"operation": name, "args": args, "via": "screen"}, headers=who)
    assert r.status_code == status, (name, r.status_code, r.text[:300])
    return r.json()


def entity(c, who=CAROL, **kw):
    args = {"name": "Alpha Works", "kind": "company", "currency": "EUR", "equity": 500000, "equity_as_of": "2026-09-30",
            "register": [{"holder": "eri_member", "person": "carol", "percent": 20}, {"holder": "external", "label": SECRET, "percent": 30}], **kw}
    op(c, "entity_create", args, who)
    return next(e for e in c.get(P + "/entities", headers=who).json()["entities"] if e["name"] == args["name"])


def stake(c, ent, who=CAROL, **kw):
    args = {"name": "My Alpha stake", "currency": "EUR", "entity": ent["id"], "valuation_method": "stake_value", "cost_basis": 10000, "value": 100000, "value_date": "2026-10-01",
            "acquired_on": "2024-01-01", **kw}
    op(c, "stake_create", args, who)
    return next(a for a in c.get(P + "/assets", headers=who).json()["assets"] if a["name"] == args["name"])


def test_a1_entity_register_stake_and_the_total_counts_the_stake_once(env):
    c = env
    e = entity(c)
    before = {t["view"]: t["value"] for t in c.get(P + "/net-worth", headers=CAROL).json()["totals"]}
    d = C.Entities.model_validate(c.get(P + "/entities", headers=CAROL).json())
    assert [x.name for x in d.entities] == ["Alpha Works"] and d.entities[0].role == "owner"
    reg = C.EntityRegister.model_validate(c.get(f"{P}/entities/{e['id']}/register", headers=CAROL).json())
    assert [(r.kind, r.percent) for r in reg.holders] == [("external", 30.0), ("me", 20.0)] and reg.unlisted_percent == 50.0      # not scaled to 100
    assert [r.third_party for r in reg.holders] == [True, False]
    s = stake(c, e)
    assert s["category"] == "equity_stake" and s["value"] == 100000.0 and s["stake"]["stake_percent"] == 20.0 and s["stake"]["cost_basis"] == 10000.0
    assert s["stake"]["shareholders_summary"] == "2 holder(s) listed, 50% not listed"
    det = C.StakeDetail.model_validate(c.get(f"{P}/assets/{s['id']}/stake", headers=CAROL).json())
    assert det.value == 100000.0 and det.net_equity_estimate == 100000.0 and "never times the stake percentage" in det.basis.note
    a = c.get(P + "/assets", headers=CAROL).json()
    assert a["totals"] == [{"currency": "EUR", "value": 100000.0, "count": 1}]       # 100000 once, not x 20 percent, not twice
    nw = {t["view"]: t for t in c.get(P + "/net-worth", headers=CAROL).json()["totals"]}
    assert nw["total"]["value"] - before["total"] == 100000.0 and nw["net"]["value"] - before["net"] == 100000.0       # the stake once: its value, not x the stake percentage
    assert "My Alpha stake" in nw["total"]["basis"]["includes"]
    # a stake without a value counts 0 and is named in excludes
    s2 = stake(c, e, name="No value yet", value=None, value_date=None)
    assert s2["value"] is None
    ex = c.get(P + "/assets", headers=CAROL).json()["basis"]["excludes"]
    assert "No value yet" in ex


def test_the_stake_percent_follows_the_register_row_and_is_not_the_owner_share(env):
    c = env
    e = entity(c)
    s = stake(c, e)
    op(c, "shareholder_set", {"entity": e["id"], "holder": "eri_member", "percent": 25})                      # no person: the caller's own row
    got = c.get(f"{P}/assets/{s['id']}", headers=CAROL).json()["asset"]
    assert got["stake"]["stake_percent"] == 25.0 and got["my_share_percent"] == 100.0 and got["value"] == 100000.0     # owner share and stake percent are different things


def test_register_rules_under_100_allowed_over_refused_nothing_normalised(env):
    c = env
    e = entity(c)
    r = op(c, "shareholder_set", {"entity": e["id"], "holder": "external", "label": "second holder", "percent": 60}, status=422)
    assert "finance.entity_register_invalid" in r["detail"] and "60" not in r["detail"] and "second holder" not in r["detail"]
    op(c, "shareholder_set", {"entity": e["id"], "holder": "external", "label": "second holder", "percent": 50})            # exactly 100: allowed
    op(c, "shareholder_set", {"entity": e["id"], "holder": "eri_member", "person": "carol", "percent": 21}, status=422)          # 21+30+50 = 101
    reg = c.get(f"{P}/entities/{e['id']}/register", headers=CAROL).json()
    assert sorted(x["percent"] for x in reg["register"]) == [20.0, 30.0, 50.0] and reg["unlisted_percent"] == 0.0
    op(c, "entity_create", {"name": "Bad one", "currency": "EUR", "register": [{"holder": "external", "percent": 70}, {"holder": "external", "percent": 40}]}, status=422)
    op(c, "shareholder_set", {"entity": e["id"], "holder": "external", "percent": -1}, status=422)


def test_a_non_member_gets_the_same_404_as_a_missing_entity_and_learns_nothing(env):
    c = env
    e = entity(c)
    s = stake(c, e)
    op(c, "shareholder_loan_set", {"asset": s["id"], "principal_initial": LOAN, "principal_residual": LOAN, "residual_as_of": "2026-09-01", "rate_annual": 3}, CAROL)
    for who in (DAVE, ERIN):
        for path in (f"/entities/{e['id']}", f"/entities/{e['id']}/register", f"/entities/{e['id']}/accounts", "/entities/ent_missing", "/entities/ent_missing/register",
                     f"/assets/{s['id']}/stake", f"/assets/{s['id']}/shareholder-loans"):
            r = c.get(P + path, headers=who)
            assert r.status_code == 404, (path, r.status_code)
            assert SECRET not in r.text and "Alpha" not in r.text and str(int(LOAN)) not in r.text
        assert c.get(P + "/entities", headers=who).json()["entities"] == []
        assert "Alpha" not in json.dumps(c.get(P + "/assets", headers=who).json())
    for name, args in (("shareholder_set", {"entity": e["id"], "holder": "eri_member", "person": "dave", "percent": 1}), ("entity_update", {"entity": e["id"], "name": "x"}),
                       ("entity_invite", {"entity": e["id"], "person": "erin"}), ("stake_set_value", {"asset": s["id"], "amount": 1})):
        r = op(c, name, args, DAVE, status=404)
        assert SECRET not in json.dumps(r) and "Alpha" not in json.dumps(r)


def test_privacy_nothing_planted_reaches_cards_errors_or_logs(env, caplog):
    import logging
    c = env
    caplog.set_level(logging.DEBUG)
    e = entity(c)
    s = stake(c, e)
    from finance_agent.assets.ops_assets import CARD_TEXT
    from finance_agent.entities import ops as EO
    texts = list(EO.CARD_TEXT.values()) + list(CARD_TEXT.values())
    assert not [t for t in texts if any(ch.isdigit() for ch in t) or "%" in t]       # a card sentence carries no figure
    p = op(c, "shareholder_loan_set", {"asset": s["id"], "principal_initial": LOAN, "principal_residual": LOAN, "residual_as_of": "2026-09-01"}, path="prepare")
    assert str(int(LOAN)) not in p["card"] and SECRET not in p["card"] and "Alpha" not in p["card"]
    p = op(c, "shareholder_set", {"entity": e["id"], "holder": "external", "label": SECRET + " TWO", "percent": 5}, path="prepare")
    assert "ZORBLAX" not in p["card"] and "ZORBLAX" not in p["preview"]
    err = op(c, "shareholder_set", {"entity": e["id"], "holder": "external", "label": SECRET, "percent": 99}, status=422)
    assert "ZORBLAX" not in json.dumps(err) and "99" not in json.dumps(err)
    assert "ZORBLAX" not in caplog.text and str(int(LOAN)) not in caplog.text


def test_invitation_acceptance_and_each_member_edits_only_their_own_row(env):
    c = env
    e = entity(c, register=[{"holder": "eri_member", "person": "carol", "percent": 20}, {"holder": "external", "label": SECRET, "percent": 30}])
    op(c, "entity_invite", {"entity": e["id"], "person": "dave"})
    inv = c.get(P + "/entities", headers=DAVE).json()["entities"]
    assert len(inv) == 1 and inv[0]["accepted"] is False and inv[0]["register"] == [] and inv[0]["equity"] is None                         # a name and nothing else
    assert c.get(f"{P}/entities/{e['id']}/register", headers=DAVE).status_code == 404                                                       # not a member yet
    op(c, "shareholder_set", {"entity": e["id"], "holder": "eri_member", "person": "dave", "percent": 10}, DAVE, status=404)
    op(c, "entity_accept", {"entity": e["id"]}, DAVE)
    op(c, "entity_accept", {"entity": e["id"]}, DAVE)                                                                                       # idempotent
    reg = c.get(f"{P}/entities/{e['id']}/register", headers=DAVE).json()["register"]
    assert {(r["kind"], r["percent"]) for r in reg} == {("eri_member", 20.0), ("external", 30.0)}                                           # members see the whole register
    op(c, "shareholder_set", {"entity": e["id"], "holder": "eri_member", "person": "dave", "percent": 10}, DAVE)
    op(c, "shareholder_set", {"entity": e["id"], "holder": "eri_member", "person": "carol", "percent": 5}, DAVE, status=403)              # not somebody else's row
    op(c, "shareholder_set", {"entity": e["id"], "holder": "external", "label": "x", "percent": 1}, DAVE, status=403)                       # the owner edits the external ones
    op(c, "shareholder_set", {"entity": e["id"], "holder": "external", "label": SECRET, "percent": 31}, CAROL)
    op(c, "entity_update", {"entity": e["id"], "name": "Renamed"}, DAVE, status=403)
    op(c, "entity_invite", {"entity": e["id"], "person": "erin"}, DAVE, status=403)
    # a member who leaves takes their row away; the last owner cannot leave
    op(c, "entity_leave", {"entity": e["id"]}, DAVE)
    assert c.get(f"{P}/entities/{e['id']}/register", headers=DAVE).status_code == 404
    assert all(r["kind"] != "eri_member" or r["percent"] != 10.0 for r in c.get(f"{P}/entities/{e['id']}/register", headers=CAROL).json()["register"])
    op(c, "entity_leave", {"entity": e["id"]}, CAROL, status=403)


def test_two_members_each_hold_their_own_stake_and_the_household_counts_only_who_agreed(env):
    c = env
    e = entity(c)
    op(c, "entity_invite", {"entity": e["id"], "person": "dave"})
    op(c, "entity_accept", {"entity": e["id"]}, DAVE)
    op(c, "shareholder_set", {"entity": e["id"], "holder": "eri_member", "person": "dave", "percent": 10}, DAVE)
    sc = stake(c, e, name="Carol stake", value=100000)
    sd = stake(c, e, DAVE, name="Dave stake", value=50000)
    assert sc["stake"]["stake_percent"] == 20.0 and sd["stake"]["stake_percent"] == 10.0
    assert c.get(f"{P}/assets/{sc['id']}", headers=DAVE).status_code == 404                  # a stake is its owner's, even inside a shared entity
    h = lambda who: {t["view"]: t["value"] for t in c.get(P + "/household", headers=who).json()["totals"]}          # noqa: E731
    base_total = h(CAROL)["total"] if c.put(P + "/household/consent", headers=CAROL, json={"include": True}).status_code == 200 else None
    c.get(P + "/net-worth", headers=CAROL)
    assert c.put(P + "/household/consent", headers=DAVE, json={"include": False}).status_code == 200
    c.get(P + "/net-worth", headers=CAROL)
    only_carol = h(CAROL)["total"]
    assert only_carol >= 100000.0 and only_carol < 100000.0 + 60000                          # Carol's stake in, Dave's (50000) not: he did not agree
    assert c.put(P + "/household/consent", headers=DAVE, json={"include": True}).status_code == 200
    c.get(P + "/net-worth", headers=DAVE)
    both = h(CAROL)["total"]
    assert both - only_carol >= 50000.0                                                       # now Dave's too, once; the entity's content is never summed
    assert base_total is not None


def _rent_ids(c, n=3):
    rows = c.get(f"{P}/accounts/acc-main/bank", headers=CAROL).json()
    return [t["id"] for g in rows["days"] for t in g["items"] if "RENT AGENCY" in t["description"]][:n], \
           [t["id"] for g in rows["days"] for t in g["items"] if "SALARY" in t["description"]][:n]


def test_a2_dividends_contributions_cost_basis_and_returns(env):
    c = env
    e = entity(c)
    s = stake(c, e, valuation_method="stake_value", cost_basis=10000, value=14000, value_date="2026-10-01", acquired_on="2024-01-01")
    out, inn = _rent_ids(c)
    op(c, "stake_link_transaction", {"asset": s["id"], "transactions": inn[:2], "cost_kind": "dividend"})          # the invented salary lines stand for dividends
    op(c, "stake_link_transaction", {"asset": s["id"], "transactions": out[:1], "cost_kind": "capital_contribution"})
    op(c, "stake_link_transaction", {"asset": s["id"], "transactions": out[1:2], "cost_kind": "dividend"}, status=422)    # a dividend is money in
    op(c, "stake_link_transaction", {"asset": s["id"], "transactions": inn[2:3], "cost_kind": "capital_contribution"}, status=422)
    op(c, "stake_link_transaction", {"asset": s["id"], "transactions": inn[:2], "cost_kind": "dividend"})              # idempotent
    p = C.AssetProfitability.model_validate(c.get(f"{P}/assets/{s['id']}/profitability", params={"from": "2026-01-01", "to": "2026-12-31"}, headers=CAROL).json())
    assert p.distributions_received == 6000.0 and p.rent_received is None and p.noi is None and p.cash_on_cash is None            # the rental fields stay null
    assert p.yield_on_cost == pytest.approx(6000 / 10950 * 100, abs=0.01) and p.yield_on_value == pytest.approx(6000 / 14000 * 100, abs=0.01)
    assert p.total_gain == pytest.approx(14000 + 6000 - 10950, abs=0.01) and p.multiple == pytest.approx((14000 + 6000) / 10950, abs=0.001)
    assert p.money_weighted_return is not None and p.n_confirmed == 3
    st = c.get(f"{P}/assets/{s['id']}", headers=CAROL).json()["asset"]["stake"]
    assert st["cost_basis"] == 10950.0                                                                                      # 10000 + 950 contributed
    # a movement belongs to one asset only, and the rental kinds are refused for a stake
    op(c, "stake_link_transaction", {"asset": s["id"], "transactions": inn[:1], "cost_kind": "rent"}, status=422)
    op(c, "asset_link_transaction", {"asset": s["id"], "transactions": out[:1], "cost_kind": "maintenance"}, status=422)
    op(c, "stake_link_transaction", {"asset": s["id"], "transactions": inn[:2] + out[:1], "remove": True})
    st = c.get(f"{P}/assets/{s['id']}/profitability", params={"from": "2026-01-01", "to": "2026-12-31"}, headers=CAROL).json()
    assert st["distributions_received"] is None and st["meta"]["warnings"]                                                   # null with a warning, never zero


def test_a3_net_equity_is_a_pending_estimate_floored_at_zero_never_a_silent_value(env):
    c = env
    e = entity(c, equity=500000)
    s = stake(c, e, valuation_method="net_equity", value=None, value_date=None)
    assert s["value"] is None
    op(c, "stake_net_equity_estimate", {"asset": s["id"]})
    op(c, "stake_net_equity_estimate", {"asset": s["id"]})                                                                  # idempotent
    a = c.get(f"{P}/assets/{s['id']}", headers=CAROL).json()["asset"]
    assert a["value"] is None and a["pending_estimate"]["amount"] == 100000.0 and a["pending_estimate"]["source"] == "net_equity"        # waits for approval
    op(c, "asset_accept_estimate", {"asset": s["id"], "valuation_id": a["pending_estimate"]["id"]})
    assert c.get(f"{P}/assets/{s['id']}", headers=CAROL).json()["asset"]["value"] == 100000.0
    op(c, "entity_update", {"entity": e["id"], "equity": -90000, "equity_as_of": "2026-12-01"})                              # a deficit
    op(c, "stake_net_equity_estimate", {"asset": s["id"]})
    pend = c.get(f"{P}/assets/{s['id']}", headers=CAROL).json()["asset"]["pending_estimate"]
    assert pend["amount"] == 0.0                                                                                            # floored at 0
    e2 = entity(c, name="No equity", equity=None, register=[])
    s2 = stake(c, e2, name="Stake without equity", stake_percent=10, value=None, value_date=None)
    op(c, "stake_net_equity_estimate", {"asset": s2["id"]}, status=422)


def test_a3_what_an_entity_holds_is_counted_through_the_stake_never_added(env):
    c = env
    e = entity(c)
    s = stake(c, e, value=100000)
    op(c, "asset_create", {"name": "Company van", "category": "vehicle", "currency": "EUR", "value": 30000, "value_date": "2026-10-01"})
    van = next(a for a in c.get(P + "/assets", headers=CAROL).json()["assets"] if a["name"] == "Company van")
    before = {t["view"]: t["value"] for t in c.get(P + "/net-worth", headers=CAROL).json()["totals"]}
    assert c.get(P + "/assets", headers=CAROL).json()["totals"][0]["value"] == 130000.0
    op(c, "entity_hold", {"entity": e["id"], "asset": van["id"]})
    op(c, "entity_hold", {"entity": e["id"], "account": "acc-sav"})
    op(c, "entity_hold", {"entity": e["id"], "asset": s["id"]}, status=422)                                               # a stake is never held by an entity
    a = c.get(P + "/assets", headers=CAROL).json()
    assert a["totals"][0]["value"] == 100000.0 and "Company van (held by an entity: counted through the stake)" in a["basis"]["excludes"]
    after = c.get(P + "/net-worth", headers=CAROL).json()["totals"]
    tot = {t["view"]: t for t in after}
    assert tot["total"]["value"] == before["total"] - 30000.0 - 5000.0                                                      # the van and the savings account left the personal total
    assert any("held by an entity" in x for x in tot["total"]["basis"]["excludes"])
    look = C.EntityAccounts.model_validate(c.get(f"{P}/entities/{e['id']}/accounts", headers=CAROL).json()).look_through
    assert {i.name for i in look.items} == {"Company van", "Rainy day"} and sorted(t.value for t in look.totals) == [35000.0]
    det = C.EntityDetail.model_validate(c.get(f"{P}/entities/{e['id']}", headers=CAROL).json())
    assert det.look_through is not None and det.entity.name == "Alpha Works"
    op(c, "entity_hold", {"entity": e["id"], "asset": van["id"], "remove": True})
    assert c.get(P + "/assets", headers=CAROL).json()["totals"][0]["value"] == 130000.0


def test_a4_shareholder_loans_are_a_receivable_listed_apart_not_in_any_total(env):
    c = env
    e = entity(c)
    s = stake(c, e)
    op(c, "shareholder_loan_set", {"asset": s["id"], "principal_initial": 20000, "principal_residual": 15000, "residual_as_of": "2026-09-01", "rate_annual": 3.5, "subordinated": True})
    op(c, "shareholder_loan_set", {"asset": s["id"], "principal_initial": 5000, "principal_residual": 5000, "residual_as_of": "2026-01-01"})
    d = C.ShareholderLoans.model_validate(c.get(f"{P}/assets/{s['id']}/shareholder-loans", headers=CAROL).json())
    assert d.total_residual == 20000.0 and len(d.loans) == 2 and any(l.subordinated for l in d.loans) and any(l.stale for l in d.loans)
    assert "not discounted" in d.basis.note and "credit risk" in d.basis.note
    assert c.get(P + "/assets", headers=CAROL).json()["totals"] == [{"currency": "EUR", "value": 100000.0, "count": 1}]       # the loan is in no total
    lid = next(l.id for l in d.loans if l.subordinated)
    op(c, "shareholder_loan_set", {"asset": s["id"], "loan": lid, "remove": True})
    assert len(c.get(f"{P}/assets/{s['id']}/shareholder-loans", headers=CAROL).json()["loans"]) == 1
    op(c, "shareholder_loan_set", {"asset": "ast_missing", "principal_initial": 1, "principal_residual": 1, "residual_as_of": "2026-01-01"}, status=404)
    car = op(c, "asset_create", {"name": "A car", "category": "vehicle", "currency": "EUR"})
    plain = next(a for a in c.get(P + "/assets", headers=CAROL).json()["assets"] if a["name"] == "A car")
    op(c, "shareholder_loan_set", {"asset": plain["id"], "principal_initial": 1, "principal_residual": 1, "residual_as_of": "2026-01-01"}, status=422)     # only a stake has them
    assert car["ok"]


def test_historical_cost_values_the_stake_at_its_adjusted_basis(env):
    c = env
    e = entity(c)
    s = stake(c, e, valuation_method="historical_cost", value=None, value_date=None, cost_basis=8000, acquired_on="2025-01-01")
    assert s["value"] == 8000.0 and s["value_source"] == "historical_cost"
    nw = {t["view"]: t for t in c.get(P + "/net-worth", headers=CAROL).json()["totals"]}
    assert any(x.startswith("My Alpha stake") for x in nw["total"]["basis"]["includes"])


def test_stake_set_value_changes_value_method_and_basis_idempotently(env):
    c = env
    e = entity(c)
    s = stake(c, e, value=100000)
    op(c, "stake_set_value", {"asset": s["id"], "amount": 120000, "date": "2026-11-01"})
    assert op(c, "stake_set_value", {"asset": s["id"], "amount": 120000, "date": "2026-11-01"})["message"] == "Nothing to change."
    op(c, "stake_set_value", {"asset": s["id"], "cost_basis": 9000, "valuation_method": "net_equity"})
    a = c.get(f"{P}/assets/{s['id']}", headers=CAROL).json()["asset"]
    assert a["value"] == 120000.0 and a["stake"]["cost_basis"] == 9000.0 and a["stake"]["valuation_method"] == "net_equity"
    op(c, "stake_set_value", {"asset": s["id"], "stake_percent": 5}, status=422)                                           # a linked stake reads its register row
    op(c, "stake_set_value", {"asset": s["id"]}, status=422)
    plain = op(c, "asset_create", {"name": "Vase", "category": "art", "currency": "EUR"})
    vase = next(a for a in c.get(P + "/assets", headers=CAROL).json()["assets"] if a["name"] == "Vase")
    op(c, "stake_set_value", {"asset": vase["id"], "amount": 5}, status=422)
    assert plain["ok"]


def test_a_stake_cannot_be_made_or_changed_with_the_plain_asset_ops(env):
    c = env
    op(c, "asset_create", {"name": "Sneaky", "category": "equity_stake", "currency": "EUR"}, status=422)
    e = entity(c)
    s = stake(c, e)
    op(c, "asset_update", {"asset": s["id"], "category": "vehicle"}, status=422)


def test_the_agent_read_and_the_prepare_card(env):
    c = env
    e = entity(c)
    s = stake(c, e)
    t = c.get("/native/entities", headers=CAROL).text
    assert "Alpha Works" in t and "not listed" in t
    t = c.get("/native/entities", params={"view": "entity", "item": "alpha"}, headers=CAROL).text
    assert "(third party)" in t
    t = c.get("/native/entities", params={"view": "stake"}, headers=CAROL).text
    assert "My Alpha stake" in t and "cost basis" in t
    assert "Alpha" not in c.get("/native/entities", headers=DAVE).text
    p = op(c, "stake_set_value", {"asset": s["id"], "amount": 5}, path="prepare")
    assert p["card"] == "Change the value or the details of one of your stakes." and p["rev"]
    r = c.post(f"{P}/assets/write", json={"operation": "stake_set_value", "args": {**p["args"], "rev": "stale"}, "via": "card"}, headers=CAROL)
    assert r.status_code == 409


def test_flag_off_the_assets_answer_what_they_did_and_every_entity_route_is_404(client, monkeypatch):
    from finance_agent import app as appmod
    monkeypatch.setenv("FINANCE_VIEW_ENABLED", "1")
    monkeypatch.setenv("FINANCE_NATIVE_ENABLED", "1")
    monkeypatch.setenv("FINANCE_NATIVE_USERS", "*")
    monkeypatch.setenv("FINANCE_ASSETS_ENABLED", "1")
    monkeypatch.delenv("FINANCE_ENTITIES_ENABLED", raising=False)
    appmod.app.state.native_store = run(world(MemoryStore()))
    appmod.app.state.assets_store, appmod.app.state.assets_store_ready = MemoryAssets(), True
    try:
        for path in ("/entities", "/entities/x", "/entities/x/register", "/entities/x/accounts", "/assets/x/stake", "/assets/x/shareholder-loans"):
            r = client.get(P + path, headers=CAROL)
            assert r.status_code == 404, path
        assert client.get("/native/entities", headers=CAROL).status_code == 404
        r = client.post(P + "/assets/write", json={"operation": "entity_create", "args": {"name": "a", "currency": "EUR"}}, headers=CAROL)
        assert r.status_code == 422                                                                                       # an unknown operation, like any other
        r = client.post(P + "/assets/write", json={"operation": "asset_create", "args": {"name": "a", "category": "equity_stake", "currency": "EUR"}}, headers=CAROL)
        assert r.status_code == 422 and "equity_stake" not in r.text.replace("category:", "")      # the message lists the nine categories only
        caps = client.get(P + "/status", headers=CAROL).json()["capabilities"]
        assert not {"entities", "equity_stakes", "shareholder_loans"} & set(caps)
        body = client.get(P + "/assets", headers=CAROL).json()
        assert not {"entities", "equity_stakes", "shareholder_loans"} & set(body["meta"]["capabilities"])
        assert all(a["stake"] is None for a in body["assets"])
    finally:
        appmod.app.state.native_store = None
        del appmod.app.state.assets_store
        del appmod.app.state.assets_store_ready
        scopes.bind({})


def test_the_visible_read_joins_the_tool_list_only_with_both_flags_and_a_store(client, monkeypatch):
    from finance_agent.app import app
    monkeypatch.setenv("FINANCE_VIEW_ENABLED", "1")

    def names():
        app.openapi_schema = None
        try:
            return {op_["operationId"] for item in app.openapi()["paths"].values() for op_ in item.values()}
        finally:
            app.openapi_schema = None
    monkeypatch.setenv("FINANCE_ASSETS_ENABLED", "1")
    monkeypatch.setenv("FINANCE_NATIVE_PG_DSN", "postgresql://ignored")
    base = names()
    monkeypatch.setenv("FINANCE_ENTITIES_ENABLED", "1")
    assert names() - base == {"native_entities"}
    monkeypatch.delenv("FINANCE_ASSETS_ENABLED")
    assert "native_entities" not in names()                      # the entities need the assets


def test_holders_added_from_a_screen_never_overwrite_each_other(env):
    c = env
    e = entity(c, register=[])
    op(c, "shareholder_set", {"entity": e["id"], "holder": "external", "percent": 10})                       # no label, no id: a new holder each time
    op(c, "shareholder_set", {"entity": e["id"], "holder": "external", "percent": 20})
    op(c, "shareholder_set", {"entity": e["id"], "holder": "external", "label": "same", "percent": 5})
    op(c, "shareholder_set", {"entity": e["id"], "holder": "external", "label": "same", "percent": 6})
    op(c, "shareholder_set", {"entity": e["id"], "holder": "treasury", "percent": 7})                        # a treasury row after unlabeled external ones
    reg = c.get(f"{P}/entities/{e['id']}/register", headers=CAROL).json()
    assert sorted(r["percent"] for r in reg["register"]) == [5.0, 6.0, 7.0, 10.0, 20.0] and reg["unlisted_percent"] == 52.0
    # a card freezes the id: the same approved card twice adds ONE row
    p = op(c, "shareholder_set", {"entity": e["id"], "holder": "external", "percent": 1}, path="prepare")
    for _ in range(2):
        op(c, "shareholder_set", {**p["args"], "rev": p["rev"]})
    assert len(c.get(f"{P}/entities/{e['id']}/register", headers=CAROL).json()["register"]) == 6


def test_an_account_an_entity_holds_leaves_the_allocation_too(env):
    c = env
    e = entity(c)
    tot = lambda: sum(s["value"] for s in c.get(P + "/allocation?dimension=asset", headers=CAROL).json()["slices"])         # noqa: E731
    before = tot()
    op(c, "entity_hold", {"entity": e["id"], "account": "acc-sav"})
    assert before - tot() == 5000.0
    op(c, "entity_hold", {"entity": e["id"], "account": "acc-sav", "remove": True})
    assert tot() == before


def test_the_plain_asset_writes_do_not_need_the_entities_store(env, monkeypatch):
    from finance_agent import app as appmod
    appmod.app.state.entities_store, appmod.app.state.entities_store_ready = None, False
    monkeypatch.delenv("FINANCE_NATIVE_PG_DSN", raising=False)
    monkeypatch.delenv("FINANCE_NATIVE_PG_DSN_FILE", raising=False)
    op(c := env, "asset_create", {"name": "Plain car", "category": "vehicle", "currency": "EUR"})            # an unavailable entities store does not stop it
    op(c, "entity_create", {"name": "x", "currency": "EUR"}, status=503)


def test_an_approved_loan_card_replayed_adds_nothing(env):
    c = env
    s = stake(c, entity(c))
    args = {"asset": s["id"], "principal_initial": 1000, "principal_residual": 800, "residual_as_of": "2026-09-01"}
    p = op(c, "shareholder_loan_set", args, path="prepare")
    for _ in range(2):
        op(c, "shareholder_loan_set", {**p["args"], "rev": p["rev"]})
    assert len(c.get(f"{P}/assets/{s['id']}/shareholder-loans", headers=CAROL).json()["loans"]) == 1
