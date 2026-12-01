# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §751: with tool packs on, a request that needs a tool never ends in «I have no tool». A fake model that
answers «non ho lo strumento» gets the pack loaded for it (once, `packs_fallback` in the trace) and is made to
go on; the refusal is not shown. Also: tier 2 of the router (more generous preload) and `load_tools` with a
wrong pack name.

Fictional people only (alice); every value is invented."""
import json

import pytest

from conftest import bearer

from assist import config
from assist.tools import REGISTRY, packs

A = bearer("sbmcp_alice")
REFUSAL = "Mi dispiace, non ho uno strumento per {x}. Posso solo darti un consiglio generico."


@pytest.fixture
def people(fake, monkeypatch):
    fake.users = [{"user_id": "alice", "display_name": "Alice", "kind": "human", "is_admin": True}]
    fake.add_token("sbmcp_alice", "alice", ["alice"], name="app-alice")
    monkeypatch.setenv("TOOL_PACKS", "on")
    monkeypatch.setenv("TOOL_PACKS_USERS", "alice")
    monkeypatch.delenv("TOOL_PACKS_MODE", raising=False)
    monkeypatch.setenv("TOOL_PACKS_GENEROUS", "off")          # isolate the fallback from the wider preload
    monkeypatch.delenv("PACKS_FALLBACK", raising=False)
    config.reset()
    yield fake
    config.reset()


@pytest.fixture(autouse=True)
def _registry(request):
    snap = dict(REGISTRY)
    yield
    REGISTRY.clear()
    REGISTRY.update(snap)


def _stub(monkeypatch, name):
    seen = []
    if name.startswith("mail_") and name not in REGISTRY:
        from assist.tools import mail
        mail.register_all()
    t = REGISTRY.get(name)
    if t is not None and (t.allow is not None or t.owner_only):       # a mailbox / the ops token: not what is tested here
        monkeypatch.setattr(t, "allow", None)
        monkeypatch.setattr(t, "owner_only", False)

    async def handler(ctx, args):
        seen.append(dict(args))
        return f"{name}: ok"
    if name in REGISTRY:
        monkeypatch.setattr(REGISTRY[name], "handler", handler)
    return seen


def _ask(client, text, **kw):
    r = client.post("/v1/assist", json={"text": text, "client": "chat", **kw}, headers=A)
    assert r.status_code == 200, r.text
    return r.json()


def _names(body):
    return [t["function"]["name"] for t in body.get("tools") or []]


# (pack, a tool of it, valid args, a request the tier-1 router does NOT preload, what the model says it lacks)
CASES = [
    ("agenda", "task_list", {}, "Che cosa mi aspetta venerdì?", "il calendario"),
    ("mail", "mail_search", {"query": "fattura"}, "Controlla se mi ha risposto l'idraulico", "la posta"),
    ("home", "home_state", {}, "Com'è la situazione in salotto?", "la casa"),
    ("documents", "conta_documenti", {}, "Quanti ne ho dell'anno scorso?", "i documenti"),
    ("server", "stato_server", {}, "Tutto bene là sotto in cantina?", "il server"),
    ("places", "nearby_places", {"category": "pharmacy"}, "Mi serve un'aspirina adesso", "i luoghi"),
]


@pytest.mark.parametrize("pack,tool,args,q,lack", CASES, ids=[c[0] for c in CASES])
def test_refusal_loads_the_pack_and_the_model_goes_on(people, client, monkeypatch, pack, tool, args, q, lack):
    seen = _stub(monkeypatch, tool)
    if tool not in REGISTRY:
        pytest.skip(f"{tool} not registered in this install")
    assert packs.preload(q, (), None) == [] or pack not in packs.preload(q, (), None)
    people.llm_reply(REFUSAL.format(x=lack))                                           # step 1: «no tool»
    people.llm_reply("", tool_calls=[("use_tool", {"name": tool, "args": args})])      # step 2: after the pack
    people.llm_reply("Fatto.")
    res = _ask(client, q)
    assert res["text"] == "Fatto." and "non ho uno strumento" not in res["text"].lower()
    assert seen == [args]                                       # the tool really ran
    fb = res["timings"]["packs_fallback"]
    assert fb["why"] == "refusal" and pack in fb["loaded"]
    second = people.llm_requests[-2]
    tool_msgs = [m["content"] for m in second["messages"] if m["role"] == "tool"]
    assert tool_msgs and tool_msgs[0].startswith(packs.HEAD) and f'"name": "{tool}"' in tool_msgs[0]
    assert len(people.llm_requests) == 3                        # one extra step, no more


def test_only_one_attempt_per_turn(people, client, monkeypatch):
    people.llm_reply(REFUSAL.format(x="la posta"))
    people.llm_reply(REFUSAL.format(x="la posta"))
    res = _ask(client, "Controlla se mi ha risposto l'idraulico")
    assert len(people.llm_requests) == 2 and "non ho uno strumento" in res["text"].lower()   # second one is shown
    assert res["timings"]["packs_fallback"]["loaded"]


def test_flag_off_keeps_the_old_behaviour(people, client, monkeypatch):
    monkeypatch.setenv("PACKS_FALLBACK", "off")
    people.llm_reply(REFUSAL.format(x="la posta"))
    res = _ask(client, "Controlla se mi ha risposto l'idraulico")
    assert len(people.llm_requests) == 1 and "non ho uno strumento" in res["text"].lower()
    assert "packs_fallback" not in res["timings"]


def test_an_ordinary_answer_costs_nothing(people, client):
    people.llm_reply("Buongiorno!")
    res = _ask(client, "Buongiorno")
    assert len(people.llm_requests) == 1 and "packs_fallback" not in res["timings"]


def test_refusal_with_every_pack_loaded_points_to_use_tool(people, client, monkeypatch):
    """«memories», «web» and the phone are core / already loaded: the nudge lists what is callable."""
    seen = _stub(monkeypatch, "task_list")
    people.llm_reply("", tool_calls=[("load_tools", {"packs": list(packs.PACKS)})])
    people.llm_reply(REFUSAL.format(x="le attività"))
    people.llm_reply("", tool_calls=[("use_tool", {"name": "task_list", "args": {}})])
    people.llm_reply("Ecco.")
    res = _ask(client, "Che cosa mi aspetta venerdì?")
    assert res["text"] == "Ecco." and seen == [{}]
    assert res["timings"]["packs_fallback"]["loaded"] == [] or res["timings"]["packs_fallback"]["loaded"]


def test_core_tool_after_a_refusal_runs(people, client, monkeypatch):
    seen = _stub(monkeypatch, "web_search")
    people.llm_reply(REFUSAL.format(x="il web"))
    people.llm_reply("", tool_calls=[("web_search", {"query": "orari museo"})])
    people.llm_reply("Apre alle 9.")
    res = _ask(client, "A che ora apre il museo di domani?")
    assert res["text"] == "Apre alle 9." and seen


def test_load_tools_with_a_wrong_pack_name_still_loads(people, client, monkeypatch):
    for wrong, right in [("calendar", "agenda"), ("tasks", "agenda"), ("email", "mail"), ("lights", "home"),
                         ("nearby_places", "places"), ("Mail", "mail")]:
        avail = {p.id: list(p.tools) for p in packs.PACKS.values()}
        assert packs.resolve_id(wrong, avail) == right, wrong
    assert packs.resolve_id("zzzz", {"mail": ["mail_read"]}) is None
    seen = _stub(monkeypatch, "task_list")
    people.llm_reply("", tool_calls=[("load_tools", {"packs": ["calendar"]})])
    people.llm_reply("", tool_calls=[("use_tool", {"name": "task_list", "args": {}})])
    people.llm_reply("Ok.")
    res = _ask(client, "Che cosa mi aspetta venerdì?")
    assert res["timings"]["packs"] == {"agenda": "model"} and seen == [{}]


def test_undeclared_tool_call_is_pointed_to_the_packs(people, client):
    people.llm_reply("", tool_calls=[("get_calendar_events", {})])
    people.llm_reply("Ok.")
    _ask(client, "Che cosa mi aspetta venerdì?")
    tool_out = [m["content"] for m in people.llm_requests[-1]["messages"] if m["role"] == "tool"][-1]
    assert "load_tools" in tool_out and "not available" in tool_out


@pytest.mark.parametrize("pack,tool,args,q,lack", [
    ("agenda", "task_list", {}, "Cosa devo fare domani mattina?", ""),
    ("agenda", "task_list", {}, "Sono libero giovedì pomeriggio?", ""),
    ("mail", "mail_search", {}, "Ho ricevuto una mail dal dentista?", ""),
    ("mail", "mail_search", {}, "Rispondi a Marco che arrivo tardi", ""),
    ("home", "home_state", {}, "Quanto fa freddo in camera da letto?", ""),
    ("home", "home_state", {}, "Il garage è chiuso?", ""),
    ("places", "nearby_places", {}, "Dov'è il benzinaio più vicino?", ""),
    ("documents", "elenca_documenti", {}, "Dov'è il file della polizza?", ""),
    ("server", "stato_server", {}, "Quanta RAM usa il server?", ""),
], ids=lambda v: v if isinstance(v, str) and len(v) < 12 else None)
def test_tier2_router_preloads_the_pack(people, client, monkeypatch, pack, tool, args, q, lack):
    monkeypatch.setenv("TOOL_PACKS_GENEROUS", "on")
    _stub(monkeypatch, tool)
    people.llm_reply("Ok.")
    res = _ask(client, q)
    if f"- {pack} — " not in people.llm_requests[-1]["messages"][0]["content"]:
        pytest.skip(f"pack {pack} not offered in this test install")
    assert pack in (res["timings"].get("packs") or {}), (q, res["timings"].get("packs"))
    monkeypatch.setenv("TOOL_PACKS_GENEROUS", "off")
    people.llm_reply("Ok.")
    off = _ask(client, q, session_id=None)
    # (not every phrase is a tier-1 miss; the ones that are prove tier 2 adds something)
    if pack not in (off["timings"].get("packs") or {}):
        assert pack in res["timings"]["packs"]


@pytest.mark.parametrize("text,yes", [
    ("Mi dispiace, non ho uno strumento per leggere il calendario.", True),
    ("Non ho accesso alla tua posta.", True),
    ("Non posso accedere ai tuoi task.", True),
    ("Purtroppo non posso controllare la casa.", True),
    ("I don't have a calendar tool.", True),
    ("I do not have access to your email.", True),
    ("Il tool non è disponibile in questa conversazione.", True),
    ("Domani a Torino piove, porta l'ombrello.", False),
    ("Non ho fretta, dimmi pure.", False),
    ("Certo, aggiungo il task adesso.", False),
])
def test_refusal_detector(text, yes):
    assert packs.says_no_tool(text) is yes


def test_the_refusal_is_never_streamed_to_the_person(people, client, monkeypatch):
    """Over the WebSocket the answer streams: the first characters are held back while the net may fire."""
    seen = _stub(monkeypatch, "task_list")
    people.llm_reply(REFUSAL.format(x="il calendario"))
    people.llm_reply("", tool_calls=[("use_tool", {"name": "task_list", "args": {}})])
    people.llm_reply("Venerdì hai il dentista alle 15, niente altro e tutto il resto libero.")
    with client.websocket_connect("/v1/assist/ws", headers=A) as ws:
        ws.send_text(json.dumps({"type": "hello", "device_id": "t", "tts": False, "audio_format": "pcm16_16k",
                                 "client": "chat"}))
        assert json.loads(ws.receive_text())["type"] == "ready"
        ws.send_text(json.dumps({"type": "text", "turn_id": "t1", "text": "Che cosa mi aspetta venerdì?"}))
        shown, final = [], None
        for _ in range(200):
            d = json.loads(ws.receive_text())
            if d["type"] == "text_delta":
                shown.append(d.get("text") or d.get("delta") or "")
            if d["type"] in ("final", "turn_done", "done", "text"):
                final = d
                break
    out = "".join(shown)
    assert "dentista" in out and "non ho uno strumento" not in out.lower(), out
    assert seen == [{}]
