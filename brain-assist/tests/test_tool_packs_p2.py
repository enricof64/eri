# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §180 P2: every pack of §180.4 (agenda, documents, home, mail, server,
research, code, filing) and one pack per MCP/OpenAPI server, behind
TOOL_PACKS — the core of §180.4, router preloads (with negatives), prefetch
implies its pack, attachments and «/lavoro», server packs (index, trigger,
use_tool on a server tool), the flag off byte for byte.

Fictional people only (alice, bob); every value is invented."""
import json

import pytest

from conftest import bearer

from assist import config, orchestrator
from assist.eval import cases, runner
from assist.router import route
from assist.tools import CANONICAL, REGISTRY, ServerTool, packs

A = bearer("sbmcp_alice")
# SPEC §180.4: the core of ERI Chat (those registered in the test install)
CORE = ["ask_brain", "remember", "journal_note", "contact_info", "weather", "web_search", "read_url",
        "delegate_task", "background_task_status", "load_skill", "save_skill"]
SETS = ("agenda", "documents", "home", "mail", "server", "research", "code", "filing")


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


def _names(body):
    return [t["function"]["name"] for t in body.get("tools") or []]


def _user(body):
    c = body["messages"][-1]["content"]
    return c if isinstance(c, str) else json.dumps(c)


def _ask(client, text, **kw):
    r = client.post("/v1/assist", json={"text": text, "client": "chat", **kw}, headers=A)
    assert r.status_code == 200, r.text
    return r.json()


def _servers(seen):
    """Two connected servers: an MCP one and an OpenAPI one (fictional)."""
    def tool(name, label, desc, params):
        async def handler(ctx, args):
            seen.append((name, dict(args)))
            return f"{name}: 2 risultati"
        return ServerTool(name, f"[{label}] {desc}", params, handler, source="mcp:x",
                          ability=f"tools of «{label}»", read_only=True)
    q = {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}
    return [tool("mcp__notes-box__list_notes", "Notes box", "List notes", {"type": "object", "properties": {}}),
            tool("mcp__notes-box__search_notes", "Notes box", "Search notes", q),
            tool("oapi__media__search_movies", "Media", "Search the film library", q)]


@pytest.fixture
def servers(monkeypatch):
    seen = []
    ts = _servers(seen)
    monkeypatch.setattr(orchestrator, "mcp_tools_for", lambda *a, **kw: list(ts))
    return seen


def _preloads(q):
    r = route(q)
    return set(r.packs) | {packs.pack_id_of(n) for n, _a in r.prefetch if packs.pack_id_of(n)}


# ── definitions ──────────────────────────────────────────────────────────────

def test_every_canonical_tool_is_core_or_in_exactly_one_pack():
    seen = {}
    for p in packs.PACKS.values():
        for t in p.tools:
            assert t not in seen, (t, p.id, seen.get(t))
            seen[t] = p.id
        assert "\n" not in p.index and p.index.startswith(p.id + " — ")
    core = [n for n in CANONICAL if n not in seen]
    assert core == ["ask_brain", "remember", "journal_note", "contact_info", "weather", "web_search",
                    "read_url", "delegate_task", "background_task_status", "load_skill", "cerca_wiki",
                    "leggi_wiki", "save_skill", "python"]
    # §180.4 membership; plus the GitHub reads of who connected GitHub in `code`
    assert set(packs.PACKS["agenda"].tools) == {"task_list", "task_add", "task_update", "calendar_list",
                                                "calendar_free", "calendar_add", "calendar_move",
                                                "agenda_brief", "timer", "follow_up"}
    assert packs.PACKS["server"].tools == ("stato_server", "azione_server")
    assert {"artifact", "ask_user", "consult_agent"}.isdisjoint(seen)


# ── the turn ─────────────────────────────────────────────────────────────────

def test_off_is_byte_identical_with_every_pack_and_server(people, client, monkeypatch, servers):
    seen = []
    for on in ("off", "", "on"):
        _flag(monkeypatch, on=on, users="bob")      # on, but not for alice
        people.llm_reply("Ciao!")
        _ask(client, "Accendi la luce e dimmi i task di oggi su Notes box")
        body = people.llm_requests[-1]
        seen.append((json.dumps(body["tools"], sort_keys=True), body["messages"][0]["content"], _user(body)))
    assert seen[0] == seen[1] == seen[2]
    names = _names(people.llm_requests[-1])
    assert {"task_list", "timer", "follow_up", "home_state", "mcp__notes-box__search_notes"} <= set(names)
    assert packs.LOAD not in names and "Tool packs" not in seen[0][1]


def test_on_declares_only_the_core(people, client, monkeypatch, servers):
    _flag(monkeypatch)
    people.llm_reply("Ciao!")
    _ask(client, "Ciao")
    people.llm_reply("Ciao!")
    _ask(client, "Raccontami una barzelletta")
    a, b = people.llm_requests[-2:]
    names = _names(a)
    assert names == CORE + [packs.LOAD, packs.USE, "artifact", "create_office_file", "send_file", "ask_user"]
    system = a["messages"][0]["content"]
    for pid in ("places", "agenda", "documents", "home", "research", "code", "filing",
                "mcp-notes-box", "api-media"):
        assert f"\n- {pid} — " in system, pid
    assert "\n- api-media — tools of «Media»: search_movies" in system
    assert "Not connected on this install" not in system     # home and cameras are packed, not missing
    assert packs.HEAD not in _user(a)
    assert a["tools"] == b["tools"] and a["messages"][0] == b["messages"][0]


def test_packed_tools_are_not_announced_as_not_connected():
    from assist.prompt import abilities_block
    assert "home" in abilities_block(["ask_brain", "web_search", "camera_look"])
    out = abilities_block(["ask_brain", "web_search"], packed=["home_state", "camera_look"])
    assert "Not connected" not in out


def test_prefetch_implies_its_pack_and_still_runs(people, client, monkeypatch):
    _flag(monkeypatch)
    calls = []

    async def brief(ctx, args):
        calls.append("agenda_brief")
        return "Oggi: dentista alle 15."

    async def tasks(ctx, args):
        calls.append("task_list")
        return "1. Comprare il pane"
    monkeypatch.setattr(REGISTRY["agenda_brief"], "handler", brief)
    monkeypatch.setattr(REGISTRY["task_list"], "handler", tasks)
    people.llm_reply("Oggi hai il dentista alle 15.")
    res = _ask(client, "Cosa ho da fare oggi?")
    body = people.llm_requests[-1]
    assert sorted(calls) == ["agenda_brief", "task_list"]
    assert _user(body).startswith(packs.HEAD + "agenda.") and "dentista" in _user(body)
    assert "task_list" not in _names(body) and res["timings"]["packs"] == {"agenda": "router"}


def test_use_tool_runs_a_server_tool_and_its_pack_text_is_the_server_schema(people, client, monkeypatch,
                                                                            servers):
    _flag(monkeypatch)
    people.llm_reply("", tool_calls=[("use_tool", {"name": "oapi__media__search_movies",
                                                   "args": {"query": "Metropolis"}})])
    people.llm_reply("Trovato.")
    res = _ask(client, "Cerca su Media il film Metropolis")
    first = people.llm_requests[-2]
    u = _user(first)
    assert u.startswith(packs.HEAD + "api-media.") and '"name": "oapi__media__search_movies"' in u
    assert not any(n.startswith(("mcp__", "oapi__")) for n in _names(first))
    assert servers == [("oapi__media__search_movies", {"query": "Metropolis"})]
    assert res["timings"]["packs"] == {"api-media": "router"}
    assert [s["name"] for s in res["steps"] if s.get("kind") == "tool"] == ["oapi__media__search_movies"]


def test_model_loads_a_server_pack(people, client, monkeypatch, servers):
    _flag(monkeypatch)
    people.llm_reply("", tool_calls=[("load_tools", {"packs": ["mcp-notes-box"]})])
    people.llm_reply("", tool_calls=[("use_tool", {"name": "mcp__notes-box__search_notes", "args": {}})])
    people.llm_reply("", tool_calls=[("use_tool", {"name": "mcp__notes-box__search_notes",
                                                   "args": {"query": "spesa"}})])
    people.llm_reply("Ecco la nota.")
    res = _ask(client, "Trova la nota sulla spesa")
    outs = [m["content"] for m in people.llm_requests[-1]["messages"] if m["role"] == "tool"]
    assert outs[0].startswith(packs.HEAD + "mcp-notes-box.") and outs[0].count('{"name": ') == 2
    assert outs[1].startswith("use_tool: mcp__notes-box__search_notes: query: missing required")
    assert servers == [("mcp__notes-box__search_notes", {"query": "spesa"})]
    assert res["timings"]["packs"] == {"mcp-notes-box": "model"} and res["timings"]["use_tool_errors"] == 1


def test_lavoro_command_preloads_research(people, client, monkeypatch):
    _flag(monkeypatch)
    people.llm_reply("Ok.")
    res = _ask(client, "/lavoro prepara un confronto fra tre bici da città")
    assert _user(people.llm_requests[-1]).startswith(packs.HEAD + "research.")
    assert res["timings"]["packs"] == {"research": "router"}


def test_turn_preloads_attachments_and_dedup():
    r = route("ciao")
    avail = {"filing": ["paperless_upload"], "documents": ["leggi_documento"], "research": ["piano_lavoro"]}
    assert orchestrator._turn_preloads(r, "ciao", avail, True, True) == ["filing", "documents", "research"]
    assert orchestrator._turn_preloads(r, "ciao", {}, True, True) == []


# ── router ───────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("q,pid", [
    ("Aggiungi ai task: comprare il latte", "agenda"),
    ("Cosa ho in calendario giovedì?", "agenda"),
    ("Mettimi un timer di 10 minuti", "agenda"),
    ("Avvisami tra 20 minuti di girare l'arrosto", "agenda"),
    ("Remind me to call the plumber tomorrow", "agenda"),
    ("Quante fatture ho del 2025?", "documents"),
    ("Estrai gli importi da tutte le bollette della luce", "documents"),
    ("List my invoices from March", "documents"),
    ("Spegni la luce del soggiorno", "home"),
    ("Che temperatura c'è in casa?", "home"),
    ("Turn off the kitchen lights", "home"),
    ("Mostrami la telecamera del giardino", "home"),
    ("Ho mail non lette?", "mail"),
    ("Aggiungi Anna ai contatti fidati di WhatsApp", "mail"),
    ("Come sta il server?", "server"),
    ("Quanta VRAM usano i modelli caricati?", "server"),
    ("Fai una ricerca approfondita sulle pompe di calore", "research"),
    ("Do a deep research on heat pumps", "research"),
    ("Che linguaggi usa il repo github.com/python/cpython?", "code"),
    ("Apri una sessione ERI Code sul progetto", "code"),
    ("Archivia questo file in Paperless", "filing"),
    ("Caricalo su Nextcloud nella cartella Bollette", "filing"),
    ("Quanto ci metto a piedi alla stazione?", "places"),
    ("Is there a pharmacy near me?", "places"),
])
def test_router_preloads(q, pid):
    assert pid in _preloads(q), (q, _preloads(q))


@pytest.mark.parametrize("q,pids", [
    ("Ciao! Come va?", set(packs.PACKS)),
    ("Traduci in inglese: buongiorno a tutti.", set(packs.PACKS)),
    ("Quanto costa una casa a Milano in media?", {"home", "agenda", "documents"}),
    ("Il mutuo della casa è a tasso fisso?", {"home"}),
    ("Alla luce dei fatti, chi ha ragione?", set()),     # «luce» alone may preload home: accepted
    ("Ricordati che preferisco il tè al caffè.", {"agenda"}),
    ("Spiegami cos'è un log in matematica", {"server"}),
    ("Fai un check della grammatica di questa frase", {"server"}),
    ("Scrivi una poesia sulla posta in gioco", set()),   # «posta» preloads mail: accepted
    ("Mi fai sapere cosa ne pensi?", {"research"}),
    ("Approfondisci questo punto in due righe", {"research"}),
    ("Chi ha scritto i Promessi Sposi?", {"code", "documents", "filing"}),
    ("Ho preso una cartella dal medico", {"filing"}),
    ("Carica le batterie prima di partire", {"filing", "server"}),
    ("Che tempo fa domani?", set(packs.PACKS)),
    ("Parlami della storia di Torino.", set(packs.PACKS)),
])
def test_router_does_not_preload(q, pids):
    assert not (_preloads(q) & pids), (q, _preloads(q))


def test_server_pack_trigger_avoids_everyday_words():
    ts = _servers([])
    avail = packs.available([], ts)
    assert list(avail) == ["api-media", "mcp-notes-box"]
    assert packs.preload("Cerca su Media un film", (), avail) == ["api-media"]
    assert packs.preload("in media ci metto un'ora", (), avail) == []
    assert packs.preload("apri notes box", (), avail) == ["mcp-notes-box"]
    assert packs.preload("usa notes-box", (), avail) == ["mcp-notes-box"]
    assert packs.pack_id_of("mcp__notes-box__list_notes") == "mcp-notes-box"
    assert packs.pack_id_of("oapi__media__search_movies") == "api-media"
    assert packs.pack_id_of("weather") is None


def test_server_pack_text_is_stable_when_the_server_reorders_keys():
    ts = _servers([])
    avail = packs.available([], ts)
    t1 = packs.text(["api-media"], avail)
    t = ts[2]
    reordered = ServerTool(t.name, t.description, {"required": ["query"], "properties": {"query": {
        "type": "string"}}, "type": "object"}, t.handler, ability=t.ability)
    avail = packs.available([], ts[:2] + [reordered])
    assert packs.text(["api-media"], avail) == t1
    assert packs.in_window([{"role": "user", "content": t1 + "\nciao"}]) == {"api-media"}


def test_router_eval_sets_preload_their_pack_and_not_the_misses():
    for name in SETS:
        data = cases.load(runner.set_path(name))
        n = 0
        for c in data["cases"]:
            got = _preloads(c["question"])
            if c["category"] in ("router_miss", "negative"):
                assert name not in got, (name, c["id"], got)
            elif c["expect"].get("router_preload"):
                assert name in got, (name, c["id"], got)
                n += 1
            for q in c.get("turns") or []:
                assert name in _preloads(q), (name, c["id"], q)
        assert n >= 6, name


def test_p2_sets_carry_no_personal_data_and_name_only_known_tools():
    import re
    from assist.tools import packs as pk
    known = set(REGISTRY) | set(CANONICAL) | {t for p in pk.PACKS.values() for t in p.tools} | {
        "set_timer", "artifact", "ask_user", "consult_agent", "load_tools", "cerca_wiki", "leggi_wiki"}
    for name in SETS:
        raw = runner.set_path(name).read_text()
        assert not re.search(r"\b(?:\d{1,3}\.){3}\d{1,3}\b|@(?!example\.com)|https?://(?!example\.com)", raw), name
        data = cases.load(runner.set_path(name))
        # home: 23 since the camera privacy and alarm cases (SPEC §187)
        assert data["here"] and 12 <= len(data["cases"]) <= 24, name
        cats = {c["category"] for c in data["cases"]}
        assert {"multi_turn", "router_miss", "negative"} <= cats, name
        for c in data["cases"]:
            e = c["expect"]
            for t in (list(e.get("tools") or []) + list(e.get("tools_any") or []) + list(e.get("args") or {})
                      + list(e.get("no_tools") or [])):
                assert t in known, (name, c["id"], t)
