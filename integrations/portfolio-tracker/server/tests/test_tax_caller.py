# SPDX-License-Identifier: MPL-2.0
"""ERI Fiscale, the caller side (docs/dev/eri-finance-cashflow.md 27): the profile and the stored inputs, the override layer, the door to the Rust engine, the hidden
route and the approved writes. Invented taxpayers only (alice, bob; no real name, income or document). The NUMBERS belong to the Rust goldens
(`rust/crates/eri-finance-engine/tests/tax_estimate.rs`): here we pin the REQUEST built for an invented taxpayer of each shipped country, the shaping of a canned
engine answer, and the rules of the module (a proposal never counts, only a person confirms, nobody reads another person's items, no value in a log line)."""
import asyncio
import json
import logging
import os
import re
import shutil
import subprocess
from datetime import date
from pathlib import Path

import httpx
import pytest

from finance_agent import app as appmod
from finance_agent.plan.opsbase import Ctx, OpError
from finance_agent.plan.settings import MemorySettings
from finance_agent.tax import engine, model as M, ops as O, packs, service
from finance_agent.tax.store import MemoryTax

HERE = Path(__file__).resolve().parents[1]
REPO = Path(__file__).resolve().parents[4]
P = "/app/view/v1"
TODAY = date(2026, 12, 24)
ENV = {"FINANCE_ENGINE_URL": "http://127.0.0.1:8802"}
MARK = "ZORBLAX-MARKER-7"                      # planted where a value must never be echoed


def run(c):
    return asyncio.run(c)


CANNED = {"schema": "eri.finance.engine/1", "ok": True, "op": "tax_estimate", "meta": {}, "result": {
    "estimate": True, "disclaimer": "estimate, not tax advice", "proposals_only": True, "currency": "EUR",
    "pack": {"country": "IT", "tax_year": 2026, "version": 1, "as_of": "2026-12-23", "origin": "pack", "used": "pack"},
    "liability_cents": {"low": 693453, "expected": 693453, "high": 693453}, "balance_cents": {"low": 193453, "expected": 193453, "high": 193453},
    "advance_vs_due": {"informational": True, "withheld_cents": 500000, "paid_cents": 0, "advanced_cents": 500000, "due_cents": 693453, "difference_cents": 193453, "direction": "owed"},
    "reserve": {"planned_cents": 193453, "due_by": "2027-06-30", "months_left": 6, "monthly_cents": 32243},
    "breakdown": [], "deductions_applied": [], "credits": [], "regimes": [], "schedule": [], "carry_forward": [], "at_risk_rules": [], "skipped_unknown": [],
    "not_modelled": [], "proposals_ignored": [{"kind": "donation_third_sector", "base_cents": 50000, "state": "proposed"}], "warnings": []}}


class Seen:
    """A fake engine: keeps the requests it got, answers with `reply`."""

    def __init__(self, reply=None, status=200):
        self.reqs, self.reply, self.status = [], reply if reply is not None else CANNED, status

    def __call__(self, req):
        self.reqs.append(json.loads(req.content))
        return httpx.Response(self.status, json=self.reply)

    _t = None

    @property
    def transport(self):
        return self._t or httpx.MockTransport(self)

    @transport.setter
    def transport(self, t):
        self._t = t


KINDS = {"IT": ("health_expenses", "donation_third_sector", "school_expenses"), "FR": ("home_employment_expenses", "donations", "childcare_under6_expenses"),
         "XB": ("health_expenses", "donation_third_sector", "school_expenses")}


async def taxpayer(country="IT", year=2026, person="alice"):
    """An invented taxpayer: one employment income with something withheld, one confirmed item, one proposal, one set aside."""
    st = MemoryTax()
    await st.set_profile(M.Profile(person, country, "individual", "single", 1, region="r1", zone="zone1"))
    await st.put_income(person, M.Income("i1", year, "employment", 3000000, withheld_cents=500000))
    await st.put_item(person, M.Item("t1", year, KINDS[country][0], 100000, date(year, 5, 1), "confirmed", "person", confirmed_by=person, confirmed_on=date(year, 6, 1)))
    await st.put_item(person, M.Item("t2", year, KINDS[country][1], 50000, date(year, 5, 2), "proposed", "agent"))
    await st.put_item(person, M.Item("t3", year, KINDS[country][2], 70000, date(year, 5, 3), "dismissed", "agent"))
    await st.put_payment(person, M.Payment("p1", year, date(year, 6, 30), "instalment", 100000))
    return st


# ── validation: generic fields, no echo ─────────────────────────────────────────────────────────────────────

def test_the_profile_is_generic_and_a_bad_value_is_refused_without_echoing_it():
    ok = M.clean_profile({"country": "FR", "situation": "couple", "filing_mode": "joint", "partner": "bob", "members": 4, "zone": "zone1"})
    assert ok["members"] == 4 and ok["region"] == ""
    assert M.clean_profile({"country": "IT"})["members"] == 1 and M.clean_profile({"country": "IT", "situation": "couple"})["members"] == 2
    for bad in ({"country": "it"}, {"country": "ITA"}, {"country": "IT", "situation": MARK}, {"country": "IT", "filing_mode": MARK}, {"country": "IT", "members": 0},
                {"country": "IT", "members": True}, {"country": "IT", "region": "a b"}, {"country": "IT", "name": MARK}, {"country": MARK}):
        with pytest.raises(M.TaxError) as e:
            M.clean_profile(bad)
        assert MARK not in str(e.value)


def test_incomes_payments_items_and_overrides_validate_and_ids_are_deterministic():
    i = M.clean_income({"tax_year": 2026, "kind": "employment", "gross_cents": 100, "gross_low_cents": 50, "gross_high_cents": 150})
    assert i["id"] == M.clean_income({"tax_year": 2026, "kind": "employment", "gross_cents": 999})["id"]            # one line per kind, regime and year
    for bad in ({"tax_year": 2026, "kind": "Employment", "gross_cents": 1}, {"tax_year": 2026, "kind": "x", "gross_cents": -1}, {"tax_year": 1999, "kind": "x", "gross_cents": 1},
                {"tax_year": 2026, "kind": "x", "gross_cents": 10, "gross_low_cents": 20, "gross_high_cents": 30}, {"tax_year": 2026, "kind": "x", "gross_cents": 1.5}):
        with pytest.raises(M.TaxError):
            M.clean_income(bad)
    with pytest.raises(M.TaxError):                                                                            # the withholding is entered with the income, never twice
        M.clean_payment({"tax_year": 2026, "paid_on": "2026-06-01", "kind": "withholding", "cents": 5})
    a = M.clean_item({"tax_year": 2026, "kind": "health_expenses", "base_cents": 100, "paid_on": "2026-03-01", "source_ref": "tx_1"})
    assert a["id"] == M.clean_item({"tax_year": 2026, "kind": "health_expenses", "base_cents": 100, "paid_on": "2026-03-01", "source_ref": "tx_1"})["id"]
    for bad in ({"tax_year": 2026, "kind": "x", "base_cents": 1, "paid_on": "2025-03-01"}, {"tax_year": 2026, "kind": "x", "base_cents": 0},
                {"tax_year": 2026, "kind": "x", "base_cents": 1, "evidence_ref": "a/b c"}, {"tax_year": 2026, "kind": "x", "base_cents": 1, "state": "confirmed"}):
        with pytest.raises(M.TaxError):
            M.clean_item(bad)
    with pytest.raises(M.TaxError):
        M.Item("x", 2026, "k", 1, date(2026, 1, 1), "confirmed")                                               # confirmed by nobody: impossible
    with pytest.raises(M.TaxError):
        M.Item("x", 2026, "k", 1, date(2026, 1, 1), "proposed", confirmed_by="alice")
    assert M.clean_override({"country": "IT", "tax_year": 2026, "rule": "relief_health_expenses", "field": "brackets[1].rate_bp", "value": 5})["field"] == "brackets[1].rate_bp"
    for bad in ({"field": "a.b"}, {"field": "../x"}, {"value": -1}, {"rule": "Rule"}):
        with pytest.raises(M.TaxError):
            M.clean_override({"country": "IT", "tax_year": 2026, "rule": "r", "field": "rate_bp", "value": 1, **bad})


def test_the_owner_of_a_custom_set_is_an_opaque_key_never_the_person():
    k = M.owner_key("alice")
    assert k.startswith("p-") and "alice" not in k and k == M.owner_key("alice") and k != M.owner_key("bob")


# ── the packs and the override layer ─────────────────────────────────────────────────────────────────────

def test_the_shipped_packs_are_read_from_the_checkout_and_name_the_declarable_kinds():
    assert packs.packs_dir({}) is not None
    it, fr = packs.shipped("IT", 2026, {}), packs.shipped("FR", 2025, {})
    assert [p["version"] for p in it] == [1] and [p["version"] for p in fr] == [1] and packs.shipped("FR", 2026, {})
    assert packs.shipped("XX", 2026, {}) == [] and packs.shipped("../", 2026, {}) == [] and packs.shipped("IT", 1999, {}) == []
    assert "health_expenses" in packs.known_kinds(it[-1]) and "taxable_income" not in packs.known_kinds(it[-1])
    assert packs.packs_dir({"FINANCE_TAX_PACKS_DIR": "/nonexistent-dir-xyz"}) is None and packs.shipped("IT", 2026, {"FINANCE_TAX_PACKS_DIR": "/nonexistent-dir-xyz"}) == []


def test_a_custom_set_replaces_the_shipped_one_labelled_unverified_with_every_change_reported():
    base = packs.shipped("IT", 2026, {})[-1]
    before = json.dumps(base, sort_keys=True)
    ovs = [M.Override("IT", 2026, "relief_health_expenses", "rate_bp", 5000), M.Override("IT", 2026, "relief_health_expenses", "nope_bp", 1),
           M.Override("IT", 2026, "no_such_rule", "rate_bp", 1), M.Override("IT", 2026, "irpef_brackets", "brackets[0].rate_bp", 2400)]
    doc, report = packs.custom_set(base, ovs, "", "alice", "IT", 2026, TODAY)
    assert json.dumps(base, sort_keys=True) == before                                                          # the shipped pack is never touched
    assert doc["origin"] == "custom" and doc["owner"] == M.owner_key("alice") and "alice" not in json.dumps(doc) and doc["as_of"] == "2026-12-24"
    assert {(r["rule"], r["field"]): r["applied"] for r in report} == {("relief_health_expenses", "rate_bp"): True, ("relief_health_expenses", "nope_bp"): False,
                                                                       ("no_such_rule", "rate_bp"): False, ("irpef_brackets", "brackets[0].rate_bp"): True}
    rule = {r["id"]: r for r in doc["rules"]}
    assert rule["relief_health_expenses"]["rule"]["rate_bp"] == 5000 and rule["irpef_brackets"]["rule"]["brackets"][0]["rate_bp"] == 2400
    assert not [r for r in doc["rules"] if r.get("confidence") in ("verified", "secondary")]                   # the engine refuses a custom set that claims better
    assert any(r.get("confidence") == "unknown" for r in doc["rules"] if r["id"] not in {o.rule_id for o in ovs})       # what was unknown and not overridden stays unknown
    assert packs.custom_set(base, [], "", "alice", "IT", 2026, TODAY)[0] is None                               # nothing overridden: the shipped pack is used as it is


def test_the_packs_folder_is_found_inside_the_image_layout_without_raising(tmp_path):
    inside = Path("/app/finance_agent/tax/packs.py")                         # the image: only four parents, the checkout fallback must not be computed
    assert len(inside.parents) <= 5
    assert packs.packs_dir({}, here=inside) in (None, Path("/app/tax-packs"))
    (tmp_path / "IT").mkdir()
    assert packs.packs_dir({"FINANCE_TAX_PACKS_DIR": str(tmp_path)}, here=inside) == tmp_path


def test_an_overridden_rule_the_pack_marked_unknown_is_applied_not_skipped():
    base = packs.shipped("IT", 2026, {})[-1]
    assert next(r for r in base["rules"] if r["id"] == "relief_transit_pass")["confidence"] == "unknown"
    doc, report = packs.custom_set(base, [M.Override("IT", 2026, "relief_transit_pass", "rate_bp", 2000)], "", "alice", "IT", 2026, TODAY)
    assert report == [{"rule": "relief_transit_pass", "field": "rate_bp", "applied": True}]
    assert next(r for r in doc["rules"] if r["id"] == "relief_transit_pass")["confidence"] == "unverified"           # the engine skips `unknown`; the person's own number counts


def test_a_country_without_a_pack_is_served_only_by_the_flat_tax_set_the_person_wrote():
    flat = [M.Override("XB", 2026, M.FLAT_KEY, "rate_bp", 2000, "XTS"), M.Override("XB", 2026, M.FLAT_KEY, "allowance_cents", 1000000, "XTS")]
    doc, _ = packs.custom_set(None, flat, "XTS", "alice", "XB", 2026, TODAY)
    assert doc["mode"] == "flat_tax" and doc["flat_tax"] == {"rate_bp": 2000, "allowance_cents": 1000000} and doc["currency"] == "XTS" and doc["origin"] == "custom"
    assert packs.custom_set(None, [], "", "alice", "XB", 2026, TODAY)[0] is None                                # nothing written: no guess, the engine says no_pack


# ── the door to the engine ────────────────────────────────────────────────────────────────────────────────

def test_the_engine_url_is_local_only():
    assert engine.engine_url({"FINANCE_ENGINE_URL": "http://127.0.0.1:8802/"}) == "http://127.0.0.1:8802"
    assert engine.engine_url({"FINANCE_ENGINE_URL": "http://eri-finance-engine.internal:8802"}) and engine.engine_url({"FINANCE_ENGINE_URL": "http://localhost:1"})
    assert engine.engine_url({"FINANCE_ENGINE_URL": "https://example.com"}) == "" and engine.engine_url({}) == ""


def test_no_engine_means_not_available_never_a_figure(caplog):
    got = run(service.read(run(taxpayer()), "alice", 2026, TODAY, env={}))
    assert got["state"] == "unavailable" and got["reason"] == "engine_not_configured" and got["estimate"] is True
    assert not [k for k in got if k in ("liability_cents", "balance_cents", "reserve", "advance_vs_due")]        # there is no Python maths to fall back to
    assert "not available" in got["message"] and [i["id"] for i in got["items"]] == ["t1", "t2"]                 # what the person entered is still shown
    for status, code in ((429, "engine_busy"), (504, "engine_timeout"), (500, "engine_internal")):
        s = Seen({"schema": "eri.finance.engine/1", "ok": False, "error": {"code": code[7:], "message": MARK}}, status)
        got = run(service.read(run(taxpayer()), "alice", 2026, TODAY, env=ENV, transport=s.transport))
        assert (got["state"], got["reason"]) == ("unavailable", code) and "liability_cents" not in got and MARK not in json.dumps(got)

    def boom(req):
        raise httpx.ConnectError(MARK)
    with caplog.at_level(logging.DEBUG):
        got = run(service.read(run(taxpayer()), "alice", 2026, TODAY, env=ENV, transport=httpx.MockTransport(boom)))
    assert got["reason"] == "engine_unreachable" and MARK not in caplog.text and MARK not in json.dumps(got)


def test_no_pack_is_its_own_state_and_a_refusal_is_not_a_failure_of_the_door():
    nopack = Seen({"schema": "eri.finance.engine/1", "ok": False, "error": {"code": "no_pack", "message": "x"}}, 422)
    st = run(taxpayer("XB"))
    got = run(service.read(st, "alice", 2026, TODAY, env=ENV, transport=nopack.transport))
    assert got["state"] == "no_pack" and "custom" in got["message"] and nopack.reqs[0]["params"]["packs"] == [] and nopack.reqs[0]["params"]["custom_owner"] == M.owner_key("alice")
    bad = Seen({"schema": "eri.finance.engine/1", "ok": False, "error": {"code": "invalid_input", "message": "m", "path": "params.incomes[0].kind"}}, 422)
    got = run(service.read(run(taxpayer()), "alice", 2026, TODAY, env=ENV, transport=bad.transport))
    assert (got["state"], got["reason"], got["path"]) == ("refused", "invalid_input", "params.incomes[0].kind")


# ── the request built for an invented taxpayer of each country ────────────────────────────────────────────

@pytest.mark.parametrize("country,year", [("IT", 2026), ("FR", 2025)])
def test_the_request_for_a_taxpayer_of_each_shipped_country(country, year):
    s = Seen()
    st = run(taxpayer(country, year))
    got = run(service.read(st, "alice", year, TODAY, env=ENV, transport=s.transport))
    (req,) = s.reqs
    assert req["schema"] == "eri.finance.engine/1" and req["op"] == "tax_estimate"
    p = req["params"]
    assert (p["country"], p["tax_year"], p["today"]) == (country, year, "2026-12-24")
    assert [(d["pack"]["origin"] if "pack" in d else d["origin"], d["country"], d["tax_year"]) for d in p["packs"]] == [("pack", country, year)]
    assert p["household"] == {"situation": "single", "members": 1} and p["residence"] == {"region": "r1", "zone": "zone1"}
    assert p["incomes"] == [{"kind": "employment", "gross_cents": 3000000, "costs_cents": 0, "withheld_cents": 500000}]
    assert p["declared"] == [{"kind": KINDS[country][0], "base_cents": 100000, "date": f"{year}-05-01", "state": "confirmed"},
                             {"kind": KINDS[country][1], "base_cents": 50000, "date": f"{year}-05-02", "state": "proposed"}]       # the dismissed one is not even sent
    assert p["payments"] == [{"date": f"{year}-06-30", "kind": "instalment", "cents": 100000}] and "use_custom" not in p and "custom_owner" not in p
    assert "alice" not in json.dumps(req)                                                                      # the person's key never travels
    assert got["state"] == "ok" and got["engine"] == "rust" and got["advance_vs_due"]["informational"] is True and got["dismissed"] == 1
    assert got["balance_cents"]["expected"] == 193453 and got["reserve"]["monthly_cents"] == 32243 and got["disclaimer"] == "estimate, not tax advice"
    assert [i["state"] for i in got["items"]] == ["confirmed", "proposed"] and got["proposals_ignored"][0]["state"] == "proposed"


def test_overrides_ride_the_request_as_the_persons_whole_custom_set_and_say_so():
    s = Seen()
    st = run(taxpayer())
    run(st.put_override("alice", M.Override("IT", 2026, "relief_health_expenses", "rate_bp", 5000)))
    run(st.put_override("alice", M.Override("IT", 2026, "relief_health_expenses", "nope_bp", 5)))
    got = run(service.read(st, "alice", 2026, TODAY, env=ENV, transport=s.transport))
    p = s.reqs[0]["params"]
    assert [d["origin"] for d in p["packs"]] == ["pack", "custom"] and p["use_custom"] is True and p["custom_owner"] == M.owner_key("alice") and p["packs"][1]["owner"] == p["custom_owner"]
    assert got["custom"] == {"used": True, "label": "custom, unverified"} and {(o["field"], o["applied"]) for o in got["overrides"]} == {("rate_bp", True), ("nope_bp", False)}
    other = run(service.read(run(taxpayer(person="bob")), "bob", 2026, TODAY, env=ENV, transport=s.transport))      # bob has none: he gets the shipped pack, not alice's numbers
    assert other["custom"]["used"] is False and [d["origin"] for d in s.reqs[1]["params"]["packs"]] == ["pack"]


def test_a_flat_tax_set_serves_a_country_with_no_pack_and_a_profile_is_needed_first():
    s = Seen()
    st = run(taxpayer("XB"))
    for f, v in (("rate_bp", 2000), ("allowance_cents", 1000000)):
        run(st.put_override("alice", M.Override("XB", 2026, M.FLAT_KEY, f, v, "XTS")))
    run(service.read(st, "alice", 2026, TODAY, env=ENV, transport=s.transport))
    p = s.reqs[0]["params"]
    assert [d["mode"] for d in p["packs"]] == ["flat_tax"] and p["use_custom"] is True and p["packs"][0]["currency"] == "XTS"
    got = run(service.read(MemoryTax(), "alice", 2026, TODAY, env=ENV, transport=s.transport))
    assert got["state"] == "needs_profile" and len(s.reqs) == 1                                                  # no profile: the engine is not even called


# ── the approved writes: only a person confirms ──────────────────────────────────────────────────────────

def fresh():
    """An empty store with the profile of an invented taxpayer of IT (a card proposes only for a person who has told ERI the country)."""
    st = MemoryTax()
    run(st.set_profile(M.Profile("alice", "IT")))
    run(st.set_profile(M.Profile("bob", "IT")))
    return st


def ctx(st, actor="person"):
    c = Ctx({"tax": st, "settings": MemorySettings()}, actor=actor)
    c.today = lambda: TODAY
    return c


def do(name, st, args, actor="person", person="alice"):
    op = O.TAX_OPS[name]
    clean = op.validate(args)
    c = ctx(st, actor)
    prep = run(op.prepare(c, person, clean))
    return run(op.execute(c, person, {**clean, "rev": prep.rev}))


ITEM = {"tax_year": 2026, "kind": "health_expenses", "base_cents": 12000, "paid_on": "2026-03-01", "rule_ref": "health_expenses", "pack_version": 1,
        "pack_as_of": "2026-12-23", "source_ref": "tx_9"}


def test_an_agent_card_can_only_propose_and_a_proposal_counts_for_nothing():
    assert O.AGENT_OPS == ("tax_item_propose",)
    st = fresh()
    assert "proposal" in do("tax_item_propose", st, ITEM, actor="agent_card")
    (it,) = run(st.items("alice"))
    assert (it.state, it.proposed_by, it.confirmed_by, it.rule_ref, it.pack_version, it.pack_as_of, it.source_ref) == ("proposed", "agent", "", "health_expenses", 1, "2026-12-23", "tx_9")
    assert "Already on your list" in do("tax_item_propose", st, ITEM, actor="agent_card")                         # idempotent, never a second row
    s = Seen()
    run(service.read(st, "alice", 2026, TODAY, env=ENV, transport=s.transport))
    assert s.reqs[0]["params"]["declared"] == [{"kind": "health_expenses", "base_cents": 12000, "date": "2026-03-01", "state": "proposed"}]
    for name in ("tax_item_confirm", "tax_item_add", "tax_item_dismiss", "tax_item_reopen", "tax_item_remove", "tax_override_set", "tax_override_clear", "tax_custom_flat_set",
                 "tax_profile_set", "tax_income_set", "tax_payment_add", "tax_income_clear", "tax_payment_clear"):
        assert name not in O.AGENT_OPS
    for name, args in (("tax_item_confirm", {"id": it.id}), ("tax_item_add", ITEM), ("tax_item_dismiss", {"id": it.id}), ("tax_item_remove", {"id": it.id})):
        with pytest.raises(OpError):                                                                             # defence in depth: execute refuses a card even if a route did not
            do(name, st, args, actor="agent_card")
    assert run(st.items("alice"))[0].state == "proposed"


def test_a_person_confirms_with_provenance_and_it_then_counts():
    st = fresh()
    do("tax_item_propose", st, ITEM, actor="agent_card")
    (it,) = run(st.items("alice"))
    assert "no evidence" in run(O.TAX_OPS["tax_item_confirm"].prepare(ctx(st), "alice", {"id": it.id, "evidence_ref": ""})).preview
    assert "Confirmed" in do("tax_item_confirm", st, {"id": it.id, "evidence_ref": "doc_77"})
    (c,) = run(st.items("alice"))
    assert (c.state, c.confirmed_by, c.confirmed_on, c.evidence_ref, c.proposed_by) == ("confirmed", "alice", TODAY, "doc_77", "agent")
    assert "Already confirmed" in do("tax_item_confirm", st, {"id": it.id})
    assert "Already on your list" in do("tax_item_propose", st, ITEM, actor="agent_card")                         # a proposal never un-confirms nor resurrects
    s = Seen()
    run(st.set_profile(M.Profile("alice", "IT")))
    run(service.read(st, "alice", 2026, TODAY, env=ENV, transport=s.transport))
    assert s.reqs[0]["params"]["declared"][0]["state"] == "confirmed"


def test_not_now_is_remembered_and_can_be_reopened_and_a_stale_card_is_refused():
    st = fresh()
    do("tax_item_propose", st, ITEM, actor="agent_card")
    (it,) = run(st.items("alice"))
    do("tax_item_dismiss", st, {"id": it.id})
    assert "set aside" in do("tax_item_propose", st, ITEM, actor="agent_card") or run(st.items("alice"))[0].state == "dismissed"
    assert run(st.items("alice"))[0].state == "dismissed"                                                        # asking again does not bring it back
    with pytest.raises(OpError):
        do("tax_item_confirm", st, {"id": it.id})                                                                # a set-aside item is reopened first
    do("tax_item_reopen", st, {"id": it.id})
    assert run(st.items("alice"))[0].state == "proposed"
    from finance_agent.plan.opsbase import StaleRequest
    c = ctx(st)
    prep = run(O.TAX_OPS["tax_item_confirm"].prepare(c, "alice", {"id": it.id, "evidence_ref": ""}))
    do("tax_item_dismiss", st, {"id": it.id})
    do("tax_item_reopen", st, {"id": it.id})
    run(st.put_item("alice", M.Item(**{**run(st.item("alice", it.id)).__dict__, "evidence_ref": "doc_1"})))
    with pytest.raises(StaleRequest):
        run(O.TAX_OPS["tax_item_confirm"].execute(c, "alice", {"id": it.id, "evidence_ref": "", "rev": prep.rev}))


def test_a_second_person_neither_sees_nor_confirms_nor_overrides_the_first_ones_items():
    st = fresh()
    do("tax_item_propose", st, ITEM, actor="agent_card")
    (it,) = run(st.items("alice"))
    with pytest.raises(OpError):
        do("tax_item_confirm", st, {"id": it.id}, person="bob")                                                  # not on bob's list
    with pytest.raises(OpError):
        do("tax_item_remove", st, {"id": it.id}, person="bob")
    assert run(st.items("bob")) == [] and run(st.item("bob", it.id)) is None and run(st.items("alice"))[0].state == "proposed"
    do("tax_override_set", st, {"country": "IT", "tax_year": 2026, "rule": "relief_health_expenses", "field": "rate_bp", "value": 5000})
    assert run(st.overrides("bob", "IT", 2026)) == [] and len(run(st.overrides("alice", "IT", 2026))) == 1
    do("tax_profile_set", st, {"country": "FR"}, person="bob")
    assert run(st.profile("alice")).country == "IT" and run(st.profile("bob")).country == "FR"           # bob's change is bob's: alice keeps hers


def test_overrides_change_only_a_number_that_is_in_the_pack_and_flat_sets_only_where_there_is_no_pack():
    st = MemoryTax()
    for bad in ({"rule": "relief_health_expenses", "field": "nope_bp"}, {"rule": "no_such_rule", "field": "rate_bp"}, {"rule": "irpef_brackets", "field": "brackets[99].rate_bp"}):
        with pytest.raises(OpError):
            do("tax_override_set", st, {"country": "IT", "tax_year": 2026, "value": 1, **bad})
    with pytest.raises(OpError):
        do("tax_override_set", st, {"country": "XB", "tax_year": 2026, "rule": "r", "field": "rate_bp", "value": 1})
    with pytest.raises(OpError):
        do("tax_custom_flat_set", st, {"country": "IT", "tax_year": 2026, "rate_bp": 1, "currency": "EUR"})
    do("tax_custom_flat_set", st, {"country": "XB", "tax_year": 2026, "rate_bp": 2000, "allowance_cents": 5, "currency": "XTS"})
    assert {(o.field, o.value, o.text) for o in run(st.overrides("alice", "XB", 2026))} == {("rate_bp", 2000, "XTS"), ("allowance_cents", 5, "XTS")}
    assert "Back" in do("tax_override_clear", st, {"country": "XB", "tax_year": 2026}) and run(st.overrides("alice", "XB", 2026)) == []
    assert "Nothing" in do("tax_override_clear", st, {"country": "XB", "tax_year": 2026})


def test_previews_and_messages_carry_no_amount_kind_or_reference():
    st = fresh()
    c = ctx(st, "agent_card")
    prep = run(O.TAX_OPS["tax_item_propose"].prepare(c, "alice", O.TAX_OPS["tax_item_propose"].validate({**ITEM, "source_ref": MARK})))
    out = prep.preview + do("tax_item_propose", st, {**ITEM, "source_ref": MARK}, actor="agent_card") + " ".join(O.CARD_TEXT.values())
    assert not re.search(r"\d", out.replace("2026", "")) and MARK not in out and "health_expenses" not in out


# ── the route: hidden until everything is on, one person's own data, never in the openapi ─────────────────────

FLAGS = {"FINANCE_PLAN_ENABLED": "1", "FINANCE_NATIVE_ENABLED": "1", "FINANCE_VIEW_ENABLED": "1", "FINANCE_PLAN_CASHFLOW": "1", "FINANCE_PLAN_CASHFLOW_TAX": "1",
         "FINANCE_ENGINE_URL": "http://127.0.0.1:8802"}


@pytest.fixture
def tx(client, monkeypatch):
    for k, v in FLAGS.items():
        monkeypatch.setenv(k, v)
    from finance_agent.native.store import MemoryStore
    st = appmod.app.state
    st.native_store, st.plan_settings, st.plan_tax = MemoryStore(), MemorySettings(), MemoryTax()
    st.plan_settings_ready = st.plan_tax_ready = True
    seen = Seen()
    real = httpx.AsyncClient

    class Client(real):
        def __init__(self, *a, **k):
            super().__init__(*a, **{**k, "transport": seen.transport})
    monkeypatch.setattr(httpx, "AsyncClient", Client)
    yield client, st, seen
    for k in ("native_store", "plan_settings", "plan_tax", "plan_settings_ready", "plan_tax_ready"):
        setattr(st, k, None)


def switch_on(c, who="alice"):
    h = {} if who == "alice" else {"X-Brain-User": who}
    assert c.put(P + "/native/plan/setting", json={"enabled": True, "cashflow_enabled": True}, headers=h).status_code == 200
    return h


def test_the_route_is_hidden_until_the_tax_part_the_person_and_the_cash_flow_switch_are_on(tx, monkeypatch):
    c, _, _ = tx
    assert c.get(P + "/cashflow/tax").status_code == 404
    switch_on(c)
    monkeypatch.delenv("FINANCE_PLAN_CASHFLOW_TAX")
    monkeypatch.setenv("FINANCE_PLAN_CASHFLOW_RESERVES", "1")
    body = {"operation": "tax_profile_set", "args": {"country": "IT"}}
    assert c.get(P + "/cashflow/tax").status_code == 404 and c.post(P + "/cashflow/tax/prepare", json=body).status_code == 404 and c.post(P + "/cashflow/tax/write", json=body).status_code == 404
    monkeypatch.setenv("FINANCE_PLAN_CASHFLOW_TAX", "1")
    assert c.get(P + "/cashflow/tax").status_code == 200
    assert not [p for p in c.get("/openapi.json").json()["paths"] if "cashflow" in p]


def test_end_to_end_a_card_proposes_the_person_confirms_and_bob_sees_none_of_it(tx):
    c, st, seen = tx
    ha, hb = switch_on(c), switch_on(c, "bob")
    assert c.get(P + "/cashflow/tax", headers=ha).json()["state"] == "needs_profile"
    for name, args in (("tax_profile_set", {"country": "IT"}), ("tax_income_set", {"tax_year": 2026, "kind": "employment", "gross_cents": 3000000, "withheld_cents": 500000})):
        assert c.post(P + "/cashflow/tax/write", json={"operation": name, "args": args}, headers=ha).status_code == 200
    ok = c.post(P + "/cashflow/tax/write", json={"operation": "tax_item_propose", "args": ITEM, "via": "card"}, headers=ha)
    assert ok.status_code == 200
    item_id = M.item_id(2026, "health_expenses", 12000, "2026-03-01", "tx_9")
    for name in ("tax_item_confirm", "tax_item_add", "tax_override_set", "tax_item_dismiss", "tax_profile_set"):                      # a card is refused on everything but proposing
        r = c.post(P + "/cashflow/tax/write", json={"operation": name, "args": {"id": item_id}, "via": "card"}, headers=ha)
        assert r.status_code == 403 and r.json()["detail"] == "finance.tax_screen_only"
        assert c.post(P + "/cashflow/tax/prepare", json={"operation": name, "args": {"id": item_id}, "via": "card"}, headers=ha).status_code == 403
    assert run(st.plan_tax.items("alice"))[0].state == "proposed"
    got = c.get(P + "/cashflow/tax?year=2026", headers=ha).json()
    assert got["state"] == "ok" and got["items"][0]["state"] == "proposed" and got["balance_cents"]["expected"] == 193453 and got["informational"] is True
    assert seen.reqs[-1]["params"]["declared"][0]["state"] == "proposed"
    p = c.post(P + "/cashflow/tax/prepare", json={"operation": "tax_item_confirm", "args": {"id": item_id}}, headers=ha)
    assert p.status_code == 200 and "count in your estimate" in p.json()["preview"]
    assert c.post(P + "/cashflow/tax/write", json={"operation": "tax_item_confirm", "args": {"id": item_id, "rev": p.json()["rev"]}}, headers=ha).status_code == 200
    c.get(P + "/cashflow/tax?year=2026", headers=ha)
    assert seen.reqs[-1]["params"]["declared"][0]["state"] == "confirmed"
    mine = c.get(P + "/cashflow/tax?year=2026", headers=hb).json()                                                                # bob: nothing of alice's
    assert mine["state"] == "needs_profile" and "items" not in mine
    assert c.post(P + "/cashflow/tax/write", json={"operation": "tax_item_confirm", "args": {"id": item_id}}, headers=hb).status_code == 422
    assert c.post(P + "/cashflow/tax/write", json={"operation": "tax_nope", "args": {}}, headers=ha).status_code == 422
    assert c.get(P + "/cashflow/tax?year=1999", headers=ha).status_code in (422,)


def test_no_value_reaches_a_log_line(tx, caplog):
    c, st, _ = tx
    ha = switch_on(c)
    with caplog.at_level(logging.DEBUG):
        c.post(P + "/cashflow/tax/write", json={"operation": "tax_profile_set", "args": {"country": "IT"}}, headers=ha)
        c.post(P + "/cashflow/tax/write", json={"operation": "tax_item_propose", "args": {**ITEM, "source_ref": MARK, "evidence_ref": MARK}, "via": "card"}, headers=ha)
        c.post(P + "/cashflow/tax/write", json={"operation": "tax_item_add", "args": {**ITEM, "kind": MARK}}, headers=ha)
        c.get(P + "/cashflow/tax?year=2026", headers=ha)
    assert MARK not in caplog.text and "alice" not in " ".join(r.getMessage() for r in caplog.records if r.name.startswith("finance-agent.tax"))
    assert MARK not in c.get(P + "/cashflow/tax?year=2026", headers=ha).text and "12000" not in " ".join(r.getMessage() for r in caplog.records if r.name.startswith("finance-agent.tax"))


# ── the schema, the image and the real engine ─────────────────────────────────────────────────────────────────

def code(name):
    return re.sub(r"--[^\n]*", "", (HERE / "finance_agent" / "native" / name).read_text())


def test_the_schema_is_additive_person_scoped_and_the_rollback_drops_only_its_own():
    up, down = code("schema_plan_tax.sql"), code("schema_plan_tax_rollback.sql")
    for t in ("tax_profile", "tax_income", "tax_payment", "tax_declared_item", "tax_override"):
        assert f"CREATE TABLE IF NOT EXISTS finance.{t} " in up and f"DROP TABLE IF EXISTS finance.{t};" in down
    assert up.count("person") >= 10 and up.count("ALTER TABLE") == up.count("ADD COLUMN IF NOT EXISTS") and "DROP" not in up
    assert "(state = 'confirmed') = (confirmed_by <> '')" in up                                                   # only a person confirms: the table says it too
    from finance_agent.tax.store import PgTax
    assert PgTax.schema_files == ("schema_plan_tax.sql",) and (HERE / "finance_agent" / "native" / "schema_plan_tax.sql").is_file()       # applied by the tax store itself, on first use


def test_the_image_carries_the_packs_and_rebuilds_when_one_changes():
    assert re.search(r"^COPY tax-packs /app/tax-packs$", (HERE / "Dockerfile").read_text(), re.M)
    entry = next(e for e in json.loads((REPO / ".github" / "images.json").read_text()) if e["name"] == "finance-agent")
    assert "tax-packs" in entry["percorsi"]


ENGINE_BIN = os.environ.get("ERI_FINANCE_ENGINE_BIN") or ""


@pytest.mark.skipif(not (ENGINE_BIN and shutil.which(ENGINE_BIN) or Path(ENGINE_BIN).is_file()), reason="ERI_FINANCE_ENGINE_BIN is not set: the request is held to the real engine only where the binary exists")
@pytest.mark.parametrize("country,year", [("IT", 2026), ("FR", 2025)])
def test_the_real_engine_accepts_the_request_and_only_confirmed_items_count(country, year):
    """The contract check: the Rust engine rejects unknown fields, so a request that drifted from it fails here. Skipped without the binary."""
    def handler(req):
        out = subprocess.run([ENGINE_BIN, "run"], input=req.content, capture_output=True, timeout=60)
        return httpx.Response(200, content=out.stdout)

    def estimate(st):
        return run(service.read(st, "alice", year, TODAY, env=ENV, transport=httpx.MockTransport(handler)))
    st = run(taxpayer(country, year))
    a = estimate(st)
    assert a["state"] == "ok" and a["advance_vs_due"]["withheld_cents"] == 500000 and a["advance_vs_due"]["paid_cents"] == 100000
    ignored = [p["kind"] for p in a["proposals_ignored"]]
    first, second = KINDS[country][:2]
    assert ignored == [second] and first in [d["kind"] for d in a["deductions_applied"]] and second not in [d["kind"] for d in a["deductions_applied"]]
    run(st.put_item("alice", M.Item("t2", year, second, 50000, date(year, 5, 2), "confirmed", "agent", confirmed_by="alice", confirmed_on=TODAY)))
    b = estimate(st)
    assert second in [d["kind"] for d in b["deductions_applied"]] and b["liability_cents"]["expected"] < a["liability_cents"]["expected"]


@pytest.mark.skipif(not (ENGINE_BIN and shutil.which(ENGINE_BIN) or Path(ENGINE_BIN).is_file()), reason="ERI_FINANCE_ENGINE_BIN is not set")
def test_the_real_engine_applies_an_overridden_unknown_rule_and_skips_it_otherwise():
    def handler(req):
        return httpx.Response(200, content=subprocess.run([ENGINE_BIN, "run"], input=req.content, capture_output=True, timeout=60).stdout)

    def estimate(st):
        return run(service.read(st, "alice", 2026, TODAY, env=ENV, transport=httpx.MockTransport(handler)))
    st = MemoryTax()
    run(st.set_profile(M.Profile("alice", "IT")))
    run(st.put_income("alice", M.Income("i1", 2026, "employment", 3000000)))
    run(st.put_item("alice", M.Item("t1", 2026, "transit_pass", 20000, date(2026, 5, 1), "confirmed", "person", confirmed_by="alice", confirmed_on=TODAY)))
    a = estimate(st)
    assert "relief_transit_pass" in a["skipped_unknown"] and not a["deductions_applied"]
    run(st.put_override("alice", M.Override("IT", 2026, "relief_transit_pass", "rate_bp", 1900)))
    b = estimate(st)
    assert "relief_transit_pass" not in b["skipped_unknown"] and [d["kind"] for d in b["deductions_applied"]] == ["transit_pass"] and b["custom"]["used"] is True


# ── joint filing: an opt-in of both partners; the household divisor needs the whole household's incomes ─────────

async def _couple(mode_a="joint", mode_b="joint", partner_a="bob", partner_b="alice"):
    st = MemoryTax()
    await st.set_profile(M.Profile("alice", "FR", mode_a, "couple", 2, partner=partner_a if mode_a == "joint" else ""))
    await st.set_profile(M.Profile("bob", "FR", mode_b, "couple", 2, partner=partner_b if mode_b == "joint" else ""))
    await st.put_income("alice", M.Income("i1", 2026, "employment", 6000000))
    await st.put_income("bob", M.Income("i2", 2026, "employment", 2000000))
    return st


def test_joint_opt_in_of_both_sends_both_incomes_and_the_parts_to_the_engine():
    async def go():
        seen = Seen()
        return await service.read(await _couple(), "alice", 2026, TODAY, env=ENV, transport=seen.transport), seen
    got, seen = run(go())
    assert got["state"] == "ok"
    p = seen.reqs[0]["params"]
    assert sorted(i["gross_cents"] for i in p["incomes"]) == [2000000, 6000000]
    assert p["household"] == {"situation": "couple", "members": 2}
    assert "filing_mode" not in p and "partner" not in json.dumps(got)       # the engine refuses unknown fields; no partner key is echoed


def test_default_is_separate_filings_own_income_only():
    async def go():
        seen = Seen()
        return await service.read(await _couple("individual", "individual"), "alice", 2026, TODAY, env=ENV, transport=seen.transport), seen
    got, seen = run(go())
    assert got["state"] == "ok" and [i["gross_cents"] for i in seen.reqs[0]["params"]["incomes"]] == [6000000]


def test_joint_without_the_partners_agreement_gives_no_number_and_reads_nothing():
    async def go():
        seen = Seen()
        # bob did not opt in; and a bob who names somebody else does not count either
        a = await service.read(await _couple(mode_b="individual"), "alice", 2026, TODAY, env=ENV, transport=seen.transport)
        b = await service.read(await _couple(partner_b="carol"), "alice", 2026, TODAY, env=ENV, transport=seen.transport)
        return a, b, seen
    a, b, seen = run(go())
    assert a["state"] == b["state"] == "needs_partner_consent"
    assert "liability_cents" not in a and seen.reqs == []


def test_clean_profile_joint_needs_a_couple_and_a_partner_and_separate_clears_it():
    assert M.clean_profile({"country": "FR", "filing_mode": "joint", "situation": "couple", "partner": "bob"})["partner"] == "bob"
    with pytest.raises(M.TaxError):
        M.clean_profile({"country": "FR", "filing_mode": "joint", "situation": "couple"})
    with pytest.raises(M.TaxError):
        M.clean_profile({"country": "FR", "filing_mode": "joint", "situation": "single", "partner": "bob"})
    assert M.clean_profile({"country": "FR", "partner": "bob"})["partner"] == ""
