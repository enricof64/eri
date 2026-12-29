# SPDX-License-Identifier: MPL-2.0
"""ERI consults a specialist agent (SPEC §117): the roster in the system
prompt, `consult_agent`, its caps, depth, errors, LLM admission and approvals.

Fictional users only: `alice` and `bob` are members of the shared account
`family`; `carol` is not. Generic agent names (Finance, Chef).
"""
import asyncio
import json

import pytest

from conftest import bearer

from assist import llm, orchestrator
from assist.agents import consult
from assist.agents import service as agents
from assist.auth import Principal
from assist.tools import REGISTRY, ServerTool

A, B, C = bearer("sbmcp_alice"), bearer("sbmcp_bob"), bearer("sbmcp_carol")


@pytest.fixture
def fam(fake):
    fake.users = [
        {"user_id": "alice", "display_name": "Alice", "kind": "human", "is_admin": True,
         "memberships": ["family"]},
        {"user_id": "bob", "display_name": "Bob", "kind": "human", "memberships": ["family"]},
        {"user_id": "carol", "display_name": "Carol", "kind": "human", "memberships": []},
        {"user_id": "family", "display_name": "Family", "kind": "shared", "memberships": []},
    ]
    fake.add_token("sbmcp_alice", "alice", ["alice", "family"], name="app-alice")
    fake.add_token("sbmcp_bob", "bob", ["bob", "family"], name="app-bob")
    fake.add_token("sbmcp_carol", "carol", ["carol", "family"], name="app-carol")
    agents.store()._rows("DELETE FROM agents")
    return fake


def mk(client, h=A, **kw):
    body = {"name": "Finance", "description": "Personal finances: accounts and budgets. Long text.",
            "instructions": "You are the finance agent.", "tools": ["web_search"], **kw}
    r = client.post("/v1/agents", json=body, headers=h)
    assert r.status_code == 201, r.text
    return r.json()


def tool_names(req):
    return [t["function"]["name"] for t in req.get("tools") or []]


def system(req):
    return req["messages"][0]["content"]


def turn(client, fam, text="hello", h=A, **kw):
    r = client.post("/v1/assist", json={"text": text, **kw}, headers=h)
    assert r.status_code == 200, r.text
    return r.json()


def tool_results(req):
    return [m["content"] for m in req["messages"] if m["role"] == "tool"]


# ── roster ──────────────────────────────────────────────────────────────────

def test_no_agents_no_roster_and_no_tool(client, fam):
    fam.llm_reply("hi")
    turn(client, fam)
    req = fam.llm_requests[-1]
    assert consult.NAME not in tool_names(req)
    assert "Specialist agents" not in system(req)


def test_roster_follows_the_agents_and_is_byte_identical(client, fam):
    fin = mk(client)
    mk(client, name="Chef", description="", summary="Recipes, cooking times and the pantry.")
    fam.llm_reply("a")
    turn(client, fam)
    first = fam.llm_requests[-1]
    sp = system(first)
    assert consult.NAME in tool_names(first)
    assert "- Chef: Recipes, cooking times and the pantry.\n- Finance: Personal finances: accounts and budgets." in sp
    assert "Long text" not in sp            # first sentence only
    assert "under its name" in sp and "relay=false" in sp
    # deterministic: same agents, same bytes (prompt cache)
    fam.llm_reply("b")
    turn(client, fam, "again")
    assert system(fam.llm_requests[-1]) == sp
    assert json.dumps(fam.llm_requests[-1]["tools"]) == json.dumps(first["tools"])
    # removing an agent removes exactly its line
    assert client.delete(f"/v1/agents/{fin['id']}", headers=A).status_code == 200
    fam.llm_reply("c")
    turn(client, fam, "third")
    sp2 = system(fam.llm_requests[-1])
    assert "- Finance" not in sp2 and "- Chef:" in sp2
    assert sp2 == sp.replace("\n- Finance: Personal finances: accounts and budgets.", "")


def test_roster_respects_ownership(client, fam):
    mk(client)                                              # alice's, private
    mk(client, name="Groceries", owner="family", description="The family's shopping list.")
    mk(client, name="Translator", visibility="everyone", description="Translates text.")
    for h, want, not_want in ((A, ["Finance", "Groceries", "Translator"], []),
                              (B, ["Groceries", "Translator"], ["Finance"]),
                              (C, ["Translator"], ["Finance", "Groceries"])):
        fam.llm_reply("x")
        turn(client, fam, h=h)
        sp = system(fam.llm_requests[-1])
        for n in want:
            assert f"- {n}" in sp
        for n in not_want:
            assert f"- {n}" not in sp


def test_summary_is_stored_exported_and_patchable(client, fam):
    a = mk(client, summary="  Accounts,   budgets  ")
    assert a["summary"] == "Accounts, budgets"
    assert client.get(f"/v1/agents/{a['id']}/export", headers=A).json()["summary"] == "Accounts, budgets"
    r = client.patch(f"/v1/agents/{a['id']}", json={"summary": ""}, headers=A).json()
    assert "summary" not in r
    assert consult.summary_of(agents.store().get(a["id"])) == "Personal finances: accounts and budgets."


# ── consult_agent ───────────────────────────────────────────────────────────

def test_happy_path_runs_the_agent_and_returns_its_answer(client, fam):
    mk(client)
    fam.llm_reply("", [("consult_agent", {"agent": "finance", "question": "What is my balance?",
                                          "context": "The user asked about the main account.",
                                          "relay": False})])
    fam.llm_reply("", [("ask_user", {"questions": [{"question": "Which account?"}]})])  # agent: refused
    fam.llm_reply("The balance is 1234 EUR.")                                          # agent answer
    fam.llm_reply("Finance says: 1234 EUR.")                                           # ERI
    r = turn(client, fam, "quanto ho sul conto?")
    assert r["text"] == "Finance says: 1234 EUR."
    main1, sub1, sub2, main2 = fam.llm_requests[-4:]
    # the sub-turn: the agent's instructions, the consult line, the question and
    # the short context, none of ERI's conversation
    user = sub1["messages"][-1]["content"]
    assert "You are the finance agent." in user and agents.CONSULTED in user
    assert "What is my balance?" in user and "The user asked about the main account." in user
    assert "quanto ho sul conto" not in json.dumps(sub1["messages"])
    # same cached prefix as ERI's own turn
    assert sub1["tools"][:len(main1["tools"])] == main1["tools"] and sub1["messages"][0] == main1["messages"][0]
    # the person-facing tool was refused inside the consult
    assert "tool not available" in tool_results(sub2)[0]
    out = tool_results(main2)[0]
    assert "Answer of the agent «Finance»" in out and "1234 EUR" in out
    # never recorded: the conversation holds only ERI's exchange
    msgs = client.get(f"/v1/history/conversations/{r['conversation_id']}/messages",
                      headers=A).json()["messages"]
    assert [m["role"] for m in msgs] == ["user", "assistant"]
    step = next(s for s in r["steps"] if s.get("name") == consult.NAME)
    assert step["status"] == "ok" and step["agent"] == "Finance"
    assert [x["name"] for x in step["sub"]] == ["ask_user"] and step["sub"][0]["status"] == "error"
    stored = next(s for s in msgs[1]["steps"] if s.get("name") == consult.NAME)
    assert stored["agent"] == "Finance" and stored["sub"][0]["name"] == "ask_user"


def test_unknown_agent_is_a_clear_error(client, fam):
    mk(client)
    fam.llm_reply("", [("consult_agent", {"agent": "Astrology", "question": "?"})])
    fam.llm_reply("sorry")
    turn(client, fam)
    out = tool_results(fam.llm_requests[-1])[0]
    assert "unknown agent" in out and "Finance" in out


def test_depth_one_an_agent_cannot_consult(client, fam):
    a = mk(client, tools=None)                   # every tool of the role, consult_agent too
    mk(client, name="Chef", description="Cooking.")
    r = client.post("/v1/history/conversations", json={"agent_id": a["id"]}, headers=A).json()
    fam.llm_reply("", [("consult_agent", {"agent": "Chef", "question": "?"})])
    fam.llm_reply("no")
    turn(client, fam, conversation_id=r["id"])
    assert "tool not available" in tool_results(fam.llm_requests[-1])[0]
    # and inside a consult: the sub-turn's own consult is refused too
    fam.llm_reply("", [("consult_agent", {"agent": "Finance", "question": "ask the chef", "relay": False})])
    fam.llm_reply("", [("consult_agent", {"agent": "Chef", "question": "?"})])   # agent tries
    fam.llm_reply("I cannot ask others.")
    fam.llm_reply("done")
    turn(client, fam)
    sub2 = fam.llm_requests[-2]
    assert "tool not available" in tool_results(sub2)[0]


def test_handler_refuses_inside_a_consult():
    from assist.tools import ToolContext
    p = Principal("alice", ("alice",), "t", "alice")
    tok = consult.DEPTH.set(1)
    try:
        out = asyncio.run(consult.run(ToolContext(principal=p), {"agent": "x", "question": "y"}))
    finally:
        consult.DEPTH.reset(tok)
    assert "cannot consult" in out


def test_at_most_n_consults_per_turn(client, fam, monkeypatch):
    monkeypatch.setenv("CONSULT_MAX_PER_TURN", "1")
    mk(client)
    fam.llm_reply("", [("consult_agent", {"agent": "Finance", "question": "a"}),
                       ("consult_agent", {"agent": "Finance", "question": "b"})])
    fam.llm_reply("one answer")
    fam.llm_reply("ok")
    turn(client, fam)
    outs = tool_results(fam.llm_requests[-1])
    assert sum("Answer of the agent" in o for o in outs) == 1
    assert sum("consultation limit for this turn reached (1)" in o for o in outs) == 1


def test_max_steps_of_the_consult(client, fam, monkeypatch):
    """CONSULT_MAX_STEPS=1: one step with tools, then the last one without."""
    monkeypatch.setenv("CONSULT_MAX_STEPS", "1")
    mk(client)
    fam.llm_reply("", [("consult_agent", {"agent": "Finance", "question": "a", "relay": False})])
    fam.llm_reply("", [("web_search", {"query": "x"})])
    fam.llm_reply("short answer")
    fam.llm_reply("ok")
    turn(client, fam)
    sub1, sub2 = fam.llm_requests[-3], fam.llm_requests[-2]
    assert sub1.get("tools") and not sub2.get("tools")
    sent = json.dumps(sub2["messages"], ensure_ascii=False)
    # the specialist answers ERI: it never asks «whether to go on» (that reached the person as «shall I go on?»)
    assert orchestrator.CONSULT_LAST_STEP_NOTE in sent and orchestrator.LAST_STEP_NOTE not in sent


def test_timeout_is_a_tool_error(client, fam, monkeypatch):
    monkeypatch.setenv("CONSULT_TIMEOUT_S", "1")
    mk(client)

    async def slow(*a, **k):
        await asyncio.sleep(3)
    real = orchestrator.start_turn

    async def start(*a, **k):
        if k.get("consult"):
            return await slow()
        return await real(*a, **k)
    monkeypatch.setattr(orchestrator, "start_turn", start)
    fam.llm_reply("", [("consult_agent", {"agent": "Finance", "question": "a"})])
    fam.llm_reply("it did not answer")
    r = client.post("/v1/assist", json={"text": "x"}, headers=A)
    assert r.status_code == 200
    assert "did not answer within 1 s" in tool_results(fam.llm_requests[-1])[0]


def test_one_llm_slot_does_not_deadlock(client, fam, monkeypatch):
    """A slot is held per model call, never across a turn: ERI's step returned
    its slot before the tool runs, so the agent's calls are admitted even with
    a single slot (a deadlock would end in `llm.busy` after the queue wait)."""
    monkeypatch.setenv("LLM_MAX_CONCURRENT", "1")
    monkeypatch.setenv("LLM_QUEUE_TIMEOUT_S", "2")
    seen = []
    real = llm._admit

    async def admit(priority):
        seen.append((priority, dict(llm._STATE)))
        return await real(priority)
    monkeypatch.setattr(llm, "_admit", admit)
    mk(client)
    fam.llm_reply("", [("consult_agent", {"agent": "Finance", "question": "a", "relay": False})])
    fam.llm_reply("1234 EUR")
    fam.llm_reply("done")
    r = turn(client, fam)
    assert r["text"] == "done"
    assert "1234 EUR" in tool_results(fam.llm_requests[-1])[0]
    # every call, the agent's included, found the slot free and ran interactive
    assert len(seen) >= 3 and all(p == "interactive" and s["interactive"] == 0 for p, s in seen)


def test_background_caller_keeps_its_lane(fam, client):
    mk(client)
    p = Principal("alice", ("alice", "family"), "app-alice", "alice")
    sess = orchestrator.get_session(p, None)
    lanes = []
    real = llm._admit

    async def admit(priority):
        lanes.append(priority)
        return await real(priority)
    fam.llm_reply("", [("consult_agent", {"agent": "Finance", "question": "a"})])
    fam.llm_reply("ans")
    fam.llm_reply("done")

    async def go():
        with llm.background():
            return await orchestrator.start_turn(p, sess, "x")
    llm._admit, saved = admit, llm._admit
    try:
        asyncio.run(go())
    finally:
        llm._admit = saved
    assert lanes and set(lanes) == {"background"}


def test_approvals_policy_follows_the_consult(fam, client):
    """A write of the consulted agent asks for approval like in its own chat:
    the request names the agent, belongs to ERI's conversation and keeps the
    caller's auto-resume policy (there every non-read call asks)."""
    seen = []

    async def handler(ctx, args):
        from assist import approvals
        seen.append({**approvals.origin(ctx), "user": ctx.principal.user_id,
                     "auto_resume": bool((ctx.channel or {}).get("auto_resume"))})
        return "queued for approval"
    REGISTRY["acme_write"] = ServerTool("acme_write", "Write to acme.", {"type": "object", "properties": {}},
                                        handler, idempotency="natural")
    try:
        mk(client, tools=["acme_write"])
        fam.llm_reply("", [("consult_agent", {"agent": "Finance", "question": "pay", "relay": False})])
        fam.llm_reply("", [("acme_write", {})])
        fam.llm_reply("Waiting for your approval.")
        fam.llm_reply("ok")
        r = turn(client, fam)
        assert seen[0]["agent"] == "Finance" and seen[0]["user"] == "alice"
        assert seen[0]["conversation_id"] == r["conversation_id"] and not seen[0]["auto_resume"]
        p = Principal("alice", ("alice", "family"), "app-alice", "alice")
        sess = orchestrator.get_session(p, None)
        fam.llm_reply("", [("consult_agent", {"agent": "Finance", "question": "pay", "relay": False})])
        fam.llm_reply("", [("acme_write", {})])
        fam.llm_reply("Waiting.")
        fam.llm_reply("ok")
        asyncio.run(orchestrator.start_turn(p, sess, "x", channel={"auto_resume": True}))
        assert seen[1]["auto_resume"] is True
    finally:
        REGISTRY.pop("acme_write", None)


def test_closed_profiles_are_never_offered_consult(fam, client):
    mk(client)
    p = Principal("alice", ("alice", "family"), "app-alice", "alice")
    sess = orchestrator.get_session(p, None)
    fam.llm_reply("ok")
    asyncio.run(orchestrator.start_turn(p, sess, "x", allowed_tools=["web_search", "consult_agent"]))
    assert consult.NAME not in tool_names(fam.llm_requests[-1])


def test_turn_block_and_allows_for_a_consult():
    ag = agents.AgentTurn("ag", "Finance", "Count.", None, None, [], consult=True)
    assert not ag.allows("ask_user") and not ag.allows("artifact") and not ag.allows("consult_agent")
    assert not ag.allows("set_timer", device=True) and ag.allows("web_search")
    plain = agents.AgentTurn("ag", "Finance", "Count.", None, ["web_search"], [])
    assert not plain.allows("consult_agent") and plain.allows("ask_user")
    assert agents.CONSULTED in agents.turn_block(ag, ["web_search"])
    assert agents.CONSULTED not in agents.turn_block(plain, ["web_search"])
    listed = agents.turn_block(agents.AgentTurn("ag", "F", "", None, ["web_search"], [], consult=True),
                               ["web_search", "ask_user", "load_skill", "consult_agent"])
    assert "ask_user" not in listed and "consult_agent" not in listed and "load_skill" in listed


def test_sources_of_the_agent_become_eri_numbers():
    from assist.sources import TurnSources
    ts = TurnSources()
    ts.add_web("https://example.com/a", "A")                       # ERI's own [1]
    found = [{"n": 1, "kind": "web", "url": "https://example.org/rates", "title": "Rates"},
             {"n": 2, "kind": "brain", "doc_id": "doc-7", "title": "Statement"}]
    out = consult._merge_sources("Rate 3% [1], balance [2], bogus [9].", found, ts)
    assert out == "Rate 3% [2], balance [3], bogus ."
    assert ts.get(2)["url"] == "https://example.org/rates" and ts.get(3)["doc_id"] == "doc-7"
    plain = consult._merge_sources("Rate [1].", found[:1], None)
    assert plain.startswith("Rate [1].") and "Sources:\n[1] Rates — https://example.org/rates" in plain


def test_consult_agent_is_not_selectable_for_an_agent(client, fam):
    names = [t["name"] for t in client.get("/v1/agents/tools", headers=A).json()["tools"]]
    assert consult.NAME not in names
    r = client.post("/v1/agents", json={"name": "x", "tools": ["consult_agent"]}, headers=A)
    assert r.status_code == 422


def test_consult_step_carries_the_specialists_reasoning_and_start_time(client, fam):
    mk(client)
    fam.llm_reply("", [("consult_agent", {"agent": "Finance", "question": "Balance?", "relay": False})])
    fam.llm_reply("The balance is 1234 EUR.")
    fam.llm_queue[-1]["choices"][0]["message"]["reasoning_content"] = "I check the main account first."
    fam.llm_reply("Done.")
    r = turn(client, fam, "quanto ho sul conto?")
    step = next(s for s in r["steps"] if s.get("name") == consult.NAME)
    assert step["status"] == "ok" and step["agent"] == "Finance"
    assert "main account" in step.get("think", "") and step["at"] > 1_700_000_000_000
    msgs = client.get(f"/v1/history/conversations/{r['conversation_id']}/messages", headers=A).json()["messages"]
    stored = next(s for s in msgs[1]["steps"] if s.get("name") == consult.NAME)
    assert "main account" in stored["think"] and stored["at"] == step["at"]


# ── per-agent limit (SPEC §264.8) ───────────────────────────────────────────

def _limit_ctx(agent_id, p):
    from assist.tools import ToolContext
    ctx = ToolContext(principal=p)
    ctx.agent_id = agent_id
    ctx.consults = 0
    return ctx


def test_per_agent_limit_defaults_clips_and_main_is_four(client, fam, monkeypatch):
    monkeypatch.delenv("CONSULT_MAX_PER_TURN", raising=False)
    monkeypatch.delenv("CONSULT_AGENT_MAX_PER_TURN", raising=False)
    monkeypatch.delenv("CONSULT_MAX_PER_TURN_CAP", raising=False)
    c = consult.cfg()
    assert c["per_turn"] == 4 and c["agent_per_turn"] == 1 and c["cap_per_turn"] == 10 and c["parallel"] == 3
    assert consult.agent_limit(None) == 4
    assert consult.agent_limit({"meta": {}}) == 1                       # default unchanged
    assert consult.agent_limit({"meta": {"consult_per_turn": 3}}) == 3
    assert consult.agent_limit({"meta": {"consult_per_turn": 99}}) == 10  # clipped, not an error
    monkeypatch.setenv("CONSULT_MAX_PER_TURN_CAP", "4")
    assert consult.agent_limit({"meta": {"consult_per_turn": 9}}) == 4
    monkeypatch.delenv("CONSULT_MAX_PER_TURN_CAP")
    a = mk(client, name="Caller")
    r = client.patch(f"/v1/agents/{a['id']}", headers=A, json={"can_consult": True, "consult_per_turn": 99})
    assert r.status_code == 200 and r.json()["consult_per_turn"] == 10
    r = client.patch(f"/v1/agents/{a['id']}", headers=A, json={"consult_per_turn": 0})
    assert "consult_per_turn" not in r.json()


def test_per_agent_limit_three_allows_three_and_refuses_the_fourth(client, fam):
    for n in ("Callee1", "Callee2", "Callee3", "Callee4"):
        r = client.post("/v1/agents", headers=A, json={"name": n, "description": "x. y", "instructions": "i",
                                                       "tools": ["web_search"], "callable": True})
        assert r.status_code == 201, r.text
    a = mk(client, name="Caller")
    client.patch(f"/v1/agents/{a['id']}", headers=A, json={"can_consult": True, "consult_per_turn": 3})
    p = Principal("alice", ("alice", "family"), "app-alice", "alice")
    ctx = _limit_ctx(a["id"], p)
    ctx.consults = 3
    out = asyncio.run(consult.run(ctx, {"agent": "Callee4", "question": "q"}))
    assert "consultation limit for this turn reached (3)" in out and "Callee4" in out
    assert "could not consult" in out and "new message" in out
    ctx.consults = 2                                                    # the third is not refused for the limit
    out = asyncio.run(consult.run(ctx, {"agent": "Callee3", "question": "q"}))
    assert "limit for this turn" not in out
    # default agent: the 2nd is refused with its real limit (1), not ERI's
    b = mk(client, name="Plain")
    client.patch(f"/v1/agents/{b['id']}", headers=A, json={"can_consult": True})
    ctx = _limit_ctx(b["id"], p)
    ctx.consults = 1
    assert "reached (1)" in asyncio.run(consult.run(ctx, {"agent": "Callee1", "question": "q"}))


# ── parallelism (SPEC §264.8) ───────────────────────────────────────────────

def _run_gated(monkeypatch, n_calls, parallel, fail=(), turns=1):
    monkeypatch.setenv("CONSULT_MAX_PARALLEL", str(parallel))
    live, peak, done, order = [0], [0], [], []

    async def fake(ctx, args, *a, **kw):
        i = args["i"]
        live[0] += 1
        peak[0] = max(peak[0], live[0])
        order.append(i)
        try:
            await asyncio.sleep(0.02)
            if i in fail:
                raise RuntimeError("boom")
            done.append(i)
            return "ok"
        finally:
            live[0] -= 1
    monkeypatch.setattr(consult, "_consult_run", fake)

    async def go():
        class Ctx:
            pass
        ctxs = [Ctx() for _ in range(turns)]
        calls = [consult._consult(c, {"i": (t, i)}, None, "n", None, "", "", {}, None, i, False, None, None, "q", "",
                                  False) for t, c in enumerate(ctxs) for i in range(n_calls)]
        return await asyncio.gather(*calls, return_exceptions=True)
    res = asyncio.run(go())
    return res, peak[0], done, order


def test_parallel_two_runs_five_consults_never_more_than_two_at_once(monkeypatch):
    res, peak, done, _ = _run_gated(monkeypatch, 5, 2)
    assert peak == 2 and len(done) == 5 and res == ["ok"] * 5          # all five completed, none refused


def test_parallel_one_is_a_sequence_and_zero_means_one(monkeypatch):
    _, peak, done, order = _run_gated(monkeypatch, 4, 1)
    assert peak == 1 and len(done) == 4 and order == sorted(order, key=lambda x: x[1])
    _, peak, done, _ = _run_gated(monkeypatch, 3, 0)
    assert peak == 1 and len(done) == 3


def test_parallel_cap_is_global_across_turns_and_released_on_error(monkeypatch):
    res, peak, done, _ = _run_gated(monkeypatch, 3, 2, fail=((0, 1), (1, 0)), turns=3)
    assert peak == 2                                                   # 3 turns together stay under the cap
    assert sum(isinstance(r, RuntimeError) for r in res) == 2 and len(done) == 7   # the others still ran




# ── result preview and the «why this agent» line (additive card fields) ──────

def test_answer_head_is_short_plain_and_cut_at_a_word():
    assert consult.answer_head("") == ""
    assert consult.answer_head("## Balance\n\n- **1234 EUR** on the main account.\n- Savings: 20 EUR") == \
        "Balance 1234 EUR on the main account. Savings: 20 EUR"
    long = " ".join(["word"] * 200)
    head = consult.answer_head(long)
    assert len(head) <= consult.HEAD_CHARS and head.endswith("…") and not head.endswith("wor…")


def test_why_is_only_stated_when_it_is_known():
    assert consult.why_of(None) == "model_choice"
    assert consult.why_of("nudged") == "keyword"
    assert consult.why_of("consulted") == ""


def test_consult_step_carries_answer_head_and_why(client, fam):
    mk(client)
    fam.llm_reply("", [("consult_agent", {"agent": "Finance", "question": "Balance?", "relay": False})])
    fam.llm_reply("The balance is **1234 EUR**.\n\nSecond paragraph.")
    fam.llm_reply("Done.")
    r = turn(client, fam, "quanto ho sul conto?")
    step = next(s for s in r["steps"] if s.get("name") == consult.NAME)
    assert step["status"] == "ok" and step["answer_head"] == "The balance is 1234 EUR. Second paragraph."
    assert step["why"] == "model_choice"
    msgs = client.get(f"/v1/history/conversations/{r['conversation_id']}/messages", headers=A).json()["messages"]
    stored = next(s for s in msgs[1]["steps"] if s.get("name") == consult.NAME)
    assert stored["answer_head"] == step["answer_head"] and stored["why"] == "model_choice"
