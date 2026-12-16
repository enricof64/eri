# SPDX-License-Identifier: MPL-2.0
"""SPEC 943.6.3: the LLM categoriser (fake model), tiers, closed set, privacy of what the model sees, corrections become rules."""
from datetime import datetime, timedelta, timezone

import pytest
from plan_b34_support import ptx, run

from finance_agent.plan import categoriser as C
from finance_agent.plan import rules as R

CATS = {"Food": "groceries and restaurants", "Fun": "leisure"}
NOW = datetime(2026, 3, 10, tzinfo=timezone.utc)


def fake(answers, calls):
    async def llm(req):
        calls.append(req)
        return [a for a in answers if a["key"] in {i["key"] for i in req["items"]}]
    return llm


def test_closed_set_threshold_and_what_the_model_sees():
    txs = [ptx(1, "2026-03-01", -1234.56, "EXAMPLEMART", account="acc-secret", merchant="EXAMPLEMART"),
           ptx(2, "2026-03-02", -9.99, "ACME GYM", merchant="ACME GYM"), ptx(3, "2026-03-03", -5.0, "ODDSHOP", merchant="ODDSHOP")]
    calls = []
    ans = [{"key": "EXAMPLEM", "category": "Food", "confidence": 0.9, "rationale": "shop"},
           {"key": "ACME GYM", "category": "Fun", "confidence": 0.4, "runner_up": "Food"},
           {"key": "ODDSHOP", "category": "Invented", "confidence": 0.99}]
    out = run(C.suggest(txs, [], CATS, fake(ans, calls), True))
    assert out["EXAMPLEM"].category == "Food" and out["EXAMPLEM"].state == "open"
    assert out["ACME GYM"].category == "" and out["ACME GYM"].state == "below_threshold" and out["ACME GYM"].runner_up == "Fun"
    assert "ODDSHOP" not in out                                              # outside the closed list: discarded
    sent = str(calls)
    assert "1234" not in sent and "acc-secret" not in sent and "2026-03" not in sent and "over 1000" in sent


def test_non_local_model_refused_and_no_model_means_nothing():
    with pytest.raises(C.NotLocalModel):
        run(C.suggest([ptx(1, "2026-03-01", -1, merchant="X")], [], CATS, fake([], []), False))
    assert run(C.suggest([ptx(1, "2026-03-01", -1, merchant="X")], [], CATS, None, True)) == {}


def test_model_not_called_for_keys_a_rule_or_the_person_covers_and_cached_once():
    txs = [ptx(1, "2026-03-01", -5, merchant="EXAMPLEMART"), ptx(2, "2026-03-01", -5, merchant="ACME GYM"), ptx(3, "2026-03-01", -5, merchant="OWNED")]
    rule = R.Rule(1, "a", "Food", R.validate({"merchant": "EXAMPLEMART"}))
    calls = []
    ans = [{"key": "ACME GYM", "category": "Fun", "confidence": 0.8}]
    cache = {}
    run(C.suggest(txs, [rule], CATS, fake(ans, calls), True, cache, own={"3": "Fun"}))
    assert [i["key"] for i in calls[0]["items"]] == ["ACME GYM"]
    run(C.suggest(txs, [rule], CATS, fake(ans, calls), True, cache, own={"3": "Fun"}))
    assert len(calls) == 1                                                    # the same merchant is classified once


def test_correction_proposes_a_rule_with_preview_and_a_band_when_two_categories():
    txs = [ptx(i, "2026-03-05", -20, merchant="EXAMPLEMART", category="Other") for i in range(4)]
    p = C.propose_rule("EXAMPLEM", "Food", NOW, [], txs, [], amount_cents=-2000)
    assert p.mode == "apply" and p.conditions == {"merchant": "EXAMPLEM"} and p.preview["matched"] == 4
    hist = [C.Correction("EXAMPLEM", "Fun", NOW - timedelta(days=90))]
    p2 = C.propose_rule("EXAMPLEM", "Food", NOW, hist, txs, [], amount_cents=-2000)
    assert "all" in p2.conditions and p2.mode == "apply"                       # old contradiction: a band, not ask
    assert p2.conditions["all"][1]["amount"] == {"min": 16.0, "max": 24.0}


def test_two_contradicting_corrections_in_30_days_make_ask_me():
    txs = [ptx(1, "2026-03-05", -20, merchant="EXAMPLEMART")]
    hist = [C.Correction("EXAMPLEM", "Fun", NOW - timedelta(days=10))]
    p = C.propose_rule("EXAMPLEM", "Food", NOW, hist, txs, [], amount_cents=-2000)
    assert p.mode == "ask" and "ask each time" in p.why
    same = C.propose_rule("EXAMPLEM", "Food", NOW, [C.Correction("EXAMPLEM", "Food", NOW - timedelta(days=1))], txs, [])
    assert same.mode == "apply"
