# SPDX-License-Identifier: MPL-2.0
# ruff: noqa: F811
"""Blind verifier: deterministic first, evidence refs required, the author's claim never reaches the verifier,
shadow changes nothing, caps and breaker. Models are faked: no network."""
import asyncio
import json
from types import SimpleNamespace


from assist import blind_verify as bv, llm
from assist.agents import consult
from assist.crews import runner

from test_crews import PA, ids, mk_crew, world  # noqa: F401  (fixtures)

CLAIM = "ALL TESTS PASS, shipped, nothing left to do"
GOAL = "make the parser reject empty input"


def fake_llm(monkeypatch, answer, seen=None, tokens=100):
    async def chat(msgs, tools, model, max_tokens=None, **kw):
        if seen is not None:
            seen.append(msgs)
        a = answer(msgs) if callable(answer) else answer
        return {"message": {"content": a if isinstance(a, str) else json.dumps(a)},
                "usage": {"prompt_tokens": tokens, "completion_tokens": 10}}
    monkeypatch.setattr(llm, "chat", chat)


def ev(ref, text="", machine=False, passed=None):
    return bv.evidence(ref, text, machine, passed)


def run(coro):
    return asyncio.run(coro)


def test_mode_defaults_off_and_reads_the_flag_each_time(monkeypatch):
    monkeypatch.delenv("CREW_BLIND_VERIFIER", raising=False)
    assert bv.mode() == "off"
    for raw, want in (("shadow", "shadow"), ("1", "on"), ("ON", "on"), ("junk", "off")):
        monkeypatch.setenv("CREW_BLIND_VERIFIER", raw)
        assert bv.mode() == want


def test_evidence_refuses_a_ref_that_carries_content():
    assert ev("test:tests/test_a.py") and ev("pr:12")
    assert ev("this is a sentence, not a ref") is None and ev("") is None
    assert ev("x:" + "a" * 200) is None
    assert ev("test:a", machine=True, passed=None)["machine"] is False      # no signal, no machine proof


def test_deterministic_pass_needs_no_model(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("no model call expected")
    monkeypatch.setattr(llm, "chat", boom)
    r = run(bv.verify(GOAL, [ev("check:s1", "pytest", True, True), ev("pr:7")]))
    assert r["verdict"] == "verified" and r["by"] == "deterministic" and r["tokens"] == 0
    assert bv.ledger_signal(r) == {"trust": "machine_verified", "evidence": ["check:s1"], "outcome": "worked"}


def test_author_who_lies_is_unmasked_by_the_blind_verifier(monkeypatch):
    """The author says everything passes; the evidence shows a failure. The verifier never sees the claim."""
    seen = []

    def answer(msgs):
        assert CLAIM not in json.dumps(msgs)                      # blind: no claim in the prompt
        return {"verdict": "rejected", "refs": ["step:w.0"], "issues": ["the test output shows 1 failed"]}
    fake_llm(monkeypatch, answer, seen)
    items = [ev("step:w.0", "FAILED tests/test_parser.py::test_empty - 1 failed, 4 passed")]
    r = run(bv.verify(GOAL, items))
    assert r["verdict"] == "rejected" and "1 failed" in r["issues"][0] and r["trust"] == "agent_reported"
    assert len(seen) == 1 and "FAILED tests/test_parser.py" in json.dumps(seen[0])
    assert bv.verify.__code__.co_varnames[:3] == ("requirement", "items", "cap")     # no argument can carry a claim


def test_approval_without_refs_or_with_unknown_refs_is_rejected(monkeypatch):
    items = [ev("step:w.0", "ok")]
    fake_llm(monkeypatch, {"verdict": "approved", "refs": [], "issues": []})
    assert run(bv.verify(GOAL, items))["verdict"] == "rejected"
    fake_llm(monkeypatch, {"verdict": "approved", "refs": ["made:up"], "issues": []})
    assert run(bv.verify(GOAL, items))["verdict"] == "rejected"
    fake_llm(monkeypatch, {"verdict": "approved", "refs": ["ref:step:w.0"], "issues": []})
    r = run(bv.verify(GOAL, items))
    assert r["verdict"] == "approved" and r["refs"] == ["step:w.0"] and r["trust"] == "agent_reported"
    assert bv.ledger_signal(r)["trust"] == "agent_reported"          # a model never makes machine_verified


def test_failed_machine_proof_blocks_a_model_approval(monkeypatch):
    fake_llm(monkeypatch, {"verdict": "approved", "refs": ["step:w.0"], "issues": []})
    r = run(bv.verify(GOAL, [ev("step:w.0", "looks fine"), ev("check:s1", "pytest", True, False)]))
    assert r["verdict"] == "rejected" and "check:s1" in r["issues"][0]


def test_no_evidence_unparsable_and_errors_are_unverified_never_approved(monkeypatch):
    assert run(bv.verify(GOAL, []))["verdict"] == "unverified"
    fake_llm(monkeypatch, "not json at all")
    cap = bv.Cap()
    assert run(bv.verify(GOAL, [ev("step:a.0", "x")], cap))["verdict"] == "unverified" and cap.errors == 1

    async def broken(*a, **k):
        raise RuntimeError("down")
    monkeypatch.setattr(llm, "chat", broken)
    assert run(bv.verify(GOAL, [ev("step:a.0", "x")], cap))["verdict"] == "unverified"


def test_cost_cap_and_breaker(monkeypatch):
    fake_llm(monkeypatch, {"verdict": "rejected", "refs": [], "issues": ["no"]}, tokens=400)
    cap = bv.Cap(cap=700)
    items = [ev("step:a.0", "x")]
    assert run(bv.verify(GOAL, items, cap))["verdict"] == "rejected" and cap.spent >= 410
    r = run(bv.verify(GOAL, items, cap))
    assert r["verdict"] == "unverified" and "cap" in r["issues"][0]
    fake_llm(monkeypatch, "garbage")
    br = bv.Cap(cap=10**6)
    for _ in range(3):
        run(bv.verify(GOAL, items, br))
    assert "breaker" in run(bv.verify(GOAL, items, br))["issues"][0]


def test_ticket_note_never_closes(monkeypatch):
    assert bv.ticket_note("off", True, ["pr:1"]) is None and bv.ticket_note("shadow", True, ["pr:1"]) is None
    assert bv.ticket_note("on", False, []) is None
    assert "pr:1" in bv.ticket_note("on", True, ["pr:1", "not a ref!"]) and "no evidence" in bv.ticket_note("on", True, [])


# ── in a review loop ────────────────────────────────────────────────────────

def liar_turns(monkeypatch):
    """The writer claims success and used a tool whose output shows a failure; the reviewer takes its word."""
    calls = []

    async def sub(p, a, text, **kw):
        calls.append(a["name"])
        if a["name"] == "Reviewer":
            return SimpleNamespace(text="APPROVED " + CLAIM, steps=[], sources=[])
        if a["name"] == "Writer":
            return SimpleNamespace(text=CLAIM, sources=[],
                                   steps=[{"kind": "tool", "name": "run_tests", "text": "FAILED test_empty: 1 failed"}])
        return SimpleNamespace(text="ok " + a["name"], steps=[{"kind": "tool"}], sources=[])
    monkeypatch.setattr(consult, "_sub_turn", sub)
    return calls


def crew_run(client, ids):
    crew = mk_crew(client, ids)
    box = {}
    asyncio.run(runner.run(PA, crew, GOAL, "t1", save=lambda m, s: box.update(meta=m)))
    return box.get("meta") or {}


def test_review_loop_flag_off_is_unchanged(world, client, ids, monkeypatch):
    monkeypatch.delenv("CREW_BLIND_VERIFIER", raising=False)
    calls = liar_turns(monkeypatch)

    def boom(*a, **k):
        raise AssertionError("the verifier must not run when off")
    monkeypatch.setattr(llm, "chat", boom)
    meta = crew_run(client, ids)
    assert calls.count("Writer") == 1 and meta["approved"] is True and "blind_verifier" not in meta


def test_review_loop_shadow_records_beside_and_changes_nothing(world, client, ids, monkeypatch):
    monkeypatch.setenv("CREW_BLIND_VERIFIER", "shadow")
    calls = liar_turns(monkeypatch)
    fake_llm(monkeypatch, {"verdict": "rejected", "refs": ["step:writer.0"], "issues": ["a test failed"]})
    meta = crew_run(client, ids)
    assert calls.count("Writer") == 1 and meta["approved"] is True            # outcome unchanged
    b = meta["blind_verifier"]
    assert b[0]["mode"] == "shadow" and b[0]["verdict"] == "rejected" and b[0]["reviewer_approved"] is True


def test_review_loop_on_rejects_the_liars_approval(world, client, ids, monkeypatch):
    monkeypatch.setenv("CREW_BLIND_VERIFIER", "on")
    calls = liar_turns(monkeypatch)
    seen = []
    fake_llm(monkeypatch, {"verdict": "rejected", "refs": ["step:writer.0"], "issues": ["a test failed"]}, seen)
    meta = crew_run(client, ids)
    assert calls.count("Writer") == 2 and meta["approved"] is False           # another round, then ends unapproved
    assert all(CLAIM not in json.dumps(m) for m in seen)


def test_code_slot_proofs_take_the_check_exit_status_and_the_pr_number():
    from assist.crews import code_slot
    out = []
    code_slot._proofs(out, "s-1", {"check": {"ok": False, "cmd": "pytest -q"}}, "https://example.org/acme/app/pull/42")
    assert [(e["ref"], e["machine"], e["passed"]) for e in out] == [("check:s-1", True, False), ("pr:42", False, None)]
    out = []
    code_slot._proofs(out, "s-2", {"check": None}, None)
    assert out == []

