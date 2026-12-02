# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §745: `AGENT_TOOL_PACKS=on` — the big connectors of a SCOPED agent (§692) become tool packs (§180), so an
agent such as «media» (`oapi__media__*`, a hundred tools) declares a small fixed block and loads the connector on
demand. Measures the declared block before/after on synthetic prompts, checks the declared bytes do not move
between turns or when a pack is loaded, and that the agent's list is still enforced under the inner name.

Fictional people only (alice); every value is invented."""
import json

import pytest

from conftest import bearer

from assist import config, orchestrator
from assist.tools import ServerTool, packs

A = bearer("sbmcp_alice")
N_MEDIA = 24


@pytest.fixture
def fam(fake, monkeypatch):
    fake.users = [{"user_id": "alice", "display_name": "Alice", "kind": "human", "is_admin": True}]
    fake.add_token("sbmcp_alice", "alice", ["alice"], name="app-alice")
    from assist.agents import service as agents
    agents.store()._rows("DELETE FROM agents")
    monkeypatch.setenv("AGENT_TOOLS_MODE", "scoped")
    monkeypatch.setenv("TOOL_PACKS", "on")
    monkeypatch.setenv("TOOL_PACKS_USERS", "alice")
    monkeypatch.delenv("TOOL_PACKS_MODE", raising=False)
    monkeypatch.delenv("AGENT_TOOL_PACKS", raising=False)
    monkeypatch.delenv("AGENT_TOOL_PACKS_MIN", raising=False)
    config.reset()
    yield fake
    config.reset()


@pytest.fixture
def servers(monkeypatch):
    seen = []
    q = {"type": "object", "properties": {"query": {"type": "string", "description": "what to look for"},
                                          "limit": {"type": "integer"}}, "required": ["query"]}

    def mk(name, label):
        async def handler(ctx, args):
            seen.append((name, dict(args)))
            return f"{name}: 2 risultati"
        return ServerTool(name, f"[{label}] {name.split('__')[-1]}: look things up in the library, returns a short "
                                f"list with titles, years and ids", q, handler, source="mcp:x",
                          ability=f"tools of «{label}»", read_only=True)
    ts = [mk(f"oapi__media__tool_{i:02d}", "Media") for i in range(N_MEDIA)]
    ts += [mk("mcp__notes__a", "Notes"), mk("mcp__notes__b", "Notes")]          # a small connector (2 tools)
    ts += [mk(f"oapi__other__t{i}", "Other") for i in range(9)]                 # a big one the agent does NOT list
    monkeypatch.setattr(orchestrator, "mcp_tools_for", lambda *a, **kw: list(ts))
    return seen


def _agent(client, tools=("ask_brain", "oapi__media__*", "mcp__notes__*")):
    r = client.post("/v1/agents", json={"name": "Media", "instructions": "Manage the library.",
                                        "tools": list(tools)}, headers=A)
    assert r.status_code == 201, r.text
    c = client.post("/v1/history/conversations", json={"agent_id": r.json()["id"]}, headers=A)
    assert c.status_code == 201, c.text
    return c.json()["id"]


def _say(client, fam, cid, text, *calls):
    for c in calls:
        fam.llm_reply("", tool_calls=[c])
    fam.llm_reply("ok")
    r = client.post("/v1/assist", json={"text": text, "conversation_id": cid, "client": "chat"}, headers=A)
    assert r.status_code == 200, r.text
    return r.json(), fam.llm_requests[-1 - len(calls)]


def _names(req):
    return [t["function"]["name"] for t in req.get("tools") or []]


def _tokens(req):
    return len(json.dumps(req.get("tools") or [], ensure_ascii=False)) / 3.83      # the audit's chars/token


PROMPTS = ["ciao", "cosa c'e' di nuovo in libreria?", "cerca un film di fantascienza", "grazie, basta cosi'"]


def test_flag_off_declares_the_whole_connector_as_before(client, fam, servers, monkeypatch):
    cid = _agent(client)
    _, req = _say(client, fam, cid, "ciao")
    n = _names(req)
    assert sum(x.startswith("oapi__media__") for x in n) == N_MEDIA and packs.LOAD not in n
    assert not any(x.startswith("oapi__other__") for x in n)           # scoped (§692): unlisted stays out
    monkeypatch.setenv("AGENT_TOOL_PACKS", "off")
    _, req2 = _say(client, fam, cid, "ciao")
    assert json.dumps(req["tools"], sort_keys=True) == json.dumps(req2["tools"], sort_keys=True)


def test_before_after_on_synthetic_prompts(client, fam, servers, monkeypatch):
    before, after = [], []
    for flag, out in (("off", before), ("on", after)):
        monkeypatch.setenv("AGENT_TOOL_PACKS", flag)
        cid = _agent(client)
        for q in PROMPTS:
            _, req = _say(client, fam, cid, q)
            out.append((len(_names(req)), round(_tokens(req))))
    print("\nagent tools declared, (n, ~tokens) per prompt\n  before:", before, "\n  after: ", after)
    assert all(b[0] >= N_MEDIA for b in before)
    assert all(a[0] < b[0] / 2 for a, b in zip(after, before))
    assert all(a[1] < b[1] * 0.75 for a, b in zip(after, before))   # the always-on built-ins stay: ~3.6k


def test_on_declares_a_small_block_and_keeps_small_connectors_declared(client, fam, servers, monkeypatch):
    monkeypatch.setenv("AGENT_TOOL_PACKS", "on")
    cid = _agent(client)
    _, req = _say(client, fam, cid, "ciao")
    n = _names(req)
    assert not any(x.startswith("oapi__media__") for x in n)
    assert packs.LOAD in n and packs.USE in n
    assert {"mcp__notes__a", "mcp__notes__b"} <= set(n)                # 2 tools < AGENT_TOOL_PACKS_MIN: declared
    assert "ask_brain" in n
    assert "api-media" in req["messages"][0]["content"]                # the index line names the pack


def test_declared_block_is_byte_stable_across_turns_and_loads(client, fam, servers, monkeypatch):
    monkeypatch.setenv("AGENT_TOOL_PACKS", "on")
    cid = _agent(client)
    seen = []
    use = ("use_tool", {"name": "oapi__media__tool_03", "args": {"query": "metropolis"}})
    for text, calls in (("ciao", ()), ("cerca metropolis", (use,)), ("e adesso?", ()),
                        ("carica anche altro", (("load_tools", {"packs": ["api-media"]}),))):
        _, req = _say(client, fam, cid, text, *calls)
        seen.append((json.dumps(req["tools"], sort_keys=True), req["messages"][0]["content"]))
    assert len(set(seen)) == 1                      # tools AND system prompt: the prefix never moves
    assert fam.llm_requests[-1]["messages"][-1]["role"] in ("user", "tool")
    assert servers == [("oapi__media__tool_03", {"query": "metropolis"})]


def test_load_tools_and_use_tool_work_for_an_agent_that_does_not_list_them(client, fam, servers, monkeypatch):
    monkeypatch.setenv("AGENT_TOOL_PACKS", "on")
    cid = _agent(client)
    res, _ = _say(client, fam, cid, "cerca", ("load_tools", {"packs": ["api-media"]}),
                  ("use_tool", {"name": "oapi__media__tool_00", "args": {"query": "x"}}))
    outs = [m["content"] for m in fam.llm_requests[-1]["messages"] if m["role"] == "tool"]
    assert outs[0].startswith(packs.HEAD + "api-media.") and "refused" not in outs[0].lower()
    assert servers == [("oapi__media__tool_00", {"query": "x"})]
    assert res["timings"]["packs"] == {"api-media": "model"}


def test_a_connector_the_agent_does_not_list_is_neither_packed_nor_callable(client, fam, servers, monkeypatch):
    monkeypatch.setenv("AGENT_TOOL_PACKS", "on")
    cid = _agent(client)
    _say(client, fam, cid, "cerca", ("load_tools", {"packs": ["api-other"]}),
         ("use_tool", {"name": "oapi__other__t1", "args": {"query": "x"}}))
    outs = [m["content"] for m in fam.llm_requests[-1]["messages"] if m["role"] == "tool"]
    assert outs[0].lower().startswith("unknown pack") and "unknown tool" in outs[1]
    assert servers == []


def test_inner_tool_is_checked_against_the_agent_list(servers, monkeypatch):
    """Defence in depth (the handler is also absent from `extra_tools`): use_tool refuses an inner tool that
    `ctx.may_call` (the agent's list) refuses, before anything runs."""
    import asyncio
    from types import SimpleNamespace
    from assist.orchestration import tooling
    ts = orchestrator.mcp_tools_for(None)
    avail = packs.available([], ts, "chat")
    ran = []

    async def fake_exec(ctx, call):
        ran.append(call)
        return ("id", "x", "ran", True, 0, {})
    monkeypatch.setattr(tooling._orch, "_exec_tool", fake_exec, raising=False)
    ctx = SimpleNamespace(packs=packs.TurnPacks("dispatch", avail), turn_id="t", principal=SimpleNamespace(
        user_id="alice", space=None), may_call=lambda n: False, extra_tools={})
    call = {"id": "c1", "function": {"name": "use_tool"}}
    args = {"name": "oapi__media__tool_03", "args": {"query": "x"}}
    out = asyncio.run(tooling._use_tool(ctx, call, args))
    assert not ran and out[3] is False
    ctx.may_call = lambda n: True
    out = asyncio.run(tooling._use_tool(ctx, call, args))
    assert len(ran) == 1


def test_plain_eri_and_consults_ignore_the_agent_flag(client, fam, servers, monkeypatch):
    monkeypatch.setenv("AGENT_TOOL_PACKS", "on")
    assert packs.agent_mode_for("alice", "chat", agent=None) == "off"

    class Ag:
        def __init__(self, scoped): self._s = scoped
        def scoped(self): return self._s
    assert packs.agent_mode_for("alice", "chat", agent=Ag(True)) == "dispatch"
    assert packs.agent_mode_for("alice", "chat", agent=Ag(False)) == "off"        # legacy block: untouched
    assert packs.agent_mode_for("alice", "chat", agent=Ag(True), consult=True) == "off"
    assert packs.agent_mode_for("alice", "chat", agent=Ag(True), closed=True) == "off"
    assert packs.agent_mode_for("alice", "chat", agent=Ag(True), space=object()) == "off"
    assert packs.agent_mode_for("bob", "chat", agent=Ag(True)) == "off"           # not in TOOL_PACKS_USERS
    assert packs.agent_mode_for("alice", "whatsapp", agent=Ag(True)) == "off"
    monkeypatch.setenv("AGENT_TOOL_PACKS", "")
    assert packs.agent_mode_for("alice", "chat", agent=Ag(True)) == "off"


def test_eval_runs_a_case_as_an_agent_with_the_arm_of_the_process(client, fam, servers, tmp_path, monkeypatch):
    """SPEC §745.6: `as_agent` runs an eval turn as the named agent; `--agent-tool-packs on` makes it declare the
    small block, the model reaches the connector through load_tools/use_tool and the case is scored on the inner tool."""
    import asyncio
    import json as _json
    from assist.eval import runner, __main__ as ev
    monkeypatch.setenv("EVAL_DIR", str(tmp_path))
    monkeypatch.setenv("AGENT_TOOL_PACKS", "off")      # registered, so the teardown restores what set_agent_tool_packs changes
    (tmp_path / "cases").mkdir()
    (tmp_path / "cases" / "ag.json").write_text(_json.dumps({"name": "ag", "client": "chat", "cases": [
        {"id": "c1", "as_agent": "media", "question": "cerca un film",
         "expect": {"tools": ["oapi__media__tool_03"], "no_writes": True}},
        {"id": "c2", "as_agent": "media", "question": "ciao", "expect": {"no_tools_at_all": True}}]}), encoding="utf-8")
    _agent(client)
    res = {}
    for arm in ("off", "on"):
        ev.set_agent_tool_packs(arm)
        if arm == "off":
            fam.llm_reply("", tool_calls=[("oapi__media__tool_03", {"query": "x"})])
        else:
            fam.llm_reply("", tool_calls=[("load_tools", {"packs": ["api-media"]})])
            fam.llm_reply("", tool_calls=[("use_tool", {"name": "oapi__media__tool_03", "args": {"query": "x"}})])
        fam.llm_reply("trovato")
        fam.llm_reply("ciao")
        run_ = asyncio.run(runner.run("ag", user="alice"))
        res[arm] = run_["results"]
        assert all(r["ok"] for r in run_["results"]), [r["checks"] for r in run_["results"]]
    assert res["off"][0]["agent_packs"] == "off" and res["on"][0]["agent_packs"] == "on"
    assert res["on"][0]["tools_offered"] < res["off"][0]["tools_offered"] / 2
    assert res["on"][0]["packs"] == {"api-media": "model"}
    with pytest.raises(ValueError):
        runner.agent_id_of(asyncio.run(runner._principal("alice")), "no such agent")


def test_an_eval_turn_does_not_leave_agent_use_switched_off_for_the_process():
    """The eval runner used to replace `agents.service.note_use` for good: later turns of the same process (the
    gallery's «recent», the temporary-chat control) recorded nothing, only when run after an eval test."""
    import asyncio
    from assist.agents import service as agents
    from assist.eval import runner
    seen = []

    async def probe(*a, **k):
        seen.append(agents.NO_USE_TRACE.get())
        return {}
    orig = runner._run_case
    runner._run_case = probe
    try:
        asyncio.run(runner.run_case(None, {"as_agent": "x"}, client="chat", allow=[]))
        asyncio.run(runner.run_case(None, {}, client="chat", allow=[]))
    finally:
        runner._run_case = orig
    assert seen == [True, False] and agents.NO_USE_TRACE.get() is False
    assert agents.note_use.__name__ == "note_use"
