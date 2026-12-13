# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §920: shared expenses, split rules and settle-up. People and money are invented."""
import asyncio
import json
from datetime import date

import pytest
from native_fixtures import CAROL, TODAY

from finance_agent.native.store import MemoryStore
from finance_agent.view import contract as C
from finance_agent.view import split as S
from test_household import DAVE, ERIN, run          # `hh`, the fixture of §917 (carol and dave), comes from conftest.py

P = "/app/view/v1/household"

M = ("carol", "dave")


def get(c, who=CAROL):
    r = c.get(P + "/split", headers=who)
    assert r.status_code == 200, r.text[:300]
    C.HouseholdSplit.model_validate(r.json())
    return r.json()


def add(c, who, amount, bucket="groceries", day="2026-10-05", note="", ref="", status=200):
    r = c.post(P + "/common", headers=who, json={"day": day, "amount": amount, "bucket": bucket, "note": note, "ref": ref})
    assert r.status_code == status, r.text[:300]
    return r.json()


def propose(c, who, kind, cadence="monthly", shares=None, buckets=None, status=200):
    r = c.put(P + "/split/settings", headers=who, json={"kind": kind, "cadence": cadence, "shares": shares or {}, "buckets": buckets})
    assert r.status_code == status, r.text[:300]
    return r.json()


def net(d):
    return {m["person"]: m["net"] for m in d["balance"]["members"]}


# ── the arithmetic, without a server ────────────────────────────────────────

def test_cents_are_split_exactly_and_always_the_same_way():
    w = {"a": 1 / 3, "b": 1 / 3, "c": 1 / 3}
    out = S.split_cents(100, w)
    assert sum(out.values()) == 100 and sorted(out.values()) == [33, 33, 34] and out == S.split_cents(100, w)
    assert S.split_cents(1, {"a": 0.5, "b": 0.5}) == {"a": 1, "b": 0} and S.split_cents(0, w) == {"a": 0, "b": 0, "c": 0}


def test_transfers_bring_everybody_to_zero_with_few_payments():
    assert S.transfers({"a": 3000, "b": -3000}) == [("b", "a", 3000)]
    t = S.transfers({"a": 5000, "b": -2000, "c": -3000})
    assert sorted(t) == [("b", "a", 2000), ("c", "a", 3000)]
    assert S.transfers({"a": 0, "b": 0}) == []


def test_periods():
    assert S.period_of("monthly", date(2026, 2, 10)) == (date(2026, 2, 1), date(2026, 2, 28))
    assert S.period_of("weekly", date(2026, 10, 14)) == (date(2026, 10, 12), date(2026, 10, 18))
    assert S.period_of("quarterly", date(2026, 11, 3)) == (date(2026, 10, 1), date(2026, 12, 31))
    assert S.period_of("quarterly", date(2026, 3, 31)) == (date(2026, 1, 1), date(2026, 3, 31))


def test_an_amount_that_is_not_a_number_is_refused():
    st = S.new_state()
    for bad in (float("inf"), float("nan"), "abc", None, 0, -5, 1e12):
        with pytest.raises(S.SplitError):
            S.add_expense(st, "carol", date(2026, 10, 1), bad, "groceries", "", "", TODAY)


# ── through the service ─────────────────────────────────────────────────────

def test_the_default_is_an_equal_split_with_a_monthly_cadence_and_nothing_shared(hh):
    c, _ = hh
    d = get(c)
    assert (d["rule"]["kind"], d["rule"]["cadence"], d["rule"]["is_default"], d["rule"]["agreed"]) == ("equal", "monthly", True, True)
    assert d["expenses"] == [] and d["balance"]["transfers"] == [] and d["balance"]["computed"] is True
    assert [w["percent"] for w in d["weights"]] == [50.0, 50.0]


def test_equal_split_one_net_transfer_and_the_settle_up(hh):
    c, _ = hh
    add(c, CAROL, 100.0, "groceries", note="weekly shop")
    d = add(c, DAVE, 40.0, "utilities", day="2026-10-06")
    assert net(d) == {"carol": 30.0, "dave": -30.0}
    assert d["balance"]["transfers"] == [{"from_person": "dave", "to_person": "carol", "amount": 30.0}]
    assert [e["mine"] for e in d["expenses"]] == [False, True]      # as dave sees it and d["expenses"][0]["note"] == "weekly shop"
    assert d["balance"]["due"] is False                                   # both are in the current month (today 2026-10-12)
    done = c.post(P + "/split/settle", headers=DAVE, json={"balance_id": d["balance"]["id"]})
    assert done.status_code == 200, done.text
    j = done.json()
    assert j["expenses"] == [] and j["balance"]["transfers"] == [] and len(j["settlements"]) == 1
    s = j["settlements"][0]
    assert s["created_by"] == "dave" and s["count"] == 2 and s["transfers"][0]["amount"] == 30.0 and s["can_reopen"]
    assert c.post(P + "/split/settle", headers=DAVE, json={"balance_id": d["balance"]["id"]}).status_code == 422     # nothing left


def test_a_settle_up_names_what_it_settles(hh):
    c, _ = hh
    d = add(c, CAROL, 10.0)
    add(c, DAVE, 5.0)                                                   # the balance moved after carol read it
    r = c.post(P + "/split/settle", headers=CAROL, json={"balance_id": d["balance"]["id"]})
    assert r.status_code == 422 and "changed" in r.json()["detail"]


def test_odd_cents_never_get_lost(hh):
    c, _ = hh
    d = add(c, CAROL, 0.01)
    assert sorted(m["owed"] for m in d["balance"]["members"]) == [0.0, 0.01] and sum(m["net"] for m in d["balance"]["members"]) == 0


def test_income_proportional_needs_both_incomes_and_shows_weights_not_incomes(hh):
    c, _ = hh
    propose(c, CAROL, "income-proportional")
    assert c.post(P + "/split/settings/agree", headers=DAVE, json={"rev": 1}).status_code == 200
    d = add(c, CAROL, 100.0)
    assert d["balance"]["computed"] is False and d["balance"]["reason"] == "income_missing"
    assert all(m["owed"] is None and m["net"] is None for m in d["balance"]["members"]) and d["weights"] is None
    c.put(P + "/split/income", headers=CAROL, json={"monthly": 3000})
    d = c.put(P + "/split/income", headers=DAVE, json={"monthly": 1000}).json()
    assert d["balance"]["computed"] is True and [w["percent"] for w in d["weights"]] == [75.0, 25.0]
    assert net(d) == {"carol": 25.0, "dave": -25.0}
    assert {m["person"]: m["income_declared"] for m in d["balance"]["members"]} == {"carol": True, "dave": True}
    raw = json.dumps(get(c, CAROL))
    assert '"income":' not in raw and '"monthly":' not in raw and "3000" not in raw and "1000.0" not in raw      # whether, never how much
    assert c.put(P + "/split/income", headers=DAVE, json={"monthly": None}).json()["balance"]["computed"] is False
    assert c.put(P + "/split/income", headers=DAVE, json={"monthly": -5}).status_code == 422


def test_by_category_each_bucket_has_its_own_share_and_unlisted_ones_are_equal(hh):
    c, _ = hh
    propose(c, CAROL, "by-category", shares={"home": {"carol": 70, "dave": 30}})
    c.post(P + "/split/settings/agree", headers=DAVE, json={"rev": 1})
    add(c, CAROL, 100.0, "home")
    d = add(c, CAROL, 100.0, "groceries")
    assert net(d) == {"carol": 80.0, "dave": -80.0}                      # carol paid 200 and bears 70 + 50; dave bears 30 + 50
    assert propose(c, CAROL, "by-category", shares={"home": {"carol": 60, "dave": 30}}, status=422)
    assert propose(c, CAROL, "by-category", shares={"nope": {"carol": 50, "dave": 50}}, status=422)
    assert propose(c, CAROL, "equal", shares={"home": {"carol": 50, "dave": 50}}, status=422)
    assert propose(c, CAROL, "by-category", shares={"home": {"carol": 50, "dave": 50, "erin": 0}}, status=422)


def test_a_rule_proposed_by_one_adult_is_not_in_force_until_the_other_agrees(hh):
    c, _ = hh
    d = propose(c, CAROL, "income-proportional", "weekly")
    assert d["rule"]["agreed"] is False and d["rule"]["waiting_for"] == ["dave"] and d["rule"]["proposed_by"] == "carol"
    assert any("Waiting for dave" in w for w in d["meta"]["warnings"])
    c.put(P + "/split/income", headers=CAROL, json={"monthly": 1})
    c.put(P + "/split/income", headers=DAVE, json={"monthly": 1})
    d = add(c, CAROL, 10.0)
    refused = c.post(P + "/split/settle", headers=CAROL, json={"balance_id": d["balance"]["id"]})
    assert refused.status_code == 422 and "not agreed" in refused.json()["detail"]
    assert c.post(P + "/split/settings/agree", headers=DAVE, json={"rev": 7}).status_code == 422          # not the revision shown
    d = c.post(P + "/split/settings/agree", headers=DAVE, json={"rev": d["rule"]["rev"]}).json()
    assert d["rule"]["agreed"] is True
    assert c.post(P + "/split/settle", headers=CAROL, json={"balance_id": d["balance"]["id"]}).status_code == 200


def test_changing_the_rule_asks_everybody_again(hh):
    c, _ = hh
    propose(c, CAROL, "by-category")
    c.post(P + "/split/settings/agree", headers=DAVE, json={"rev": 1})
    d = propose(c, DAVE, "equal", "quarterly")
    assert d["rule"]["rev"] == 2 and d["rule"]["waiting_for"] == ["carol"] and d["rule"]["cadence"] == "quarterly"


def test_buckets_are_the_households_own_list(hh):
    c, _ = hh
    add(c, CAROL, 5.0, "pets", status=422)
    d = propose(c, CAROL, "equal", buckets=["pets", "home"])
    assert d["rule"]["buckets"] == ["pets", "home"]
    add(c, CAROL, 5.0, "pets")
    assert propose(c, CAROL, "equal", buckets=["home"], status=422)       # an open expense still uses «pets»
    assert propose(c, CAROL, "equal", buckets=["a b", "A;B"], status=422) and propose(c, CAROL, "equal", buckets=[], status=422) is not None


def test_due_when_an_open_expense_belongs_to_a_period_that_ended(hh):
    c, _ = hh
    d = add(c, CAROL, 10.0, day="2026-09-20")
    assert d["balance"]["due"] is True and d["balance"]["period_start"] == "2026-10-01"
    w = propose(c, CAROL, "equal", "weekly")
    assert w["balance"]["period_start"] == "2026-10-12"


def test_only_the_payer_removes_an_open_expense_and_a_ref_is_idempotent(hh):
    c, _ = hh
    a = add(c, CAROL, 12.0, ref="mv-1")
    again = add(c, CAROL, 12.0, ref="mv-1")
    assert len(again["expenses"]) == 1 and a["expenses"][0]["id"] == again["expenses"][0]["id"]
    eid = a["expenses"][0]["id"]
    assert c.delete(P + f"/common/{eid}", headers=DAVE).status_code == 422                       # not dave's
    assert c.delete(P + f"/common/{eid}", headers=CAROL).status_code == 200
    d = add(c, CAROL, 12.0)
    c.post(P + "/split/settle", headers=CAROL, json={"balance_id": d["balance"]["id"]})
    assert c.delete(P + f"/common/{d['expenses'][0]['id']}", headers=CAROL).status_code == 422   # settled


def test_the_last_settlement_can_be_reopened_for_a_while(hh, monkeypatch):
    c, _ = hh
    d = add(c, CAROL, 20.0)
    j = c.post(P + "/split/settle", headers=CAROL, json={"balance_id": d["balance"]["id"]}).json()
    sid = j["settlements"][0]["id"]
    back = c.delete(P + f"/split/settle/{sid}", headers=DAVE)
    assert back.status_code == 200 and len(back.json()["expenses"]) == 1 and back.json()["settlements"] == []
    j = c.post(P + "/split/settle", headers=CAROL, json={"balance_id": get(c)["balance"]["id"]}).json()
    monkeypatch.setenv("FINANCE_TODAY", "2026-11-20")
    r = c.delete(P + f"/split/settle/{j['settlements'][0]['id']}", headers=CAROL)
    assert r.status_code == 422 and "14 days" in r.json()["detail"]


def test_bad_inputs_and_bodies_that_name_somebody_else(hh):
    c, _ = hh
    for body in ({"day": "2026-10-05", "amount": 5, "bucket": "groceries", "paid_by": "dave"},
                 {"day": "2026-10-05", "amount": 5, "bucket": "groceries", "category": "Hobby"},
                 {"day": "nope", "amount": 5, "bucket": "groceries"}, {"day": "2027-12-31", "amount": 5, "bucket": "groceries"},
                 {"day": "2026-10-05", "amount": 5, "bucket": "groceries", "ref": "a b"}):
        assert c.post(P + "/common", headers=CAROL, json=body).status_code == 422, body
    assert c.put(P + "/split/income", headers=CAROL, json={"monthly": 5, "person": "dave"}).status_code == 422
    assert c.post(P + "/split/settings/agree", headers=CAROL, json={"rev": 1, "by": "dave"}).status_code == 422


def test_it_is_for_household_members_only_and_off_without_the_flag(hh, monkeypatch):
    c, _ = hh
    for who in (ERIN, {"X-Brain-User": "frank", "X-Brain-Connectors": ""}):
        assert c.get(P + "/split", headers=who).status_code == 404
        assert c.post(P + "/common", headers=who, json={"day": "2026-10-05", "amount": 5, "bucket": "groceries"}).status_code == 404
    monkeypatch.setenv("FINANCE_VIEW_ENABLED", "")
    assert c.get(P + "/split", headers=CAROL).status_code == 404


def test_the_other_adult_sees_neither_categories_merchants_accounts_nor_incomes(hh):
    c, _ = hh
    c.put(P + "/split/income", headers=DAVE, json={"monthly": 4321.5})
    add(c, DAVE, 61.0, "leisure", note="birthday present")                # dave chose to share this one, with this note
    raw = json.dumps(get(c, CAROL))
    up = raw.upper()
    for secret in ("SECRET HOBBY", "PRIVATE CLINIC", "DAVE PRIVATE", "4321", "-9.9", "COUNTERPARTY", "DESCRIPTION", "MERCHANT"):
        assert secret not in up, secret
    d = json.loads(raw)
    assert set(d["expenses"][0]) == {"id", "paid_by", "day", "amount", "bucket", "note", "mine"}
    assert set(d["balance"]["members"][0]) == {"person", "is_me", "income_declared", "paid", "owed", "net"}
    assert d["expenses"][0]["note"] == "birthday present" and d["expenses"][0]["mine"] is False


def test_a_concurrent_write_is_retried_on_the_fresh_document(hh, monkeypatch):
    c, store = hh
    real = store.split_save
    calls = []

    async def flaky(hid, doc, expected):
        calls.append(expected)
        if len(calls) == 1:
            await real(hid, {**S.new_state(), "next_id": 50}, expected)     # somebody else wrote first
            return False
        return await real(hid, doc, expected)
    monkeypatch.setattr(store, "split_save", flaky)
    d = add(c, CAROL, 8.0)
    assert calls == [0, 1] and d["expenses"][0]["id"] == 50                   # applied on top of the other writer's document


def test_the_store_keeps_one_document_per_household_with_a_version():
    async def go():
        st = MemoryStore()
        assert await st.split_load("home") == ({}, 0)
        assert await st.split_save("home", {"a": 1}, 0) is True
        assert await st.split_save("home", {"a": 2}, 0) is False
        assert await st.split_load("home") == ({"a": 1}, 1) and await st.split_load("other") == ({}, 0)
    asyncio.run(go())
