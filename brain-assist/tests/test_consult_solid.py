# SPDX-License-Identifier: AGPL-3.0-only
"""Specialist consultations that survive a back-and-forth (SPEC §154.13).

Deterministic (fake LLM): the same specialist session resumes whatever the model passes (the id, a cut id, nothing),
bundled questions are put one at a time, an expired session restarts with a summary, a busy model is retried.
Fictional users only; generic agent names.
"""
import json
import re

import pytest

from test_consult_agent import mk, tool_results, turn
from test_consult_agent import fam as _fam
from test_consult_sessions import ASK, consult_step, first_round, sid_of

from assist.agents import consult
from assist.agents import consult_sessions as sessions
from assist.errors import ApiError

fam = _fam


@pytest.fixture(autouse=True)
def _clean():
    sessions.reset()
    yield
    sessions.reset()


def cont(client, fam, r, call, text="freelance, no ACRE", final="You owe 3.100 EUR."):
    fam.llm_reply("", [("consult_agent", {"agent": "finance", **call})])
    if final is not None:
        fam.llm_reply(final)
    return turn(client, fam, text, conversation_id=r["conversation_id"])


def test_the_answer_resumes_the_same_session_with_the_exact_id(client, fam):
    r, req = first_round(client, fam)
    sid = sid_of(req)
    before = sessions._OPEN[sid].sub
    r2 = cont(client, fam, r, {"continue_session": sid, "answer": "freelance, no ACRE"})
    sub = fam.llm_requests[-1]
    assert "Mario Rossi" in json.dumps(sub["messages"])        # its own thread, same context
    assert [m for m in sub["messages"] if m["role"] == "assistant"]   # its earlier ask_caller call is still there
    assert sid not in sessions.ids() and before is not None
    assert consult_step(r2)["session"] == sid                  # the session id is in the trace


def test_a_truncated_id_still_finds_the_session(client, fam):
    r, req = first_round(client, fam)
    sid = sid_of(req)
    cont(client, fam, r, {"continue_session": sid[:9], "answer": "freelance"})
    sub = fam.llm_requests[-1]
    assert "Mario Rossi" in json.dumps(sub["messages"]) and "freelance" in sub["messages"][-1]["content"]
    assert "do not restart" in sub["messages"][-1]["content"]


def test_a_forgotten_id_resumes_the_waiting_session_not_a_new_consult(client, fam):
    r, req = first_round(client, fam)
    sid = sid_of(req)
    # the model calls consult_agent again as if it were new: no continue_session, a fresh question
    cont(client, fam, r, {"question": "freelance, no ACRE, 12.500 EUR in March", "context": "answer to your question"})
    sub = fam.llm_requests[-1]
    last = sub["messages"][-1]["content"]
    assert "Mario Rossi" in json.dumps(sub["messages"])        # same thread
    assert "freelance, no ACRE" in last and "Which kind of activity" in last and "different request" in last
    assert "Context from the conversation" not in last         # not a fresh brief
    assert sid not in sessions.ids()


def test_new_topic_starts_fresh_and_forgets_the_waiting_session(client, fam):
    r, req = first_round(client, fam)
    sid = sid_of(req)
    cont(client, fam, r, {"question": "What is the capital gains tax on shares?", "new_topic": True},
         text="actually another thing", final="Different answer.")
    last = fam.llm_requests[-1]["messages"]
    assert "Mario Rossi" not in json.dumps(last[:-1])          # a new thread
    assert sid not in sessions.ids()


def test_bundled_questions_are_asked_one_at_a_time(client, fam):
    mk(client, tools=["web_search"])
    fam.llm_reply("", [("consult_agent", {"agent": "finance", "question": "How much tax do I owe?"})])
    fam.llm_reply("", [("ask_caller", {"question": "1. Which activity? 2. Which year? 3. Any ACRE?"})])
    fam.llm_reply("Which activity?")
    r = turn(client, fam, "quanto devo pagare?")
    req = fam.llm_requests[-1]
    sid = sid_of(req)
    res = " ".join(tool_results(req))
    assert "Which activity?" in res and "do NOT ask them now" in res and "ONLY this question" in res
    assert "2 more question" in res and res.index("Which activity?") < res.index("do NOT ask them now") < res.index("Which year?")
    cs = sessions._OPEN[sid]
    assert cs.queue == ["Which year?", "Any ACRE?"]
    n_llm = len(fam.llm_requests)
    # answer 1: the specialist is NOT woken, the next question comes back
    fam.llm_reply("", [("consult_agent", {"agent": "finance", "continue_session": sid, "answer": "freelance"})])
    fam.llm_reply("Which year?")
    turn(client, fam, "freelance", conversation_id=r["conversation_id"])
    assert len(fam.llm_requests) == n_llm + 2                  # only ERI's two calls: no specialist step
    assert "Which year?" in " ".join(tool_results(fam.llm_requests[-1])) and cs.asked == 1
    fam.llm_reply("", [("consult_agent", {"agent": "finance", "continue_session": sid, "answer": "2026"})])
    fam.llm_reply("Any ACRE?")
    turn(client, fam, "2026", conversation_id=r["conversation_id"])
    # last answer: now the specialist resumes with ALL the answers at once
    fam.llm_reply("", [("consult_agent", {"agent": "finance", "continue_session": sid, "answer": "no"})])
    fam.llm_reply("You owe 3.100 EUR.")
    r4 = turn(client, fam, "no", conversation_id=r["conversation_id"])
    last = fam.llm_requests[-1]["messages"][-1]["content"]
    for frag in ("Which activity?", "freelance", "Which year?", "2026", "Any ACRE?", "no"):
        assert frag in last
    assert "You owe 3.100 EUR." in r4["text"] and sid not in sessions.ids()


def test_split_questions():
    sq = consult.split_questions
    assert sq("Which activity do you run?") == ["Which activity do you run?"]
    assert sq("Which year? And which regime?") == ["Which year?", "And which regime?"]
    assert sq("I need three things:\n1. The year\n2) The regime\n- The ACRE") == ["The year", "The regime", "The ACRE"]
    assert sq("") == []
    assert len(sq(" ".join(f"Q{i}?" for i in range(20)))) == consult.QUEUE_MAX + 1


def test_expired_session_restarts_with_a_compact_summary(client, fam):
    r, req = first_round(client, fam)
    sid = sid_of(req)
    sessions._OPEN[sid].touched -= sessions.ttl_s() + 10      # the person took too long
    cont(client, fam, r, {"continue_session": sid, "answer": "freelance, no ACRE"}, final="3.100 EUR assuming it.")
    last = fam.llm_requests[-1]["messages"][-1]["content"]
    assert "fresh start" in last and "Which kind of activity do you run?" in last and "freelance, no ACRE" in last
    assert "How much tax do I owe?" in last                    # the original request is carried over
    assert sessions.ids() == []


def test_lost_session_without_summary_still_carries_the_answer(client, fam):
    r, req = first_round(client, fam)
    sid = sid_of(req)
    sessions.reset()                                           # e.g. a restart of the server
    cont(client, fam, r, {"continue_session": sid, "answer": "freelance", "question": "How much tax do I owe?"},
         final="ok")
    last = fam.llm_requests[-1]["messages"][-1]["content"]
    assert "How much tax do I owe?" in last and "freelance" in last


def test_a_long_answer_goes_in_whole(client, fam):
    r, req = first_round(client, fam)
    sid = sid_of(req)
    long = "freelance " + "x" * 3000 + " END"
    cont(client, fam, r, {"continue_session": sid, "answer": long})
    assert fam.llm_requests[-1]["messages"][-1]["content"].count("x") >= 3000
    assert " END" in fam.llm_requests[-1]["messages"][-1]["content"]


def _flaky(monkeypatch, fails, code="llm.timeout", status=504, junk=True):
    orig = consult._sub_turn
    state = {"n": 0}

    async def wrapper(*a, **kw):
        state["n"] += 1
        if state["n"] <= fails:
            if junk and kw.get("sub") is not None:
                kw["sub"].history.append({"role": "user", "content": "HALF-DONE STEP"})
            raise ApiError(status, code, "boom")
        return await orig(*a, **kw)
    monkeypatch.setattr(consult, "_sub_turn", wrapper)
    monkeypatch.setenv("CONSULT_RETRY_DELAYS_S", "0")
    return state


def test_a_busy_model_is_retried_then_answers(client, fam, monkeypatch):
    mk(client)
    st = _flaky(monkeypatch, 2)
    fam.llm_reply("", [("consult_agent", {"agent": "finance", "question": "Tax?"})])
    fam.llm_reply("Final answer.")
    r = turn(client, fam, "tasse?")
    assert st["n"] == 3 and "Final answer." in r["text"]


def test_a_model_that_stays_busy_gives_a_clear_message_and_keeps_the_session(client, fam, monkeypatch):
    r, req = first_round(client, fam)
    sid = sid_of(req)
    snap = list(sessions._OPEN[sid].sub.history)
    _flaky(monkeypatch, 99)
    fam.llm_reply("", [("consult_agent", {"agent": "finance", "continue_session": sid, "answer": "freelance"})])
    fam.llm_reply("It is busy, try again in a moment.")
    turn(client, fam, "freelance", conversation_id=r["conversation_id"])
    res = " ".join(tool_results(fam.llm_requests[-1]))
    assert "temporarily unavailable" in res and "Do not answer in its place" in res and sid in res
    assert sid in sessions.ids() and sessions._OPEN[sid].sub.history == snap   # nothing half-done in its thread
    assert sessions._OPEN[sid].busy is False


def test_context_overflow_is_not_retried(client, fam, monkeypatch):
    mk(client)
    st = _flaky(monkeypatch, 99, code="llm.context", status=502)
    fam.llm_reply("", [("consult_agent", {"agent": "finance", "question": "Tax?"})])
    fam.llm_reply("sorry")
    turn(client, fam, "tasse?")
    assert st["n"] == 1


def test_two_specialists_asking_at_once_resume_independently(client, fam):
    mk(client)
    mk(client, name="Chef", description="Recipes.")
    fam.llm_reply("", [("consult_agent", {"agent": "finance", "question": "Tax?"}),
                       ("consult_agent", {"agent": "chef", "question": "Dinner?"})])
    fam.llm_reply("", [("ask_caller", {"question": "Which year?"})])
    fam.llm_reply("", [("ask_caller", {"question": "How many guests?"})])
    fam.llm_reply("Which year, and how many guests?")
    r = turn(client, fam, "tasse e cena")
    ids = re.findall(r"session_id: (cs_[A-Za-z0-9_-]+)", " ".join(tool_results(fam.llm_requests[-1])))
    by = {sessions._OPEN[i].agent_name: i for i in ids}
    fam.llm_reply("", [("consult_agent", {"agent": "finance", "continue_session": by["Finance"], "answer": "2026"}),
                       ("consult_agent", {"agent": "chef", "continue_session": by["Chef"], "answer": "four"})])
    fam.llm_reply("Answer A.")
    fam.llm_reply("Answer B.")
    r2 = turn(client, fam, "2026, quattro", conversation_id=r["conversation_id"])
    assert "Answer A." in r2["text"] and "Answer B." in r2["text"]
    assert sessions.ids() == []


def test_ask_caller_schema_takes_one_short_question():
    sch = consult.ASK_TOOL.parameters
    assert sch["properties"]["question"]["maxLength"] == 400 and "questions" not in sch["properties"]
    assert "ONE" in consult.ASK_TOOL.description


def test_conversation_id_in_the_body_is_an_alias_of_the_header(client, fam):
    cid = turn(client, fam, "first")["conversation_id"]
    from conftest import bearer
    h = bearer("sbmcp_alice")
    fam.llm_reply("ok")
    r = client.post("/v1/chat/completions", headers=h, json={
        "model": "eri", "conversation_id": cid, "messages": [{"role": "user", "content": "more"}]})
    assert r.status_code == 200 and r.json()["conversation_id"] == cid
    # the header wins over the body
    cid2 = turn(client, fam, "second")["conversation_id"]
    fam.llm_reply("ok")
    r = client.post("/v1/chat/completions", headers={**h, "x-conversation-id": cid2}, json={
        "model": "eri", "conversation_id": cid, "messages": [{"role": "user", "content": "more"}]})
    assert r.json()["conversation_id"] == cid2
    # a wrong id in the body is a clean 404, like the header's
    r = client.post("/v1/chat/completions", headers=h, json={
        "model": "eri", "conversation_id": "nope", "messages": [{"role": "user", "content": "x"}]})
    assert r.status_code == 404


def test_a_server_tool_called_without_its_prefix_is_resolved():
    from assist.orchestration.tooling import short_name
    extra = {"mcp__fisco-fr__simula_micro_entreprise": 1, "mcp__fisco-fr__cerca_norma": 1, "oapi__a__cerca_norma": 1}
    assert short_name(extra, "simula_micro_entreprise") == "mcp__fisco-fr__simula_micro_entreprise"
    assert short_name(extra, "cerca_norma") is None            # ambiguous: never guess
    assert short_name(extra, "mcp__fisco-fr__cerca_norma") is None and short_name(extra, "") is None


def test_eval_case_keeps_the_session_across_turns_and_scores_the_specialist_calls(client, fam):
    """The `consult` eval set's wiring, with a fake model: ask back in turn 1, resume in turn 2, scored."""
    import asyncio
    from assist.auth import Principal
    from assist.eval import cases, runner
    mk(client, tools=["web_search"])
    case = {"id": "t", "category": "x", "consult_session": True, "question": "freelance, no ACRE",
            "turns": ["How much tax do I owe?"],
            "fixtures": {"web_search": "page"},
            "expect": {"agent": "Finance", "consult_asks": {"min": 1, "max": 1},
                       "consult_tools": ["web_search"], "consult_args": {"web_search": {"query": "tax rate"}},
                       "numbers": [{"value": 3100, "tol": 1}], "clarify": False}}
    fam.llm_reply("", [("consult_agent", {"agent": "finance", "question": "How much tax do I owe?"})])
    fam.llm_reply("", [ASK])
    fam.llm_reply("Which kind of activity do you run?")
    fam.llm_reply("", [("consult_agent", {"agent": "finance", "continue_session": "", "answer": "freelance, no ACRE"})])
    fam.llm_reply("", [("web_search", {"query": "tax rate freelance"})])
    fam.llm_reply("You owe 3.100 EUR.")
    p = Principal("alice", ("alice", "family"), "app-alice", "alice")
    out = asyncio.run(runner.run_case(p, case, client="chat", allow=[], verify_mode="off", prefs={}))
    assert out.get("error") is None, out
    names = [c["name"] for c in out["consult_calls"]]
    assert names.count("ask_caller") == 1 and "web_search" in names
    sc = cases.score(case, out)
    assert sc["ok"], sc


def test_split_questions_keeps_options_and_reasons_with_their_question():
    sq = consult.split_questions
    assert sq("Quale attività svolgi? (es. commercio, servizi)") == ["Quale attività svolgi? (es. commercio, servizi)"]
    assert sq("Quel type d'activité ? (vente, services, libéral)") == ["Quel type d'activité ? (vente, services, libéral)"]
    assert sq("Hai l'ACRE? (sì/no)") == ["Hai l'ACRE? (sì/no)"]
    assert sq("Which year? I need it for the rate.") == ["Which year? I need it for the rate."]
    assert sq("Which year? (2025 or 2026) And which regime? (micro or réel)") == [
        "Which year? (2025 or 2026)", "And which regime? (micro or réel)"]


def test_a_reply_that_answers_all_the_waiting_questions_wakes_the_specialist_at_once(client, fam):
    mk(client, tools=["web_search"])
    fam.llm_reply("", [("consult_agent", {"agent": "finance", "question": "How much tax do I owe?"})])
    fam.llm_reply("", [("ask_caller", {"question": "Which activity? Which year? Any ACRE?"})])
    fam.llm_reply("Which activity?")
    r = turn(client, fam, "quanto devo pagare?")
    req = fam.llm_requests[-1]
    sid = sid_of(req)
    res = " ".join(tool_results(req))
    assert "Which year?" in res and "Any ACRE?" in res and "answers_all=true" in res   # ERI SEES what waits
    fam.llm_reply("", [("consult_agent", {"agent": "finance", "continue_session": sid, "answers_all": True,
                                          "answer": "freelance, 2026, no ACRE"})])
    fam.llm_reply("You owe 3.100 EUR.")
    r2 = turn(client, fam, "freelance, 2026, niente ACRE", conversation_id=r["conversation_id"])
    last = fam.llm_requests[-1]["messages"][-1]["content"]
    assert "freelance, 2026, no ACRE" in last and "Which year?" in last and "Any ACRE?" in last
    assert "You owe 3.100 EUR." in r2["text"] and sessions.ids() == []


def test_the_api_path_resumes_with_the_conversation_id_in_the_body(client, fam):
    """The 2026-12-01 production finding: a second /v1/chat/completions turn without the header started a NEW
    conversation, so the specialist's session was unknown and a fresh consult began with the answer pasted in."""
    from conftest import bearer
    h = bearer("sbmcp_alice")
    mk(client, tools=["web_search"])
    fam.llm_reply("", [("consult_agent", {"agent": "finance", "question": "How much tax do I owe?"})])
    fam.llm_reply("", [ASK])
    fam.llm_reply("Which kind of activity do you run?")
    r1 = client.post("/v1/chat/completions", headers=h, json={
        "model": "eri", "messages": [{"role": "user", "content": "quanto devo pagare?"}]})
    cid = r1.json()["conversation_id"]
    sid = sid_of(fam.llm_requests[-1])
    fam.llm_reply("", [("consult_agent", {"agent": "finance", "continue_session": sid, "answer": "freelance"})])
    fam.llm_reply("You owe 3.100 EUR.")
    r2 = client.post("/v1/chat/completions", headers=h, json={       # a client that sends only the answer
        "model": "eri", "conversation_id": cid, "messages": [{"role": "user", "content": "freelance"}]})
    assert r2.status_code == 200 and "You owe 3.100 EUR." in r2.json()["choices"][0]["message"]["content"]
    assert "do not restart" in fam.llm_requests[-1]["messages"][-1]["content"]
    assert sid not in sessions.ids()


def test_a_busy_session_refuses_a_second_resume(client, fam):
    r, req = first_round(client, fam)
    sid = sid_of(req)
    sessions._OPEN[sid].busy = True
    fam.llm_reply("", [("consult_agent", {"agent": "finance", "continue_session": sid, "answer": "x"})])
    fam.llm_reply("It is still running.")
    turn(client, fam, "x", conversation_id=r["conversation_id"])
    assert "already running a step" in " ".join(tool_results(fam.llm_requests[-1]))
    assert sid in sessions.ids()


def test_a_stopped_step_leaves_the_session_open_and_clean(client, fam, monkeypatch):
    import asyncio
    r, req = first_round(client, fam)
    sid = sid_of(req)
    cs = sessions._OPEN[sid]
    snap = list(cs.sub.history)
    orig = consult._sub_turn
    state = {"n": 0}

    async def stop(*a, **kw):
        state["n"] += 1
        if state["n"] == 1:
            kw["sub"].history.append({"role": "user", "content": "HALF-DONE STEP"})
            raise asyncio.CancelledError()
        return await orig(*a, **kw)
    monkeypatch.setattr(consult, "_sub_turn", stop)
    fam.llm_reply("", [("consult_agent", {"agent": "finance", "continue_session": sid, "answer": "freelance"})])
    try:
        turn(client, fam, "freelance", conversation_id=r["conversation_id"])
    except BaseException:  # noqa: BLE001 - the cancelled turn may surface in any form
        pass
    assert sid in sessions.ids() and cs.busy is False and cs.sub.history == snap
    # and the next try resumes the same thread
    fam.llm_reply("", [("consult_agent", {"agent": "finance", "continue_session": sid, "answer": "freelance"})])
    fam.llm_reply("You owe 3.100 EUR.")
    r3 = turn(client, fam, "freelance", conversation_id=r["conversation_id"])
    assert "You owe 3.100 EUR." in r3["text"] and "Mario Rossi" in json.dumps(fam.llm_requests[-1]["messages"])


def test_retries_share_one_time_budget(client, fam, monkeypatch):
    """No retry when the time budget is nearly spent: the user gets the clear message, not the tool's timeout."""
    monkeypatch.setenv("CONSULT_TIMEOUT_S", "25")
    monkeypatch.setenv("CONSULT_RETRY_DELAYS_S", "10")
    mk(client)
    st = _flaky(monkeypatch, 99)
    monkeypatch.setenv("CONSULT_RETRY_DELAYS_S", "10")
    fam.llm_reply("", [("consult_agent", {"agent": "finance", "question": "Tax?"})])
    fam.llm_reply("sorry")
    turn(client, fam, "tasse?")
    assert st["n"] == 1                        # 25 s - 10 s delay < 20 s left: not retried
    assert "temporarily unavailable" in " ".join(tool_results(fam.llm_requests[-1]))
