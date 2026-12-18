# SPDX-License-Identifier: MPL-2.0
"""SPEC §745.8: a big connector split into themed sub-packs (data in `assist/tools/subpacks.json`), preloaded by the
router's words, loaded one theme at a time, `use_tool` on a tool of a pack not loaded yet loading it itself, and the
short tool name accepted as alias. Flag off (AGENT_TOOL_SUBPACKS) = the §745 packs, byte for byte.

Fictional people only (alice); every value is invented."""
import asyncio
import json
from types import SimpleNamespace

import pytest

from conftest import bearer

from assist import config, orchestrator
from assist.tools import ServerTool, packs, subpacks

A = bearer("sbmcp_alice")
CHEF = ["cerca_ricette", "leggi_ricetta", "calcola_cottura", "converti_forno", "lista_spesa",
        "aggiungi_alla_spesa", "menu", "pianifica_pasto", "strumenti_cucina", "abbinamenti", "tool_nuovo_senza_gruppo"]


@pytest.fixture
def fam(fake, monkeypatch):
    fake.users = [{"user_id": "alice", "display_name": "Alice", "kind": "human", "is_admin": True}]
    fake.add_token("sbmcp_alice", "alice", ["alice"], name="app-alice")
    from assist.agents import service as agents
    agents.store()._rows("DELETE FROM agents")
    monkeypatch.setenv("AGENT_TOOLS_MODE", "scoped")
    monkeypatch.setenv("TOOL_PACKS", "on")
    monkeypatch.setenv("TOOL_PACKS_USERS", "alice")
    monkeypatch.setenv("AGENT_TOOL_PACKS", "on")
    monkeypatch.setenv("AGENT_TOOL_SUBPACKS", "on")
    for k in ("TOOL_PACKS_MODE", "AGENT_TOOL_PACKS_MIN", "TOOL_SUBPACKS", "TOOL_SUBPACKS_FILE"):
        monkeypatch.delenv(k, raising=False)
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
        return ServerTool(name, f"[{label}] {name.split('__')[-1]}: looks things up, returns a short list", q,
                          handler, source="mcp:x", ability=f"tools of «{label}»", read_only=True)
    ts = [mk(f"oapi__chef__{n}", "ERI Chef") for n in CHEF]
    ts += [mk("mcp__notes__a", "Notes"), mk("mcp__notes__b", "Notes")]            # a small connector: declared
    ts += [mk(f"oapi__other__t{i}", "Other") for i in range(9)]                    # a big one the agent does not list
    monkeypatch.setattr(orchestrator, "mcp_tools_for", lambda *a, **kw: list(ts))
    return seen


def _agent(client, tools=("ask_brain", "oapi__chef__*", "mcp__notes__*")):
    r = client.post("/v1/agents", json={"name": "Chef", "instructions": "Cook with the user.",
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


def _tool_outs(fam):
    return [m["content"] for m in fam.llm_requests[-1]["messages"] if m["role"] == "tool"]


# ── the data ────────────────────────────────────────────────────────────────

def test_the_data_is_valid_and_every_group_has_words():
    t = subpacks.table()
    assert {"api-chef", "api-media", "mcp-fisco-fr", "api-finance", "api-health",
            "mcp-server-ops", "api-trip"} <= set(t)
    assert "mcp-tarot" not in t                                    # an optional bundle (bundles/tarot)
    for cid, gs in t.items():
        ids = [g.id for g in gs]
        assert len(ids) == len(set(ids)) and subpacks.OTHER not in ids, cid
        listed = [x for g in gs for x in g.tools]
        assert len(listed) == len(set(listed)), f"{cid}: a tool is named by two groups"
        assert all(g.words is not None and g.index for g in gs), cid


def test_classify_first_group_wins_and_the_unknown_falls_in_other():
    assert subpacks.classify("api-chef", "oapi__chef__cerca_ricette") == "recipes"
    assert subpacks.classify("api-chef", "oapi__chef__aggiungi_ricetta_alla_spesa") == "shopping"
    assert subpacks.classify("api-chef", "oapi__chef__novita") == subpacks.OTHER
    assert subpacks.classify("api-trip", "oapi__trip__read_packing_lists_api_trips__trip_id__pac_73a237b3") == "packing"
    assert subpacks.classify("api-nothing", "oapi__nothing__x") == subpacks.OTHER


def test_override_file_replaces_a_connector_and_a_bad_one_is_skipped(tmp_path, monkeypatch):
    f = tmp_path / "o.json"
    f.write_text(json.dumps({"connectors": {
        "api-chef": {"groups": [{"id": "all-recipes", "index": "x", "match": ["ricett"], "words": ["ricett"]}]},
        "api-bad": {"groups": [{"id": "g", "index": "x", "match": ["("]}]}}}))
    monkeypatch.setenv("TOOL_SUBPACKS_FILE", str(f))
    t = subpacks.table()
    assert [g.id for g in t["api-chef"]] == ["all-recipes"] and "api-bad" not in t and "api-media" in t
    assert subpacks.classify("api-chef", "oapi__chef__cerca_ricette") == "all-recipes"
    monkeypatch.setenv("TOOL_SUBPACKS_FILE", str(tmp_path / "missing.json"))
    assert "api-chef" in subpacks.table() and subpacks.classify("api-chef", "oapi__chef__menu") == "menu"


# ── the turn ───────────────────────────────────────────────────────────────

def test_flag_off_is_the_745_pack_byte_for_byte(client, fam, servers, monkeypatch):
    cid = _agent(client)
    monkeypatch.setenv("AGENT_TOOL_SUBPACKS", "off")
    _, off = _say(client, fam, cid, "ciao")
    monkeypatch.delenv("AGENT_TOOL_SUBPACKS")
    _, none = _say(client, fam, cid, "ciao")
    assert json.dumps(off["tools"], sort_keys=True) == json.dumps(none["tools"], sort_keys=True)
    assert off["messages"][0]["content"] == none["messages"][0]["content"]
    assert "- api-chef — " in off["messages"][0]["content"] and "api-chef." not in off["messages"][0]["content"]
    monkeypatch.setenv("AGENT_TOOL_SUBPACKS", "on")
    monkeypatch.setenv("AGENT_TOOL_PACKS", "off")                  # sub-packs without the agent packs: nothing
    _, nopacks = _say(client, fam, cid, "ciao")
    assert not any(t["function"]["name"] == packs.LOAD for t in nopacks["tools"])
    assert "api-chef" not in nopacks["messages"][0]["content"]


def test_index_lists_the_themes_and_the_declared_block_never_moves(client, fam, servers):
    cid = _agent(client)
    seen = []
    for text, calls in (("ciao", ()), ("cerca una ricetta di carbonara", ()),
                        ("carica", (("load_tools", {"packs": ["api-chef.menu", "api-chef.shopping"]}),)),
                        ("e adesso?", (("use_tool", {"name": "lista_spesa", "args": {"query": "x"}}),))):
        _, req = _say(client, fam, cid, text, *calls)
        seen.append((json.dumps(req["tools"], sort_keys=True), req["messages"][0]["content"]))
    assert len(set(seen)) == 1
    sys = seen[0][1]
    for sid in ("api-chef.recipes", "api-chef.cooking", "api-chef.menu", "api-chef.shopping", "api-chef.other"):
        assert f"- {sid} — «ERI Chef»" in sys
    assert "api-chef — " not in sys and "load_tools first" in sys
    assert "mcp__notes__a" in seen[0][0]                           # the 2-tool connector is still declared


def test_a_recipe_request_preloads_only_the_recipes(client, fam, servers):
    cid = _agent(client)
    res, req = _say(client, fam, cid, "Cercami una ricetta di carbonara nel mio ricettario")
    user = req["messages"][-1]["content"]
    assert res["timings"]["packs"] == {"api-chef.recipes": "router"}
    assert "cerca_ricette" in user and "leggi_ricetta" in user
    for other in ("aggiungi_alla_spesa", "lista_spesa", "pianifica_pasto", "calcola_cottura"):
        assert other not in user
    res, req = _say(client, fam, cid, "Aggiungi alla lista della spesa due limoni")
    assert set(res["timings"]["packs"]) == {"api-chef.recipes", "api-chef.shopping"}      # the conversation keeps it
    res, req = _say(client, fam, _agent(client), "Quanto cuocio un petto di pollo?")
    assert res["timings"]["packs"] == {"api-chef.cooking": "router"}


def test_load_tools_takes_one_or_several_themes_and_the_connector_id_lists_them(client, fam, servers):
    cid = _agent(client)
    _say(client, fam, cid, "x", ("load_tools", {"packs": ["menu"]}),
         ("load_tools", {"packs": ["api-chef.cooking", "api-chef.food"]}), ("load_tools", {"packs": ["api-chef"]}),
         ("load_tools", {"packs": ["nonsense"]}))
    outs = _tool_outs(fam)
    assert outs[0].startswith(packs.HEAD + "api-chef.menu.") and "pianifica_pasto" in outs[0]
    assert "lista_spesa" not in outs[0]
    assert outs[1].startswith(packs.HEAD + "api-chef.cooking, api-chef.food.")
    assert "split into themes" in outs[2] and "api-chef.shopping" in outs[2] and "Unknown" not in outs[2]
    assert outs[3].lower().startswith("unknown pack") and "api-chef.recipes" in outs[3]


def test_use_tool_on_a_pack_not_loaded_loads_it_and_runs_when_the_arguments_validate(client, fam, servers):
    cid = _agent(client)
    res, _ = _say(client, fam, cid, "ciao", ("use_tool", {"name": "oapi__chef__lista_spesa", "args": {"query": "x"}}))
    assert servers == [("oapi__chef__lista_spesa", {"query": "x"})]
    out = _tool_outs(fam)[0]
    assert "2 risultati" in out and packs.HEAD + "api-chef.shopping." in out and "cerca_ricette" not in out
    assert res["timings"]["packs"] == {"api-chef.shopping": "model"}


def test_use_tool_with_guessed_arguments_gets_the_schema_and_the_precise_hint(client, fam, servers):
    cid = _agent(client)
    res, _ = _say(client, fam, cid, "ciao", ("use_tool", {"name": "cerca_ricette", "args": {"testo": "carbonara"}}),
                  ("use_tool", {"name": "cerca_ricette", "args": {"query": "carbonara"}}))
    first, second = _tool_outs(fam)
    assert "query" in first and "required" in first and "Call use_tool again" in first
    assert packs.HEAD + "api-chef.recipes." in first and '"name": "oapi__chef__cerca_ricette"' in first   # the schema
    assert "2 risultati" in second and servers == [("oapi__chef__cerca_ricette", {"query": "carbonara"})]
    assert res["timings"]["packs"] == {"api-chef.recipes": "model"} and res["timings"]["use_tool_autoloads"] == 1


def test_the_short_name_is_an_alias_and_never_widens_the_permissions(client, fam, servers):
    cid = _agent(client)
    _say(client, fam, cid, "ciao", ("use_tool", {"name": "Calcola-Cottura", "args": {"query": "pollo"}}),
         ("use_tool", {"name": "t1", "args": {"query": "x"}}),                    # oapi__other__t1: not the agent's
         ("use_tool", {"name": "cerca_ricett", "args": {"query": "x"}}))           # a typo: a suggestion
    outs = _tool_outs(fam)
    assert servers == [("oapi__chef__calcola_cottura", {"query": "pollo"})]
    assert "unknown tool" in outs[1] and "unknown tool" in outs[2] and "Did you mean oapi__chef__cerca_ricette" in outs[2]


def test_the_inner_check_applies_to_the_alias_and_to_a_not_loaded_pack(servers, monkeypatch):
    from assist.orchestration import tooling
    ts = orchestrator.mcp_tools_for(None)
    monkeypatch.setenv("AGENT_TOOL_SUBPACKS", "on")
    avail = packs.split(packs.server_only(packs.available([], ts, "chat"), 8), True)
    assert "api-chef.recipes" in avail and "api-other.t0" not in avail and "api-other" in avail   # no data: one pack
    ran = []

    async def fake_exec(ctx, call):
        ran.append(call)
        return ("id", "x", "ran", True, 0, {})
    monkeypatch.setattr(tooling._orch, "_exec_tool", fake_exec, raising=False)
    pk = packs.TurnPacks("dispatch", avail, agent=True)
    ctx = SimpleNamespace(packs=pk, turn_id="t", principal=SimpleNamespace(user_id="alice", space=None),
                          may_call=lambda n: False, extra_tools={})
    call = {"id": "c1", "function": {"name": "use_tool"}}
    out = asyncio.run(tooling._use_tool(ctx, call, {"name": "cerca_ricette", "args": {"query": "x"}}))
    assert not ran and out[3] is False and not pk.loaded                          # refused: nothing loaded, nothing run
    out = asyncio.run(tooling._use_tool(ctx, call, {"name": "cerca_ricette", "args": {"testo": "x"}}))
    assert not ran and not pk.loaded and "tool not available" not in out[2]       # bad args AND not allowed: no schema
    ctx.may_call = lambda n: True
    out = asyncio.run(tooling._use_tool(ctx, call, {"name": "cerca_ricette", "args": {"query": "x"}}))
    assert len(ran) == 1 and ran[0]["function"]["name"] == "oapi__chef__cerca_ricette"
    assert pk.loaded == {"api-chef.recipes": "model"}


def test_the_threshold_counts_the_connector_not_the_theme(servers, monkeypatch):
    ts = orchestrator.mcp_tools_for(None)
    monkeypatch.setenv("AGENT_TOOL_SUBPACKS", "on")
    avail = packs.split(packs.server_only(packs.available([], ts, "chat"), 8), True)
    assert not any(p.startswith("mcp-notes") for p in avail)                      # 2 tools < 8: stays declared
    assert avail["api-chef.menu"] == ["oapi__chef__menu", "oapi__chef__pianifica_pasto"]       # a 2-tool theme is a pack
    assert avail["api-chef.other"] == ["oapi__chef__tool_nuovo_senza_gruppo"]
    assert sorted(t for ts_ in avail.values() for t in ts_ if "chef" in t) == sorted(f"oapi__chef__{n}" for n in CHEF)
    monkeypatch.setenv("AGENT_TOOL_PACKS_MIN", "12")
    assert not any("chef" in p for p in packs.server_only(packs.available([], ts, "chat"), 12))


def test_plain_eri_has_its_own_switch(servers, monkeypatch):
    ts = orchestrator.mcp_tools_for(None)
    av = packs.available([], ts, "chat")
    monkeypatch.setenv("AGENT_TOOL_SUBPACKS", "on")
    assert packs.split(av) == av                                                  # AGENT_… does not touch plain ERI
    monkeypatch.setenv("TOOL_SUBPACKS", "on")
    assert "api-chef.recipes" in packs.split(av) and "api-chef" not in packs.split(av)


def test_without_the_subpack_flag_a_bad_call_is_refused_as_in_745(client, fam, servers, monkeypatch):
    """§745.8 changes nothing for §745 packs (nor plain ERI): bad arguments on a not-loaded pack are a plain
    refusal with the parameters, nothing is loaded, and a short name is an unknown tool."""
    monkeypatch.setenv("AGENT_TOOL_SUBPACKS", "off")
    cid = _agent(client)
    res, _ = _say(client, fam, cid, "ciao", ("use_tool", {"name": "oapi__chef__lista_spesa", "args": {"testo": "x"}}),
                  ("use_tool", {"name": "lista_spesa", "args": {"query": "x"}}))
    first, second = _tool_outs(fam)
    assert first.startswith("use_tool: oapi__chef__lista_spesa:") and packs.HEAD not in first
    assert first.endswith("Call use_tool again with corrected args.")
    assert "unknown tool" in second and servers == []
    assert not res["timings"]["packs"] and "use_tool_autoloads" not in res["timings"]


def test_load_tools_by_short_tool_name_opens_its_theme(client, fam, servers):
    cid = _agent(client)
    _say(client, fam, cid, "x", ("load_tools", {"packs": ["pianifica_pasto"]}), ("load_tools", {"packs": ["recipes"]}))
    outs = _tool_outs(fam)
    assert outs[0].startswith(packs.HEAD + "api-chef.menu.") and outs[1].startswith(packs.HEAD + "api-chef.recipes.")


def test_the_tarot_bundle_subpacks_classify_when_enabled(tarot_bundle):
    assert subpacks.classify("mcp-tarot", "mcp__tarot__analyze_reading") == "analysis"      # before «reading»
    assert subpacks.classify("mcp-tarot", "mcp__tarot__add_reading_to_topic") == "topics"
