# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §180 P3: the pill's profile (client `assist`, and car mode) behind
TOOL_PACKS + TOOL_PACKS_SURFACES — its own core (home, timers, the offline
wiki, the phone's tools native), its own packs and Italian triggers, the
surface switch off byte for byte, prewarm, the `pill` eval set.

Fictional people only (alice, bob); every value is invented."""
import json
import re

import pytest

from conftest import bearer

from assist import config, orchestrator
from assist.agents import consult as consult_mod
from assist.eval import cases, runner
from assist.router import route
from assist.tools import CANONICAL, REGISTRY, packs

A = bearer("sbmcp_alice")
TIMER = {"name": "set_timer", "description": "Avvia un timer.", "risk": "low",
         "parameters": {"type": "object", "properties": {"seconds": {"type": "integer"}},
                        "required": ["seconds"]}}
CALL = {"name": "call", "description": "Telefona.", "risk": "high",
        "parameters": {"type": "object", "properties": {"to": {"type": "string"}}, "required": ["to"]}}
DEVICE = [TIMER, CALL]
# the pill's core as registered in the test install (no Kiwix, no Python here)
PILL_CORE = ["ask_brain", "remember", "journal_note", "contact_info", "home_state", "home_control",
             "weather", "web_search", "read_url", "camera_look", "camera_privacy", "load_skill"]


@pytest.fixture
def people(fake, monkeypatch):
    fake.users = [{"user_id": "alice", "display_name": "Alice", "kind": "human", "is_admin": True},
                  {"user_id": "bob", "display_name": "Bob", "kind": "human"}]
    fake.add_token("sbmcp_alice", "alice", ["alice"], name="app-alice")
    fake.add_token("sbmcp_bob", "bob", ["bob"], name="app-bob")
    yield fake
    config.reset()


def _flag(monkeypatch, on="on", users="alice", surfaces="chat,pill"):
    monkeypatch.setenv("TOOL_PACKS_GENEROUS", "off")     # SPEC §180 behaviour; tier 2 is §751
    monkeypatch.setenv("TOOL_PACKS", on)
    monkeypatch.setenv("TOOL_PACKS_USERS", users)
    monkeypatch.delenv("TOOL_PACKS_MODE", raising=False)
    if surfaces is None:
        monkeypatch.delenv("TOOL_PACKS_SURFACES", raising=False)
    else:
        monkeypatch.setenv("TOOL_PACKS_SURFACES", surfaces)
    config.reset()


def _names(body):
    return [t["function"]["name"] for t in body.get("tools") or []]


def _user(body):
    c = body["messages"][-1]["content"]
    c = c if isinstance(c, str) else json.dumps(c)
    # The turn's "[Context: <date>, HH:MM ...]" line carries the wall clock: a test that spans a minute boundary
    # must not see two different prompts, so the clock digits are masked for comparisons.
    return re.sub(r"\b\d{2}:\d{2}\b", "HH:MM", c)


def _pill(tc, text, **kw):
    r = tc.post("/v1/assist", json={"text": text, "client": "assist", "device_tools": DEVICE, **kw},
                    headers=A)
    assert r.status_code == 200, r.text
    return r.json()


def _car(tc, text, **kw):
    """A car-mode turn: the chat client with `mode: car` in the context (SPEC §170)."""
    return _pill(tc, text, client="chat", context={"mode": "car"}, **kw)


def _pill_preloads(q):
    r = route(q)
    return (set(packs.preload(q, r.groups, None, "pill"))
            | {packs.pack_id_of(n, "pill") for n, _a in r.prefetch if packs.pack_id_of(n, "pill")})


# ── definitions ──────────────────────────────────────────────────────────────

def test_every_tool_is_pill_core_or_in_exactly_one_pill_pack():
    offers = ["consult_agent", "artifact", "ask_user", "timer", "follow_up", "mostra_ui", "code_task",
              "github_repos", "github_issues", "github_issue"]
    seen = {}
    for p in packs.PILL_PACKS.values():
        assert "\n" not in p.index and p.index.startswith(p.id + " — ")
        for t in p.tools:
            assert t not in seen and t not in packs.PILL_CORE, (t, p.id)
            seen[t] = p.id
    for t in list(CANONICAL) + offers:
        assert (t in packs.PILL_CORE) != (t in seen), t
    # owner decisions: home and timers in the core, and the offline wiki
    assert {"home_state", "home_control", "camera_look", "timer", "cerca_wiki", "leggi_wiki"} <= set(
        packs.PILL_CORE)
    assert "home" not in packs.PILL_PACKS and "timer" not in packs.PILL_PACKS["agenda"].tools
    assert "timer" not in packs.PILL_PACKS["agenda"].index
    # the chat's table is P2's, untouched
    assert "timer" in packs.PACKS["agenda"].tools and "home" in packs.PACKS
    assert packs.pack_id_of("timer") == "agenda" and packs.pack_id_of("timer", "pill") is None
    assert packs.pack_id_of("python", "pill") == "python" and packs.pack_id_of("python") is None


def test_surface_and_mode(monkeypatch):
    assert packs.surface("assist") == "pill" and packs.surface("assist", input_kind="voice") == "pill"
    assert packs.surface("chat", input_kind="voice", car=True) == "pill"
    assert packs.surface("chat") == "chat" and packs.surface("app") == "chat"
    assert packs.surface("chat", input_kind="voice") == ""        # ERI Chat's voice mode: unchanged
    assert packs.surface("whatsapp") == "" and packs.surface("api") == ""
    _flag(monkeypatch, surfaces=None)                             # default: chat only
    assert config.settings().tool_packs_surfaces == ("chat",)
    assert packs.mode_for("alice", "assist") == "off" and packs.mode_for("alice", "chat") == "dispatch"
    assert packs.mode_for("alice", "chat", car=True) == "off"
    _flag(monkeypatch, surfaces="pill")
    assert packs.mode_for("alice", "assist") == "dispatch" and packs.mode_for("alice", "chat") == "off"
    assert packs.mode_for("alice", "assist", agent=object()) == "off"
    assert packs.mode_for("alice", "assist", closed=True) == "off"
    _flag(monkeypatch, surfaces=" Pill , chat,bogus")
    assert config.settings().tool_packs_surfaces == ("pill", "chat")
    config.reset()


# ── the switch: off or chat-only = the pill's block unchanged ───────────────

@pytest.mark.parametrize("turn", [_pill, _car])
def test_pill_and_car_unchanged_unless_the_surface_is_on(people, client, monkeypatch, turn):
    seen = []
    for on, surfaces in (("off", "chat,pill"), ("on", None), ("on", "chat"), ("on", "chat,pill")):
        _flag(monkeypatch, on=on, users="bob" if surfaces == "chat,pill" and on == "on" else "alice",
              surfaces=surfaces)
        people.llm_reply("Ciao!")
        turn(client, "Spegni la luce e poi dimmi i task di oggi")
        body = people.llm_requests[-1]
        seen.append((json.dumps(body["tools"], sort_keys=True), body["messages"][0]["content"], _user(body)))
    assert seen[0] == seen[1] == seen[2] == seen[3]
    names = _names(people.llm_requests[-1])
    assert {"task_list", "home_state", "set_timer", "call"} & set(names) and packs.LOAD not in names
    assert "Tool packs" not in seen[0][1]


# ── on ───────────────────────────────────────────────────────────────────────

def test_pill_declares_its_core_then_the_phone_tools(people, client, monkeypatch):
    _flag(monkeypatch)
    people.llm_reply("Ciao!")
    _pill(client, "Ciao")
    people.llm_reply("Ciao!")
    _pill(client, "Raccontami una barzelletta")
    a, b = people.llm_requests[-2:]
    names = _names(a)
    core = [n for n in names if n not in ("set_timer", "call")]
    assert sorted(core) == sorted(PILL_CORE + [packs.LOAD, packs.USE])
    assert names[-2:] == ["set_timer", "call"]                     # the phone's, native, in the app's order
    assert names.index(packs.USE) == names.index(packs.LOAD) + 1
    system = a["messages"][0]["content"]
    assert "\n- agenda — tasks, calendar, free slots, day overview, follow-ups" in system
    assert "\n- places — " in system and "\n- agents — " in system
    assert "\n- home — " not in system and "Not connected on this install" not in system
    assert packs.HEAD not in _user(a)
    assert a["tools"] == b["tools"] and a["messages"][0] == b["messages"][0]


def test_pill_timer_stays_core_where_chat_preloads_agenda(people, client, monkeypatch):
    _flag(monkeypatch)
    people.llm_reply("", tool_calls=[("set_timer", {"seconds": 600})])
    res = _pill(client, "Metti un timer di dieci minuti per la pasta")
    body = people.llm_requests[-1]
    assert packs.HEAD not in _user(body) and res["timings"]["packs"] == {}
    assert [a["name"] for a in res["device_actions"]] == ["set_timer"]
    assert "agenda" in packs.preload("Metti un timer di dieci minuti per la pasta", ())   # the chat's table


def test_pill_router_preloads_places(people, client, monkeypatch):
    _flag(monkeypatch)
    people.llm_reply("Ce n'è una a 120 m.")
    res = _pill(client, "C'è una farmacia aperta qui vicino?")
    u = _user(people.llm_requests[-1])
    assert u.startswith(packs.HEAD + "places.") and '"name": "nearby_places"' in u
    assert res["timings"]["packs"] == {"places": "router"} and res["timings"]["pack_profile"] == "pill"


def test_pill_loads_a_pill_only_pack(people, client, monkeypatch):
    _flag(monkeypatch)
    people.llm_reply("", tool_calls=[("load_tools", {"packs": ["skills"]})])
    people.llm_reply("Fatto.")
    res = _pill(client, "Tienilo a mente come si fa")
    out = [m["content"] for m in people.llm_requests[-1]["messages"] if m["role"] == "tool"][0]
    assert out.startswith(packs.HEAD + "skills.") and '"name": "save_skill"' in out
    assert res["timings"]["packs"] == {"skills": "model"}


def test_pill_consult_hint_preloads_the_agents_pack(people, client, monkeypatch):
    _flag(monkeypatch)
    monkeypatch.setattr(consult_mod, "consultable", lambda p: [{"id": "chef", "name": "Chef"}])
    monkeypatch.setattr(consult_mod, "hint_block", lambda p, text, **kw: "[Agents that may fit: Chef]")
    people.llm_reply("Chiedo allo chef.")
    res = _pill(client, "Che vino ci sta con il risotto ai funghi?")
    u = _user(people.llm_requests[-1])
    assert "consult_agent" not in _names(people.llm_requests[-1])
    assert u.startswith(packs.HEAD + "agents.") and "[Agents that may fit: Chef]" in u
    assert res["timings"]["packs"] == {"agents": "router"}


def test_car_follows_the_pill_profile(people, client, monkeypatch):
    _flag(monkeypatch)
    people.llm_reply("Ciao!")
    _car(client, "Ciao")
    names = _names(people.llm_requests[-1])
    assert "timer" in names and "set_timer" not in names          # the server timer (chat client), core
    assert {"artifact", "ask_user", "follow_up", "task_list"}.isdisjoint(names)
    assert "call" in names and packs.LOAD in names
    system = people.llm_requests[-1]["messages"][0]["content"]
    assert "\n- cards — " in system and "\n- home — " not in system
    # the same chat client typed (no car mode): the chat's profile
    people.llm_reply("Ciao!")
    _pill(client, "Ciao", client="chat")
    names = _names(people.llm_requests[-1])
    assert "artifact" in names and "home_state" not in names and "timer" not in names


def test_prewarm_warms_the_pill_prefix(people, client, monkeypatch):
    _flag(monkeypatch)
    hello = {"type": "hello", "device_id": "t", "tts": False, "device_tools": DEVICE}
    with client.websocket_connect("/v1/assist/ws", headers=A) as ws:
        ws.send_text(json.dumps(hello))
        assert json.loads(ws.receive_text())["type"] == "ready"
        people.llm_reply("Ciao!")
        ws.send_text(json.dumps({"type": "text", "turn_id": "t1", "text": "Ciao"}))
        while json.loads(ws.receive_text())["type"] not in ("done", "error"):
            pass
    warm = [r for r in people.llm_requests if r.get("max_tokens") == 1]
    turn = [r for r in people.llm_requests if r.get("max_tokens") != 1][-1]
    assert warm and packs.LOAD in _names(turn) and "task_list" not in _names(turn)
    assert all(w["tools"] == turn["tools"] and w["messages"][0] == turn["messages"][0] for w in warm)


# ── router and the eval set ──────────────────────────────────────────────────

@pytest.mark.parametrize("q,pid", [
    ("C'è un bancomat qui vicino?", "places"),
    ("Quanto ci metto a piedi alla stazione?", "places"),
    ("Cosa ho in calendario domani?", "agenda"),
    ("Ricordami di chiamare l'idraulico", "agenda"),
    ("Cosa devo fare oggi?", "agenda"),
    ("Ho mail non lette?", "mail"),
    ("Quante bollette ho pagato quest'anno?", "documents"),
    ("Delega all'agente la ricerca dei voli", "agents"),
    ("Calcola esattamente la radice quadrata di 2", "python"),
    ("Salva questa procedura come skill", "skills"),
])
def test_pill_router_preloads(q, pid):
    assert pid in _pill_preloads(q), (q, _pill_preloads(q))


@pytest.mark.parametrize("q", [
    "Metti un timer di dieci minuti", "Svegliami alle sette", "Avvisami tra venti minuti",
    "Spegni la luce del soggiorno", "Fammi vedere la telecamera", "Chiama Bob",
    "Scrivi a Bob che arrivo tra dieci minuti", "Chi era Giuseppe Garibaldi?", "Che tempo fa domani?",
    "Raccontami una barzelletta",
])
def test_pill_router_keeps_core_requests_in_the_core(q):
    assert not _pill_preloads(q), (q, _pill_preloads(q))


def test_pill_eval_set_preloads_where_it_says():
    data = cases.load(runner.set_path("pill"))
    assert data["client"] == "assist" and data["here"] and 22 <= len(data["cases"]) <= 32   # §187: +5
    names = [d["name"] for d in data["device_tools"]]
    assert names[:3] == ["set_timer", "set_alarm", "open_app"] and "current_location" in names
    known = (set(REGISTRY) | set(CANONICAL) | set(names) | set(packs.PILL_CORE)
             | {t for p in packs.PILL_PACKS.values() for t in p.tools} | {packs.LOAD})
    cats = {c["category"] for c in data["cases"]}
    assert {"phone", "timer", "home", "knowledge", "preload", "multi_turn", "router_miss", "negative"} <= cats
    for c in data["cases"]:
        e = c["expect"]
        got = _pill_preloads(c["question"])
        if e.get("router_preload"):
            assert set(e["packs"]) <= got, (c["id"], got)
        elif c["category"] != "multi_turn":
            assert not got, (c["id"], got)
        for q in c.get("turns") or []:
            assert set(e.get("packs") or []) <= _pill_preloads(q), (c["id"], q)
        for t in (list(e.get("tools") or []) + list(e.get("tools_any") or []) + list(e.get("args") or {})
                  + list(e.get("no_tools") or [])):
            assert t in known, (c["id"], t)


def test_eval_arm_turns_every_surface_on(monkeypatch):
    import os
    from assist.eval.__main__ import set_tool_packs
    for k in ("TOOL_PACKS", "TOOL_PACKS_USERS", "TOOL_PACKS_MODE", "TOOL_PACKS_SURFACES"):
        monkeypatch.delenv(k, raising=False)
    set_tool_packs("dispatch")
    try:
        assert config.settings().tool_packs_surfaces == ("chat", "pill")
        assert packs.mode_for("erin", "assist") == "dispatch"
    finally:
        for k in ("TOOL_PACKS", "TOOL_PACKS_MODE", "TOOL_PACKS_SURFACES"):
            os.environ.pop(k, None)
        config.reset()


def test_eval_set_device_tools_reach_the_session(fake, tmp_path, monkeypatch):
    import asyncio
    monkeypatch.setenv("EVAL_DIR", str(tmp_path))
    (tmp_path / "cases").mkdir()
    (tmp_path / "cases" / "p.json").write_text(json.dumps({
        "name": "p", "client": "assist", "device_tools": [CALL],
        "cases": [{"id": "call", "question": "Chiama Bob", "expect": {"tools": ["call"]}}]}), encoding="utf-8")
    fake.llm_reply("", tool_calls=[("call", {"to": "Bob"})])
    r = asyncio.run(runner.run("p", user="erin"))["results"][0]
    assert r["ok"], r["checks"]
    assert "call" in _names(fake.llm_requests[-1])
