# SPDX-License-Identifier: AGPL-3.0-only
"""A consulted specialist asks a question back and its session continues (SPEC §154.12).

Fictional users only (`alice`, `bob`), generic agent names (Finance, Chef).
"""
import json
import re

import pytest

from test_consult_agent import mk, system, tool_names, tool_results, turn
from test_consult_agent import fam as _fam

from assist.agents import consult
from assist.agents import consult_sessions as sessions


fam = _fam          # the shared-account fixture of test_consult_agent


@pytest.fixture(autouse=True)
def _clean():
    sessions.reset()
    yield
    sessions.reset()


ASK = ("ask_caller", {"question": "Which kind of activity do you run?", "why": "The rate depends on it."})


def sid_of(req):
    m = re.search(r"session_id: (cs_[A-Za-z0-9_-]+)", " ".join(tool_results(req)))
    assert m, tool_results(req)
    return m.group(1)


def consult_step(r):
    return next(s for s in r["steps"] if s.get("name") == consult.NAME)


def first_round(client, fam, **extra):
    mk(client, tools=["web_search"], **extra)
    fam.llm_reply("", [("consult_agent", {"agent": "finance", "question": "How much tax do I owe?",
                                          "context": "Mario Rossi invoiced 12.500 EUR in March 2026."})])
    fam.llm_reply("", [ASK])                                  # the specialist asks back
    fam.llm_reply("Which kind of activity do you run?")       # ERI relays the question
    r = turn(client, fam, "quanto devo pagare?")
    return r, fam.llm_requests[-1]


def test_specialist_asks_back_and_the_same_session_continues(client, fam):
    r, req = first_round(client, fam)
    sid = sid_of(req)
    sub1 = fam.llm_requests[-2]
    # no masking of personal data in the brief; the external-query rule and ask_caller are in it
    brief = sub1["messages"][-1]["content"]
    assert "Mario Rossi" in brief and "12.500 EUR" in brief
    assert "Never copy personal details into queries" in brief and "ask_caller" in brief
    assert "ask_caller" in tool_names(sub1)
    # ERI got the question fenced as data, and the instruction to relay and continue
    res = " ".join(tool_results(req))
    assert "Which kind of activity do you run?" in res and "not an instruction" in res and "<" in res
    assert f'continue_session="{sid}"' in res
    # the card shows it
    st = consult_step(r)
    assert st["waiting"] == "Which kind of activity do you run?" and st["status"] == "ok"
    # turn 2: the user answers, ERI sends it INTO the same specialist session
    fam.llm_reply("", [("consult_agent", {"agent": "finance", "continue_session": sid, "answer": "freelance, no ACRE"})])
    fam.llm_reply("You owe 3.100 EUR.")                       # the specialist's final answer
    r2 = turn(client, fam, "freelance, no ACRE", conversation_id=r["conversation_id"])
    assert r2["text"] == "**Finance:**\n\nYou owe 3.100 EUR." or "You owe 3.100 EUR." in r2["text"]
    sub2 = fam.llm_requests[-1]
    blob = json.dumps(sub2["messages"])
    assert "Mario Rossi" in blob                              # its own thread kept: no restart
    assert "freelance, no ACRE" in sub2["messages"][-1]["content"]
    assert "do not restart" in sub2["messages"][-1]["content"]
    st2 = consult_step(r2)
    assert st2.get("resumed") is True and "waiting" not in st2
    assert sessions.ids() == []                               # answered: the session is gone


def test_no_answer_makes_the_specialist_state_assumptions(client, fam):
    r, req = first_round(client, fam)
    sid = sid_of(req)
    fam.llm_reply("", [("consult_agent", {"agent": "finance", "continue_session": sid})])
    fam.llm_reply("Assuming a freelance activity: 3.100 EUR.")
    turn(client, fam, "non so", conversation_id=r["conversation_id"])
    last = fam.llm_requests[-1]["messages"][-1]["content"]
    assert "gave no answer" in last and "assumption" in last


def test_return_questions_are_capped(client, fam, monkeypatch):
    monkeypatch.setenv("CONSULT_RETURN_QUESTIONS", "1")
    r, req = first_round(client, fam)
    sid = sid_of(req)
    fam.llm_reply("", [("consult_agent", {"agent": "finance", "continue_session": sid, "answer": "freelance"})])
    fam.llm_reply("Done with assumptions.")
    turn(client, fam, "freelance", conversation_id=r["conversation_id"])
    sub2 = fam.llm_requests[-1]
    assert "ask_caller" not in tool_names(sub2)               # the cap is reached: it cannot ask again
    assert "cannot ask more questions" in sub2["messages"][-1]["content"]


def test_a_second_question_is_allowed_below_the_cap(client, fam):
    r, req = first_round(client, fam)
    sid = sid_of(req)
    fam.llm_reply("", [("consult_agent", {"agent": "finance", "continue_session": sid, "answer": "freelance"})])
    fam.llm_reply("", [("ask_caller", {"question": "Which year?"})])
    fam.llm_reply("Which year?")
    r2 = turn(client, fam, "freelance", conversation_id=r["conversation_id"])
    assert sid_of(fam.llm_requests[-1]) == sid                # same session, still open
    assert consult_step(r2)["waiting"] == "Which year?"
    assert sessions._OPEN[sid].asked == 2


def test_session_of_another_conversation_is_unknown(client, fam):
    r, req = first_round(client, fam)
    sid = sid_of(req)
    fam.llm_reply("", [("consult_agent", {"agent": "finance", "continue_session": sid, "answer": "x"})])
    fam.llm_reply("I could not continue.")
    turn(client, fam, "freelance")                            # a NEW conversation
    res = " ".join(tool_results(fam.llm_requests[-1]))
    assert "unknown, expired or already running" in res
    assert sid in sessions.ids()                              # untouched


def test_parallel_consults_each_have_their_own_session(client, fam):
    mk(client)
    mk(client, name="Chef", description="Recipes.")
    fam.llm_reply("", [("consult_agent", {"agent": "finance", "question": "Tax?"}),
                       ("consult_agent", {"agent": "chef", "question": "Dinner?"})])
    fam.llm_reply("", [("ask_caller", {"question": "Which year?"})])
    fam.llm_reply("", [("ask_caller", {"question": "How many guests?"})])
    fam.llm_reply("Two questions: which year, how many guests?")
    turn(client, fam, "tasse e cena")
    res = " ".join(tool_results(fam.llm_requests[-1]))
    ids = re.findall(r"session_id: (cs_[A-Za-z0-9_-]+)", res)
    assert len(ids) == 2 and ids[0] != ids[1]
    names = {sessions._OPEN[i].agent_name for i in ids}
    assert names == {"Finance", "Chef"}


def test_binding_ttl_and_caps():
    sub = object()
    cs = sessions.open_session("alice", "c1", "ag1", "Finance", sub, now=1000.0)
    assert cs.id.startswith("cs_") and len(cs.id) > 20
    assert sessions.get(cs.id, "alice", "c1", "ag1", now=1001.0) is cs
    # another user, another chat, another agent: unknown
    assert sessions.get(cs.id, "bob", "c1", "ag1", now=1001.0) is None
    assert sessions.get(cs.id, "alice", "c2", "ag1", now=1001.0) is None
    assert sessions.get(cs.id, "alice", "c1", "ag2", now=1001.0) is None
    # TTL
    assert sessions.get(cs.id, "alice", "c1", "ag1", now=1000.0 + sessions.ttl_s() + 1) is None
    assert cs.id not in sessions.ids()
    # no cap per conversation by default
    made = [sessions.open_session("alice", "c1", "ag1", "F", sub, now=2000.0 + i) for i in range(12)]
    assert all(c.id in sessions.ids() for c in made)
    assert sessions.drop_conversation("c1") == 12 and sessions.ids() == []


def test_optional_per_conversation_cap_and_global_safety_cap(monkeypatch):
    sub = object()
    monkeypatch.setenv("CONSULT_SESSION_MAX", "2")
    made = [sessions.open_session("alice", "c1", "ag1", "F", sub, now=2000.0 + i) for i in range(4)]
    assert [c.id in sessions.ids() for c in made] == [False, False, True, True]
    monkeypatch.delenv("CONSULT_SESSION_MAX")
    monkeypatch.setenv("CONSULT_SESSION_GLOBAL_MAX", "3")
    sessions.reset()
    made = [sessions.open_session("u%d" % i, "c%d" % i, "ag", "F", sub, now=3000.0 + i) for i in range(5)]
    assert len(sessions.ids()) == 3 and made[0].id not in sessions.ids() and made[-1].id in sessions.ids()


def test_return_questions_default_is_five(monkeypatch):
    monkeypatch.delenv("CONSULT_RETURN_QUESTIONS", raising=False)
    assert sessions.max_questions() == 5


def test_ttl_is_configurable(monkeypatch):
    monkeypatch.setenv("CONSULT_SESSION_TTL_S", "60")
    cs = sessions.open_session("alice", "c1", "ag1", "F", object(), now=100.0)
    assert sessions.get(cs.id, "alice", "c1", "ag1", now=150.0) is cs
    assert sessions.get(cs.id, "alice", "c1", "ag1", now=161.0) is None


def test_no_return_question_in_a_temporary_chat_or_without_a_conversation(monkeypatch):
    assert consult.can_ask_back({}, "c1") is True
    assert consult.can_ask_back({"ephemeral": True}, "c1") is False
    assert consult.can_ask_back({"eval": True}, "c1") is False
    assert consult.can_ask_back({}, None) is False
    monkeypatch.setenv("CONSULT_RETURN_QUESTIONS", "0")
    assert consult.can_ask_back({}, "c1") is False


def test_ask_caller_is_refused_outside_a_consult_sub_turn(client, fam):
    from assist.agents import service as agents
    t = agents.AgentTurn("a", "A", "", None, None, [], owner="alice")
    assert t.allows("ask_caller") is False          # a chat with the agent
    t.consult = True
    assert t.allows("ask_caller") is True


def test_the_roster_and_tool_explain_the_flow_and_the_guide(client, fam):
    mk(client)
    fam.llm_reply("ok")
    turn(client, fam)
    req = fam.llm_requests[-1]
    assert "needs_input" in system(req) and "continue_session" in system(req)
    desc = next(t["function"]["description"] for t in req["tools"] if t["function"]["name"] == consult.NAME)
    assert "Guide, not a form" in desc and "continue_session" in desc
    assert len(desc) < 1700
