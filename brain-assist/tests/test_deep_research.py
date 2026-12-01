# SPDX-License-Identifier: AGPL-3.0-only
"""Deep Research lifecycle and source evidence."""
import asyncio
import json
import logging

import httpx

import pytest

from assist import bgtasks, research
from assist.auth import Principal
from assist.tools import ToolContext
from assist.mcp_client import netguard
from assist.tools import web


P = Principal("erin", ("erin",), "test", "erin")


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("BG_STORE", str(tmp_path / "tasks.sqlite"))
    monkeypatch.setenv("FIRECRAWL_URL", "http://firecrawl")
    monkeypatch.setattr(netguard, "RESOLVER", lambda host, port: (
        ["93.184.216.34"] if host.endswith(".example") else ["127.0.0.1"]))


def routes(fake, broken_scrape=False):
    fake.routes["GET searx/search"] = lambda req: httpx.Response(200, json={"results": [
        {"url": "https://one.example/article", "title": "Fonte Uno", "content": "snippet uno"},
        {"url": "https://two.example/article", "title": "Fonte Due", "content": "snippet due"},
    ]})
    fake.routes["POST firecrawl/v1/scrape"] = lambda req: httpx.Response(
        503 if broken_scrape else 200, json={"data": {"markdown": PAGE}})


# A page is "read" only with real text (research.MIN_TEXT): shorter is a wall.
PAGE = "Evidence from page. " + "Testo della pagina con dati e fatti verificabili. " * 10


def test_research_plans_reads_follows_up_and_reports(fake):
    routes(fake)
    fake.llm_reply('["energie rinnovabili costi", "energie rinnovabili limiti"]')
    fake.llm_reply('["energie rinnovabili dati primari"]')
    fake.llm_reply('{"answered": true, "gaps": [], "queries": []}')   # round 2: done
    fake.llm_reply("Conclusioni basate sulle prove [Uno](https://one.example/article).")
    report, steps = asyncio.run(research.run("confronta energie rinnovabili", "eri-high"))
    assert "Conclusioni" in report and "2 pagine lette" in report
    assert len([x for x in fake.calls if x.url.path == "/search"]) == 3
    assert fake.paths().count("POST firecrawl/v1/scrape") == 2
    assert steps == 7                    # plan, 2 searches, gaps, 1 search, gaps, report
    assert "Evidence from page" in fake.llm_requests[-1]["messages"][-1]["content"]


def test_nothing_read_gives_no_report_but_what_was_tried(fake):
    """SPEC §76.4: snippets alone never become a «report»."""
    routes(fake, broken_scrape=True)
    fake.llm_reply('["musei"]')
    out = {}
    report, _ = asyncio.run(research.run("musei", "eri-high", out))
    assert report.startswith("Non ho trovato fonti specifiche su musei")
    assert "«musei»" in report and "Fonte Uno" in report and out["empty"] is True
    # only the planners ran: no report was asked for
    assert not any("Prepara un rapporto" in json.dumps(r, ensure_ascii=False)
                   for r in fake.llm_requests)
    # too little read: a wider round (Reddit, forums, news) was tried
    searched = [x.url.params["q"] for x in fake.calls if x.url.path == "/search"]
    assert "musei reddit" in searched


def test_private_sources_never_sent_to_scraper(fake):
    assert asyncio.run(research._read({"url": "http://127.0.0.1/admin"})) is None
    assert not fake.calls


def test_empty_searx_results_use_firecrawl(fake):
    fake.routes["GET searx/search"] = lambda req: httpx.Response(200, json={"results": []})
    fake.routes["POST firecrawl/v1/search"] = lambda req: httpx.Response(200, json={"data": [
        {"url": "https://one.example/article", "title": "Source"}]})
    rows, backend = asyncio.run(research._search("energia"))
    assert backend == "firecrawl"
    assert rows[0]["title"] == "Source"
    assert "POST firecrawl/v1/search" in fake.paths()


def test_tool_queues_id_and_status_is_owner_scoped(fake):
    text = asyncio.run(web._deep_research(ToolContext(principal=P), {"topic": "storia di Parigi"}))
    row = bgtasks._exec("SELECT * FROM bg_tasks")[0]
    assert row["id"] in text and row["status"] == "queued" and row["origin"] == "deep_research"
    other = ToolContext(principal=Principal("cleo", ("cleo",), "test", "cleo"))
    assert asyncio.run(web._research_status(other, {"task_id": row["id"]})) == "Research not found."


def test_disabled_queue_does_not_claim_started(fake, monkeypatch):
    monkeypatch.setenv("BG_TASKS_ENABLED", "0")
    text = asyncio.run(web._deep_research(ToolContext(principal=P), {"topic": "qualcosa"}))
    assert "NOT started" in text
    assert not bgtasks._exec("SELECT * FROM bg_tasks")


def test_worker_saves_report_to_original_chat(client, fake):
    from conftest import bearer
    fake.add_token("sbmcp_e", "erin", ["erin"])
    response = client.post("/v1/history/conversations", headers=bearer("sbmcp_e"), json={"title": "Ricerca"})
    assert response.status_code in (200, 201), response.text
    data = response.json()
    cid = data.get("id") or data["conversation"]["id"]
    row = bgtasks.enqueue(P, "storia di Parigi", origin="deep_research", conversation_id=cid)
    routes(fake)
    fake.llm_reply('["storia Parigi"]')
    fake.llm_reply("[]")
    fake.llm_reply("Rapporto su Parigi.")
    asyncio.run(bgtasks.run_task(row["id"]))
    assert bgtasks.get(row["id"])["status"] == "done"
    data = client.get(f"/v1/history/conversations/{cid}", headers=bearer("sbmcp_e")).json()
    assert "Rapporto su Parigi" in data["messages"][-1]["content"]


# ── «Deep Search» toggle (SPEC §29.1) ─────────────────────────────────────────


def _deep_users(fake, monkeypatch):
    monkeypatch.setattr(bgtasks, "start_worker", lambda: None)   # the job is only queued here
    fake.add_token("sbmcp_alice", "alice", ["alice"], name="app-alice")
    return {"Authorization": "Bearer sbmcp_alice"}


def test_deep_search_mode_queues_research_without_the_model_deciding(client, fake, monkeypatch):
    h = _deep_users(fake, monkeypatch)
    fake.llm_reply('{"brief": "costi reali del fotovoltaico in Italia", "entities": ["Italia"]}')
    fake.llm_reply("Ricerca avviata: il rapporto arriverà qui.")
    r = client.post("/v1/assist", json={"text": "costi reali del fotovoltaico in Italia",
                                        "mode": "deep_research"}, headers=h)
    assert r.status_code == 200, r.text
    d = r.json()
    rows = bgtasks._exec("SELECT * FROM bg_tasks")
    assert len(rows) == 1 and rows[0]["origin"] == "deep_research"
    assert rows[0]["goal"] == "costi reali del fotovoltaico in Italia"
    assert rows[0]["conversation_id"] == d["conversation_id"]
    req = fake.llm_requests[-1]
    offered = [t["function"]["name"] for t in req.get("tools") or []]
    assert "deep_research" not in offered                  # never a second job from the model
    assert "Deep Search" in req["messages"][-1]["content"] and rows[0]["id"] in req["messages"][-1]["content"]
    assert d["timings"]["mode"] == "deep_research"
    assert any(s.get("name") == "deep_research" and s.get("status") == "ok" for s in d.get("steps") or [])
    msgs = client.get(f"/v1/history/conversations/{d['conversation_id']}", headers=h).json()["messages"]
    assert msgs[0]["role"] == "user" and msgs[0]["mode"] == "deep_research"
    assert "mode" not in msgs[1]


def test_without_mode_or_with_an_unknown_one_nothing_is_queued(client, fake, monkeypatch):
    h = _deep_users(fake, monkeypatch)
    for body in ({}, {"mode": "turbo"}):
        fake.llm_reply("Ok.")
        r = client.post("/v1/assist", json={"text": "costi del fotovoltaico", **body}, headers=h)
        assert r.status_code == 200, r.text
        assert "mode" not in r.json()["timings"]
    assert bgtasks._exec("SELECT * FROM bg_tasks") == []


def test_ws_mode_is_whitelisted():
    from assist.ws import _turn_mode
    assert _turn_mode({"mode": "deep_research"}) == "deep_research"
    assert _turn_mode({"mode": "DEEP_RESEARCH"}) is None
    assert _turn_mode({"mode": ["deep_research"]}) is None
    assert _turn_mode({}) is None


# ── SPEC §76: root causes of the 2026-10-15 field report ─────────────────────

def _reply_raw(fake, content, finish="stop", tokens=10, reasoning=""):
    msg = {"role": "assistant", "content": content}
    if reasoning:
        msg["reasoning_content"] = reasoning
    fake.llm_queue.append({"choices": [{"message": msg, "finish_reason": finish}],
                           "usage": {"completion_tokens": tokens}})


def test_planner_out_of_tokens_retries_on_the_default_model(fake):
    """76.1: a reasoning model spent its whole budget thinking (empty content,
    finish_reason=length): the plan is asked again of the default model."""
    from assist.config import settings
    routes(fake)
    _reply_raw(fake, "", finish="length", tokens=3000, reasoning="pensa " * 100)
    fake.llm_reply('["pannelli solari resa"]')
    fake.llm_reply("[]")
    fake.llm_reply("Rapporto [1].")
    report, _ = asyncio.run(research.run("resa dei pannelli solari", "eri-high"))
    assert fake.llm_requests[0]["model"] == "eri-high"
    assert fake.llm_requests[0]["max_tokens"] >= research.PLAN_TOKENS
    assert fake.llm_requests[1]["model"] == settings().model_default
    searched = [x.url.params["q"] for x in fake.calls if x.url.path == "/search"]
    assert searched[0] == "pannelli solari resa" and "Rapporto" in report


def test_planner_without_any_answer_never_searches_the_conversation_block(fake):
    """76.1: the old fallback searched the raw goal, conversation block
    included, cut at 300 characters."""
    routes(fake)
    for _ in range(2):
        _reply_raw(fake, "", finish="length")
    goal = ("che si dice di Acme Robotics\n\nContesto della conversazione (solo per chiarire "
            "riferimenti impliciti):\nUtente: una frase privata")
    asyncio.run(research.run(goal, "eri-high", entities=["Acme Robotics"]))
    searched = [x.url.params["q"] for x in fake.calls if x.url.path == "/search"]
    # 2026-10-25: fallback_queries uses keywords, not the full sentence
    # keywords("che si dice di Acme Robotics...") extracts ["acme", "robotics"]
    assert searched[0] == "acme robotics"
    assert "Acme Robotics" in searched[:4]   # v2: general, sub-question, then the subject
    assert not any("privata" in q or "Contesto" in q for q in searched)


def test_report_out_of_tokens_fails_with_words_and_keeps_the_steps(client, fake):
    """76.1: «research.empty» with steps=0 told nothing: now the steps done
    and a sentence the person understands."""
    from conftest import bearer
    fake.add_token("sbmcp_e", "erin", ["erin"])
    cid = client.post("/v1/history/conversations", headers=bearer("sbmcp_e"),
                      json={"title": "Ricerca"}).json()
    cid = cid.get("id") or cid["conversation"]["id"]
    row = bgtasks.enqueue(P, "storia di Parigi", origin="deep_research", conversation_id=cid)
    routes(fake)
    fake.llm_reply('["storia Parigi"]')
    fake.llm_reply("[]")
    for _ in range(2):
        _reply_raw(fake, "", finish="length", tokens=6000)
    done = asyncio.run(bgtasks.run_task(row["id"]))
    assert done["status"] == "failed" and done["steps"] >= 3
    assert done["error"].startswith("research.empty")
    note = client.get(f"/v1/history/conversations/{cid}", headers=bearer("sbmcp_e")).json()
    body = note["messages"][-1]["content"]
    assert "Ho letto 2 pagine" in body and "research.empty" not in body


def test_stage_logs_carry_no_content(fake, caplog):
    routes(fake)
    fake.llm_reply('["Zorblax segreto"]')
    fake.llm_reply("[]")
    fake.llm_reply("Rapporto Zorblax [1].")
    with caplog.at_level(logging.INFO, logger="brain-assist.research"):
        asyncio.run(research.run("Zorblax segreto", "eri-high", tid="t1"))
    text = caplog.text
    assert "stage=plan" in text and "stage=search" in text and "stage=report" in text
    assert "Zorblax" not in text and "one.example" not in text


def test_generic_and_off_topic_results_are_never_read(fake):
    """76.3: directory index pages («Aziende e recensioni») and pages that do
    not name the subject are dropped before reading."""
    fake.routes["GET searx/search"] = lambda req: httpx.Response(200, json={"results": [
        {"url": "https://reviews.example/Recensioni/index.htm", "title": "Aziende e recensioni"},
        {"url": "https://reviews.example/", "title": "Reviews"},
        {"url": "https://news.example/cerca?q=acme", "title": "Acme Robotics - ricerca"},
        {"url": "https://other.example/clima-aziendale", "title": "Clima aziendale: guida",
         "content": "consigli generali"},
        {"url": "https://one.example/acme-robotics-dipendenti", "title": "Acme Robotics: i dipendenti"},
    ]})
    fake.routes["POST firecrawl/v1/scrape"] = lambda req: httpx.Response(
        200, json={"data": {"markdown": PAGE}})
    fake.llm_reply('["\\"Acme Robotics\\" dipendenti"]')
    fake.llm_reply("[]")
    fake.llm_reply("Rapporto [1].")
    out = {}
    asyncio.run(research.run("clima in Acme Robotics", "eri-high", out, entities=["Acme Robotics Srl"]))
    scraped = [json.loads(x.content)["url"] for x in fake.calls if x.url.path == "/v1/scrape"]
    assert scraped == ["https://one.example/acme-robotics-dipendenti"]


def test_url_and_mention_rules():
    assert research.generic_page("https://www.glassdoor.example/Recensioni/index.htm")
    assert research.generic_page("https://site.example/en/")
    assert research.generic_page("https://site.example/search?q=x")
    assert not research.generic_page("https://site.example/2026/10/acme-robotics-news")
    item = {"title": "Lavorare in Acme Robotics", "url": "https://x.example/a"}
    assert research.mentions(item, ["Acme Robotics S.r.l."])
    assert not research.mentions({"title": "Robotics jobs"}, ["Acme Robotics"])
    assert research.mentions({"url": "https://x.example/acme-robotics/reviews"}, ["Acme Robotics"])
    assert research.snippet_only("https://www.glassdoor.it/x") and research.snippet_only("https://x.com/a")
    assert not research.snippet_only("https://example.com/x")


def test_blocked_review_sites_stay_snippets_and_readers_go_direct_first(fake):
    """76.3: anti-bot sites are not read (no 20 s timeout per page); the plain
    reader goes first and Firecrawl is only the fallback."""
    fake.routes["GET searx/search"] = lambda req: httpx.Response(200, json={"results": [
        {"url": "https://www.glassdoor.example/Recensioni/Acme-Robotics-E1.htm",
         "title": "Recensioni Acme Robotics", "content": "snippet glassdoor"},
        {"url": "https://one.example/acme-robotics", "title": "Acme Robotics forum"},
        {"url": "https://two.example/acme-robotics", "title": "Acme Robotics news"},
    ]})
    html = "<html><title>Acme</title><body><p>" + PAGE + "</p></body></html>"
    fake.routes["GET one.example/acme-robotics"] = lambda req: httpx.Response(
        200, text=html, headers={"content-type": "text/html"})
    fake.routes["GET two.example/acme-robotics"] = lambda req: httpx.Response(
        200, text=html, headers={"content-type": "text/html"})
    fake.llm_reply('["Acme Robotics opinioni"]')
    fake.llm_reply("[]")
    fake.llm_reply("Rapporto [1][2].")
    report, _ = asyncio.run(research.run("Acme Robotics", "eri-high", entities=["Acme Robotics"]))
    assert "POST firecrawl/v1/scrape" not in fake.paths()
    assert not any("glassdoor" in (x.headers.get("host") or "") for x in fake.calls)
    assert "2 pagine lette" in report


def test_report_is_written_only_from_pages_read(fake):
    """Owner requirement: the report cites only sources actually read."""
    fake.routes["GET searx/search"] = lambda req: httpx.Response(200, json={"results": [
        {"url": "https://one.example/a", "title": "Uno"},
        {"url": "https://www.indeed.example/cmp/x", "title": "Indeed", "content": "snippet"}]})
    fake.routes["POST firecrawl/v1/scrape"] = lambda req: httpx.Response(
        200, json={"data": {"markdown": PAGE}})
    fake.llm_reply('["uno"]')
    fake.llm_reply("[]")
    fake.llm_reply("Rapporto [1] [2].")
    report, _ = asyncio.run(research.run("uno", "eri-high"))
    evidence = fake.llm_requests[-1]["messages"][-1]["content"]
    assert "one.example" in evidence and "indeed.example" not in evidence
    assert "non letta (il sito blocca la lettura automatica), non usata" in report


# ── 76.2 the brief, before any search ────────────────────────────────────────

class _Sess:
    def __init__(self, history=None):
        self.history = history or []
        self.conversation_id = None
        self.deep_pending = 0.0


def _memories(fake, by_user, when=""):
    def handler(req):
        body = json.loads(req.content)
        if when not in body["query"]:
            return httpx.Response(200, json={"results": []})
        return httpx.Response(200, json={"results": [
            {"memory": m, "score": 0.9} for m in by_user.get(body["user_id"], [])]})
    fake.routes["POST mem0/v1/memories/search/"] = handler


def test_vague_request_is_resolved_from_conversation_and_memory(fake):
    # found only when the resolver names what it misses (the second lookup)
    _memories(fake, {"erin": ["Erin lavora come tecnica presso Acme Robotics a Torino"]},
              when="datore")
    fake.llm_reply('{"brief": "", "entities": [], "missing": ["datore di lavoro di Erin"], '
                   '"question": "Di quale azienda parli?"}')
    fake.llm_reply('{"brief": "Cosa dicono online dipendenti ed ex dipendenti del clima '
                   'aziendale in Acme Robotics?", "entities": ["Acme Robotics"], "question": ""}')
    sess = _Sess([{"role": "user", "content": "al lavoro il clima è pesante"},
                  {"role": "assistant", "content": "Mi dispiace, vuoi parlarne?"}])
    ctx = ToolContext(principal=P, session=sess)
    text = asyncio.run(web._deep_research(ctx, {"topic": "guarda un po' online che si dice"}))
    row = bgtasks._exec("SELECT * FROM bg_tasks")[0]
    assert "Acme Robotics" in row["goal"] and json.loads(row["meta"])["entities"] == ["Acme Robotics"]
    assert "Cerco: «Cosa dicono online" in text
    second = fake.llm_requests[1]["messages"][-1]["content"]
    assert "Acme Robotics a Torino" in second and "il clima è pesante" in second
    assert sess.deep_pending == 0.0


def test_unknown_subject_asks_one_question_and_queues_nothing(fake):
    fake.llm_reply('{"brief": "", "entities": [], "missing": [], '
                   '"question": "Di quale azienda vuoi sapere cosa si dice?"}')
    sess = _Sess()
    ctx = ToolContext(principal=P, session=sess)
    text = asyncio.run(web._deep_research(ctx, {"topic": "che si dice online?"}))
    assert "NOT started" in text and "Di quale azienda vuoi sapere" in text
    assert bgtasks._exec("SELECT * FROM bg_tasks") == []
    assert sess.deep_pending > 0


def test_brief_reads_only_the_callers_memories(fake):
    """Multi-user: Cleo's brief never sees Erin's memories."""
    _memories(fake, {"erin": ["Erin lavora presso Acme Robotics"], "cleo": []})
    fake.llm_reply('{"brief": "", "question": "Di quale azienda parli?"}')
    cleo = ToolContext(principal=Principal("cleo", ("cleo",), "test", "cleo"), session=_Sess())
    asyncio.run(web._deep_research(cleo, {"topic": "che si dice della mia azienda?"}))
    asked = [json.loads(x.content)["user_id"] for x in fake.calls
             if x.url.path == "/v1/memories/search/"]
    assert asked and set(asked) == {"cleo"}
    assert "Acme" not in json.dumps(fake.llm_requests, ensure_ascii=False)


def test_an_agent_without_ask_brain_gets_no_memory_in_the_brief(fake):
    _memories(fake, {"erin": ["Erin lavora presso Acme Robotics"]})
    fake.llm_reply('{"brief": "clima aziendale", "entities": []}')
    ctx = ToolContext(principal=P, session=_Sess(), agent_name="ERI media")
    asyncio.run(web._deep_research(ctx, {"topic": "clima aziendale"}))
    assert not [x for x in fake.calls if x.url.path == "/v1/memories/search/"]


def test_unusable_resolver_answer_keeps_the_request(fake):
    fake.llm_reply("non è JSON")
    asyncio.run(web._deep_research(ToolContext(principal=P, session=_Sess()),
                                   {"topic": "storia di Parigi"}))
    assert bgtasks._exec("SELECT goal FROM bg_tasks")[0]["goal"] == "storia di Parigi"


def test_deep_search_question_then_answer_starts_the_research(client, fake, monkeypatch):
    """The toggle's question is answered by a plain message: that starts it."""
    h = _deep_users(fake, monkeypatch)
    fake.llm_reply('{"brief": "", "question": "Di quale azienda parli?"}')
    fake.llm_reply("Di quale azienda parli?")
    d = client.post("/v1/assist", json={"text": "guarda online che si dice",
                                        "mode": "deep_research"}, headers=h).json()
    assert bgtasks._exec("SELECT * FROM bg_tasks") == []
    assert "Di quale azienda parli?" in fake.llm_requests[-1]["messages"][-1]["content"]
    fake.llm_reply('{"brief": "Cosa si dice online di Acme Robotics come datore di lavoro?", '
                   '"entities": ["Acme Robotics"]}')
    fake.llm_reply("Cerco: Cosa si dice online di Acme Robotics come datore di lavoro?")
    client.post("/v1/assist", json={"text": "Acme Robotics", "session_id": d["session_id"],
                                    "conversation_id": d["conversation_id"]}, headers=h)
    rows = bgtasks._exec("SELECT * FROM bg_tasks")
    assert len(rows) == 1 and "Acme Robotics" in rows[0]["goal"]
    assert "pending" in json.dumps(fake.llm_requests[-2], ensure_ascii=False) or \
        "was pending" in fake.llm_requests[-2]["messages"][-1]["content"]
    # a third, unrelated message starts nothing
    fake.llm_reply("Ok.")
    client.post("/v1/assist", json={"text": "che ore sono?", "session_id": d["session_id"],
                                    "conversation_id": d["conversation_id"]}, headers=h)
    assert len(bgtasks._exec("SELECT * FROM bg_tasks")) == 1


@pytest.mark.lang("it")      # asserts the Italian server texts
def test_no_evidence_task_is_titled_as_such(fake, monkeypatch):
    routes(fake, broken_scrape=True)
    sent = []

    async def fake_notify(user, payload, **kw):
        sent.append(payload)
        raise RuntimeError("no push in tests")
    monkeypatch.setattr(bgtasks.notify, "notify", fake_notify)
    row = bgtasks.enqueue(P, "musei", origin="deep_research")
    fake.llm_reply('["musei"]')
    done = asyncio.run(bgtasks.run_task(row["id"]))
    assert done["status"] == "done" and done["result"].startswith("Non ho trovato")
    assert sent[0]["title"].startswith("Nessuna fonte trovata")


def test_queries_with_operators_are_relaxed_when_they_find_nothing(fake):
    """76.3: SearXNG answered 0 results to quoted / site: / OR queries."""
    def searx(req):
        q = req.url.params["q"]
        rows = [] if '"' in q or "site:" in q else [{"url": "https://one.example/acme", "title": "Acme"}]
        return httpx.Response(200, json={"results": rows})
    fake.routes["GET searx/search"] = searx
    rows, backend = asyncio.run(research._search('"Acme Robotics" opinioni site:reddit.com OR forum'))
    assert backend == "searxng" and rows[0]["title"] == "Acme"
    searched = [x.url.params["q"] for x in fake.calls if x.url.path == "/search"]
    assert searched[-1] == "Acme Robotics opinioni forum"


def test_blocked_search_engines_are_logged_and_told(fake, caplog):
    """76.3: SearXNG answers 200 with no results when its engines are blocked."""
    fake.routes["GET searx/search"] = lambda req: httpx.Response(200, json={
        "results": [], "unresponsive_engines": [["duckduckgo", "CAPTCHA"]]})
    fake.routes["POST firecrawl/v1/search"] = lambda req: httpx.Response(200, json={"data": []})
    fake.llm_reply('["musei"]')
    with caplog.at_level(logging.INFO, logger="brain-assist.research"):
        text, _ = asyncio.run(research.run("musei", "eri-high"))
    assert "unresponsive=duckduckgo:CAPTCHA" in caplog.text and "musei" not in caplog.text
    assert "rifiutato le richieste (blocco o CAPTCHA)" in text
