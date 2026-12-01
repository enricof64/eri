# SPDX-License-Identifier: AGPL-3.0-only
"""Il manuale di cucina (`cerca_manuale`): seme, ricerca in italiano, embeddings
opzionali, build. Niente rete: gli HTTP esterni sono MockTransport."""
import asyncio
import json

import httpx
import pytest

from chef_agent import build_manuale, sapere


@pytest.fixture(autouse=True)
def datadir(tmp_path, monkeypatch):
    monkeypatch.setenv("CHEF_DATA_DIR", str(tmp_path / "data"))
    for k in ("CHEF_EMBED_URL", "CHEF_EMBED_MODEL", "CHEF_EMBED_KEY"):
        monkeypatch.delenv(k, raising=False)
    sapere.reset()
    yield tmp_path / "data"
    sapere.reset()
    sapere.TRANSPORT = None


def top_sections(q, n=3):
    m = sapere.get()
    return [r["section"] for r in asyncio.run(sapere.search(m, q, n))]


# ── seme ─────────────────────────────────────────────────────────────────────

def test_seed_chunks_carry_attribution():
    chunks = sapere.seed_chunks()
    assert len(chunks) >= 50
    for c in chunks:
        assert c["text"] and c["title"] and c["section"], c
        assert c["source"] and c["license"], c["section"]
        assert c["url"].startswith("https://"), c["section"]
        assert not c["text"].startswith(("Fonte:", "Tag:", "URL:")), c["section"]
    fsis = next(c for c in chunks if c["section"].startswith("Temperature minime di sicurezza"))
    assert "USDA FSIS" in fsis["source"] and "fsis.usda.gov" in fsis["url"]
    assert "temperatura al cuore" in fsis["tags"]


def test_seed_is_ingested_once_and_reingested_when_changed(datadir):
    m = sapere.get()
    n = len(sapere.seed_chunks())
    assert m.count("seme") == n
    assert (datadir / "manuale.sqlite").exists()
    assert m.ensure_seed() is False                      # già aggiornato
    m.set_meta("seed_hash", "vecchio")                  # come dopo un deploy con seme nuovo
    assert m.ensure_seed() is True
    assert m.count("seme") == n                          # sostituito, non duplicato
    sapere.reset()
    assert sapere.get().count("seme") == n               # il DB su disco sopravvive al riavvio


def test_replace_kind_keeps_other_sources():
    m = sapere.get()
    m.replace_kind("wikibooks", [{"text": "Braising is cooking slowly in liquid.", "title": "Braising",
                                  "source": "Wikibooks", "license": "CC BY-SA 4.0", "url": "https://x"}])
    m.replace_kind("wikibooks", [{"text": "Braising again.", "title": "Braising"}])
    assert m.kinds()["wikibooks"] == 1
    m.ensure_seed()
    assert m.kinds()["wikibooks"] == 1 and m.kinds()["seme"] > 0


# ── ricerca in italiano ──────────────────────────────────────────────────────

@pytest.mark.parametrize("q, expected", [
    ("cottura inversa della bistecca", "Cottura inversa"),
    ("reverse sear", "Cottura inversa"),
    ("temperatura al cuore del pollo", "Pollame"),
    ("uovo a 63 gradi", "Tabella sottovuoto: pesce, uova"),
    ("maionese impazzita", "Maionese"),
    ("pesce crudo anisakis", "Anisakis"),
    ("come scongelare la carne", "Scongelamento"),
    ("temperatura dell'olio per friggere", "Frittura"),
    ("temperaggio del cioccolato", "Cioccolato"),
    ("far riposare la carne dopo la cottura", "Inerzia termica"),
    ("quanto sale nell'acqua della pasta", "Pasta secca"),
    ("aglio sott'olio botulino", "Botulino"),
    ("beef doneness", "Manzo: punti di cottura"),
    ("salamoia per il pollo", "Salamoia liquida"),
])
def test_italian_queries_find_the_right_passage(q, expected):
    got = top_sections(q, 2)
    assert any(s.startswith(expected) for s in got), (q, got)


def test_stems_and_synonyms():
    assert sapere.stem("cotture") == sapere.stem("cottura")
    assert sapere.stem("uova") == sapere.stem("uovo")
    assert sapere.stem("63") == "63"
    alts = [a for c in sapere.concepts("cottura inversa") for a in c]
    assert ("revers", "sear") in alts
    # «salmon*» non deve coprire «salmonella»
    assert sapere.coverage(sapere.concepts("salmone"), ["salmonell"]) == 0
    assert sapere.coverage(sapere.concepts("salmone"), ["salmon"]) == 1


def test_search_without_fts5_still_works():
    m = sapere.get()
    m.fts5 = False
    assert top_sections("cottura inversa bistecca", 1)[0].startswith("Cottura inversa")


def test_nothing_found_is_said():
    assert top_sections("xqzw kkvv", 3) == []
    assert "non ho trovato" in sapere.format_hits("xqzw", [])


# ── embeddings opzionali ─────────────────────────────────────────────────────

def _vec(i, dim=8):
    return [1.0 if j == i % dim else 0.0 for j in range(dim)]


def test_hybrid_search_adds_semantic_hits(monkeypatch):
    monkeypatch.setenv("CHEF_EMBED_URL", "http://litellm.test/v1")
    monkeypatch.setenv("CHEF_EMBED_MODEL", "eri-embed")
    m = sapere.get()
    target = next(r["id"] for r in m.db.execute("SELECT id FROM chunks WHERE section LIKE 'Cioccolato%'"))
    ids = [r[0] for r in m.db.execute("SELECT id FROM chunks")]
    m.put_embeddings("eri-embed", [(i, _vec(0) if i == target else _vec(1 + i % 7)) for i in ids])
    seen = []

    def handler(req):
        seen.append(req)
        body = json.loads(req.content)
        return httpx.Response(200, json={"data": [{"index": 0, "embedding": _vec(0)} for _ in body["input"]]})
    sapere.TRANSPORT = httpx.MockTransport(handler)
    # nessuna parola in comune: solo il vettore lo trova
    rows = asyncio.run(sapere.search(m, "lucido e croccante quando si spezza", 3))
    assert rows and rows[0]["id"] == target
    assert str(seen[0].url) == "http://litellm.test/v1/embeddings"
    assert json.loads(seen[0].content)["model"] == "eri-embed"


def test_embedding_failure_falls_back_to_text(monkeypatch):
    monkeypatch.setenv("CHEF_EMBED_URL", "http://litellm.test/v1")
    monkeypatch.setenv("CHEF_EMBED_MODEL", "eri-embed")
    m = sapere.get()
    m.put_embeddings("eri-embed", [(r[0], _vec(3)) for r in m.db.execute("SELECT id FROM chunks")])
    sapere.TRANSPORT = httpx.MockTransport(lambda req: httpx.Response(500))
    assert top_sections("cottura inversa", 1)[0].startswith("Cottura inversa")


# ── endpoint ─────────────────────────────────────────────────────────────────

def test_cerca_manuale_endpoint_cites_sources(client):
    r = client.get("/manuale/cerca", params={"q": "temperatura al cuore del maiale", "limite": 3})
    assert r.status_code == 200, r.text
    t = r.text
    assert t.startswith("Manuale di cucina") and "[1]" in t
    assert "Fonte:" in t and "licenza:" in t and "https://" in t
    assert len(t) <= sapere.MAX_CHARS


def test_cerca_manuale_needs_key_and_person(client, monkeypatch):
    assert client.get("/manuale/cerca", params={"q": "brasato"},
                      headers={"X-Brain-User": ""}).status_code == 401
    monkeypatch.setenv("CHEF_API_KEY", "s3cret")
    assert client.get("/manuale/cerca", params={"q": "brasato"}).status_code == 401
    assert client.get("/manuale/cerca", params={"q": "brasato"},
                      headers={"Authorization": "Bearer s3cret"}).status_code == 200


def test_openapi_has_the_new_tools(client):
    doc = client.get("/openapi.json").json()
    ops = {op["operationId"]: (p, m) for p, item in doc["paths"].items() for m, op in item.items()}
    assert ops["cerca_manuale"] == ("/manuale/cerca", "get")
    assert ops["info_alimento"] == ("/alimenti/info", "get")
    assert ops["abbinamenti"] == ("/alimenti/abbinamenti", "get")


# ── build ────────────────────────────────────────────────────────────────────

def test_split_sections_skips_references_and_short():
    text = ("Intro paragraph that is long enough to keep because it explains braising in detail. " * 2
            + "\n\n== Method ==\n" + "Brown the meat, add liquid, cover and simmer slowly. " * 3
            + "\n\n== See also ==\nOther pages and links that should never be indexed at all here.\n"
            + "== Tiny ==\nshort\n")
    secs = build_manuale.split_sections(text)
    assert [s for s, _ in secs] == ["Introduzione", "Method"]


def test_wiki_chunks_have_page_attribution():
    def handler(req):
        assert req.url.host == "en.wikibooks.org"
        title = req.url.params["titles"]
        return httpx.Response(200, json={"query": {"pages": [
            {"title": title, "extract": "== Technique ==\n" + "Sear then braise gently in stock. " * 5}]}})
    with httpx.Client(transport=httpx.MockTransport(handler)) as c:
        ch = build_manuale.wiki_chunks("en.wikibooks.org", "Cookbook:", ["Braising"], "wikibooks",
                                       "Wikibooks Cookbook", "en", c)
    assert len(ch) == 1
    assert ch[0]["url"] == "https://en.wikibooks.org/wiki/Cookbook:Braising"
    assert "CC BY-SA" in ch[0]["license"] and ch[0]["title"] == "Braising"
    m = sapere.get()
    m.replace_kind("wikibooks", ch)
    assert any(s == "Technique" for s in top_sections("braise braising", 5))


def test_build_main_offline_is_idempotent(capsys):
    assert build_manuale.main(["--solo-seme"]) == 0
    assert build_manuale.main(["--solo-seme"]) == 0
    assert sapere.get().kinds() == {"seme": len(sapere.seed_chunks())}
