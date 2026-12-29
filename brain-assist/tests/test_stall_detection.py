# SPDX-License-Identifier: MPL-2.0
# ruff: noqa: F811
"""Stall detection in a crew's review loop: the same objection N times -> ONE escalation -> one more identical failure fails
the run with a report. Flag off = unchanged. Consult sub-turns are faked: no model."""
import asyncio
from types import SimpleNamespace

import pytest

from assist import stall
from assist.agents import consult
from assist.crews import gate, runner
from assist.errors import ApiError

from test_crews import PA, ids, mk_crew, world  # noqa: F401  (fixtures)

SAME = "CHANGES: the parser still accepts empty input, add the rejection and a test"
SAME2 = "CHANGES: parser still accepts empty input - add the rejection plus a test"      # reworded: same approach
OTHER = "CHANGES: the docstring of the module is missing"


def turns(monkeypatch, verdicts):
    calls, rv = [], list(verdicts)

    async def sub(p, a, text, **kw):
        calls.append({"agent": a["name"], "text": text})
        out = "ok " + a["name"]
        if a["name"] == "Reviewer":
            out = rv.pop(0) if len(rv) > 1 else rv[0]
        return SimpleNamespace(text=out, steps=[{"kind": "tool"}], sources=[])
    monkeypatch.setattr(consult, "_sub_turn", sub)
    return calls


def loop_crew(client, ids, rounds=3):
    return mk_crew(client, ids, flow={"type": "review_loop", "steps": ["planner", "writer", "reviewer"], "max_rounds": rounds})


def go(crew, tid="st1"):
    box = {}
    try:
        asyncio.run(runner.run(PA, crew, "goal", tid, save=lambda m, s: box.update(meta=m)))
    except ApiError as e:
        return box.get("meta") or {}, e
    return box.get("meta") or {}, None


def test_words_group_rewordings_and_keep_different_failures_apart():
    a, b, c = stall.words(SAME), stall.words(SAME2), stall.words(OTHER)
    assert stall.similar(a, b) and not stall.similar(a, c)
    t = stall.Tracker(n=2)
    k1, n1 = t.observe("crew:x", SAME)
    k2, n2 = t.observe("crew:x", SAME2)
    k3, n3 = t.observe("crew:x", OTHER)
    assert k1 == k2 and (n1, n2, n3) == (1, 2, 1) and k3 != k1 and t.stalled(n2) and not t.stalled(n3)
    assert t.observe("crew:other", SAME)[1] == 1                                   # another subject counts on its own


def test_prior_failures_from_elsewhere_count_and_a_broken_lookup_is_no_history():
    t = stall.Tracker(n=3, prior=lambda s, k: 2)
    assert t.stalled(t.observe("crew:x", SAME)[1])
    t = stall.Tracker(n=3, prior=lambda s, k: 1 / 0)
    assert t.observe("crew:x", SAME)[1] == 1


def test_flag_and_limits(monkeypatch):
    monkeypatch.delenv("CREW_STALL_DETECTION", raising=False)
    assert not stall.enabled() and stall.threshold() == 2 and stall.escalation() == "strategy"
    monkeypatch.setenv("CREW_STALL_DETECTION", "on")
    monkeypatch.setenv("CREW_STALL_AFTER", "99")
    monkeypatch.setenv("CREW_STALL_ESCALATION", "ask")
    assert stall.enabled() and stall.threshold() == 10 and stall.escalation() == "ask"


def test_flag_off_runs_every_round_as_before(world, client, ids, monkeypatch):
    monkeypatch.delenv("CREW_STALL_DETECTION", raising=False)
    calls = turns(monkeypatch, [SAME, SAME, SAME])
    meta, err = go(loop_crew(client, ids))
    assert err is None and [c["agent"] for c in calls].count("Writer") == 3 and "stall" not in meta


def test_one_escalation_then_failure_with_a_report(world, client, ids, monkeypatch):
    monkeypatch.setenv("CREW_STALL_DETECTION", "on")
    calls = turns(monkeypatch, [SAME, SAME2, SAME])
    meta, err = go(loop_crew(client, ids))
    writers = [c["text"] for c in calls if c["agent"] == "Writer"]
    assert err is not None and err.code == "crews.stalled" and "Stalled" in str(err.message) and "empty input" in str(err.message)
    assert len(writers) == 3
    assert "Do NOT repeat it" not in writers[1] and "Do NOT repeat it" in writers[2]        # the escalation: before round 3 only
    assert meta["stall"]["state"] == "failed" and meta["stall"]["action"] == "strategy"


def test_escalation_that_works_ends_normally(world, client, ids, monkeypatch):
    monkeypatch.setenv("CREW_STALL_DETECTION", "on")
    calls = turns(monkeypatch, [SAME, SAME, "APPROVED now"])
    meta, err = go(loop_crew(client, ids))
    assert err is None and meta["approved"] is True and meta["stall"]["state"] == "escalated"
    assert [c["agent"] for c in calls].count("Writer") == 3


def test_different_objections_never_stall(world, client, ids, monkeypatch):
    monkeypatch.setenv("CREW_STALL_DETECTION", "on")
    calls = turns(monkeypatch, [SAME, OTHER, "CHANGES: the changelog entry has a typo in the heading"])
    meta, err = go(loop_crew(client, ids))
    assert err is None and "stall" not in meta and [c["agent"] for c in calls].count("Writer") == 3


def test_threshold_is_configurable(world, client, ids, monkeypatch):
    monkeypatch.setenv("CREW_STALL_DETECTION", "on")
    monkeypatch.setenv("CREW_STALL_AFTER", "3")
    turns(monkeypatch, [SAME, SAME, SAME])
    meta, err = go(loop_crew(client, ids))
    assert err is None and meta["stall"]["state"] == "detected"                  # N reached on the last round: no attempt left


def ask_run(crew, decision, comment, tid):
    async def main():
        t = asyncio.ensure_future(runner.run(PA, crew, "goal", tid))
        for _ in range(800):
            await asyncio.sleep(0.01)
            info = gate.pending(tid)
            if info:
                assert info[0]["slot"] == "writer" and "Stalled" in info[0]["output"]
                assert gate.decide(tid, "writer", info[0]["since"], decision, comment) == "ok"
                break
        return await t
    return asyncio.run(main())


def test_ask_escalation_continues_with_the_persons_words(world, client, ids, monkeypatch):
    monkeypatch.setenv("CREW_STALL_DETECTION", "on")
    monkeypatch.setenv("CREW_STALL_ESCALATION", "ask")
    calls = turns(monkeypatch, [SAME, SAME, "APPROVED"])
    ask_run(loop_crew(client, ids), "approve", "use a guard clause", "st-ask1")
    last = [c["text"] for c in calls if c["agent"] == "Writer"][-1]
    assert "use a guard clause" in last and "Do NOT repeat it" in last


def test_ask_escalation_rejected_fails_the_run(world, client, ids, monkeypatch):
    monkeypatch.setenv("CREW_STALL_DETECTION", "on")
    monkeypatch.setenv("CREW_STALL_ESCALATION", "ask")
    turns(monkeypatch, [SAME, SAME, SAME])
    with pytest.raises(ApiError) as e:
        ask_run(loop_crew(client, ids), "reject", "stop", "st-ask2")
    assert e.value.code == "crews.stalled"
