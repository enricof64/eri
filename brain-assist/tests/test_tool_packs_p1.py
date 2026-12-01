# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §180 P1: the pilot pack `places` behind TOOL_PACKS — core + load_tools/
use_tool, router preload as a pinned block, validation with corrective errors,
persistence and replay, the index block, the native eval arm.

Fictional people only (alice, bob); every place and number is invented."""
import json

import pytest

from conftest import bearer

from assist import config, orchestrator
from assist.eval import cases, runner
from assist.feedback import telemetry
from assist.history import service as hsvc
from assist.tools import REGISTRY, argcheck, packs

A, B = bearer("sbmcp_alice"), bearer("sbmcp_bob")
PLACES = ("nearby_places", "percorso", "isocrona", "location")


@pytest.fixture
def people(fake, monkeypatch):
    fake.users = [{"user_id": "alice", "display_name": "Alice", "kind": "human", "is_admin": True},
                  {"user_id": "bob", "display_name": "Bob", "kind": "human"}]
    fake.add_token("sbmcp_alice", "alice", ["alice"], name="app-alice")
    fake.add_token("sbmcp_bob", "bob", ["bob"], name="app-bob")
    yield fake
    config.reset()


def _flag(monkeypatch, on="on", users="alice", mode=""):
    monkeypatch.setenv("TOOL_PACKS_GENEROUS", "off")     # SPEC §180 behaviour; tier 2 is §751
    monkeypatch.setenv("TOOL_PACKS", on)
    monkeypatch.setenv("TOOL_PACKS_USERS", users)
    if mode:
        monkeypatch.setenv("TOOL_PACKS_MODE", mode)
    else:
        monkeypatch.delenv("TOOL_PACKS_MODE", raising=False)
    config.reset()


@pytest.fixture
def nearby(monkeypatch):
    """nearby_places without OpenStreetMap: records its arguments."""
    seen = []

    async def handler(ctx, args):
        seen.append(dict(args))
        return "1. Farmacia Centrale — 120 m, aperta"
    monkeypatch.setattr(REGISTRY["nearby_places"], "handler", handler)
    return seen


def _names(body):
    return [t["function"]["name"] for t in body.get("tools") or []]


def _user(body):
    c = body["messages"][-1]["content"] if body["messages"][-1]["role"] == "user" else None
    return c if isinstance(c, str) else json.dumps(c)


def _ask(client, text, headers=A, **kw):
    r = client.post("/v1/assist", json={"text": text, "client": "chat", **kw}, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def _assistant(cid):
    return [m for m in hsvc.store().all_messages(cid) if m["role"] == "assistant"][-1]


# ── off = unchanged ──────────────────────────────────────────────────────────

def test_off_declares_every_tool_and_no_pack_machinery(people, client, monkeypatch):
    seen = []
    for on in ("off", "", "on"):
        _flag(monkeypatch, on=on, users="bob")     # on, but not for alice
        people.llm_reply("Ciao!")
        _ask(client, "C'è una farmacia vicino a me?")
        body = people.llm_requests[-1]
        seen.append((json.dumps(body["tools"], sort_keys=True), body["messages"][0]["content"],
                     _user(body)))
    assert seen[0] == seen[1] == seen[2]
    names = _names(people.llm_requests[-1])
    assert "nearby_places" in names and "location" in names
    assert packs.LOAD not in names and packs.USE not in names
    assert "Tool packs" not in seen[0][1] and packs.HEAD not in seen[0][2]


def test_pill_and_voice_keep_every_tool(people, client, monkeypatch):
    _flag(monkeypatch)
    people.llm_reply("Ciao!")
    r = client.post("/v1/assist", json={"text": "Ciao", "client": "assist"}, headers=A)
    assert r.status_code == 200, r.text
    assert "nearby_places" in _names(people.llm_requests[-1])
    assert packs.mode_for("alice", "chat", input_kind="voice") == "off"
    assert packs.mode_for("alice", "chat", agent=object()) == "off"
    assert packs.mode_for("alice", "chat", closed=True) == "off"
    assert packs.mode_for("alice", "chat") == "dispatch"


# ── on: core + dispatcher, index, pinned block ───────────────────────────────

def test_on_moves_the_pack_out_and_keeps_the_prefix(people, client, monkeypatch):
    _flag(monkeypatch)
    people.llm_reply("Ciao!")
    _ask(client, "Ciao")
    people.llm_reply("Ciao di nuovo!")
    _ask(client, "Parlami di qualcosa")
    a, b = people.llm_requests[-2:]
    names = _names(a)
    assert not set(PLACES) & set(names)
    assert packs.LOAD in names and packs.USE in names and "weather" in names
    system = a["messages"][0]["content"]
    assert packs.INDEX_HEAD["dispatch"] in system and "\n- places — places nearby" in system
    assert packs.HEAD not in _user(a)                   # nothing preloaded for «Ciao»
    assert a["tools"] == b["tools"] and a["messages"][0] == b["messages"][0]


def test_router_preload_pins_the_block_and_use_tool_runs_the_inner_tool(people, client, monkeypatch,
                                                                       nearby):
    _flag(monkeypatch)
    q = "C'è una farmacia aperta vicino a me?"
    people.llm_reply("", tool_calls=[("use_tool", {"name": "nearby_places",
                                                   "args": {"category": "pharmacy", "open_now": "true",
                                                            "limit": "3"}})])
    people.llm_reply("La Farmacia Centrale, a 120 m.")
    res = _ask(client, q)
    first, second = people.llm_requests[-2:]
    u = _user(first)
    assert u.startswith(packs.HEAD + "places.") and '"name": "nearby_places"' in u
    assert u.rstrip().endswith(q)
    assert nearby == [{"category": "pharmacy", "open_now": True, "limit": 3}]   # coerced
    tool_msg = [m for m in second["messages"] if m["role"] == "tool"][-1]
    assert "Farmacia Centrale" in tool_msg["content"] and packs.HEAD not in tool_msg["content"]
    assert [s["name"] for s in res["steps"] if s.get("kind") == "tool"] == ["nearby_places"]
    assert res["timings"]["packs"] == {"places": "router"} and res["timings"]["use_tool_errors"] == 0
    stored = hsvc.store().all_messages(res["conversation_id"])
    assert next(m for m in stored if m["role"] == "user")["content"] == q     # no block stored
    ans = _assistant(res["conversation_id"])
    assert ans["meta"]["tools"] == ["nearby_places"] and ans["meta"]["packs"] == ["places"]
    tr = ans["meta"]["trace"]
    assert tr["packs"] == {"places": "router"} and tr["use_tool_errors"] == 0
    assert tr["calls"][0]["tool"] == "nearby_places" and tr["calls"][0]["via"] == "use_tool"


def test_use_tool_errors_are_corrective_and_counted(people, client, monkeypatch, nearby):
    _flag(monkeypatch)
    people.llm_reply("", tool_calls=[("use_tool", {"name": "nearby_places", "args": {"radius": 300}}),
                                     ("use_tool", {"name": "teleport", "args": {}})])
    people.llm_reply("Scusa.")
    res = _ask(client, "Una farmacia qui vicino?")
    outs = [m["content"] for m in people.llm_requests[-1]["messages"] if m["role"] == "tool"]
    assert outs[0].startswith("use_tool: nearby_places: category: missing required; "
                              "radius: unknown parameter. Parameters: category (string, required)")
    assert "mode (string, one of walk|drive)" in outs[0]
    assert outs[1].startswith('use_tool: unknown tool "teleport". Tools of the loaded packs: nearby_places')
    assert nearby == [] and res["timings"]["use_tool_errors"] == 2


def test_model_loads_the_pack_and_the_next_turn_finds_it_in_the_history(people, client, monkeypatch,
                                                                       nearby):
    _flag(monkeypatch)
    people.llm_reply("", tool_calls=[("load_tools", {"packs": ["places"]})])
    people.llm_reply("", tool_calls=[("use_tool", {"name": "nearby_places", "args": {"category": "pharmacy"}})])
    people.llm_reply("In Farmacia Centrale.")
    res = _ask(client, "Mi serve un'aspirina, dove la compro adesso?")
    assert packs.HEAD not in _user(people.llm_requests[-3])           # the router did not preload
    loaded = [m for m in people.llm_requests[-2]["messages"] if m["role"] == "tool"][-1]["content"]
    assert loaded.startswith(packs.HEAD + "places.")
    assert res["timings"]["packs"] == {"places": "model"}
    people.llm_reply("", tool_calls=[("use_tool", {"name": "nearby_places", "args": {"category": "fuel"}})])
    people.llm_reply("Il distributore è a 300 m.")
    res2 = _ask(client, "E un benzinaio?", session_id=res["session_id"])
    body = people.llm_requests[-2]
    assert packs.HEAD not in _user(body)                                # still in the window
    assert any(m["role"] == "tool" and m["content"] == loaded for m in body["messages"])   # kept whole
    assert res2["timings"]["packs"] == {"places": "history"}
    assert nearby[-1] == {"category": "fuel"}


def test_second_turn_reuses_the_pinned_block_and_the_prefix(people, client, monkeypatch, nearby):
    _flag(monkeypatch)
    people.llm_reply("Ce n'è una a 120 m.")
    res = _ask(client, "Un bancomat qui vicino?")
    t1 = people.llm_requests[-1]
    people.llm_reply("Sì.")
    res2 = _ask(client, "E un benzinaio?", session_id=res["session_id"])
    t2 = people.llm_requests[-1]
    assert t1["tools"] == t2["tools"] and t1["messages"][0] == t2["messages"][0]
    hist_user = t2["messages"][1]["content"]
    assert hist_user.startswith(packs.HEAD + "places.")
    # the bytes up to the end of the block are the ones turn 1 sent
    block_end = hist_user.index("]\n") + 1
    assert _user(t1)[:block_end] == hist_user[:block_end]
    assert packs.HEAD not in _user(t2) and res2["timings"]["packs"] == {"places": "history"}


def test_a_rebuilt_context_pins_the_current_pack_text_again(people, client, monkeypatch, nearby):
    _flag(monkeypatch)
    people.llm_reply("Ce n'è una a 120 m.")
    res = _ask(client, "Un bancomat qui vicino?")
    orchestrator.SESSIONS.clear()                # a restart: the context comes from the store
    people.llm_reply("Va bene.")
    res2 = _ask(client, "Grazie, e domani?", conversation_id=res["conversation_id"])
    u = _user(people.llm_requests[-1])
    assert u.startswith(packs.HEAD + "places.") and res2["timings"]["packs"] == {"places": "replay"}
    assert hsvc.branch_packs(res["conversation_id"]) == {"places": "replay"}


def test_unlisted_user_has_no_packs_when_on_for_another(people, client, monkeypatch):
    _flag(monkeypatch, users="alice")
    people.llm_reply("Ciao")
    _ask(client, "Un bancomat qui vicino?", headers=B)
    names = _names(people.llm_requests[-1])
    assert "nearby_places" in names and packs.LOAD not in names


# ── native arm ───────────────────────────────────────────────────────────────

def test_native_arm_appends_the_schemas_instead_of_text(people, client, monkeypatch, nearby):
    _flag(monkeypatch, mode="native")
    people.llm_reply("", tool_calls=[("nearby_places", {"category": "atm"})])
    people.llm_reply("A 50 m.")
    res = _ask(client, "Un bancomat qui vicino?")
    body = people.llm_requests[-2]
    names = _names(body)
    assert packs.LOAD in names and packs.USE not in names
    assert names[-2:] == ["nearby_places", "location"] and packs.HEAD not in _user(body)
    assert packs.INDEX_HEAD["native"] in body["messages"][0]["content"]
    assert nearby == [{"category": "atm"}] and res["timings"]["packs"] == {"places": "router"}


def test_native_arm_model_load_declares_from_the_next_step(people, client, monkeypatch, nearby):
    _flag(monkeypatch, mode="native")
    people.llm_reply("", tool_calls=[("load_tools", {"packs": ["places"]})])
    people.llm_reply("", tool_calls=[("nearby_places", {"category": "pharmacy"})])
    people.llm_reply("Trovata.")
    res = _ask(client, "Mi serve un'aspirina, dove la compro adesso?")
    a, b, _c = people.llm_requests[-3:]
    assert "nearby_places" not in _names(a) and "nearby_places" in _names(b)
    assert nearby == [{"category": "pharmacy"}] and res["timings"]["packs"] == {"places": "model"}


# ── pieces ───────────────────────────────────────────────────────────────────

def test_router_preloads_the_pilot_cases_and_not_the_misses_or_negatives():
    from assist.router import route
    data = cases.load(runner.set_path("places"))
    # P2 added other packs: only `places` is checked here (the others: test_tool_packs_p2)
    for c in data["cases"]:
        got = "places" in route(c["question"]).packs
        if c["category"] in ("router_miss", "negative"):
            assert not got, c["id"]
        elif c["category"] != "multi_turn":
            assert got, c["id"]
        for q in c.get("turns") or []:
            assert "places" in route(q).packs, (c["id"], q)
    for q in ("Ciao", "Che tempo fa domani?", "Ricordami di chiamare Bob"):
        assert "places" not in route(q).packs
    assert route("Ciao").packs == [] and route("Che tempo fa domani?").packs == []


def test_load_tools_answers_already_loaded_and_unknown():
    import asyncio
    from assist.auth import Principal
    from assist.tools import ToolContext
    ctx = ToolContext(principal=Principal("alice", ("alice",), "t", "alice"))
    ctx.packs = packs.TurnPacks("dispatch", {"places": ["nearby_places"]})
    out = asyncio.run(packs._load(ctx, {"packs": ["places", "mail"]}))
    assert out.startswith(packs.HEAD + "places.") and "Unknown pack: mail." in out
    assert "- places —" in out and ctx.packs.loaded == {"places": "model"}
    again = asyncio.run(packs._load(ctx, {"packs": "places"}))
    assert again == "Already loaded: places. Call its tools with use_tool."
    ctx.packs = None
    assert "no tool packs" in asyncio.run(packs._load(ctx, {"packs": ["places"]}))


def test_pack_text_index_and_window_detection():
    avail = packs.available(["nearby_places", "location", "weather"])
    assert avail == {"places": ["nearby_places", "location"]}
    assert packs.available(["weather"]) == {}
    assert packs.core(["ask_brain", "nearby_places", "weather", "location"], avail, "dispatch") == [
        "ask_brain", "weather", "load_tools", "use_tool"]
    assert packs.core(["ask_brain", "weather"], {}, "dispatch") == ["ask_brain", "weather"]
    t = packs.text(["places"], avail)
    lines = t.splitlines()
    assert json.loads(lines[1])["name"] == "nearby_places" and json.loads(lines[2])["name"] == "location"
    assert t.endswith("]") and REGISTRY["nearby_places"].hint in t
    assert packs.in_window([{"role": "user", "content": t + "\nciao"}]) == {"places"}
    assert packs.in_window([{"role": "user", "content": "(foto) " + t + "\nciao"}]) == {"places"}
    assert packs.in_window([{"role": "user", "content": "ciao\n" + t}]) == set()       # typed, not pinned
    assert packs.in_window([{"role": "tool", "content": t}]) == {"places"}
    assert packs.in_window([{"role": "tool", "content": "1. Bar — 50 m\n\n" + t[:200]}]) == set()
    assert packs.in_window([{"role": "assistant", "content": t}]) == set()


def test_coerce_matches_what_errors_accepts():
    schema = {"type": "object", "properties": {"n": {"type": "integer"}, "x": {"type": "number"},
                                               "b": {"type": "boolean"}, "s": {"type": "string"}}}
    args = {"n": "5", "x": "2.5", "b": "False", "s": "7", "extra": "1"}
    assert argcheck.errors(schema, {k: v for k, v in args.items() if k != "extra"}) == []
    assert argcheck.coerce(schema, args) == {"n": 5, "x": 2.5, "b": False, "s": "7", "extra": "1"}


def test_meta_tools_unwrap_use_tool():
    msgs = [{"role": "assistant", "tool_calls": [{"function": {"name": "use_tool", "arguments": json.dumps(
        {"name": "nearby_places", "args": {"category": "atm"}})}}]}]
    assert hsvc.tool_calls_of(msgs) == [("nearby_places", {"category": "atm"})]


def test_scorer_and_totals_count_only_the_packs_a_turn_brought_in():
    assert cases.router_preloaded({"places": "router"})
    assert not cases.router_preloaded({"places": "model"})
    assert not cases.router_preloaded({"places": "history"})
    rs = [{"tool_packs": "dispatch", "packs": {"places": "router"}, "use_tool_errors": 0},
          {"tool_packs": "dispatch", "packs": {"places": "history"}, "use_tool_errors": 1},
          {"tool_packs": "dispatch", "packs": {"places": "model"}, "use_tool_errors": 0}]
    t = cases.totals(rs)
    assert t["router_recall"] == 0.5 and t["use_tool_errors"] == 1


def test_telemetry_counts_pack_loads_and_errors():
    rows = [{"surface": "chat", "packs": {"places": "router"}, "use_tool_errors": 1,
             "llm_steps": [{"first_token_ms": 100, "prompt_tokens": 10, "cached_tokens": 5}]},
            {"surface": "chat", "packs": {"places": "model"},
             "llm_steps": [{"first_token_ms": 100, "prompt_tokens": 10, "cached_tokens": 5}]}]
    f = telemetry.summarize(rows)["chat"]
    assert f["pack_loads"] == {"router": 1, "model": 1} and f["use_tool_errors"] == 1


def test_prewarm_warms_the_same_prefix_as_a_chat_turn(people, client, monkeypatch):
    _flag(monkeypatch)
    hello = {"type": "hello", "device_id": "t", "tts": False, "client": "chat"}
    with client.websocket_connect("/v1/assist/ws", headers=A) as ws:
        ws.send_text(json.dumps(hello))
        assert json.loads(ws.receive_text())["type"] == "ready"
        people.llm_reply("Ciao!")
        ws.send_text(json.dumps({"type": "text", "turn_id": "t1", "text": "Ciao"}))
        while json.loads(ws.receive_text())["type"] not in ("done", "error"):
            pass
    warm = [r for r in people.llm_requests if r.get("max_tokens") == 1]
    turn = [r for r in people.llm_requests if r.get("max_tokens") != 1][-1]
    assert warm and packs.LOAD in _names(turn)
    assert all(w["tools"] == turn["tools"] and w["messages"][0] == turn["messages"][0] for w in warm)


def test_eval_dispatch_arm_scores_the_inner_tool_and_the_router_preload(fake, tmp_path, monkeypatch,
                                                                         nearby):
    import asyncio
    from assist.eval.__main__ import set_tool_packs
    monkeypatch.setenv("EVAL_DIR", str(tmp_path))
    (tmp_path / "cases").mkdir()
    (tmp_path / "cases" / "p.json").write_text(json.dumps({"name": "p", "client": "app",
        "here": {"lat": 45.0, "lon": 9.0},
        "cases": [{"id": "atm", "category": "nearby", "question": "Un bancomat qui vicino?",
                   "expect": {"tools": ["nearby_places"], "args_valid": True, "packs": ["places"],
                              "router_preload": True, "no_tools": ["load_tools"]}}]}), encoding="utf-8")
    for k in ("TOOL_PACKS", "TOOL_PACKS_USERS", "TOOL_PACKS_MODE"):
        monkeypatch.delenv(k, raising=False)
    set_tool_packs("dispatch")
    try:
        fake.llm_reply("", tool_calls=[("use_tool", {"name": "nearby_places", "args": {"category": "atm"}})])
        fake.llm_reply("Ce n'è uno a 50 m.")
        r = asyncio.run(runner.run("p", user="erin"))["results"][0]
    finally:
        import os
        for k in ("TOOL_PACKS", "TOOL_PACKS_MODE", "TOOL_PACKS_SURFACES"):  # set by set_tool_packs
            os.environ.pop(k, None)
        config.reset()
    assert r["ok"], r["checks"]
    assert r["tool_packs"] == "dispatch" and r["packs"] == {"places": "router"}
    assert r["use_tool_errors"] == 0 and r["calls"][0]["via"] == "use_tool"


def test_a_pack_condensed_away_is_pinned_again(people, client, monkeypatch, nearby):
    _flag(monkeypatch)
    people.llm_reply("Ce n'è una a 120 m.")
    res = _ask(client, "Un bancomat qui vicino?")

    async def fit(sess, *a, **kw):
        sess.history = []                   # the turn with the block went into the summary
        return {"condensed": True, "reason": "test"}
    monkeypatch.setattr(orchestrator.budget, "fit", fit)
    people.llm_reply("Prego.")
    res2 = _ask(client, "Grazie", session_id=res["session_id"])
    u = _user(people.llm_requests[-1])
    assert u.startswith(packs.HEAD + "places.") and u.count(packs.HEAD) == 1
    assert u.rstrip().endswith("Grazie") and res2["timings"]["packs"] == {"places": "replay"}
