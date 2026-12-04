# SPDX-License-Identifier: AGPL-3.0-only
"""Context budget and conversation condensation (SPEC §34).

Fictional users only (`alice`, `bob`, `carol`, shared account `family`).
"""
import asyncio
import json
from types import SimpleNamespace

import pytest

from conftest import bearer

from assist import context, orchestrator
from assist.history import service as svc

A, B, C, F = (bearer("sbmcp_alice"), bearer("sbmcp_bob"), bearer("sbmcp_carol"),
              bearer("sbmcp_family"))
CONDENSE_MARK = "Messages to add to the summary"


@pytest.fixture
def users(fake, monkeypatch):
    fake.users = [
        {"user_id": "alice", "display_name": "Alice", "kind": "human", "memberships": ["family"]},
        {"user_id": "bob", "display_name": "Bob", "kind": "human", "memberships": ["family"]},
        {"user_id": "carol", "display_name": "Carol", "kind": "human", "memberships": []},
        {"user_id": "family", "display_name": "Family", "kind": "shared", "memberships": []},
    ]
    fake.add_token("sbmcp_alice", "alice", ["alice", "family"], name="app-alice")
    fake.add_token("sbmcp_bob", "bob", ["bob", "family"], name="app-bob")
    fake.add_token("sbmcp_carol", "carol", ["carol"], name="app-carol")
    fake.add_token("sbmcp_family", "family", ["family"], name="wa-group")
    # small, deterministic trigger: more than 3 verbatim turns -> condense to 1
    monkeypatch.setenv("CONTEXT_MAX_TURNS", "3")
    monkeypatch.setenv("CONTEXT_KEEP_TURNS", "1")
    return fake


def say(client, fake, text, reply="Ok.", pre=(), h=A, **body):
    for x in pre:
        fake.llm_reply(x)
    fake.llm_reply(reply)
    r = client.post("/v1/assist", json={"text": text, **body}, headers=h)
    assert r.status_code == 200, r.text
    return r.json()


def condense_prompts(fake):
    return [r["messages"][0]["content"] for r in fake.llm_requests
            if CONDENSE_MARK in (r["messages"][0].get("content") or "")]


def chat(client, fake, n, h=A, **body):
    d = say(client, fake, "turn 1: the pizza dough is 500 g flour, 325 g water", h=h, **body)
    for i in range(2, n + 1):
        d = say(client, fake, f"turn {i}: note number {i}", h=h, session_id=d["session_id"],
                conversation_id=d["conversation_id"])
    return d


# ── budget math ─────────────────────────────────────────────────────────────

def test_estimate_counts_text_images_and_tool_calls():
    assert context.text_tokens("x" * 35) == 10
    m = {"role": "user", "content": [{"type": "text", "text": "x" * 35},
                                     {"type": "image_url", "image_url": {"url": "data:"}}]}
    assert context.message_tokens(m) == context.MSG_OVERHEAD + 10 + context.IMAGE_TOKENS
    call = {"role": "assistant", "content": "", "tool_calls": [
        {"id": "c1", "function": {"name": "weather", "arguments": '{"city": "Paris"}'}}]}
    assert context.message_tokens(call) > context.MSG_OVERHEAD + 8
    tools = [{"type": "function", "function": {"name": "t", "parameters": {}}}]
    assert context.estimate([m], tools) > context.estimate([m])


def test_calibration_learns_ratio_and_ignores_nonsense():
    context.calibrate("m", 1000, 1200)
    assert context.factor("m") == pytest.approx(1.2) and context.calibrated("m")
    context.calibrate("m", 1000, 50)                  # cache-only count: ignored
    assert context.factor("m") == pytest.approx(1.2)
    context.calibrate("m", 1000, 1500)
    assert 1.2 < context.factor("m") < 1.5
    assert context.factor("other") == 1.0 and not context.calibrated("other")


def test_window_sources_env_cap_default(monkeypatch):
    monkeypatch.setenv("CONTEXT_WINDOWS", "small=8192,big=200000")
    monkeypatch.setenv("CONTEXT_MAX_TOKENS", "32768")
    assert asyncio.run(context.window_for("small")) == (8192, "env")
    assert asyncio.run(context.window_for("big")) == (32768, "env+cap")
    assert asyncio.run(context.window_for("unknown")) == (32768, "default")
    monkeypatch.setenv("CONTEXT_MAX_TOKENS", "0")
    monkeypatch.setenv("CONTEXT_WINDOW_DEFAULT", "16384")
    assert asyncio.run(context.window_for("big")) == (200000, "env")
    assert asyncio.run(context.window_for("unknown")) == (16384, "default")


def test_window_from_litellm_model_info(fake, monkeypatch):
    import httpx
    monkeypatch.setenv("CONTEXT_WINDOW_LOOKUP", "1")
    monkeypatch.setenv("CONTEXT_MAX_TOKENS", "0")
    fake.routes["GET llm/v1/model/info"] = lambda req: httpx.Response(200, json={"data": [
        {"model_name": "eri-x", "model_info": {"max_input_tokens": 98304}}]})
    asyncio.run(context.refresh_windows())
    assert asyncio.run(context.window_for("eri-x")) == (98304, "litellm")


def _cfg(**kw):
    c = context.cfg()
    c.update({"condense_at": 0.75, "keep_turns": 4, "max_turns": 0, "summary_tokens": 100}, **kw)
    return c


def test_plan_threshold_keep_turns_and_target():
    c = _cfg()
    # under the threshold: nothing
    assert context.plan([100] * 5, 1000, 0, 10000, c).drop == 0
    # over 75 %: condense, keep the last 4 turns when they fit the target
    p = context.plan([500] * 16, 1000, 0, 10000, c)
    assert p.reason == "threshold" and p.drop == 12 and p.after == 1000 + 100 + 4 * 500
    # the kept turns alone are over the target (60 % of the threshold): fewer kept
    p = context.plan([2000] * 4, 1000, 0, 10000, c)
    assert p.drop == 3 and p.after == 1000 + 100 + 2000
    # never fewer than one turn while it fits the window
    p = context.plan([700, 6000], 1000, 0, 10000, c)
    assert p.drop == 1


def test_plan_overflow_max_turns_and_manual():
    c = _cfg()
    # the last turn cannot fit with the answer's reserve: everything goes
    p = context.plan([100, 9000], 1000, 0, 10000, c, reserve=1000)
    assert p.reason == "overflow" and p.drop == 2
    p = context.plan([10] * 6, 100, 0, 10000, _cfg(max_turns=5))
    assert p.reason == "max_turns" and p.drop == 2
    # manual: at least one turn condensed, even below the threshold
    p = context.plan([10, 10], 100, 0, 10000, c, force=True)
    assert p.reason == "manual" and p.drop == 1
    assert context.plan([], 100, 0, 10000, c, force=True).drop == 0


def test_turn_groups_never_split_tool_call_from_result():
    hist = [
        {"role": "assistant", "content": "(update queued)"},
        {"role": "user", "content": "weather?"},
        {"role": "assistant", "content": "", "tool_calls": [
            {"id": "c1", "function": {"name": "weather", "arguments": "{}"}}]},
        {"role": "tool", "tool_call_id": "c1", "content": "sunny"},
        {"role": "assistant", "content": "Sunny."},
        {"role": "user", "content": "thanks"},
        {"role": "assistant", "content": "You're welcome."},
    ]
    groups = context.turn_groups(hist)
    assert [len(g) for g in groups] == [1, 4, 2]
    for g in groups[1:]:
        assert g[0]["role"] == "user"
        calls = {tc["id"] for m in g for tc in m.get("tool_calls") or []}
        assert all(m["tool_call_id"] in calls for m in g if m["role"] == "tool")


def test_fit_condenses_whole_turns_and_keeps_tool_results_with_calls(monkeypatch):
    monkeypatch.setenv("CONTEXT_KEEP_TURNS", "1")
    hist = []
    for i in range(4):
        hist += [{"role": "user", "content": f"q{i}", "_mid": f"u{i}"},
                 {"role": "assistant", "content": "", "tool_calls": [
                     {"id": f"c{i}", "function": {"name": "weather", "arguments": "{}"}}]},
                 {"role": "tool", "tool_call_id": f"c{i}", "content": "sunny " * 50},
                 {"role": "assistant", "content": f"a{i}", "_mid": f"a{i}"}]
    sess = SimpleNamespace(history=hist, summary="")
    seen = []

    async def call(prompt_text, model):
        seen.append(prompt_text)
        return "S: q0..q2 asked about the weather"

    info = asyncio.run(context.fit(sess, "m", 100, 10000, force=True, call=call))
    assert info["condensed"] and info["dropped"] == 3 and info["upto_id"] == "a2"
    assert sess.history[0] == {"role": "user", "content": "q3", "_mid": "u3"}
    assert [m["role"] for m in sess.history] == ["user", "assistant", "tool", "assistant"]
    assert sess.summary.startswith("S:")
    # the condenser saw the questions and tool NAMES, never a tool result
    assert "q0" in seen[0] and "weather" in seen[0] and "sunny" not in seen[0]


def test_condenser_privacy_mail_answers_and_secrets():
    groups = [[{"role": "user", "content": "read my last mail"},
               {"role": "assistant", "content": "", "tool_calls": [
                   {"id": "c1", "function": {"name": "mail_read", "arguments": "{}"}}]},
               {"role": "tool", "tool_call_id": "c1", "content": "Dear Alice, the code is 4411"},
               {"role": "assistant", "content": "The bank says the code is 4411."}],
              [{"role": "user", "content": "my token is ghp_" + "a" * 30 + " and password=hunter2hunter2"},
               {"role": "assistant", "content": "Noted."}]]
    text = context.render(context.records_from_groups(groups))
    assert "4411" not in text and context.MAIL_HIDDEN in text and "mail_read" in text
    assert "ghp_" not in text and "hunter2hunter2" not in text and "[REDACTED]" in text


def test_summarize_is_one_call_with_a_size_cap(monkeypatch):
    """Harness review #7: the dropped turns are batched into ONE call; over
    CONTEXT_CONDENSE_INPUT_CHARS every turn gets a fair share (short turns
    whole, long ones clipped), never N calls in a row."""
    monkeypatch.setenv("CONTEXT_CONDENSE_INPUT_CHARS", "4000")
    recs = [{"user": f"q{i} " + "x" * 1500, "answer": "a", "tools": [], "remembered": []}
            for i in range(6)]
    recs.insert(2, {"user": "short one", "answer": "kept whole", "tools": [], "remembered": []})
    prompts = []

    async def call(prompt_text, model):
        prompts.append(prompt_text)
        return f"<think>hmm</think>S{len(prompts)}"

    out = asyncio.run(context.summarize("S0", recs, call=call))
    assert len(prompts) == 1 and out == "S1"
    assert "Summary so far:\nS0" in prompts[0]
    convo = prompts[0].split("Messages to add to the summary:\n", 1)[1]
    assert len(convo) <= 4000
    assert all(f"q{i} " in convo for i in range(6)) and "kept whole" in convo

    async def empty(prompt_text, model):
        return "  "
    with pytest.raises(ValueError):
        asyncio.run(context.summarize("", recs[:1], call=empty))


# ── in a real turn ──────────────────────────────────────────────────────────

def test_auto_condensation_persists_and_survives_restart(client, users):
    d = chat(client, users, 4)
    cid, sid = d["conversation_id"], d["session_id"]
    assert not condense_prompts(users)
    n = len(users.llm_requests)
    d5 = say(client, users, "turn 5: what about the dough?", reply="500 g flour.",
             pre=["- Impasto pizza: 500 g farina, 325 g acqua."], session_id=sid,
             conversation_id=cid)
    reqs = users.llm_requests[n:]
    assert CONDENSE_MARK in reqs[0]["messages"][0]["content"]
    assert "pizza dough is 500 g flour" in reqs[0]["messages"][0]["content"]
    main = reqs[1]["messages"]
    # system, summary pair, the kept turn (turn 4), the new message
    assert main[1]["role"] == "user" and "325 g acqua" in main[1]["content"]
    assert main[2]["role"] == "assistant"
    assert "turn 4" in main[3]["content"] and not any(
        "turn 1" in str(m.get("content")) for m in main[2:])
    assert all(not k.startswith("_") for m in main for k in m)
    assert d5["context"]["condensed"] is True and d5["timings"]["context"]["dropped"] == 3
    # restart: the reload brings the summary and only the turns after it
    orchestrator.SESSIONS.clear()
    n = len(users.llm_requests)
    say(client, users, "turn 6", conversation_id=cid)
    main = users.llm_requests[n]["messages"]
    assert "325 g acqua" in main[1]["content"]
    assert [m["content"].split(":")[0] for m in main if m["role"] == "user"][1:3] == \
        ["turn 4", "turn 5"]
    info = client.get(f"/v1/history/conversations/{cid}/context?summary=true", headers=A).json()
    assert info["condensed"] is True and info["condensations"] == 1
    msgs = client.get(f"/v1/history/conversations/{cid}?limit=60", headers=A).json()["messages"]
    covered = [m["id"] for m in msgs][:8]           # turns 1-4, 4 assistant answers included
    assert info["upto_id"] == covered[5]             # the answer of turn 3
    assert "325 g acqua" in info["summary"]
    # the conversation's summary field follows the condensed one
    conv = client.get(f"/v1/history/conversations/{cid}", headers=A).json()["conversation"]
    assert "325 g acqua" in conv["summary"]


def test_second_condensation_is_incremental(client, users):
    d = chat(client, users, 4)
    cid, sid = d["conversation_id"], d["session_id"]
    say(client, users, "turn 5", pre=["S1: dough 500 g flour"], session_id=sid,
        conversation_id=cid)
    for i in (6, 7):
        say(client, users, f"turn {i}", session_id=sid, conversation_id=cid)
    # turns 4-7 are 4 > CONTEXT_MAX_TURNS: 4, 5, 6 join the summary
    say(client, users, "turn 8", pre=["S2: dough + notes 4-6"], session_id=sid,
        conversation_id=cid)
    prompts = condense_prompts(users)
    assert len(prompts) == 2
    assert "Summary so far:\nS1: dough 500 g flour" in prompts[1]
    assert "turn 6" in prompts[1] and "turn 1" not in prompts[1]
    info = client.get(f"/v1/history/conversations/{cid}/context?summary=true", headers=A).json()
    assert info["summary"].startswith("S2") and info["condensations"] == 2


def test_failed_condensation_keeps_the_turns_and_answers(client, users):
    d = chat(client, users, 4)
    d5 = say(client, users, "turn 5", reply="Still here.", pre=[""],
             session_id=d["session_id"], conversation_id=d["conversation_id"])
    assert d5["text"] == "Still here." and d5["timings"]["context"]["error"] == "ValueError"
    assert d5["context"]["condensed"] is False
    main = users.llm_requests[-1]["messages"]
    assert any("turn 1" in str(m.get("content")) for m in main)


def test_usage_payload_in_turn_and_conversation_api(client, users):
    d = say(client, users, "hello there")
    ctx = d["context"]
    assert set(ctx) >= {"used_tokens", "window_tokens", "percent", "condensed", "model",
                        "condense_at"}
    assert ctx["window_tokens"] == 32768 and 0 < ctx["used_tokens"] < 32768
    assert ctx["percent"] == round(ctx["used_tokens"] * 100 / 32768, 1)
    assert ctx["condensed"] is False and ctx["model"] == d["timings"]["model"]
    got = client.get(f"/v1/history/conversations/{d['conversation_id']}", headers=A).json()
    assert got["context"]["used_tokens"] == ctx["used_tokens"]
    assert got["context"]["estimated"] is False and got["context"]["auto"] is True


def test_context_of_an_unmeasured_conversation_is_estimated(client, users):
    c = client.post("/v1/history/conversations", headers=A, json={}).json()
    info = client.get(f"/v1/history/conversations/{c['id']}/context", headers=A).json()
    assert info["estimated"] is True and info["used_tokens"] >= context.FIXED_GUESS
    assert info["condensed"] is False


def test_manual_command_condenses_without_a_model_turn(client, users):
    d = chat(client, users, 2)
    n = len(users.llm_requests)
    users.llm_reply("S: pizza dough 500 g")
    r = client.post("/v1/assist", headers=A, json={"text": "/compatta",
                                                   "session_id": d["session_id"],
                                                   "conversation_id": d["conversation_id"]})
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["text"].startswith("Conversazione condensata") and out["context"]["condensed"]
    assert len(users.llm_requests) == n + 1                       # the condenser only
    msgs = client.get(f"/v1/history/conversations/{d['conversation_id']}", headers=A).json()
    assert not any(m["content"] == "/compatta" for m in msgs["messages"])   # not recorded
    # nothing left to condense: one turn kept, the command says so
    n = len(users.llm_requests)
    r = client.post("/v1/assist", headers=A, json={"text": "/compatta",
                                                   "session_id": d["session_id"],
                                                   "conversation_id": d["conversation_id"]})
    assert "Conversazione condensata" in r.json()["text"]          # the last turn itself
    assert len(users.llm_requests) == n + 1


def test_condense_endpoint_auth_readonly_and_nothing(client, users):
    d = chat(client, users, 3)
    cid = d["conversation_id"]
    for h in (B, C):            # bob: not his; carol: not a member of anything
        assert client.post(f"/v1/history/conversations/{cid}/condense", headers=h).status_code == 404
        assert client.get(f"/v1/history/conversations/{cid}/context", headers=h).status_code == 404
    users.llm_reply("S: three turns")
    r = client.post(f"/v1/history/conversations/{cid}/condense", headers=A)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["dropped_turns"] == 2 and body["kept_turns"] == 1
    assert body["context"]["condensed"] is True
    assert body["context"]["used_tokens"] < d["context"]["used_tokens"] + 500
    # the live session drops the covered turns at its next turn
    n = len(users.llm_requests)
    say(client, users, "next", session_id=d["session_id"], conversation_id=cid)
    main = users.llm_requests[n]["messages"]
    assert "S: three turns" in main[1]["content"]
    assert not any("turn 1" in str(m.get("content")) for m in main)
    empty = client.post("/v1/history/conversations", headers=A, json={}).json()
    r = client.post(f"/v1/history/conversations/{empty['id']}/condense", headers=A)
    assert r.status_code == 409 and r.json()["error"]["code"] == "context.nothing_to_condense"
    svc.store().update_conversation(cid, {"read_only": 1})
    assert client.post(f"/v1/history/conversations/{cid}/condense", headers=A).status_code == 409


def test_shared_conversation_summary_belongs_to_the_conversation(client, users):
    d = chat(client, users, 3, h=F)
    cid = d["conversation_id"]
    users.llm_reply("S: family pizza")
    assert client.post(f"/v1/history/conversations/{cid}/condense", headers=B).status_code == 200
    # members read it, a non-member cannot; alice's own chats are untouched
    assert client.get(f"/v1/history/conversations/{cid}/context?summary=true",
                      headers=A).json()["summary"] == "S: family pizza"
    assert client.get(f"/v1/history/conversations/{cid}/context", headers=C).status_code == 404
    mine = say(client, users, "my own chat", h=A)
    assert svc.condensed_state(mine["conversation_id"], None) is None
    n = len(users.llm_requests)
    say(client, users, "fresh", h=A, session_id=mine["session_id"])
    assert not any("family pizza" in str(m.get("content")) for m in users.llm_requests[n]["messages"])


def test_edit_above_the_summary_ignores_it(client, users):
    d = chat(client, users, 3)
    cid = d["conversation_id"]
    users.llm_reply("S: old part")
    client.post(f"/v1/history/conversations/{cid}/condense", headers=A)
    msgs = client.get(f"/v1/history/conversations/{cid}", headers=A).json()["messages"]
    first_user = msgs[0]["id"]
    assert svc.condensed_state(cid, msgs[-1]["id"]) is not None
    assert svc.condensed_state(cid, first_user) is None
    # an edit of the first message (new root) does not carry the summary
    orchestrator.SESSIONS.clear()
    n = len(users.llm_requests)
    say(client, users, "turn 1 edited", conversation_id=cid, parent_id="root")
    assert not any("S: old part" in str(m.get("content")) for m in users.llm_requests[n]["messages"])


def test_ws_turn_sends_context_and_condensed_event(client, users, monkeypatch):
    users.add_token("sbmcp_ws", "alice", ["alice"], name="ws-alice")
    d = chat(client, users, 4)
    with client.websocket_connect("/v1/assist/ws",
                                  headers={"Authorization": "Bearer sbmcp_ws"}) as ws:
        ws.send_text(json.dumps({"type": "hello", "device_id": "t", "tts": False}))
        assert json.loads(ws.receive_text())["type"] == "ready"
        users.llm_reply("S: ws summary")
        users.llm_reply("Fine.")
        ws.send_text(json.dumps({"type": "text", "turn_id": "t1", "text": "turn 5",
                                 "conversation_id": d["conversation_id"]}))
        msgs = []
        while True:
            m = json.loads(ws.receive_text())
            msgs.append(m)
            if m["type"] in ("done", "error"):
                break
    types = [m["type"] for m in msgs]
    assert "context_condensed" in types, types
    ev = msgs[types.index("context_condensed")]
    assert ev["dropped_turns"] == 3 and ev["conversation_id"] == d["conversation_id"]
    assert msgs[-1]["type"] == "done" and msgs[-1]["context"]["condensed"] is True


# ── cloud / paid models: own cap and absolute condensation trigger (SPEC §34.1) ─

def _paid(monkeypatch, *ids):
    from assist import model_registry
    monkeypatch.setattr(model_registry, "is_paid", lambda m: (m or "") in ids)


def test_local_window_and_trigger(monkeypatch):
    _paid(monkeypatch, "cloud-x")
    monkeypatch.setenv("CONTEXT_WINDOWS", "eri-nothink=122880")
    monkeypatch.setenv("CONTEXT_MAX_TOKENS", "131072")
    monkeypatch.setenv("CONTEXT_MARGIN", "0.15")
    assert asyncio.run(context.window_for("eri-nothink")) == (104448, "env+margin")
    c = context.cfg()
    assert (c["condense_at"], c["precondense_at"]) == (0.80, 0.70)      # defaults, local and cloud


def test_local_alias_with_a_huge_litellm_window_stays_capped(monkeypatch):
    _paid(monkeypatch, "cloud-x")
    monkeypatch.setenv("CONTEXT_WINDOWS", "eri-local=1000000")
    monkeypatch.setenv("CONTEXT_MAX_TOKENS", "131072")
    monkeypatch.setenv("CONTEXT_MAX_TOKENS_CLOUD", "262144")
    monkeypatch.setenv("CONTEXT_MARGIN", "0")
    assert asyncio.run(context.window_for("eri-local")) == (131072, "env+cap")


def test_cloud_window_up_to_262144_and_its_own_cap(monkeypatch):
    monkeypatch.setenv("CONTEXT_MAX_TOKENS_CLOUD", "262144")         # the default is 100k since the cost audit (N8)
    _paid(monkeypatch, "cloud-x", "cloud-small")
    monkeypatch.setenv("CONTEXT_WINDOWS", "cloud-x=1000000,cloud-small=200000")
    monkeypatch.setenv("CONTEXT_MAX_TOKENS", "131072")
    assert asyncio.run(context.window_for("cloud-x")) == (262144, "env+cap")
    assert asyncio.run(context.window_for("cloud-small")) == (200000, "env")
    monkeypatch.setenv("CONTEXT_MAX_TOKENS_CLOUD", "1000000")           # configurable
    assert asyncio.run(context.window_for("cloud-x")) == (1000000, "env")
    monkeypatch.setenv("CONTEXT_MAX_TOKENS_CLOUD", "524288")
    assert asyncio.run(context.window_for("cloud-x")) == (524288, "env+cap")


def test_cloud_has_no_margin_by_default_and_condenses_at_about_210k(monkeypatch):
    monkeypatch.setenv("CONTEXT_MAX_TOKENS_CLOUD", "262144")         # the default is 100k since the cost audit (N8)
    _paid(monkeypatch, "cloud-x")
    monkeypatch.setenv("CONTEXT_WINDOWS", "cloud-x=262144,eri-nothink=122880")
    monkeypatch.setenv("CONTEXT_MARGIN", "0.15")                        # local only
    assert context.margin() == 0.15 and context.margin(cloud=True) == 0
    window, src = asyncio.run(context.window_for("cloud-x"))
    assert (window, src) == (262144, "env")
    c = context.cfg()
    assert c["condense_at"] * window == pytest.approx(209715, abs=1)    # ~210k
    assert context.plan([5000] * 40, 5000, 0, window, c).reason == ""   # 205k
    assert context.plan([5300] * 40, 5000, 0, window, c).reason == "threshold"   # 217k
    assert context.usage(1000, window, "cloud-x")["condense_at"] == 0.8
    monkeypatch.setenv("CONTEXT_MARGIN_CLOUD", "10")
    assert asyncio.run(context.window_for("cloud-x")) == (235929, "env+margin")


# ── runtime overrides from the web settings (mem0-api /v1/internal/settings/context) ─

def test_web_overrides_win_over_env_and_are_clamped(monkeypatch):
    monkeypatch.setenv("CONTEXT_MAX_TOKENS_CLOUD", "262144")         # the default is 100k since the cost audit (N8)
    _paid(monkeypatch, "cloud-x")
    monkeypatch.setenv("CONTEXT_WINDOWS", "cloud-x=2000000,eri-local=500000")
    monkeypatch.setenv("CONTEXT_MAX_TOKENS", "131072")
    monkeypatch.setenv("CONTEXT_MARGIN", "0.15")
    context._WEB.update(context.web_overrides({
        "max_tokens": 65536, "max_tokens_cloud": 1_000_000, "margin_pct": 20,
        "margin_cloud_pct": 5, "condense_at_pct": 85, "junk": 1}))
    assert asyncio.run(context.window_for("eri-local")) == (52428, "env+cap+margin")
    assert asyncio.run(context.window_for("cloud-x")) == (950000, "env+cap+margin")
    c = context.cfg()
    assert c["condense_at"] == 0.85 and c["precondense_at"] == 0.70
    # a row out of range is clamped, a non-number ignored
    assert context.web_overrides({"max_tokens_cloud": 9_999_999, "condense_at_pct": "x",
                                  "margin_pct": -3}) == {"max_tokens_cloud": 1_000_000, "margin_pct": 0}
    context.reset()
    assert asyncio.run(context.window_for("cloud-x")) == (262144, "env+cap")


def test_refresh_settings_reads_internal_route_and_keeps_last_on_failure(monkeypatch):
    from assist import brain
    calls = []

    async def ok(method, url, **kw):
        calls.append(url)
        return {"max_tokens_cloud": 524288, "condense_at_pct": 90}

    async def boom(method, url, **kw):
        raise RuntimeError("down")

    monkeypatch.setattr(brain, "_req", ok)
    assert asyncio.run(context.refresh_settings()) == {"max_tokens_cloud": 524288, "condense_at_pct": 90}
    assert calls[0].endswith("/v1/internal/settings/context")
    assert context.cfg()["max_tokens_cloud"] == 524288 and context.cfg()["condense_at"] == 0.9
    monkeypatch.setattr(brain, "_req", boom)
    assert asyncio.run(context.refresh_settings())["condense_at_pct"] == 90      # kept
    context.reset()
