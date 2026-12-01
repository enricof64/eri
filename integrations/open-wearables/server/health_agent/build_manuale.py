# SPDX-License-Identifier: AGPL-3.0-only
"""Costruisce/aggiorna il DB del manuale di salute (idempotente).

    python -m health_agent.build_manuale              # tutto ciò che è configurato
    python -m health_agent.build_manuale --solo-seme  # solo il seme curato (offline)

Nel container: `docker exec health-agent python -m health_agent.build_manuale`.

Fonti, ciascuna sostituita in blocco a ogni esecuzione (rieseguire non
duplica), con attribuzione per passaggio:
- seme curato del pacchetto (MIT, testi nostri) — sempre;
- MedlinePlus Health Topics (NLM): file XML pubblico
  (https://medlineplus.gov/xml.html), riassunti in inglese, pubblico dominio
  (opera del governo USA; MedlinePlus chiede di citarlo come fonte). Solo
  `full-summary` dei temi in inglese: niente enciclopedia A.D.A.M. (protetta),
  che nel file non c'è;
- NHS website content API (Open Government Licence v3.0), SOLO se c'è la
  chiave gratuita `NHS_API_KEY` (developer.api.service.nhs.uk); pagine
  «conditions» scelte a mano;
- embeddings dei passaggi se HEALTH_EMBED_URL/HEALTH_EMBED_MODEL sono
  impostati (usare un modello LOCALE: le domande dell'utente passano di lì).

NIH ODS (schede integratori, pubblico dominio) è dietro una verifica
Cloudflare (verificato il 2026-10-13: 403 sia l'API sia le pagine): i
contenuti ODS entrano come riassunti nostri nel seme, con il link alla scheda.
"""
from __future__ import annotations

import argparse
import asyncio
import html
import io
import logging
import os
import re
import sys
import xml.etree.ElementTree as ET
from typing import Any, Dict, List, Optional, Tuple

import httpx

from . import sapere

log = logging.getLogger("health-agent.build")

UA = "ERI-Health/1.0 (self-hosted personal assistant; knowledge base build)"
MEDLINEPLUS_INDEX = "https://medlineplus.gov/xml.html"
LICENSE_MEDLINEPLUS = "pubblico dominio (NLM, MedlinePlus)"
NHS_API = "https://api.service.nhs.uk/nhs-website-content/conditions/"
LICENSE_NHS = "Open Government Licence v3.0 (contiene informazioni del settore pubblico, NHS website)"
NHS_CONDITIONS = ["flu", "common-cold", "sore-throat", "tonsillitis", "coronavirus-covid-19", "cough",
                  "fever-in-adults", "headaches", "migraine", "tension-type-headaches", "diarrhoea-and-vomiting",
                  "food-poisoning", "urinary-tract-infections", "cystitis", "back-pain", "sciatica", "insomnia",
                  "iron-deficiency-anaemia", "vitamin-b12-or-folate-deficiency-anaemia", "high-cholesterol",
                  "high-blood-pressure-hypertension", "type-2-diabetes", "underactive-thyroid-hypothyroidism",
                  "overactive-thyroid-hyperthyroidism", "heart-attack", "stroke", "sepsis", "meningitis",
                  "anaphylaxis", "chest-pain", "shortness-of-breath", "dehydration", "heatstroke", "gout",
                  "kidney-stones", "acid-reflux", "irritable-bowel-syndrome-ibs", "anxiety", "depression",
                  "chickenpox", "shingles", "hay-fever", "asthma", "sinusitis-sinus-infection", "conjunctivitis"]


def strip_html(s: str) -> str:
    s = re.sub(r"(?i)<\s*(br|/p|/li|/h\d)\s*/?>", "\n", s or "")
    s = re.sub(r"(?i)<li[^>]*>", "- ", s)
    s = re.sub(r"<[^>]+>", "", s)
    s = html.unescape(s)
    s = re.sub(r"[ \t]+", " ", s)
    return re.sub(r"\n\s*\n+", "\n\n", s).strip()


def split_text(text: str, max_chars: int = 1400) -> List[str]:
    out, buf = [], ""
    for para in re.split(r"\n\s*\n", text):
        if buf and len(buf) + len(para) > max_chars:
            out.append(buf.strip())
            buf = ""
        buf += para + "\n\n"
    if buf.strip():
        out.append(buf.strip()[: max_chars * 2])
    return out


# ── MedlinePlus ─────────────────────────────────────────────────────────────

def medlineplus_latest_url(index_html: str) -> Optional[str]:
    files = sorted(set(re.findall(r"xml/mplus_topics_(\d{4}-\d{2}-\d{2})\.xml", index_html)))
    return f"https://medlineplus.gov/xml/mplus_topics_{files[-1]}.xml" if files else None


def medlineplus_chunks(xml_bytes: bytes) -> List[Dict[str, str]]:
    chunks: List[Dict[str, str]] = []
    for _, el in ET.iterparse(io.BytesIO(xml_bytes), events=("end",)):
        if el.tag != "health-topic":
            continue
        if (el.get("language") or "English") != "English":
            el.clear()
            continue
        title, url = el.get("title") or "", el.get("url") or ""
        summ = el.findtext("full-summary") or ""
        also = ", ".join(a.text or "" for a in el.findall("also-called") if a.text)
        text = strip_html(summ)
        if len(text) >= 120:
            for i, part in enumerate(split_text(text)):
                chunks.append({"kind": "medlineplus", "doc": title, "title": title,
                               "section": "Summary" if i == 0 else f"Summary ({i + 1})",
                               "text": part, "tags": also, "source": f"MedlinePlus — «{title}»",
                               "license": LICENSE_MEDLINEPLUS, "url": url, "lang": "en"})
        el.clear()
    return chunks


# ── NHS (optional) ──────────────────────────────────────────────────────────

def _walk_parts(node: Any, out: List[Tuple[str, str]], head: str = "") -> None:
    if isinstance(node, dict):
        h = str(node.get("headline") or node.get("name") or head)
        if isinstance(node.get("text"), str) and node["text"].strip():
            out.append((h, strip_html(node["text"])))
        for k in ("mainEntityOfPage", "hasPart"):
            if k in node:
                _walk_parts(node[k], out, h)
    elif isinstance(node, list):
        for x in node:
            _walk_parts(x, out, head)


def nhs_chunks(slug: str, doc: Dict[str, Any]) -> List[Dict[str, str]]:
    title = str(doc.get("name") or doc.get("headline") or slug)
    url = str(doc.get("url") or f"https://www.nhs.uk/conditions/{slug}/")
    parts: List[Tuple[str, str]] = []
    _walk_parts(doc, parts)
    merged: Dict[str, List[str]] = {}
    for h, t in parts:
        if t:
            merged.setdefault(h or title, []).append(t)
    out = []
    for h, ts in merged.items():
        for part in split_text("\n\n".join(ts)):
            if len(part) >= 80:
                out.append({"kind": "nhs", "doc": slug, "title": title, "section": h, "text": part, "tags": "",
                            "source": f"NHS website — «{title}»", "license": LICENSE_NHS, "url": url,
                            "lang": "en"})
    return out


# ── embeddings ──────────────────────────────────────────────────────────────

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


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--solo-seme", action="store_true", help="solo il seme curato, senza rete")
    ap.add_argument("--no-medlineplus", action="store_true")
    ap.add_argument("--no-nhs", action="store_true")
    ap.add_argument("--no-embed", action="store_true")
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    m = sapere.get()
    print(f"DB: {m.path}")
    m.ensure_seed()
    print(f"seme: {m.count('seme')} passaggi")
    if not a.solo_seme:
        with httpx.Client(timeout=120, headers={"User-Agent": UA}, follow_redirects=True) as c:
            if not a.no_medlineplus:
                try:
                    url = medlineplus_latest_url(c.get(MEDLINEPLUS_INDEX).text)
                    if url:
                        r = c.get(url)
                        r.raise_for_status()
                        print(f"medlineplus: {m.replace_kind('medlineplus', medlineplus_chunks(r.content))} "
                              f"passaggi ({url.rsplit('/', 1)[-1]})")
                    else:
                        print("medlineplus: file XML non trovato nell'indice, saltato")
                except (httpx.HTTPError, ET.ParseError) as e:
                    print(f"medlineplus: saltato ({type(e).__name__}), restano i dati precedenti")
            key = os.environ.get("NHS_API_KEY", "").strip()
            if not a.no_nhs and key:
                chunks: List[Dict[str, str]] = []
                for slug in NHS_CONDITIONS:
                    try:
                        r = c.get(NHS_API + slug, headers={"apikey": key})
                        if r.status_code == 200:
                            chunks.extend(nhs_chunks(slug, r.json()))
                    except (httpx.HTTPError, ValueError):
                        continue
                if chunks:
                    print(f"nhs: {m.replace_kind('nhs', chunks)} passaggi")
                else:
                    print("nhs: nessuna pagina (chiave non valida?), restano i dati precedenti")
            elif not a.no_nhs:
                print("nhs: saltato (manca NHS_API_KEY)")
        if not a.no_embed and sapere.embed_config():
            print(f"embeddings: {asyncio.run(build_embeddings(m))} nuovi")
    print("totale: " + ", ".join(f"{k} {v}" for k, v in sorted(m.kinds().items())))
    return 0


if __name__ == "__main__":
    sys.exit(main())
