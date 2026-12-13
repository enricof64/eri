# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §917: the household view. Opt-in per person, totals only, joint accounts once. People and money are invented."""
import asyncio
import json
from datetime import date, timedelta

import pytest
from native_fixtures import CAROL, TODAY, seed, tx

from finance_agent import scopes
from finance_agent.native.model import HouseholdShare, StoredAccount, with_fingerprints
from finance_agent.native.store import MemoryStore
from finance_agent.view import contract as C

P = "/app/view/v1"
DAVE = {"X-Brain-User": "dave", "X-Brain-Connectors": ""}
ERIN = {"X-Brain-User": "erin", "X-Brain-Connectors": ""}
SCOPES = {"households": {"home": ["carol", "dave"], "solo": ["erin"]}}


def run(c):
    return asyncio.run(c)


async def world(store):
    await seed(store, "carol")                                     # bank 2000, savings 5000, fund 10500, loan -90000
    for a in (StoredAccount(id="dave-main", person="dave", name="Dave private current", kind="bank", titolari=("dave",),
                            balance=1500.0, balance_at=TODAY, manual=True),
              StoredAccount(id="dave-inv", person="dave", name="Dave private fund", kind="investment", titolari=("dave",),
                            balance=4000.0, balance_at=TODAY, manual=True),
              StoredAccount(id="joint-1", person="carol", name="Shared current", kind="bank", tipo="cointestato",
                            titolari=("carol", "dave"), balance=800.0, balance_at=TODAY, manual=True)):
        await store.save_account(a)
    await store.add_transactions("dave-main", "import:csv", with_fingerprints("dave-main", [
        tx("dave-main", date(2026, 10, 3), -61.0, "SECRET HOBBY SHOP"), tx("dave-main", date(2026, 10, 4), -9.9, "PRIVATE CLINIC")]))
    return store


@pytest.fixture
def hh(client, monkeypatch):
    from finance_agent import app as appmod
    store = run(world(MemoryStore()))
    monkeypatch.setenv("FINANCE_VIEW_ENABLED", "1")
    monkeypatch.setenv("FINANCE_NATIVE_ENABLED", "1")
    monkeypatch.setenv("FINANCE_SCOPES", json.dumps(SCOPES))
    appmod.app.state.native_store = store
    yield client, store
    appmod.app.state.native_store = None
    scopes.bind({})


def get(c, who=CAROL, status=200):
    r = c.get(P + "/household", headers=who)
    assert r.status_code == status, r.text[:300]
    if status == 200:
        C.Household.model_validate(r.json())
    return r.json()


def consent(c, who, include, status=200):
    r = c.put(P + "/household/consent", headers=who, json={"include": include})
    assert r.status_code == status, r.text[:300]
    return r.json()


def member(d, person):
    return next(m for m in d["members"] if m["person"] == person)


def total(d, view):
    return next(t["value"] for t in d["totals"] if t["view"] == view)


def test_it_is_off_without_the_native_store_and_for_people_outside_a_household(hh, client, monkeypatch):
    c, _ = hh
    get(c, ERIN, 404)                                              # erin's household has only herself: not a household
    get(c, {"X-Brain-User": "frank", "X-Brain-Connectors": ""}, 404)
    monkeypatch.delenv("FINANCE_NATIVE_ENABLED")
    get(c, CAROL, 404)


def test_status_says_whether_the_household_applies(hh):
    c, _ = hh
    assert c.get(P + "/status", headers=CAROL).json()["capabilities"]["household"] is True
    assert c.get(P + "/status", headers=ERIN).json()["capabilities"]["household"] is False


def test_nothing_is_shared_by_default_and_a_missing_figure_is_not_a_zero(hh):
    c, _ = hh
    d = get(c)
    assert d["my_sharing"] is False and [m["shared"] for m in d["members"]] == [False, False]
    assert all(m["total"] is None and m["net"] is None and m["as_of"] is None for m in d["members"])
    assert total(d, "net") == 0 and d["totals"][0]["basis"]["excludes"][:2] == ["carol", "dave"]


def test_opening_the_screen_does_not_publish_anything_for_somebody_who_did_not_agree(hh):
    c, store = hh
    get(c)
    c.get(P + "/overview", headers=CAROL)
    assert run(store.household_shares(["carol"])) == []


def test_one_person_sharing_shows_their_totals_and_keeps_the_joint_account_out_until_both_agree(hh):
    c, _ = hh
    d = consent(c, CAROL, True)
    me = member(d, "carol")
    assert d["my_sharing"] is True and me["is_me"] and me["total"] == 17500 and me["net"] == -72500 and me["financial"] == 10500
    assert member(d, "dave")["shared"] is False and member(d, "dave")["total"] is None
    j = d["joint"][0]
    assert (j["id"], j["value"], j["counted"], j["reason"]) == ("joint-1", 800, False, "not_all_holders_shared")
    assert total(d, "total") == 17500


def test_both_sharing_counts_the_joint_account_once(hh):
    c, _ = hh
    consent(c, CAROL, True)
    d = consent(c, DAVE, True)
    assert member(d, "dave")["total"] == 5500 and member(d, "dave")["financial"] == 4000
    assert [j["counted"] for j in d["joint"]] == [True] and len(d["joint"]) == 1
    assert total(d, "total") == 17500 + 5500 + 800 and total(d, "net") == 17500 + 5500 + 800 - 90000
    assert total(d, "financial") == 14500
    assert "Shared current" in d["totals"][0]["basis"]["includes"]


def test_the_other_adult_never_sees_personal_accounts_movements_categories_or_merchants(hh):
    c, _ = hh
    consent(c, DAVE, True)
    raw = json.dumps(get(c, CAROL)).upper()                        # what carol receives about dave
    for secret in ("SECRET HOBBY", "PRIVATE CLINIC", "DAVE PRIVATE", "-61", "DESCRIPTION", "COUNTERPARTY"):
        assert secret not in raw, secret
    assert set(member(get(c, CAROL), "dave")) == {"person", "is_me", "shared", "waiting", "total", "net", "financial",
                                                  "as_of", "stale_days"}


def test_turning_it_off_deletes_the_figures_and_takes_effect_on_the_next_request(hh):
    c, store = hh
    consent(c, CAROL, True)
    consent(c, DAVE, True)
    d = consent(c, DAVE, False)
    assert d["my_sharing"] is False
    seen = get(c, CAROL)
    assert member(seen, "dave")["shared"] is False and member(seen, "dave")["total"] is None
    assert seen["joint"][0]["counted"] is False and total(seen, "total") == 17500
    row = run(store.household_shares(["dave"]))[0]
    assert (row.include, row.assets, row.liabilities, row.joint, row.as_of) == (False, 0.0, 0.0, [], None)


def test_the_body_cannot_name_another_person_and_each_consent_moves_only_its_own_caller(hh):
    c, store = hh
    r = c.put(P + "/household/consent", headers=DAVE, json={"include": True, "person": "carol"})
    assert r.status_code == 422
    consent(c, DAVE, True)
    assert [s.person for s in run(store.household_shares(["carol", "dave"]))] == ["dave"]
    assert c.put(P + "/household/consent", headers=ERIN, json={"include": True}).status_code == 404     # not a member


def test_an_inactive_joint_account_is_left_out_without_an_error(hh):
    c, store = hh
    run(store.save_account(StoredAccount(id="joint-1", person="carol", name="Shared current", kind="bank",
                                         tipo="cointestato", titolari=("carol", "dave"), balance=800.0,
                                         balance_at=TODAY, manual=True, active=False)))
    d = consent(c, CAROL, True)
    assert d["joint"] == [] and member(d, "carol")["total"] == 17500


def test_old_figures_say_how_old_they_are(hh):
    c, store = hh
    consent(c, DAVE, True)
    old = run(store.household_shares(["dave"]))[0]
    old.as_of = TODAY - timedelta(days=12)
    run(store.household_publish(old))
    run(store.household_consent("carol", False))
    d = get(c, CAROL)                                              # carol has not agreed: nothing of hers is published
    assert member(d, "dave")["stale_days"] == 12 and any("12 days" in w for w in d["meta"]["warnings"])


def test_sharing_stays_an_opt_in_even_if_somebody_else_publishes_for_them(hh):
    c, store = hh
    run(store.household_publish(HouseholdShare(person="carol", include=True, as_of=TODAY, assets=999.0)))
    assert run(store.household_shares(["carol"])) == []            # no consent row: the publish is ignored
