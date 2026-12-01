# SPDX-License-Identifier: AGPL-3.0-only
"""Costruisce/aggiorna il DB del manuale di cucina (idempotente).

    python -m chef_agent.build_manuale              # tutto ciò che è configurato
    python -m chef_agent.build_manuale --solo-seme  # solo il seme curato (offline)

Nel container: `docker exec chef-agent python -m chef_agent.build_manuale`
(scripts/build_manuale.py fa lo stesso da una copia del repository).

Fonti, ciascuna sostituita in blocco a ogni esecuzione (rieseguire non
duplica nulla), con attribuzione per passaggio:
- seme curato del pacchetto (MIT) — sempre;
- Wikibooks Cookbook (inglese) e Wikipedia in italiano: CC BY-SA 4.0,
  attribuzione = titolo + URL della pagina (gli autori sono nella cronologia);
- FlavorGraph (Park et al. 2021, Apache-2.0): coppie di ingredienti per
  `abbinamenti` (tabella fg_pairs);
- embeddings dei passaggi se CHEF_EMBED_URL/CHEF_EMBED_MODEL sono impostati;
- cache dei valori USDA per gli alimenti della tabella, se c'è FDC_API_KEY
  (con DEMO_KEY il limite orario non basterebbe).
"""
from __future__ import annotations

import argparse
import asyncio
import csv
import io
import logging
import re
import sys
from collections import defaultdict
from typing import Dict, Iterable, List, Optional, Set, Tuple
from urllib.parse import quote

import httpx

from . import alimenti, sapere

log = logging.getLogger("chef-agent.build")

UA = alimenti.UA
LICENSE_WIKI = "CC BY-SA 4.0 (autori: cronologia della pagina)"

# Pagine scelte a mano: tecnica, non ricette singole. Verificate il 2026-10-12.
WIKIBOOKS = ["Braising", "Roasting", "Frying", "Deep Fat Frying", "Sautéing", "Poaching", "Blanching",
             "Grilling", "Steaming", "Boiling", "Simmering", "Stewing", "Broiling", "Smoking", "Roux",
             "Béchamel Sauce", "Hollandaise Sauce", "Mayonnaise", "Brining", "Marinating", "Caramelization",
             "Deglazing", "Sous-vide", "Thermometer", "Broth and Stock", "Risotto", "Pasta", "Salt",
             "Sauces", "Cooking Techniques"]
WIKIPEDIA_IT = ["Reazione di Maillard", "Cottura sottovuoto", "Brasatura", "Frittura", "Soffritto", "Risotto",
                "Emulsione", "Maionese", "Salsa olandese", "Besciamella", "Caramellizzazione", "Salamoia",
                "Anisakis", "Ebollizione", "Cottura a vapore", "Arrosto", "Marinatura", "Ragù bolognese",
                "Pasta", "Pizza napoletana", "Pasta alla carbonara", "Lievito naturale", "Roux", "Stufato",
                "Affumicatura", "Salsa (gastronomia)", "Pastorizzazione", "Tossina botulinica", "Umami",
                "Cottura"]

FG_BASE = "https://raw.githubusercontent.com/lamypark/FlavorGraph/master/input/"
SKIP_SECTIONS = {"see also", "references", "external links", "note", "voci correlate", "bibliografia",
                 "altri progetti", "collegamenti esterni", "notes", "further reading", "sources"}


# ── MediaWiki ────────────────────────────────────────────────────────────────

def wiki_extracts(host: str, titles: List[str], client: httpx.Client) -> Dict[str, str]:
    """Testo semplice (TextExtracts) delle pagine: titolo finale → testo."""
    out: Dict[str, str] = {}
    for t in titles:                    # TextExtracts dà il testo intero di una pagina per richiesta
        r = client.get(f"https://{host}/w/api.php", params={
            "action": "query", "format": "json", "formatversion": 2, "redirects": 1, "prop": "extracts",
            "explaintext": 1, "exsectionformat": "wiki", "titles": t})
        r.raise_for_status()
        for p in r.json().get("query", {}).get("pages", []):
            if not p.get("missing") and p.get("extract"):
                out[p["title"]] = p["extract"]
    return out


def split_sections(text: str, max_chars: int = 1400) -> List[Tuple[str, str]]:
    """(sezione, testo) dai titoli `== X ==`; sezioni lunghe divise per paragrafi."""
    parts: List[Tuple[str, List[str]]] = [("Introduzione", [])]
    for line in text.splitlines():
        m = re.match(r"^(=+)\s*(.*?)\s*\1\s*$", line)
        if m:
            parts.append((m.group(2), []))
        else:
            parts[-1][1].append(line)
    out: List[Tuple[str, str]] = []
    for sec, lines in parts:
        if sec.strip().lower() in SKIP_SECTIONS:
            continue
        body = "\n".join(lines).strip()
        if len(body) < 80:
            continue
        buf = ""
        for para in re.split(r"\n\s*\n", body):
            if buf and len(buf) + len(para) > max_chars:
                out.append((sec, buf.strip()))
                buf = ""
            buf += para + "\n\n"
        if buf.strip():
            out.append((sec, buf.strip()[: max_chars * 2]))
    return out


def wiki_chunks(host: str, prefix: str, pages: Iterable[str], kind: str, sitename: str, lang: str,
                client: httpx.Client) -> List[Dict[str, str]]:
    titles = [prefix + p for p in pages]
    texts = wiki_extracts(host, titles, client)
    chunks = []
    for title, text in texts.items():
        url = f"https://{host}/wiki/{quote(title.replace(' ', '_'), safe=':/(),')}"
        for sec, body in split_sections(text):
            chunks.append({"kind": kind, "doc": title, "title": title.removeprefix(prefix), "section": sec,
                           "text": body, "tags": "", "source": f"{sitename} — «{title}»",
                           "license": LICENSE_WIKI, "url": url, "lang": lang})
    return chunks


# ── FlavorGraph ──────────────────────────────────────────────────────────────

def flavorgraph_pairs(nodes_csv: str, edges_csv: str, top: int = 25) -> List[Tuple[str, str, float, int]]:
    """(ingrediente, partner, punteggio, composti in comune): per ogni
    ingrediente i `top` partner per co-occorrenza nelle ricette (NPMI)."""
    names: Dict[str, str] = {}
    kinds: Dict[str, str] = {}
    for row in csv.DictReader(io.StringIO(nodes_csv)):
        names[row["node_id"]] = row["name"]
        kinds[row["node_id"]] = row["node_type"]
    adj: Dict[str, List[Tuple[float, str]]] = defaultdict(list)
    comps: Dict[str, Set[str]] = defaultdict(set)
    for row in csv.DictReader(io.StringIO(edges_csv)):
        a, b, t = row["id_1"], row["id_2"], row["edge_type"]
        try:
            s = float(row["score"])
        except (TypeError, ValueError):
            continue
        if t == "ingr-ingr":
            adj[a].append((s, b))
            adj[b].append((s, a))
        elif t in ("ingr-fcomp", "ingr-dcomp"):
            ing, comp = (a, b) if kinds.get(a) == "ingredient" else (b, a)
            comps[ing].add(comp)
    out = []
    for a, lst in adj.items():
        if a not in names:
            continue
        lst.sort(reverse=True)
        for s, b in lst[:top]:
            if b in names:
                out.append((names[a], names[b], s, len(comps.get(a, set()) & comps.get(b, set()))))
    return out


def store_flavorgraph(m: sapere.Manuale, pairs: List[Tuple[str, str, float, int]]) -> None:
    with m.lock:
        m.db.executescript("""
            CREATE TABLE IF NOT EXISTS fg_pairs (ing TEXT, partner TEXT, score REAL, shared INTEGER);
            CREATE INDEX IF NOT EXISTS fg_pairs_ing ON fg_pairs(ing);
            DELETE FROM fg_pairs;
        """)
        m.db.executemany("INSERT INTO fg_pairs VALUES (?,?,?,?)", pairs)
        m.db.commit()


# ── embeddings e cache USDA ──────────────────────────────────────────────────

async def build_embeddings(m: sapere.Manuale, batch: int = 32) -> int:
    cfg = sapere.embed_config()
    if not cfg:
        return 0
    todo = m.missing_embeddings(cfg[1])
    done = 0
    for i in range(0, len(todo), batch):
        part = todo[i:i + batch]
        texts = [f"{r['title']} — {r['section']}\n{r['text']}"[:4000] for r in part]
        vecs = await sapere.embed(texts, timeout=120.0)
        if not vecs:
            log.warning("embeddings interrotti dopo %d passaggi", done)
            break
        m.put_embeddings(cfg[1], [(r["id"], v) for r, v in zip(part, vecs)])
        done += len(part)
    return done


async def warm_fdc() -> int:
    n = 0
    for e in alimenti.foods().values():
        if e.get("en") and await alimenti.fdc_lookup(e["en"]):
            n += 1
    return n


# ── main ─────────────────────────────────────────────────────────────────────

def main(argv: Optional[List[str]] = None) -> int:
    import os
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--solo-seme", action="store_true", help="solo il seme curato, senza rete")
    ap.add_argument("--no-wiki", action="store_true")
    ap.add_argument("--no-flavorgraph", action="store_true")
    ap.add_argument("--no-embed", action="store_true")
    ap.add_argument("--fdc", action="store_true", help="riempie la cache USDA anche con DEMO_KEY")
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)       # niente riga per ogni pagina
    m = sapere.get()
    print(f"DB: {m.path}")
    m.ensure_seed()
    print(f"seme: {m.count('seme')} passaggi")
    if not a.solo_seme:
        with httpx.Client(timeout=30, headers={"User-Agent": UA}, follow_redirects=True) as c:
            if not a.no_wiki:
                for kind, host, prefix, pages, site, lang in (
                        ("wikibooks", "en.wikibooks.org", "Cookbook:", WIKIBOOKS, "Wikibooks Cookbook", "en"),
                        ("wikipedia_it", "it.wikipedia.org", "", WIKIPEDIA_IT, "Wikipedia", "it")):
                    try:
                        ch = wiki_chunks(host, prefix, pages, kind, site, lang, c)
                        print(f"{kind}: {m.replace_kind(kind, ch)} passaggi")
                    except httpx.HTTPError as e:
                        print(f"{kind}: saltato ({type(e).__name__}), restano i dati precedenti")
            if not a.no_flavorgraph:
                try:
                    nodes = c.get(FG_BASE + "nodes_191120.csv")
                    edges = c.get(FG_BASE + "edges_191120.csv")
                    nodes.raise_for_status()
                    edges.raise_for_status()
                    pairs = flavorgraph_pairs(nodes.text, edges.text)
                    store_flavorgraph(m, pairs)
                    print(f"flavorgraph: {len(pairs)} coppie")
                except httpx.HTTPError as e:
                    print(f"flavorgraph: saltato ({type(e).__name__})")
        if not a.no_embed and sapere.embed_config():
            print(f"embeddings: {asyncio.run(build_embeddings(m))} nuovi")
        if a.fdc or os.environ.get("FDC_API_KEY"):
            print(f"USDA: {asyncio.run(warm_fdc())} alimenti in cache")
    print("totale: " + ", ".join(f"{k} {v}" for k, v in sorted(m.kinds().items())))
    return 0


if __name__ == "__main__":
    sys.exit(main())
