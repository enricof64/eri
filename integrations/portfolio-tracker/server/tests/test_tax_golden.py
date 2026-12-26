# SPDX-License-Identifier: MPL-2.0
"""ERI Fiscale, the seam between the finance agent and the Rust engine, pinned per country with invented taxpayers (tests/fixtures/tax_golden/cases/*.json, regenerated from the
real engine by tests/fixtures/tax_golden/gen.py), and the rules that must hold whatever the numbers: a proposal never counts, only a person confirms, one person never reads
another's data, and no personal value reaches a log line or an error body. The NUMBERS belong to the Rust goldens; nothing here recomputes tax."""
import asyncio
import copy
import importlib.util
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
from finance_agent.tax import agentpacks, model as M, proposals, service
from finance_agent.tax.store import MemoryTax
from test_tax_caller import ENV, MARK, P, TODAY, ctx, do, run, switch_on, tx  # noqa: F401  (tx is a fixture)

FIX = Path(__file__).resolve().parent / "fixtures" / "tax_golden"
spec = importlib.util.spec_from_file_location("tax_golden_gen", FIX / "gen.py")
gen = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gen)
CASES = {f.stem: json.loads(f.read_text()) for f in sorted((FIX / "cases").glob("*.json"))}
ENGINE_BIN = os.environ.get("ERI_FINANCE_ENGINE_BIN") or ""
HAS_BIN = bool(ENGINE_BIN and (shutil.which(ENGINE_BIN) or Path(ENGINE_BIN).is_file()))


def canned(case):
    """The engine as a case recorded it: the same answer, whatever the request (the request is what is checked)."""
    return lambda body: {"schema": "eri.finance.engine/1", "ok": True, "op": "tax_estimate", "result": copy.deepcopy(case["engine_result"])}


def replay(case):
    inp = case["input"]
    st = run(gen.build(inp))
    rec = gen.Recorder(canned(case))
    got = run(service.read(st, inp.get("person", "alice"), inp["tax_year"], date.fromisoformat(inp["today"]), env=ENV, transport=rec.transport))
    return st, rec, got


def test_there_is_a_case_for_each_country_and_the_no_pack_mode():
    assert {c["input"]["profile"]["country"] for c in CASES.values()} >= {"IT", "FR", "XB"} and len(CASES) >= 4


@pytest.mark.parametrize("name", sorted(CASES))
def test_the_request_and_the_shaped_answer_are_the_goldens(name):
    case = CASES[name]
    _, rec, got = replay(case)
    assert gen.describe(rec.reqs[0], {o["rule"] for o in case["input"].get("overrides", [])}) == case["request"]
    assert json.loads(json.dumps(got)) == case["expect"]
    assert got["estimate"] is True and got["disclaimer"] == "estimate, not tax advice" and got["state"] == "ok" and got["informational"] is True
    assert "alice" not in json.dumps(case["request"])                                                            # the person's key never travels to the engine


@pytest.mark.parametrize("name", sorted(CASES))
def test_only_confirmed_items_are_confirmed_in_the_request_and_a_set_aside_one_is_not_sent(name):
    case = CASES[name]
    _, rec, _ = replay(case)
    want = [(i["kind"], i["state"]) for i in case["input"].get("items", []) if i["state"] != "dismissed"]
    assert [(d["kind"], d["state"]) for d in rec.reqs[0]["declared"]] == want
    assert all(d["state"] != "confirmed" for d, i in zip(rec.reqs[0]["declared"], [i for i in case["input"].get("items", []) if i["state"] != "dismissed"]) if i["state"] == "proposed")


def test_the_candidates_goldens_say_what_counts_and_what_does_not():
    for name in ("it-employee-refund", "fr-couple-donations"):
        case = CASES[name]
        st = run(gen.build(case["input"]))
        replies = iter(case["candidates_replies"])
        rec = gen.Recorder(lambda body: {"schema": "eri.finance.engine/1", "ok": True, "op": "tax_estimate", "result": copy.deepcopy(next(replies))})
        got = run(proposals.candidates(st, "alice", proposals.clean(case["candidates"]), date.fromisoformat(case["input"]["today"]), env=ENV, transport=rec.transport))
        assert json.loads(json.dumps(got)) == case["expect_candidates"]
        assert got["proposals_only"] is True and got["state"] == "ok" and all(c["citation"]["as_of"] for c in got["candidates"])
        assert all(c["effect_on_estimate"] is None for c in got["candidates"] if not c["counts_in_estimate"])
        assert [d["base_cents"] for d in rec.reqs[1]["declared"]][-1] == case["candidates"]["amount_cents"] and rec.reqs[0]["declared"] != rec.reqs[1]["declared"]       # the what-if rides the request only
        assert [i["id"] for i in case["input"]["items"]] == [i.id for i in run(st.items("alice"))]                  # and was never stored


@pytest.mark.skipif(not HAS_BIN, reason="ERI_FINANCE_ENGINE_BIN is not set: the goldens are held to the real engine only where the binary exists")
@pytest.mark.parametrize("name", sorted(CASES))
def test_the_real_engine_still_answers_what_the_golden_recorded(name):
    case = CASES[name]
    inp = case["input"]
    st = run(gen.build(inp))
    rec = gen.Recorder(gen.real_engine(ENGINE_BIN))
    got = run(service.read(st, inp.get("person", "alice"), inp["tax_year"], date.fromisoformat(inp["today"]), env=ENV, transport=rec.transport))
    assert gen.describe(rec.reqs[0], {o["rule"] for o in inp.get("overrides", [])}) == case["request"]
    assert rec.replies[0]["result"] == case["engine_result"], "the engine's answer moved: regenerate with tests/fixtures/tax_golden/gen.py after reading the diff"
    assert json.loads(json.dumps(got)) == case["expect"]


# ── a proposal never counts, for every entry of every catalogue ───────────────────────────────────────────

def catalogue_entries():
    out = []
    for country in ("IT", "FR"):
        doc = agentpacks.load(country, 2026, {})
        out += [(country, e["id"], e["kind"]) for e in doc["catalogue"]]
    return out


@pytest.mark.parametrize("country,entry,kind", catalogue_entries(), ids=lambda v: str(v))
def test_a_card_proposes_every_entry_and_none_of_them_counts_or_can_be_confirmed_by_a_card(country, entry, kind):
    st = MemoryTax()
    run(st.set_profile(M.Profile("alice", country)))
    args = {"tax_year": 2026, "kind": kind, "base_cents": 10000, "paid_on": "2026-04-01", "rule_ref": entry, "source_ref": "tx_1"}
    do("tax_item_propose", st, args, actor="agent_card")
    (it,) = run(st.items("alice"))
    assert (it.state, it.proposed_by, it.confirmed_by, it.rule_ref, it.pack_version, it.pack_as_of) == ("proposed", "agent", "", entry, 1, "2026-12-23")
    rec = gen.Recorder(lambda body: {"ok": False, "error": {"code": "busy"}})
    run(service.read(st, "alice", 2026, TODAY, env=ENV, transport=rec.transport))
    assert [d["state"] for d in rec.reqs[0]["declared"]] == ["proposed"]                                      # sent as a proposal: the engine counts only `confirmed`
    for name in ("tax_item_confirm", "tax_item_add", "tax_item_reopen"):
        with pytest.raises(OpError):
            do(name, st, {"id": it.id} if name != "tax_item_add" else args, actor="agent_card")
    assert run(st.items("alice"))[0].state == "proposed"
    do("tax_item_confirm", st, {"id": it.id})                                                                   # only the person
    assert run(st.items("alice"))[0].confirmed_by == "alice"


def test_one_person_does_not_see_that_another_was_proposed_the_same_expense():
    st = MemoryTax()
    for who in ("alice", "bob"):
        run(st.set_profile(M.Profile(who, "IT")))
    args = {"tax_year": 2026, "kind": "health_expenses", "base_cents": 12000, "paid_on": "2026-03-01", "rule_ref": "health_expenses", "source_ref": "tx_9"}
    do("tax_item_propose", st, args, actor="agent_card")
    req = proposals.clean({"tax_year": 2026, "tags": ["health"], "amount_cents": 12000, "paid_on": "2026-03-01", "source_ref": "tx_9"})
    a = run(proposals.candidates(st, "alice", req, TODAY, env={}))
    b = run(proposals.candidates(st, "bob", req, TODAY, env={}))
    assert a["candidates"][0]["already_on_list"] == "proposed" and "already_on_list" not in b["candidates"][0]


# ── no personal value reaches a log line or an error body ─────────────────────────────────────────────────

def test_a_marker_planted_in_every_free_field_never_reaches_a_log_or_an_error_body(tx, caplog):  # noqa: F811
    c, st, _ = tx
    ha = switch_on(c)
    bodies = []
    with caplog.at_level(logging.DEBUG):
        for op, args in (("tax_profile_set", {"country": "IT", "region": MARK}), ("tax_profile_set", {"country": MARK}), ("tax_profile_set", {"country": "IT", "zone": "zone1"}),
                         ("tax_income_set", {"tax_year": 2026, "kind": MARK, "gross_cents": 5}), ("tax_income_set", {"tax_year": 2026, "kind": "employment", "gross_cents": 5, "regime": MARK}),
                         ("tax_payment_add", {"tax_year": 2026, "paid_on": MARK, "kind": "balance", "cents": 5}), ("tax_item_add", {"tax_year": 2026, "kind": "x", "base_cents": 5, "evidence_ref": MARK}),
                         ("tax_item_add", {"tax_year": 2026, "kind": "x", "base_cents": 5, "rule_ref": MARK + "!"}), ("tax_item_propose", {"tax_year": 2026, "kind": "health_expenses", "base_cents": 5, "rule_ref": MARK}),
                         ("tax_item_confirm", {"id": MARK}), ("tax_override_set", {"country": "IT", "tax_year": 2026, "rule": MARK, "field": "rate_bp", "value": 1}),
                         ("tax_override_set", {"country": "IT", "tax_year": 2026, "rule": "irpef_brackets", "field": MARK, "value": 1}), ("tax_custom_flat_set", {"country": "XB", "tax_year": 2026, "rate_bp": 5, "currency": MARK})):
            for via in ("screen", "card"):
                r = c.post(P + "/cashflow/tax/write", json={"operation": op, "args": args, "via": via}, headers=ha)
                bodies.append(r.text)
                r = c.post(P + "/cashflow/tax/prepare", json={"operation": op, "args": args, "via": via}, headers=ha)
                bodies.append(r.text)
        for body in ({"tax_year": 2026, "tags": [MARK], "amount_cents": 5}, {"tax_year": 2026, "tags": ["health"], "amount_cents": 5, "source_ref": MARK + " x"}, {"tax_year": 2026, "tags": ["health"], "amount_cents": 5, "evidence_ref": MARK}):
            bodies.append(c.post(P + "/cashflow/tax/candidates", json=body, headers=ha).text)
        bodies.append(c.get(P + "/cashflow/tax?year=2026", headers=ha).text)
    assert MARK not in caplog.text, "a value reached a log line"
    refusals = [b for b in bodies if '"detail"' in b]
    assert len(refusals) >= 10, "the sweep must hit the refusal paths"
    assert not [b for b in refusals if MARK in b], "a refusal echoed what the person typed"
    assert "alice" not in " ".join(r.getMessage() for r in caplog.records if r.name.startswith("finance-agent.tax"))
