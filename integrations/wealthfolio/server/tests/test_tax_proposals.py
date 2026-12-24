# SPDX-License-Identifier: MPL-2.0
"""ERI Fiscale, the tax agent as a PROPOSAL generator (docs/dev/eri-finance-cashflow.md 27.10-27.11): the catalogues in `tax-packs/agents/`, the candidates for an expense,
the effect on the estimate as a «what if» that is never stored, and the rule that an agent card proposes only what the catalogue lists and that a proposal counts for nothing
until a person confirms it. Invented taxpayers only."""
import copy
import json
import logging
import os
import shutil
import subprocess
from datetime import date
from pathlib import Path

import httpx
import pytest

from finance_agent.plan.opsbase import OpError
from finance_agent.tax import agentpacks, model as M, packs, proposals, service
from finance_agent.tax.store import MemoryTax
from test_tax_caller import CANNED, ENV, FLAGS, ITEM, MARK, P, TODAY, Seen, ctx, do, run, switch_on, taxpayer, tx  # noqa: F401  (tx is a fixture)

REQ = {"tax_year": 2026, "tags": ["health"], "amount_cents": 12000, "paid_on": "2026-03-01", "source_ref": "tx_9"}


def engine_that_counts(base_balance=193453, per_item=-2000):
    """A fake engine: every confirmed item lowers the balance by `per_item` (it never reads a proposal), so a «what if» is visible and a stored item is too."""
    seen = Seen()

    def handler(req):
        body = json.loads(req.content)
        seen.reqs.append(body)
        n = sum(1 for d in body["params"]["declared"] if d["state"] == "confirmed")
        r = copy.deepcopy(CANNED)
        r["result"]["balance_cents"] = {k: base_balance + per_item * n for k in ("low", "expected", "high")}
        r["result"]["liability_cents"] = {k: 693453 + per_item * n for k in ("low", "expected", "high")}
        return httpx.Response(200, json=r)
    seen.transport = httpx.MockTransport(handler)
    return seen


# ── the catalogues ───────────────────────────────────────────────────────────────────────────────────────

def test_the_catalogues_load_by_country_and_year_and_nothing_else():
    it, fr = agentpacks.load("IT", 2026, {}), agentpacks.load("FR", 2026, {})
    assert it["country"] == "IT" and fr["country"] == "FR" and it["language"] == "en"
    assert agentpacks.load("IT", 2025, {}) is None and agentpacks.load("XX", 2026, {}) is None and agentpacks.load("../", 2026, {}) is None
    assert agentpacks.load("IT", 2026, {"FINANCE_TAX_PACKS_DIR": "/nonexistent-dir-xyz"}) is None
    assert packs.shipped("IT", 2026, {}) and not [p for p in packs.shipped("IT", 2026, {}) if "catalogue" in p]       # the agents' folder is not a country's pack folder


def test_candidates_are_ranked_by_overlap_then_how_sure_then_id_and_tags_are_validated():
    it = agentpacks.load("IT", 2026, {})
    assert [e["id"] for e in agentpacks.rank(it, ["health"])] == ["health_expenses"]
    got = [e["id"] for e in agentpacks.rank(it, ["donation_charity", "pension_fund"])]
    assert got[:2] == ["gift_third_sector", "gift_third_sector_deduction"] or set(got) >= {"gift_third_sector", "pension_fund_contributions"}
    assert got == [e["id"] for e in agentpacks.rank(it, ["pension_fund", "donation_charity"])]                         # the order never depends on the order of the tags
    assert agentpacks.rank(it, ["no_such_tag"]) == []
    for bad in ([], "health", ["Health"], [1], ["a"] * 13):
        with pytest.raises(ValueError):
            agentpacks.clean_tags(bad)


def test_a_candidate_carries_the_citation_its_date_the_checklist_and_says_when_it_counts_for_nothing():
    it = agentpacks.load("IT", 2026, {})
    c = agentpacks.view(it, agentpacks.entry(it, "health_expenses"), evidence_linked=False)
    assert c["citation"] == {"text": "art. 15(1)(c) TUIR", "verified": False, "as_of": "2026-12-23", "catalogue_version": 1}
    assert c["counts_in_estimate"] is True and c["evidence_linked"] is False and c["evidence_checklist"] and c["conditions"] and c["confidence"] == "verified"
    assert {"no_itemised_receipt", "cash_private_visits"} <= set(it["pitfalls"][0:0] or []) | {p["id"] for p in it["pitfalls"]} and len(c["pitfalls"]) == 3
    nm = agentpacks.view(it, agentpacks.entry(it, "university_expenses"), evidence_linked=True)
    assert nm["counts_in_estimate"] is False and "counts for nothing" in nm["note"] and nm["confidence"] == "unknown"
    pend = agentpacks.view(it, agentpacks.entry(it, "home_renovation"), evidence_linked=True)
    assert pend["pending_law"]["note"] and agentpacks.general_pitfalls(it)


# ── the candidates for an expense ─────────────────────────────────────────────────────────────────────────

def test_the_effect_is_a_what_if_that_is_never_stored_and_a_not_modelled_candidate_has_none():
    st = run(taxpayer())
    s = engine_that_counts()
    got = run(proposals.candidates(st, "alice", proposals.clean({**REQ, "tags": ["health", "university"]}), TODAY, env=ENV, transport=s.transport))
    assert got["state"] == "ok" and got["proposals_only"] is True and got["estimate"] is True and got["disclaimer"] == "estimate, not tax advice" and got["country"] == "IT"
    by = {c["entry"]: c for c in got["candidates"]}
    assert by["health_expenses"]["effect_on_estimate"] == {"balance_delta_cents": -2000, "liability_delta_cents": -2000, "balance_before_cents": 191453, "balance_after_cents": 189453,
                                                           "reading": "a lower balance to pay"} or by["health_expenses"]["effect_on_estimate"]["balance_delta_cents"] == -2000
    assert by["university_expenses"]["effect_on_estimate"] is None and by["university_expenses"]["counts_in_estimate"] is False
    assert got["catalogue"] == {"version": 1, "as_of": "2026-12-23", "notice": got["catalogue"]["notice"]}
    hypo = [r for r in s.reqs if any(d["base_cents"] == 12000 for d in r["params"]["declared"])]
    assert len(hypo) == 1 and [d["state"] for d in hypo[0]["params"]["declared"] if d["base_cents"] == 12000] == ["confirmed"]
    assert [i.id for i in run(st.items("alice"))] == ["t1", "t2", "t3"] and all(d["base_cents"] != 12000 for r in s.reqs[:1] for d in r["params"]["declared"])   # nothing was stored


def test_no_profile_no_catalogue_no_engine_and_an_item_already_on_the_list():
    s = engine_that_counts()
    assert run(proposals.candidates(MemoryTax(), "alice", proposals.clean(REQ), TODAY, env=ENV, transport=s.transport))["state"] == "needs_profile" and not s.reqs
    st = run(taxpayer("XB"))
    assert run(proposals.candidates(st, "alice", proposals.clean(REQ), TODAY, env=ENV, transport=s.transport))["state"] == "no_catalogue"
    st = run(taxpayer())
    got = run(proposals.candidates(st, "alice", proposals.clean(REQ), TODAY, env={}))
    c = got["candidates"][0]
    assert got["state"] == "ok" and c["effect_on_estimate"] is None and c["effect_state"] == "unavailable"         # no engine: the candidate is still shown, with no figure
    do("tax_item_propose", st, {"tax_year": 2026, "kind": "health_expenses", "base_cents": 12000, "paid_on": "2026-03-01", "rule_ref": "health_expenses", "source_ref": "tx_9"}, actor="agent_card")
    got = run(proposals.candidates(st, "alice", proposals.clean(REQ), TODAY, env=ENV, transport=s.transport))
    assert got["candidates"][0]["already_on_list"] == "proposed"


def test_the_request_is_validated_without_echoing_a_value():
    for bad in ({"tags": ["health"], "amount_cents": 0, "tax_year": 2026}, {"tags": ["health"], "amount_cents": 5, "tax_year": 2026, "paid_on": "2025-01-01"},
                {"tags": ["health"], "amount_cents": 5, "tax_year": 2026, "who": MARK}, {"tags": [MARK], "amount_cents": 5, "tax_year": 2026}, {"tags": ["health"], "tax_year": 2026}):
        with pytest.raises(M.TaxError) as e:
            proposals.clean(bad)
        assert MARK not in str(e.value)


# ── an agent card proposes only what the catalogue lists ─────────────────────────────────────────────────────

CARD = {"tax_year": 2026, "kind": "health_expenses", "base_cents": 12000, "paid_on": "2026-03-01", "rule_ref": "health_expenses", "source_ref": "tx_9"}


def test_a_card_proposes_from_the_catalogue_and_the_provenance_is_written_by_the_server():
    st = MemoryTax()
    run(st.set_profile(M.Profile("alice", "IT")))
    do("tax_item_propose", st, {**CARD, "pack_version": 99, "pack_as_of": "2000-01-01"}, actor="agent_card")           # whatever the card says about the version is ignored
    (it,) = run(st.items("alice"))
    assert (it.state, it.proposed_by, it.rule_ref, it.pack_version, it.pack_as_of, it.confirmed_by) == ("proposed", "agent", "health_expenses", 1, "2026-12-23", "")
    for bad in ({"rule_ref": "made_up_deduction"}, {"rule_ref": ""}, {"kind": "school_expenses"}, {"rule_ref": "university_expenses"}):
        with pytest.raises(OpError):
            do("tax_item_propose", st, {**CARD, "base_cents": 777, **bad}, actor="agent_card")
    assert len(run(st.items("alice"))) == 1
    with pytest.raises(OpError):                                                                                    # no profile, no country, no catalogue: no proposal
        do("tax_item_propose", MemoryTax(), CARD, actor="agent_card")
    run(st.set_profile(M.Profile("alice", "XB")))
    with pytest.raises(OpError):
        do("tax_item_propose", st, {**CARD, "base_cents": 5}, actor="agent_card")
    do("tax_item_add", st, {**CARD, "kind": "my_own_kind", "rule_ref": "", "base_cents": 31}, actor="person")       # the person on their own screen is not held to the catalogue
    assert any(i.kind == "my_own_kind" and i.state == "confirmed" for i in run(st.items("alice")))


def test_a_proposal_changes_no_number_until_the_person_confirms():
    st = run(taxpayer())
    s = engine_that_counts()
    before = run(service.read(st, "alice", 2026, TODAY, env=ENV, transport=s.transport))["balance_cents"]["expected"]
    do("tax_item_propose", st, CARD, actor="agent_card")
    after = run(service.read(st, "alice", 2026, TODAY, env=ENV, transport=s.transport))
    assert after["balance_cents"]["expected"] == before and [d["state"] for d in s.reqs[-1]["params"]["declared"]].count("confirmed") == 1
    item_id = M.item_id(2026, "health_expenses", 12000, "2026-03-01", "tx_9")
    do("tax_item_confirm", st, {"id": item_id})
    done = run(service.read(st, "alice", 2026, TODAY, env=ENV, transport=s.transport))
    assert done["balance_cents"]["expected"] == before - 2000 and [d["state"] for d in s.reqs[-1]["params"]["declared"]].count("confirmed") == 2


# ── the route ─────────────────────────────────────────────────────────────────────────────────────────────

def test_the_candidates_route_is_gated_per_person_and_reads_nothing_of_anybody_else(tx):  # noqa: F811
    c, st, seen = tx
    body = {"tax_year": 2026, "tags": ["health"], "amount_cents": 12000, "paid_on": "2026-03-01", "source_ref": "tx_9"}
    assert c.post(P + "/cashflow/tax/candidates", json=body).status_code == 404
    ha, hb = switch_on(c), switch_on(c, "bob")
    assert c.post(P + "/cashflow/tax/candidates", json=body, headers=ha).json()["state"] == "needs_profile"
    assert c.post(P + "/cashflow/tax/write", json={"operation": "tax_profile_set", "args": {"country": "IT"}}, headers=ha).status_code == 200
    got = c.post(P + "/cashflow/tax/candidates", json=body, headers=ha).json()
    assert got["state"] == "ok" and got["candidates"][0]["entry"] == "health_expenses" and got["candidates"][0]["effect_on_estimate"] is not None
    assert run(st.plan_tax.items("alice")) == []                                                                        # a read: nothing was written
    assert c.post(P + "/cashflow/tax/candidates", json=body, headers=hb).json()["state"] == "needs_profile"            # bob has no profile of his own: alice's is not his
    assert c.post(P + "/cashflow/tax/candidates", json={**body, "tags": []}, headers=ha).status_code == 422
    assert c.post(P + "/cashflow/tax/candidates", json={**body, "extra": 1}, headers=ha).status_code == 422
    assert c.post(P + "/cashflow/tax/candidates", json={**body, "paid_on": "2025-03-01"}, headers=ha).status_code == 422
    assert not [p for p in c.get("/openapi.json").json()["paths"] if "cashflow" in p]


def test_the_whole_flow_by_card_then_screen_and_no_value_reaches_a_log_line(tx, caplog):  # noqa: F811
    c, st, seen = tx
    ha = switch_on(c)
    with caplog.at_level(logging.DEBUG):
        c.post(P + "/cashflow/tax/write", json={"operation": "tax_profile_set", "args": {"country": "IT"}}, headers=ha)
        c.post(P + "/cashflow/tax/candidates", json={"tax_year": 2026, "tags": ["health"], "amount_cents": 12345, "paid_on": "2026-03-01", "source_ref": MARK, "evidence_ref": MARK}, headers=ha)
        r = c.post(P + "/cashflow/tax/write", json={"operation": "tax_item_propose", "args": {**CARD, "source_ref": MARK, "evidence_ref": MARK}, "via": "card"}, headers=ha)
        assert r.status_code == 200
        iid = M.item_id(2026, "health_expenses", 12000, "2026-03-01", MARK)
        assert c.post(P + "/cashflow/tax/write", json={"operation": "tax_item_confirm", "args": {"id": iid}, "via": "card"}, headers=ha).status_code == 403
        assert c.post(P + "/cashflow/tax/write", json={"operation": "tax_item_confirm", "args": {"id": iid}}, headers=ha).status_code == 200
        c.get(P + "/cashflow/tax?year=2026", headers=ha)
    logged = " ".join(r.getMessage() for r in caplog.records)
    assert MARK not in logged and "12345" not in logged and "12000" not in logged and "health_expenses" not in " ".join(r.getMessage() for r in caplog.records if r.name.startswith("finance-agent.tax"))
    (it,) = run(st.plan_tax.items("alice"))
    assert (it.state, it.proposed_by, it.confirmed_by, it.rule_ref, it.pack_version) == ("confirmed", "agent", "alice", "health_expenses", 1)


ENGINE_BIN = os.environ.get("ERI_FINANCE_ENGINE_BIN") or ""


@pytest.mark.skipif(not (ENGINE_BIN and shutil.which(ENGINE_BIN) or Path(ENGINE_BIN).is_file()), reason="ERI_FINANCE_ENGINE_BIN is not set")
@pytest.mark.parametrize("country,year,tag", [("IT", 2026, "health"), ("FR", 2026, "donation_association")])
def test_the_real_engine_prices_the_what_if_and_the_catalogue_kinds_are_the_ones_it_reads(country, year, tag):
    def handler(req):
        return httpx.Response(200, content=subprocess.run([ENGINE_BIN, "run"], input=req.content, capture_output=True, timeout=60).stdout)
    st = MemoryTax()
    run(st.set_profile(M.Profile("alice", country)))
    run(st.put_income("alice", M.Income("i1", year, "employment", 4000000, withheld_cents=300000)))
    got = run(proposals.candidates(st, "alice", proposals.clean({"tax_year": year, "tags": [tag], "amount_cents": 100000, "paid_on": f"{year}-05-01"}), TODAY, env=ENV, transport=httpx.MockTransport(handler)))
    top = got["candidates"][0]
    assert top["counts_in_estimate"] is True and top["effect_on_estimate"]["balance_delta_cents"] < 0, "a modelled candidate must lower the balance in the real engine"
    assert run(st.items("alice")) == []
