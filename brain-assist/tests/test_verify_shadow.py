# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §698: the answer check in `shadow` mode changes nothing the person sees, is recorded in
the turn's trace, never fails a turn, and `off` stays the default. Invented figures only."""
import asyncio
import json

import httpx
import pytest

from assist import orchestrator, verify
from assist.auth import Principal
from assist.feedback import telemetry, trace
from assist.history import service as hsvc
from conftest import bearer

P = Principal("erin", ("erin", "family"), "eval", "erin")
SRC = ("LOAN OFFER. Fixed interest rate 2,50 % per year. The annual percentage rate (TAEG) is "
       "2,95 % per year. " + "x" * 3000)
ANSWER = "Il tasso nominale è 2,95 %."
FLAG = '{"ok": false, "issues": ["2,95 % è il TAEG, il nominale è 2,50 %"]}'


def _routes(fake):
    fake.routes["POST mem0/v1/ask"] = lambda req: httpx.Response(200, json={
        "answer_context": SRC[:400], "results": [], "layers": {}})
    fake.llm_reply("", tool_calls=[("ask_brain", {"query": "tasso mutuo"})])
    fake.llm_reply(ANSWER)


def _turn(fake, monkeypatch, mode, verify_reply):
    monkeypatch.setenv("VERIFY_ANSWERS", mode)
    _routes(fake)
    if verify_reply is not None:
        fake.llm_reply(verify_reply)
    sess = orchestrator.Session(id="vs", user_id="erin", token_name="eval")
    sess.client = "app"
    deltas = []

    async def on_delta(d):
        deltas.append(d)
    res = asyncio.run(orchestrator.start_turn(P, sess, "Qual è il tasso del mutuo?", client="app",
                                              channel={"eval": True}, on_delta=on_delta))
    return res, deltas


def test_mode_default_is_off_and_channel_overrides(monkeypatch):
    monkeypatch.delenv("VERIFY_ANSWERS", raising=False)
    assert verify.mode() == "off" and verify.mode({}) == "off"
    for raw, want in (("0", "off"), ("", "off"), ("maybe", "off"), ("1", "on"), ("On", "on"),
                      ("true", "on"), ("shadow", "shadow"), ("SHADOW", "shadow")):
        monkeypatch.setenv("VERIFY_ANSWERS", raw)
        assert verify.mode() == want, raw
    monkeypatch.setenv("VERIFY_ANSWERS", "shadow")
    assert verify.mode({"verify": "0"}) == "off"             # a channel can switch it off
    assert verify.mode({"verify": "on"}) == "on"


def test_shadow_streams_nothing_and_keeps_the_answer(fake, monkeypatch):
    res, deltas = _turn(fake, monkeypatch, "shadow", FLAG)
    assert res.text == ANSWER and verify.NOTE_HEAD not in res.text
    assert not any(verify.NOTE_HEAD in d for d in deltas)
    v = res.timings["verify"]
    assert v["mode"] == "shadow" and v["issues"] and v["ok"] is False
    req = fake.llm_requests[-1]                       # the one extra call: no tools, short answer
    assert not req.get("tools") and req["max_tokens"] <= 400
    assert len(fake.llm_requests) == 3                # tool step, answer, check


@pytest.mark.parametrize("reply", ["not json at all", '{"ok": true}'])
def test_shadow_with_unreadable_or_ok_reply_keeps_the_answer(fake, monkeypatch, reply):
    res, _ = _turn(fake, monkeypatch, "shadow", reply)
    assert res.text == ANSWER
    v = res.timings["verify"]
    assert (v.get("error") == "unparsed") if reply.startswith("not") else v["ok"] is True


def test_shadow_check_that_fails_never_fails_the_turn(fake, monkeypatch):
    from assist import llm
    real = llm.chat

    async def flaky(messages, *a, **k):
        if messages and messages[0].get("content") == verify.localize(verify.SYSTEM):
            raise TimeoutError("model busy")
        return await real(messages, *a, **k)
    monkeypatch.setattr(llm, "chat", flaky)
    res, deltas = _turn(fake, monkeypatch, "shadow", None)
    assert res.text == ANSWER and res.timings["verify"]["error"] == "TimeoutError"
    assert not any(verify.NOTE_HEAD in d for d in deltas)


def test_off_makes_no_extra_call(fake, monkeypatch):
    res, _ = _turn(fake, monkeypatch, "0", None)
    assert "verify" not in res.timings and len(fake.llm_requests) == 2


def test_shadow_outcome_is_recorded_in_the_stored_trace_not_in_the_answer(client, fake, monkeypatch):
    fake.add_token("sbmcp_vs", "erin", ["erin"], name="app-erin")
    monkeypatch.setenv("VERIFY_ANSWERS", "shadow")
    _routes(fake)
    fake.llm_reply(FLAG)
    r = client.post("/v1/assist", json={"text": "Qual è il tasso del mutuo?"}, headers=bearer("sbmcp_vs"))
    assert r.status_code == 200, r.text
    cid = r.json()["conversation_id"]
    assert r.json()["text"] == ANSWER
    msg = next(m for m in hsvc.store().all_messages(cid) if m["role"] == "assistant")
    assert msg["content"] == ANSWER                     # what history keeps is the plain answer
    v = msg["meta"]["trace"]["verify"]
    assert v["mode"] == "shadow" and v["ok"] is False and v["n_issues"] == 1
    assert v["kinds"] and set(v["kinds"]) <= set(verify.KINDS) and "issues" not in v
    assert "TAEG" not in json.dumps(msg["meta"])        # no text of an issue reaches the store
    assert isinstance(v["ms"], int) and "timings" in msg["meta"] and "verify" not in msg["meta"]["timings"]


def test_kind_of_is_a_closed_set():
    assert verify.kind_of("la somma non torna") == "arithmetic"
    assert verify.kind_of("il TAEG è presentato come tasso nominale") == "label"
    assert verify.kind_of("la citazione non è nelle fonti") == "quote"
    assert verify.kind_of("importo non presente nelle fonti") == "missing"
    assert verify.kind_of("boh") == "other" and verify.kind_of("") == "other"
    assert {verify.kind_of(t) for t in ("somma", "TAEG", "«x»", "non trovato", "?")} <= set(verify.KINDS)


def test_trace_verify_row_keeps_no_text_and_old_traces_read_as_before():
    tr = trace.capture({"turn_id": "t1", "verify": {
        "mode": "shadow", "ok": False, "ms": 812.4, "prompt_tokens": 900,
        "issues": ["valore segreto 12.345,67 € nel documento", "la somma non torna", "c", "d"],
        "junk": "x"}}, [])
    v = tr["verify"]
    assert v["mode"] == "shadow" and v["ms"] == 812 and v["n_issues"] == 3
    assert set(v["kinds"]) <= set(verify.KINDS) and "junk" not in v and "issues" not in v
    assert "12.345" not in json.dumps(tr) and "segreto" not in json.dumps(tr)
    assert "verify" not in trace.capture({"total": 5}, [])
    rows = [{"turn_id": "t1", "llm_steps": [{"ms": 1}], "verify": v},
            {"turn_id": "t2", "llm_steps": [{"ms": 1}], "verify": {"mode": "shadow", "ok": True, "ms": 400}},
            {"turn_id": "t3", "llm_steps": [{"ms": 1}], "verify": {"mode": "shadow", "error": "TimeoutError"}},
            {"llm_steps": [{"ms": 1}]}]
    f = telemetry.summarize(rows)["all"]["verify"]
    assert f["checked"] == 3 and f["flagged"] == 1 and f["errors"] == 1
    assert f["flagged_turn_ids"] == ["t1"] and f["kinds"].get("arithmetic") == 1
    assert telemetry.summarize(rows[3:])["all"]["verify"] is None
