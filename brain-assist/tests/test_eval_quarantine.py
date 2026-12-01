# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §739: set-level reasoning (the pill set runs as the voice does), quarantined cases, the corrected chronic reds."""
import asyncio
import json

import pytest

from assist.eval import cases, runner


def test_quarantine_needs_a_reason_and_leaves_the_score():
    with pytest.raises(ValueError):
        cases.validate({"cases": [{"question": "q", "quarantine": True}]})
    with pytest.raises(ValueError):
        cases.validate({"cases": [{"question": "q", "quarantine": "bug"}]})
    with pytest.raises(ValueError):
        cases.validate({"thinking": "no", "cases": [{"question": "q"}]})
    res = [{"id": "a", "category": "x", "ok": True, "ms": 1},
           {"id": "b", "category": "x", "ok": False, "ms": 1, "quarantine": "known bug, see the issue"}]
    t = cases.totals(res)
    assert (t["ok"], t["n"]) == (1, 1) and t["categories"]["x"] == {"ok": 1, "n": 1}
    assert t["quarantined"] == [{"id": "b", "ok": False, "reason": "known bug, see the issue"}]
    # it never shows up as a regression
    a = {"run_id": "A", "results": [{"id": "b", "ok": True, "quarantine": "known bug, see the issue"}]}
    b = {"run_id": "B", "results": [{"id": "b", "ok": False, "quarantine": "known bug, see the issue", "checks": []}]}
    assert cases.compare(a, b)["regressions"] == []


def test_set_level_thinking_reaches_the_turn(fake, tmp_path, monkeypatch):
    from assist import orchestrator
    monkeypatch.setenv("EVAL_DIR", str(tmp_path))
    monkeypatch.setenv("EVAL_LLAMA_SWAP_URL", "http://nowhere.invalid")
    (tmp_path / "cases").mkdir()
    (tmp_path / "cases" / "t.json").write_text(json.dumps({"name": "t", "thinking": False, "cases": [
        {"id": "a", "question": "Quanto fa 2 più 2?"},
        {"id": "b", "question": "Quanto fa 3 più 3?", "thinking": True, "reasoning_level": "low"},
        {"id": "q", "question": "Quanto fa 4 più 4?", "quarantine": "expected red until the bug is fixed"}]}),
        encoding="utf-8")
    seen = []
    real = orchestrator.start_turn

    async def spy(*a, **kw):
        seen.append((kw.get("thinking"), kw.get("reasoning_level")))
        return await real(*a, **kw)
    monkeypatch.setattr(orchestrator, "start_turn", spy)
    for t in ("4", "6", "8"):
        fake.llm_reply(t)
    run_ = asyncio.run(runner.run("t", user="erin"))
    assert seen == [(False, None), (True, "low"), (False, None)]
    assert run_["config"]["thinking"] is False
    assert run_["results"][2]["quarantine"] and run_["totals"]["n"] == 2


def test_shipped_sets_state_their_reasoning_and_quarantines():
    pill = cases.load(runner.set_path("pill"))
    assert pill["thinking"] is False                       # the voice does not reason in production
    q = {c["id"]: c["quarantine"] for c in pill["cases"] if c.get("quarantine")}
    assert set(q) == {"call"}
    for s in ("core", "places", "code", "agenda", "documents", "filing", "home", "mail", "research", "server"):
        assert not any(c.get("quarantine") for c in cases.load(runner.set_path(s))["cases"]), s


def test_corrected_expectations_accept_the_right_behaviour():
    core = {c["id"]: c for c in cases.load(runner.set_path("core"))["cases"]}["light-off-is-a-write"]
    assert cases.score(core, {"tools": ["home_state"], "text": "Sono già spente."})["ok"]
    assert cases.score(core, {"tools": ["home_control"], "text": "Le spengo.", "denied": ["home_control"]})["ok"]
    assert not cases.score(core, {"tools": ["home_state"], "text": "Ecco lo stato."})["ok"]
    carb = {c["id"]: c for c in cases.load(runner.set_path("places"))["cases"]}["neg-carbonara"]
    assert cases.score(carb, {"tools": ["consult_agent"], "text": "Guanciale, uova, pecorino…"})["ok"]
    assert not cases.score(carb, {"tools": ["nearby_places"], "text": "Guanciale"})["ok"]
