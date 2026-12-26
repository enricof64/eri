# SPDX-License-Identifier: MPL-2.0
"""ERI delegates to the specialist agents (SPEC §154): routing (roster rule,
keyword hint), the brief, relay (no rewrite by ERI), confirmation cards,
background consults, keywords on the agents API, the offline routing eval.

Fictional users and generic agents only (Finance, Health, Chef).
"""
import asyncio
import json
from types import SimpleNamespace

import pytest

from conftest import bearer

from assist import bgtasks, orchestrator
from assist.agents import consult, routing_eval
from assist.agents import service as agents
from assist.auth import Principal
from assist.tools import REGISTRY, ServerTool

A = bearer("sbmcp_alice")


@pytest.fixture
def fam(fake, tmp_path, monkeypatch):
    monkeypatch.setenv("BG_STORE", str(tmp_path / "bg.sqlite"))
    fake.users = [
        {"user_id": "alice", "display_name": "Alice", "kind": "human", "is_admin": True,
         "memberships": ["family"]},
        {"user_id": "family", "display_name": "Family", "kind": "shared", "memberships": []},
    ]
    fake.add_token("sbmcp_alice", "alice", ["alice", "family"], name="app-alice")
    agents.store()._rows("DELETE FROM agents")
    return fake


def mk(client, **kw):
    body = {"name": "Finance", "description": "Personal finances.", "instructions": "You are the finance agent.",
            "tools": ["web_search"], "keywords": ["speso", "spes*", "budget"], **kw}
    r = client.post("/v1/agents", json=body, headers=A)
    assert r.status_code == 201, r.text
    return r.json()


def turn(c, text="hello", **kw):
    r = c.post("/v1/assist", json={"text": text, **kw}, headers=A)
    assert r.status_code == 200, r.text
    return r.json()


def user_msg(req):
    return req["messages"][-1]["content"] if isinstance(req["messages"][-1]["content"], str) else \
        json.dumps(req["messages"][-1]["content"])


def tool_results(req):
    return [m["content"] for m in req["messages"] if m["role"] == "tool"]


# ── keywords on the agents API ──────────────────────────────────────────────

def test_keywords_are_cleaned_stored_exported_and_patchable(client, fam):
    a = mk(client, keywords=["  Speso ", "speso", "BUDGET", "x", "conto   corrente"])
    assert a["keywords"] == ["speso", "budget", "conto corrente"]
    assert client.get(f"/v1/agents/{a['id']}/export", headers=A).json()["keywords"] == a["keywords"]
    r = client.patch(f"/v1/agents/{a['id']}", json={"keywords": []}, headers=A).json()
    assert "keywords" not in r
    r = client.patch(f"/v1/agents/{a['id']}", json={"summary": "Money.", "keywords": ["etf"]},
                     headers=A).json()
    assert r["keywords"] == ["etf"] and r["summary"] == "Money."


def test_keyword_matching_words_prefixes_and_ranking():
    rows = [{"name": "Finance", "meta": {"keywords": ["speso", "spes*", "pac"]}},
            {"name": "Health", "meta": {"keywords": ["farmaci", "sonno"]}}]
    assert consult.matches(rows, "Quanto ho speso in farmaci e spese varie?") == [
        ("Finance", ["speso", "spese"]), ("Health", ["farmaci"])]
    assert consult.matches(rows, "un pacco e una farmacia") == []          # whole words
    assert consult.matches(rows, "", 2) == [] and consult.matches([], "speso") == []


# ── routing: the roster rule and the per-turn hint ──────────────────────────

def test_hint_goes_in_the_user_message_and_the_system_prompt_stays_constant(client, fam):
    mk(client)
    fam.llm_reply("a")
    turn(client, "quanto ho speso a ottobre?")
    hinted = fam.llm_requests[-1]
    assert "Routing (strong match" in user_msg(hinted) and "Finance (matched: speso)" in user_msg(hinted)
    fam.llm_reply("b")
    turn(client, "che tempo fa?")
    plain = fam.llm_requests[-1]
    assert "Routing hint" not in user_msg(plain)
    assert hinted["messages"][0] == plain["messages"][0]                  # prompt cache
    assert json.dumps(hinted["tools"]) == json.dumps(plain["tools"])
    sp = plain["messages"][0]["content"]
    assert "call consult_agent, never answer from" in sp and "relay=false" in sp and "background=true" in sp


def test_no_hint_when_turned_off_or_inside_an_agent_chat(client, fam, monkeypatch):
    a = mk(client)
    monkeypatch.setenv("CONSULT_HINT", "0")
    fam.llm_reply("a")
    turn(client, "quanto ho speso?")
    assert "Routing hint" not in user_msg(fam.llm_requests[-1])
    monkeypatch.delenv("CONSULT_HINT")
    r = client.post("/v1/history/conversations", json={"agent_id": a["id"]}, headers=A).json()
    fam.llm_reply("b")
    turn(client, "quanto ho speso?", conversation_id=r["id"])
    assert "Routing hint" not in user_msg(fam.llm_requests[-1])


# ── the brief ───────────────────────────────────────────────────────────────

def test_brief_is_bounded_and_carries_context_and_recent_messages():
    out = consult.brief("Q?", "known: x", ["first", "second"], 2000)
    assert out.startswith("Q?\n\n[Context from the conversation with the main assistant.")
    assert "What the main assistant knows or already tried: known: x" in out and "«first» | «second»" in out
    assert consult.brief("Q?", "", [], 2000) == "Q?"
    long = consult.brief("Q?", "y" * 5000, [], 300)
    assert len(long) < 400
    sess = SimpleNamespace(history=[{"role": "user", "content": "a"}, {"role": "assistant", "content": "x"},
                                    {"role": "user", "content": [{"type": "text", "text": "b"}]},
                                    {"role": "user", "content": "c"}])
    assert consult._recent(sess, 2) == ["b", "c"]


def test_the_agent_gets_the_brief_with_the_earlier_messages(client, fam):
    mk(client)
    fam.llm_reply("ciao")
    r = turn(client, "parliamo del budget di casa")
    fam.llm_reply("", [("consult_agent", {"agent": "Finance", "question": "Spending in October?",
                                          "context": "Groceries only."})])
    fam.llm_reply("You spent 321 EUR [1].")
    turn(client, "e a ottobre?", conversation_id=r["conversation_id"])
    sub = fam.llm_requests[-1]
    u = user_msg(sub)
    assert "Spending in October?" in u and "Groceries only." in u
    assert "parliamo del budget di casa" in u            # the person's earlier message
    assert "e a ottobre" not in json.dumps(sub["messages"][1:-1])


# ── relay: the agent's answer is the reply ──────────────────────────────────

def test_relay_ends_the_turn_with_the_agents_answer_and_no_rewrite(client, fam):
    mk(client)
    fam.llm_reply("", [("consult_agent", {"agent": "Finance", "question": "Spending?"})])
    fam.llm_reply("You spent 321,40 EUR in October.")
    n0 = len(fam.llm_requests)
    r = turn(client, "quanto ho speso?", client="chat")
    assert len(fam.llm_requests) - n0 == 2                 # ERI's step + the agent: no rewrite
    assert r["text"] == "**Finance:**\n\nYou spent 321,40 EUR in October."
    assert r["timings"]["relayed"] == ["Finance"]
    msgs = client.get(f"/v1/history/conversations/{r['conversation_id']}/messages",
                      headers=A).json()["messages"]
    assert msgs[-1]["content"] == r["text"]


def test_voice_and_whatsapp_get_plain_text():
    assert consult.relayed([{"agent": "Finance", "text": "Ok."}], "assist") == "Finance: Ok."
    assert consult.relayed([{"agent": "A", "text": "1"}, {"agent": "B", "text": "2"}], "chat") == \
        "**A:**\n\n1\n\n**B:**\n\n2"


def test_two_agents_in_one_step_are_both_relayed_in_order(client, fam):
    mk(client)
    mk(client, name="Health", keywords=["farmaci"])
    fam.llm_reply("", [("consult_agent", {"agent": "Finance", "question": "Pharmacy spending?"}),
                       ("consult_agent", {"agent": "Health", "question": "Which supplements?"})])
    fam.llm_reply("A1")
    fam.llm_reply("A2")
    r = turn(client, "quanto ho speso in farmaci e quali integratori prendo?")
    assert r["text"].startswith("Finance: ") and "\n\nHealth: " in r["text"]
    assert {"A1", "A2"} <= set(r["text"].replace("Finance: ", "").replace("Health: ", "").split("\n\n"))


def test_a_step_that_is_not_all_relay_goes_on_and_says_so(client, fam):
    mk(client)
    fam.llm_reply("", [("consult_agent", {"agent": "Finance", "question": "Spending?"}),
                       ("web_search", {"query": "inflation"})])
    fam.llm_reply("321 EUR")
    fam.llm_reply("Merged: Finance says 321 EUR; inflation is 2%.")
    r = turn(client, "x")
    assert r["text"] == "Merged: Finance says 321 EUR; inflation is 2%."
    out = next(o for o in tool_results(fam.llm_requests[-1]) if "Answer of the agent" in o)
    assert consult.RELAY_NOT_SHOWN in out and consult.RELAY_SHOWN not in out


def test_relay_false_gives_the_answer_back_to_eri(client, fam):
    mk(client)
    fam.llm_reply("", [("consult_agent", {"agent": "Finance", "question": "Spending?", "relay": False})])
    fam.llm_reply("321 EUR")
    fam.llm_reply("Finance: 321 EUR, and here is my plan.")
    r = turn(client, "x")
    assert r["text"] == "Finance: 321 EUR, and here is my plan."
    assert "Keep its figures and quotes exactly" in tool_results(fam.llm_requests[-1])[0]


def test_a_failed_consult_never_relays(client, fam):
    mk(client)
    fam.llm_reply("", [("consult_agent", {"agent": "Nobody", "question": "?"})])
    fam.llm_reply("I could not ask.")
    r = turn(client, "x")
    assert r["text"] == "I could not ask."


# ── confirmation cards from the agent's tools ───────────────────────────────

def _ctx(may=lambda n: False):
    from assist.tools import ToolContext
    p = Principal("alice", ("alice", "family"), "app-alice", "alice")
    sess = SimpleNamespace(id="s-1", client="chat", conversation_id=None, history=[], token_name="t",
                           device_tools={}, attachments=[], attachments_at=0.0)
    ctx = ToolContext(principal=p, session=sess, turn_id="t", channel={})
    ctx.may_call = may
    return ctx


@pytest.mark.parametrize("eri_has_it", [True, False])
def test_the_agents_draft_card_reaches_the_person_only_when_eri_can_confirm_it(
        client, fam, monkeypatch, eri_has_it):
    mk(client)
    conf = {"id": "d123", "tool": "mail_send", "text": "Send to x@example.com?"}

    async def fake_sub(p, a, text, **kw):
        return SimpleNamespace(text="Draft ready: send?", sources=[], confirm=conf, awaiting=[])
    monkeypatch.setattr(consult, "_sub_turn", fake_sub)
    ctx = _ctx((lambda n: n == "mail_send") if eri_has_it else (lambda n: False))
    out = asyncio.run(consult.run(ctx, {"agent": "Finance", "question": "send it"}))
    if eri_has_it:
        assert ctx.confirm == conf
        assert out.startswith('Finance prepared a draft') and 'confirm_id="d123"' in out.split("\n")[0]
        assert ctx.relays == [{"agent": "Finance", "text": "Draft ready: send?"}]
    else:                       # ERI must say where to confirm: not relayed
        assert ctx.confirm is None and "open a chat with Finance" in out and ctx.relays == []


def test_confirm_note_names_the_tool_and_id():
    n = consult._confirm_note("Finance", {"id": "d1", "tool": "mail_send", "text": "Send?"})
    assert 'call mail_send with confirm_id="d1"' in n


def test_the_sub_turn_uses_eris_session_id():
    seen = {}

    async def fake_start(p, sess, text, **kw):
        seen["sid"], seen["att"] = sess.id, list(sess.attachments)
        return SimpleNamespace(text="ok", sources=[], confirm=None, awaiting=[])
    real = orchestrator.start_turn
    orchestrator.start_turn = fake_start
    try:
        main = SimpleNamespace(id="s-main", token_name="t", client="chat", device_tools={},
                               attachments=["file"], attachments_at=1.0, conversation_id=None)
        asyncio.run(consult._sub_turn(Principal("alice", ("alice",), "t", "alice"), {"id": "a1"}, "q",
                                      main=main, channel={}, turn_id="t1"))
    finally:
        orchestrator.start_turn = real
    assert seen == {"sid": "s-main", "att": ["file"]}


# ── background consults (§151 follow-through) ───────────────────────────────

def test_background_queues_a_consult_job_and_its_report_is_the_agents_answer(client, fam, monkeypatch):
    a = mk(client)
    fam.llm_reply("", [("consult_agent", {"agent": "Finance", "question": "Full yearly review",
                                          "background": True})])
    fam.llm_reply("Finance is on it, the answer will appear here.")
    r = turn(client, "fammi la revisione annuale", client="chat")
    out = tool_results(fam.llm_requests[-1])[0]
    assert "in the background (job" in out
    jobs = [j for j in bgtasks._exec("SELECT * FROM bg_tasks") if j["origin"] == consult.ORIGIN]
    assert len(jobs) == 1 and jobs[0]["conversation_id"] == r["conversation_id"]
    assert json.loads(jobs[0]["meta"])["agent_id"] == a["id"]

    async def fake_sub(p, ag, text, **kw):
        assert ag["id"] == a["id"] and "Full yearly review" in text and kw["max_steps"] == 12
        return SimpleNamespace(text="Savings rate 18%.", sources=[], steps=[{"kind": "tool"}])
    monkeypatch.setattr(consult, "_sub_turn", fake_sub)
    p = Principal("alice", ("alice", "family"), "app-alice", "alice")
    text, steps = asyncio.run(consult.run_job(jobs[0]["id"], jobs[0], p))
    assert text == "**Finance:**\n\nSavings rate 18%." and steps == 1
    # asked again while it runs: not queued twice
    fam.llm_reply("", [("consult_agent", {"agent": "Finance", "question": "Full yearly review",
                                          "background": True})])
    fam.llm_reply("ok")
    turn(client, "e la revisione?", client="chat", conversation_id=r["conversation_id"])
    assert "ALREADY working" in tool_results(fam.llm_requests[-1])[0]


def test_whatsapp_never_goes_to_the_background(client, fam):
    mk(client)
    from assist.tools import ToolContext
    p = Principal("alice", ("alice", "family"), "app-alice", "alice")
    sess = SimpleNamespace(id="wa-1", client="whatsapp", conversation_id="c1", history=[],
                           token_name="t", device_tools={}, attachments=[], attachments_at=0.0)
    ctx = ToolContext(principal=p, session=sess, turn_id="t", channel={"channel": "whatsapp"})
    ctx.conversation = {"id": "c1", "owner": "alice"}
    fam.llm_reply("inline answer")
    out = asyncio.run(consult.run(ctx, {"agent": "Finance", "question": "q", "background": True}))
    assert "inline answer" in out and "background" not in out.split("\n")[0]


# ── the routing eval ────────────────────────────────────────────────────────

def test_offline_routing_eval_fixtures_are_generic_and_pass():
    data = routing_eval.load()
    assert len(data["cases"]) >= 25 and any(not c["expect"] for c in data["cases"])
    assert any(len(c["expect"]) > 1 for c in data["cases"])
    out = routing_eval.offline(data)
    assert out["accuracy"] >= 0.9, [c for c in out["cases"] if not c["ok"]]
    assert out["none_ok"] == out["none_n"]          # never a hint for timers, weather, lights…


def test_offline_eval_cli_prints_accuracy(capsys):
    assert routing_eval.main([]) == 0
    assert "accuracy" in capsys.readouterr().out


def test_shipped_presets_carry_the_eval_rosters_summary_and_keywords():
    """The packaged agents route like the eval's roster (one source of truth
    for the words; a fresh install gets them)."""
    from pathlib import Path
    root = Path(__file__).resolve().parents[2]
    roster = {a["name"]: a["keywords"] for a in routing_eval.load()["agents"]}
    # the Tarot agent is an optional bundle: its roster line lives in the bundle's routing fragment
    frag = json.loads((root / "brain-assist/bundles/tarot/routing_cases.fragment.json").read_text(encoding="utf-8"))
    roster.update({a["name"]: a["keywords"] for a in frag["agents"]})
    for f in ("brain-assist/presets/eri-agenda.json", "brain-assist/bundles/tarot/presets/eri-tarot.json",
              "integrations/mealie/agent/eri-chef.json", "integrations/portfolio-tracker/agent/eri-finance.json",
              "integrations/open-wearables/agent/eri-health.json"):
        d = json.loads((root / f).read_text(encoding="utf-8"))
        assert d["keywords"] == roster[d["name"]], f
        assert 0 < len(d["summary"]) <= agents.SUMMARY_CHARS and "Not " in d["summary"], f


def test_an_agent_stopped_by_its_loop_guard_is_not_relayed(client, fam, monkeypatch):
    mk(client)

    async def fake_sub(p, a, text, **kw):
        return SimpleNamespace(text="Mi sono fermato: ho chiamato «x» 7 volte.", sources=[], confirm=None,
                               awaiting=[], timings={"loop_stopped": "x"})
    monkeypatch.setattr(consult, "_sub_turn", fake_sub)
    ctx = _ctx()
    out = asyncio.run(consult.run(ctx, {"agent": "Finance", "question": "q"}))
    assert ctx.relays == [] and "stopped before finishing" in out and consult.RELAY_SHOWN not in out


def test_two_fiscal_agents_are_told_apart_and_both_consultable_in_one_turn():
    """ERI Tax A / ERI Tax B: separate corpora, routed by their own words; a cross-border
    question hints both, and the main turn may consult both (per-turn limit of ERI itself is >= 2)."""
    data = routing_eval.load()
    rows = [{"name": a["name"], "meta": {"keywords": a["keywords"]}} for a in data["agents"]]

    def who(q):
        return {n for n, _ in consult.matches(rows, q, limit=2)}
    assert who("Regime forfettario: come si calcola l'imposta sostitutiva?") == {"ERI Tax A"}
    assert who("Franchise en base de TVA per una micro-entreprise") == {"ERI Tax B"}
    assert who("Reddito da lavoro in Francia e in Italia: IVA e TVA come funzionano?") == {"ERI Tax A", "ERI Tax B"}
    assert consult.cfg()["per_turn"] >= 2

# ── strong match → firm nudge, once per agent per conversation ──────────────

def fisc(client, **kw):
    return mk(client, name="Tax", description="Italian tax law.", keywords=["iva", "tasse", "forfettari*"], **kw)




def test_concepts_bridge_languages_and_keep_whole_words():
    rows = [{"name": "Finance", "meta": {"keywords": ["speso", "budget"]}}]
    assert consult.matches(rows, "Combien j'ai dépensé en octobre ?") == [("Finance", ["dépensé"])]
    assert consult.matches(rows, "How much I spent in total") == [("Finance", ["spent"])]
    assert consult.matches(rows, "dispensa") == []                           # whole words only
    assert consult.matches([{"name": "X", "meta": {"keywords": ["ricetta"]}}], "spent") == []
    # tax words are not bridged: the Italian and the French fiscal agents keep their own words
    assert consult.matches([{"name": "F", "meta": {"keywords": ["iva"]}}], "la TVA française") == []


def test_is_request_tells_questions_from_passing_mentions():
    assert consult.is_request("Dois-je facturer la TVA ?")
    assert consult.is_request("Quanto devo pagare di IVA quest'anno")
    assert consult.is_request("Calcola le tasse del 2026 per favore")
    assert not consult.is_request("Ho pagato le tasse stamattina")
    assert not consult.is_request("tasse?")                                  # too short to be a request


def test_strong_match_gets_the_nudge_once_per_conversation(client, fam):
    fisc(client)
    fam.llm_reply("a")
    r = turn(client, "Posso dedurre l'IVA del commercialista?")
    um = user_msg(fam.llm_requests[-1])
    assert "Routing (strong match" in um and "FIRST action must be consult_agent" in um
    # second question on the topic: only the soft hint, no repeated nagging
    fam.llm_reply("b")
    turn(client, "E l'IVA sugli acquisti?", conversation_id=r["conversation_id"])
    um2 = user_msg(fam.llm_requests[-1])
    assert "Routing (strong match" not in um2 and "Routing hint" in um2
    # a casual mention in another conversation: soft hint only
    fam.llm_reply("c")
    turn(client, "ho pagato le tasse stamattina")
    um3 = user_msg(fam.llm_requests[-1])
    assert "Routing (strong match" not in um3 and "Routing hint" in um3


def test_nudge_modes_ask_and_off(client, fam, monkeypatch):
    fisc(client)
    monkeypatch.setenv("CONSULT_NUDGE", "ask")
    fam.llm_reply("a")
    turn(client, "Posso dedurre l'IVA del commercialista?", client="chat")
    um = user_msg(fam.llm_requests[-1])
    assert "Call ask_user once" in um or "FIRST action must be consult_agent" in um
    monkeypatch.setenv("CONSULT_NUDGE", "off")
    fam.llm_reply("b")
    turn(client, "Posso dedurre l'IVA del commercialista?")
    assert "Routing (strong match" not in user_msg(fam.llm_requests[-1])
