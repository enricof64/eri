# SPDX-License-Identifier: AGPL-3.0-only
"""Research v2 (SPEC §76.6): layered plan, rounds, authority, reader chain, notes,
answer-first report. Network is mocked (conftest `fake`)."""
import asyncio
import dataclasses
import json
import re

import httpx
import pytest

from assist import research, research_domains, research_limits
from assist.mcp_client import netguard


PAGE = "Monstera care: water when the top soil is dry, bright indirect light. " * 12
HTML = f"<html><body><nav>menu shop login</nav><article>{PAGE}</article></body></html>"
DONE = '{"answered": true, "gaps": [], "queries": []}'


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("BG_STORE", str(tmp_path / "tasks.sqlite"))
    monkeypatch.setenv("FIRECRAWL_URL", "http://firecrawl")
    monkeypatch.setattr(netguard, "RESOLVER", lambda host, port: (
        ["93.184.216.34"] if host.endswith(".example") else ["127.0.0.1"]))


def lim(**kw):
    return dataclasses.replace(research_limits.PRESETS["deep"], extract=False, **kw)


def page(_req):
    return httpx.Response(200, text=HTML, headers={"content-type": "text/html"})


def per_query_pages(fake, n=1, title=""):
    """Every query gets `n` pages of its own, on its own domains."""
    def search(req):
        slug = re.sub(r"[^a-z0-9]+", "-", req.url.params["q"].lower()).strip("-")
        rows = []
        for i in range(n):
            host = f"{slug}-{i}.example"
            fake.routes[f"GET {host}/page"] = page
            rows.append({"url": f"https://{host}/page", "title": title or f"{slug} {i}",
                         "content": "houseplant care"})
        return httpx.Response(200, json={"results": rows})
    fake.routes["GET searx/search"] = search


def searched(fake):
    return [x.url.params["q"] for x in fake.calls if x.url.path == "/search"]


def fetched_hosts(fake):
    return [x.headers.get("host") for x in fake.calls if x.url.path != "/search"
            and (x.headers.get("host") or "").endswith(".example")]


def test_layered_plan_runs_general_english_and_entity_queries(fake):
    per_query_pages(fake, title="Acme GrowLamp and houseplant care")
    fake.llm_reply(json.dumps({
        "general": ["cura piante da appartamento"],
        "general_en": ["houseplant care guide"],
        "sub": [{"question": "luce", "queries": ["piante appartamento luce indiretta"]}],
        "entity": ["Acme GrowLamp recensioni"]}))
    fake.llm_reply(DONE)
    fake.llm_reply("## In breve\nAnnaffiare poco [1].")
    report, _ = asyncio.run(research.run("cura delle piante da appartamento", "eri-high",
                                         entities=["Acme GrowLamp"], limits=lim()))
    assert searched(fake)[:4] == ["cura piante da appartamento", "houseplant care guide",
                                  "piante appartamento luce indiretta", "Acme GrowLamp recensioni"]
    assert "In breve" in report and "4 pagine lette" in report
    plan_prompt = fake.llm_requests[0]["messages"][-1]["content"]
    assert "general_en" in plan_prompt and "Acme GrowLamp" in plan_prompt


def test_entity_filter_only_applies_to_queries_naming_the_entity(fake):
    def search(req):
        slug = "ent" if "Acme" in req.url.params["q"] else "gen"
        fake.routes[f"GET {slug}.example/page"] = page
        return httpx.Response(200, json={"results": [
            {"url": f"https://{slug}.example/page", "title": "Houseplant watering",
             "content": "no brand named here"}]})
    fake.routes["GET searx/search"] = search
    fake.llm_reply('{"general": ["innaffiare piante"], "entity": ["Acme GrowLamp opinioni"]}')
    fake.llm_reply("## In breve\nOk [1].")
    asyncio.run(research.run("piante e lampade", "eri-high", entities=["Acme GrowLamp"],
                             limits=lim(rounds=1)))
    hosts = fetched_hosts(fake)
    assert "gen.example" in hosts            # general query: not held to the subject's name
    assert "ent.example" not in hosts        # subject query: a result without it is off-topic
    assert research.names_entity("Acme GrowLamp opinioni", ["Acme GrowLamp"])
    assert not research.names_entity("innaffiare piante", ["Acme GrowLamp"])


def test_direct_403_falls_back_to_firecrawl_inside_research(fake):
    fake.routes["GET searx/search"] = lambda req: httpx.Response(200, json={"results": [
        {"url": "https://blocked.example/art", "title": "Watering", "content": "x"}]})
    fake.routes["GET blocked.example/art"] = lambda r: httpx.Response(403)
    fake.routes["POST firecrawl/v1/scrape"] = lambda r: httpx.Response(
        200, json={"data": {"markdown": PAGE}})
    fake.llm_reply('["innaffiare piante"]')
    fake.llm_reply("## In breve\nAnnaffiare poco [1].")     # rounds=1: no gaps call
    out = {}
    report, _ = asyncio.run(research.run("piante", "eri-high", out, limits=lim(rounds=1)))
    assert "POST firecrawl/v1/scrape" in fake.paths()
    assert len(out["sources"]) == 1 and "1 pagine lette" in report
    assert "Monstera care" in fake.llm_requests[-1]["messages"][-1]["content"]


def test_authority_first_and_per_domain_cap(fake):
    rows = ([{"url": f"https://plants-shop.example/product/x{i}", "title": "Shop"} for i in range(3)]
            + [{"url": f"https://lab.univ-green.example/guide{i}", "title": "Guide"} for i in range(3)])
    fake.routes["GET searx/search"] = lambda req: httpx.Response(200, json={"results": rows})
    for r in rows:
        fake.routes["GET " + r["url"].split("://", 1)[1]] = page
    fake.llm_reply('["piante"]')
    fake.llm_reply(DONE)
    fake.llm_reply("## In breve\nOk [1] [2] [3] [4].")
    report, _ = asyncio.run(research.run("piante", "eri-high",
                                         limits=lim(read_per_query=4, per_domain=2)))
    read = re.findall(r"\]\((https://[^)]+)\) — pagina letta", report)
    assert len(read) == 4
    assert read[0].startswith("https://lab.univ-green.example")    # authority before order
    counts = {}
    for u in read:
        d = research_domains.registrable(u)
        counts[d] = counts.get(d, 0) + 1
    assert sorted(counts.values()) == [2, 2]
    evidence = fake.llm_requests[-1]["messages"][-1]["content"]
    assert '"tier": "accademica"' in evidence and '"tier": "commerciale"' in evidence


def test_search_asks_for_more_results(fake):
    fake.routes["GET searx/search"] = lambda req: httpx.Response(200, json={"results": [
        {"url": f"https://p{i}.example/a", "title": f"P{i}"} for i in range(25)]})
    rows, backend = asyncio.run(research._search("piante", {}, 20))
    assert backend == "searxng" and len(rows) == 20


def test_multi_round_gap_queries_and_round_progress(fake):
    per_query_pages(fake, n=2)
    fake.llm_reply('["piante appartamento"]')
    fake.llm_reply('{"answered": false, "gaps": ["inverno"], '
                   '"queries": ["piante appartamento inverno"]}')
    fake.llm_reply(DONE)
    fake.llm_reply("## In breve\nOk [1] [3].")
    events = []

    async def sink(e):
        events.append(e)
    report, _ = asyncio.run(research.run("piante", "eri-high", progress=sink, limits=lim()))
    assert [(e["round"], e["rounds"]) for e in events if e.get("phase") == "round"] == [(1, 3), (2, 3)]
    assert searched(fake) == ["piante appartamento", "piante appartamento inverno"]
    assert "2 giri" in report and "4 pagine lette" in report
    gaps_prompt = fake.llm_requests[1]["messages"][-1]["content"]
    assert "Queries already run" in gaps_prompt and "piante appartamento" in gaps_prompt
    assert "inverno" in fake.llm_requests[-1]["messages"][-1]["content"]   # gaps reach the report


def test_weak_evidence_report_lists_gaps_not_a_verdict(fake):
    fake.routes["GET searx/search"] = lambda req: httpx.Response(200, json={"results": [
        {"url": "https://p1.example/a", "title": "Watering"}]})
    fake.routes["GET p1.example/a"] = page
    fake.llm_reply('["piante"]')
    fake.llm_reply("Le prove non rispondono pienamente alla domanda. Annaffiare poco [1].")
    out = {}
    report, _ = asyncio.run(research.run("piante", "eri-high", out, limits=lim(rounds=1)))
    assert "non rispondono" not in report and "Annaffiare poco [1]" in report
    assert "## Cosa manca" in report and "Posso riprovare" in report
    assert "Cosa manca" in fake.llm_requests[-1]["messages"][-1]["content"]   # weak instruction
    assert not out.get("empty")


def test_cheap_model_takes_notes_of_long_pages(fake, monkeypatch):
    monkeypatch.setenv("RESEARCH_EXTRACT_MODEL", "cheap-model")
    fake.routes["GET searx/search"] = lambda req: httpx.Response(200, json={"results": [
        {"url": "https://long.example/art", "title": "Long"}]})
    fake.routes["GET long.example/art"] = page
    fake.llm_reply('["piante"]')
    fake.llm_reply("- Annaffiare quando il terriccio è asciutto.")
    fake.llm_reply("## In breve\nOk [1].")
    asyncio.run(research.run("piante", "eri-high", limits=dataclasses.replace(
        research_limits.PRESETS["deep"], extract=True, extract_min_chars=500, rounds=1)))
    assert fake.llm_requests[1]["model"] == "cheap-model"
    assert fake.llm_requests[0]["model"] == fake.llm_requests[-1]["model"] == "eri-high"
    evidence = fake.llm_requests[-1]["messages"][-1]["content"]
    assert "terriccio è asciutto" in evidence and "Monstera care" not in evidence


def test_limits_from_env_drive_the_research(fake, monkeypatch):
    monkeypatch.setenv("RESEARCH_PRESET", "standard")
    monkeypatch.setenv("RESEARCH_MAX_SOURCES", "1")
    per_query_pages(fake, n=3)
    fake.llm_reply('["piante"]')
    fake.llm_reply("## In breve\nOk [1].")
    report, _ = asyncio.run(research.run("piante", "eri-high"))
    assert "1 fonti, 1 pagine lette" in report


def test_end_to_end_neutral_topic_reads_at_least_12_pages(fake):
    per_query_pages(fake, n=4)
    fake.llm_reply(json.dumps({
        "general": ["cura piante da appartamento", "piante da interno manutenzione"],
        "general_en": ["houseplant care guide", "indoor plants maintenance"],
        "sub": [{"question": "acqua", "queries": ["quanto annaffiare piante appartamento"]},
                {"question": "luce", "queries": ["luce piante da interno"]}],
        "entity": ["monstera cura", "pothos cura"]}))
    # 8 queries x 4 pages reach max_sources (30): no gaps round is asked for
    fake.llm_reply("## In breve\nAnnaffiare poco [1], luce indiretta [2] [3].")
    out = {}
    report, _ = asyncio.run(research.run("cura delle piante da appartamento", "eri-high",
                                         out, limits=lim(rounds=2)))
    assert len(searched(fake)) == 8
    assert report.count("— pagina letta") >= 12
    assert len(out["sources"]) >= 3
    assert report.count("— pagina letta") == 30 and len(fake.llm_requests) == 2
