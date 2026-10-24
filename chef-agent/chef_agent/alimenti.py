"""Schede degli alimenti e abbinamenti: `info_alimento`, `abbinamenti`.

- Stagionalità in Italia, allergeni UE, conservazione e usi: tabella curata
  nel pacchetto (data/alimenti.json), funziona senza rete.
- Valori nutrizionali per 100 g: USDA FoodData Central (pubblico dominio),
  chiave FDC_API_KEY (DEMO_KEY se manca), risposte in cache su disco.
- Prodotti confezionati e codici a barre: Open Food Facts (ODbL, da citare).
- Abbinamenti: tabella curata (data/abbinamenti.json) più, se costruito con
  build_manuale, il grafo FlavorGraph (Apache-2.0) nel DB del manuale.
Ogni risposta dice da dove vengono i dati.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import sqlite3
import time
from datetime import datetime
from functools import lru_cache
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

import httpx
from fastapi import APIRouter, Query
from fastapi.responses import PlainTextResponse

from . import sapere
from .sapere import fold, stems, testo

log = logging.getLogger("chef-agent.alimenti")

MESI = ["gennaio", "febbraio", "marzo", "aprile", "maggio", "giugno", "luglio", "agosto", "settembre",
        "ottobre", "novembre", "dicembre"]
CATEGORIE = {"verdura": "verdura", "frutta": "frutta", "agrumi": "agrumi", "pesce": "pesce",
             "molluschi": "molluschi", "crostacei": "crostacei", "carne": "carne", "pollame": "pollame",
             "salumi": "salumi", "latticini": "latticini", "formaggi": "formaggi", "uova": "uova",
             "cereali": "cereali e farine", "legumi": "legumi", "frutta_secca": "frutta secca",
             "erbe": "erbe aromatiche", "spezie": "spezie", "condimenti": "condimenti", "funghi": "funghi",
             "dolci": "dolci"}
FDC_URL = "https://api.nal.usda.gov/fdc/v1/foods/search"
OFF_URL = "https://world.openfoodfacts.org"
UA = "ERI-Chef/1.0 (+https://github.com/enricof64/eri)"
DAY = 86400.0

TRANSPORT: Optional[httpx.AsyncBaseTransport] = None   # i test mettono qui un MockTransport


def _month() -> int:
    try:
        tz = ZoneInfo(os.environ.get("TZ") or "Europe/Rome")
    except Exception:  # noqa: BLE001
        tz = ZoneInfo("Europe/Rome")
    return datetime.now(tz).month


# ── tabelle curate ───────────────────────────────────────────────────────────

@lru_cache(maxsize=1)
def _load(name: str) -> Dict[str, Any]:
    with open(sapere.PKG_DATA / name, encoding="utf-8") as fh:
        return json.load(fh)


def foods() -> Dict[str, Dict[str, Any]]:
    return _load("alimenti.json")["alimenti"]


def foods_meta() -> Dict[str, Any]:
    return _load("alimenti.json")["_meta"]


def pairings() -> Dict[str, Any]:
    return _load("abbinamenti.json")


def _key(s: str) -> Tuple[str, ...]:
    return tuple(stems(s))


@lru_cache(maxsize=1)
def _food_index() -> List[Tuple[Tuple[str, ...], str]]:
    """(radici del nome o sinonimo, chiave) dalla frase più lunga."""
    out = []
    for k, e in foods().items():
        for name in [k] + list(e.get("sin") or []):
            st = _key(name)
            if st:
                out.append((st, k))
    out.sort(key=lambda x: -len(x[0]))
    return out


def resolve(nome: str) -> Optional[str]:
    """Il nome (anche plurale, sinonimo o dentro una frase: «costata di
    manzo») → chiave della tabella, o None."""
    f = re.sub(r"\s+", " ", fold(nome)).strip()
    if f in foods():
        return f
    for k, e in foods().items():                    # sinonimo scritto per intero (burrata ≠ burro)
        if f in (fold(x) for x in e.get("sin") or []):
            return k
    q = _key(nome)
    if not q:
        return None
    for st, k in _food_index():
        if st == q:
            return k
    for st, k in _food_index():                     # frase contenuta nella domanda
        n = len(st)
        if any(q[i:i + n] == st for i in range(len(q) - n + 1)):
            return k
    return None


def _names(k: str) -> List[str]:
    e = foods().get(k) or {}
    return [k] + list(e.get("sin") or [])


def months_text(ms: List[int]) -> str:
    s = sorted(set(m for m in ms if 1 <= m <= 12))
    if not s:
        return ""
    if len(s) == 12:
        return "tutto l'anno"
    runs, seen = [], set()
    for m in s:
        if m in seen or ((m - 2) % 12 + 1) in s:
            continue
        end = m
        while (end % 12 + 1) in s and (end % 12 + 1) != m:
            end = end % 12 + 1
            seen.add(end)
        runs.append(MESI[m - 1] if end == m else f"{MESI[m - 1]}–{MESI[end - 1]}")
    return ", ".join(runs)


def allergens(e: Dict[str, Any]) -> List[str]:
    meta = foods_meta()
    codes = e.get("all")
    if codes is None:
        codes = (meta["categorie"].get(e.get("cat", ""), {}) or {}).get("all", [])
    return [meta["allergeni_ue"].get(c, c) for c in codes]


def in_season(month: int) -> Dict[str, List[str]]:
    out: Dict[str, List[str]] = {}
    for k, e in foods().items():
        ms = e.get("mesi") or []
        if month in ms and len(ms) < 12 and e.get("cat") in ("verdura", "frutta", "agrumi", "pesce",
                                                            "molluschi", "funghi", "erbe", "frutta_secca"):
            out.setdefault(CATEGORIE.get(e["cat"], e["cat"]), []).append(k)
    return out


# ── cache su disco ───────────────────────────────────────────────────────────

def _cache_file(ns: str, key: str):
    d = sapere.data_dir() / "cache" / ns
    d.mkdir(parents=True, exist_ok=True)
    return d / (hashlib.sha1(key.encode()).hexdigest() + ".json")


def cache_get(ns: str, key: str, ttl: float) -> Optional[Dict[str, Any]]:
    try:
        p = _cache_file(ns, key)
        if not p.exists():
            return None
        d = json.loads(p.read_text(encoding="utf-8"))
        if time.time() - d.get("t", 0) > (ttl if d.get("ok") else min(ttl, DAY)):
            return None
        return d
    except (OSError, ValueError):
        return None


def cache_put(ns: str, key: str, data: Any) -> None:
    try:
        p = _cache_file(ns, key)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps({"t": time.time(), "ok": data is not None, "data": data},
                                  ensure_ascii=False), encoding="utf-8")
        tmp.replace(p)
    except OSError as e:
        log.warning("cache %s non scrivibile: %s", ns, e)


def _client(timeout: float = 8.0) -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=timeout, transport=TRANSPORT, headers={"User-Agent": UA},
                             follow_redirects=True)


# ── USDA FoodData Central ────────────────────────────────────────────────────

# numero del nutriente FDC → (etichetta, unità mostrata)
NUTRIENTI = {"208": "kcal", "957": "kcal_atwater", "958": "kcal_atwater2", "203": "proteine",
             "204": "grassi", "606": "saturi", "205": "carboidrati", "269": "zuccheri", "291": "fibre",
             "307": "sodio", "255": "acqua"}


def _pick_fdc(foods_: List[Dict[str, Any]], query: str) -> Optional[Dict[str, Any]]:
    if not foods_:
        return None
    q = query.strip().lower()
    for f in foods_:
        if (f.get("description") or "").strip().lower() == q:
            return f
    return foods_[0]


def _fdc_nutrients(f: Dict[str, Any]) -> Dict[str, float]:
    out: Dict[str, float] = {}
    for n in f.get("foodNutrients") or []:
        num = str(n.get("nutrientNumber") or "")
        name = NUTRIENTI.get(num)
        if name and n.get("value") is not None:
            if name == "kcal" and (n.get("unitName") or "").upper() != "KCAL":
                continue
            out.setdefault(name, float(n["value"]))
    if "kcal" not in out:
        for alt in ("kcal_atwater2", "kcal_atwater"):
            if alt in out:
                out["kcal"] = out[alt]
                break
    return {k: v for k, v in out.items() if not k.startswith("kcal_")}


async def fdc_lookup(query: str) -> Optional[Dict[str, Any]]:
    """Il primo alimento FDC (Foundation / SR Legacy: valori per 100 g)."""
    if not query:
        return None
    hit = cache_get("fdc", query.lower(), 180 * DAY)
    if hit is not None:
        return hit["data"]
    key = os.environ.get("FDC_API_KEY", "").strip() or "DEMO_KEY"
    try:
        async with _client() as c:
            r = await c.get(FDC_URL, params={"query": query, "dataType": "Foundation,SR Legacy",
                                             "pageSize": 5, "api_key": key})
            if r.status_code == 429:
                log.warning("FDC: limite di richieste raggiunto (imposta FDC_API_KEY)")
                return None
            r.raise_for_status()
            f = _pick_fdc(r.json().get("foods") or [], query)
    except (httpx.HTTPError, ValueError) as e:
        log.warning("FDC non raggiungibile: %s", type(e).__name__)
        return None                                   # niente cache: riproverà
    data = None
    if f:
        data = {"fdcId": f.get("fdcId"), "description": f.get("description"),
                "dataType": f.get("dataType"), "nutrienti": _fdc_nutrients(f)}
    cache_put("fdc", query.lower(), data)
    return data


def _n(x: Optional[float], unit: str = "g", nd: int = 1) -> str:
    if x is None:
        return "?"
    v = round(float(x), nd)
    s = (str(int(v)) if v == int(v) else f"{v:.{nd}f}").replace(".", ",")
    return f"{s} {unit}".strip()


def format_nutrients(nu: Dict[str, float]) -> str:
    parts = []
    if "kcal" in nu:
        parts.append(f"{_n(nu['kcal'], 'kcal', 0)}")
    if "proteine" in nu:
        parts.append(f"proteine {_n(nu['proteine'])}")
    if "grassi" in nu:
        parts.append(f"grassi {_n(nu['grassi'])}" + (f" (saturi {_n(nu['saturi'])})" if "saturi" in nu else ""))
    if "carboidrati" in nu:
        parts.append(f"carboidrati {_n(nu['carboidrati'])}"
                     + (f" (zuccheri {_n(nu['zuccheri'])})" if "zuccheri" in nu else ""))
    if "fibre" in nu:
        parts.append(f"fibre {_n(nu['fibre'])}")
    if "sodio" in nu:
        parts.append(f"sodio {_n(nu['sodio'], 'mg', 0)} (sale ≈ {_n(nu['sodio'] * 2.5 / 1000, 'g', 2)})")
    if "acqua" in nu:
        parts.append(f"acqua {_n(nu['acqua'])}")
    return " · ".join(parts)


# ── Open Food Facts ──────────────────────────────────────────────────────────

OFF_FIELDS = ("code,product_name,product_name_it,brands,allergens_tags,traces_tags,nutriments,"
              "nutriscore_grade,quantity")
OFF_ALLERGENI = {"gluten": "glutine", "crustaceans": "crostacei", "eggs": "uova", "fish": "pesce",
                 "peanuts": "arachidi", "soybeans": "soia", "milk": "latte", "nuts": "frutta a guscio",
                 "celery": "sedano", "mustard": "senape", "sesame-seeds": "sesamo",
                 "sulphur-dioxide-and-sulphites": "solfiti", "lupin": "lupini", "molluscs": "molluschi"}


async def off_search(q: str, n: int = 3) -> Optional[List[Dict[str, Any]]]:
    """Prodotti confezionati per nome o codice a barre (None = OFF irraggiungibile)."""
    q = q.strip()
    barcode = re.fullmatch(r"\d{8,14}", q) is not None
    ck = f"{'ean' if barcode else 'q'}:{q.lower()}"
    hit = cache_get("off", ck, 14 * DAY)
    if hit is not None:
        return hit["data"] or []
    try:
        async with _client() as c:
            if barcode:
                r = await c.get(f"{OFF_URL}/api/v2/product/{q}.json", params={"fields": OFF_FIELDS})
                if r.status_code == 404:
                    prods: List[Dict[str, Any]] = []
                else:
                    r.raise_for_status()
                    d = r.json()
                    prods = [d["product"]] if d.get("status") == 1 and d.get("product") else []
            else:
                r = await c.get(f"{OFF_URL}/cgi/search.pl",
                                params={"search_terms": q, "search_simple": 1, "action": "process",
                                        "json": 1, "page_size": n, "fields": OFF_FIELDS, "lc": "it",
                                        "cc": "it"})
                r.raise_for_status()
                prods = (r.json().get("products") or [])[:n]
    except (httpx.HTTPError, ValueError) as e:
        log.warning("Open Food Facts non raggiungibile: %s", type(e).__name__)
        return None
    cache_put("off", ck, prods)
    return prods


def _tags(tags: List[str]) -> str:
    out = []
    for t in tags or []:
        name = t.split(":", 1)[-1]
        out.append(OFF_ALLERGENI.get(name, name.replace("-", " ")))
    return ", ".join(dict.fromkeys(out))


def format_off(p: Dict[str, Any]) -> str:
    name = p.get("product_name_it") or p.get("product_name") or "(senza nome)"
    brand = f" ({p['brands']})" if p.get("brands") else ""
    code = p.get("code") or ""
    nu = p.get("nutriments") or {}
    vals = []
    for k, lab, unit in (("energy-kcal_100g", "", "kcal"), ("proteins_100g", "proteine ", "g"),
                         ("fat_100g", "grassi ", "g"), ("saturated-fat_100g", "saturi ", "g"),
                         ("carbohydrates_100g", "carboidrati ", "g"), ("sugars_100g", "zuccheri ", "g"),
                         ("fiber_100g", "fibre ", "g"), ("salt_100g", "sale ", "g")):
        if nu.get(k) is not None:
            try:
                vals.append(f"{lab}{_n(float(nu[k]), unit, 0 if unit == 'kcal' else 1)}")
            except (TypeError, ValueError):
                pass
    line = f"- {name}{brand}" + (f" [{code}]" if code else "")
    al = _tags(p.get("allergens_tags") or [])
    tr = _tags(p.get("traces_tags") or [])
    line += f"\n  allergeni: {al or 'nessuno dichiarato'}" + (f"; può contenere tracce di: {tr}" if tr else "")
    if vals:
        line += "\n  per 100 g: " + " · ".join(vals)
    if p.get("nutriscore_grade") and p["nutriscore_grade"] not in ("unknown", "not-applicable"):
        line += f" · Nutri-Score {p['nutriscore_grade'].upper()}"
    if code:
        line += f"\n  {OFF_URL}/product/{code}"
    return line


OFF_CREDIT = ("prodotti: Open Food Facts (© contributori Open Food Facts, banca dati ODbL; "
              "dati inseriti dagli utenti: verificare sempre l'etichetta).")


# ── scheda dell'alimento ─────────────────────────────────────────────────────

async def scheda(nome: str, confezionato: bool = False) -> str:
    k = resolve(nome)
    lines: List[str] = []
    sources: List[str] = []
    off_q: Optional[str] = None
    if k:
        e = foods()[k]
        meta = foods_meta()
        lines.append(f"# {k.capitalize()} ({CATEGORIE.get(e.get('cat', ''), e.get('cat', ''))})")
        ms = e.get("mesi") or []
        if ms:
            mo = _month()
            now = "sì, è di stagione" if mo in ms else "no, fuori stagione"
            lines.append(f"Stagione in Italia: {months_text(ms)} (ora, {MESI[mo - 1]}: {now}). "
                         "Indicativa: varia per zona; serra, allevamento e importazione la allungano.")
        al = allergens(e)
        lines.append("Allergeni UE: " + (", ".join(al) if al else "nessuno dei 14 allergeni UE"))
        cons = e.get("cons") or (meta["categorie"].get(e.get("cat", ""), {}) or {}).get("cons")
        if cons:
            lines.append(f"Conservazione: {cons}")
        if e.get("usi"):
            lines.append(f"Usi tipici: {e['usi']}")
        sources.append("scheda: tabella curata ERI Chef (MIT)")
        en = e.get("en")
        if en:
            fdc = await fdc_lookup(en)
            if fdc and fdc.get("nutrienti"):
                nota = f"; {e['en_nota']}" if e.get("en_nota") else ""
                lines.append(f"Valori per 100 g, crudo (USDA «{fdc['description']}»{nota}): "
                             + format_nutrients(fdc["nutrienti"]))
                sources.append(f"valori nutrizionali: USDA FoodData Central, pubblico dominio — "
                               f"https://fdc.nal.usda.gov/food-details/{fdc['fdcId']}/nutrients")
            elif fdc is None:
                lines.append("Valori nutrizionali: USDA FoodData Central non disponibile ora.")
        if confezionato:
            off_q = nome
    else:
        lines.append(f"«{nome}» non è nella tabella degli alimenti di base: cerco fra i prodotti confezionati.")
        off_q = nome
    if off_q:
        prods = await off_search(off_q)
        if prods is None:
            lines.append("Open Food Facts non raggiungibile ora.")
        elif prods:
            lines.append("Prodotti confezionati (Open Food Facts):\n" + "\n".join(format_off(p) for p in prods))
            sources.append(OFF_CREDIT)
        else:
            lines.append("Nessun prodotto trovato su Open Food Facts.")
    if sources:
        lines.append("Fonti: " + " · ".join(sources))
    return "\n".join(lines)


def stagione_text(month: int) -> str:
    groups = in_season(month)
    if not groups:
        return f"Nessun dato di stagione per {MESI[month - 1]}."
    out = [f"Di stagione in Italia a {MESI[month - 1]} (indicativo):"]
    for cat in ("verdura", "funghi", "frutta", "agrumi", "frutta secca", "erbe aromatiche", "pesce", "molluschi"):
        if groups.get(cat):
            out.append(f"- {cat}: {', '.join(sorted(groups[cat]))}")
    out.append("Fonte: tabella curata ERI Chef (MIT).")
    return "\n".join(out)


# ── abbinamenti ──────────────────────────────────────────────────────────────

TIPI = {"classico": "classico", "aromi": "aromi in comune", "umami": "sinergia umami",
        "contrasto": "contrasto", "stagione": "stessa stagione"}


def _pair_key(ingrediente: str) -> Tuple[Optional[str], List[str]]:
    """(chiave nella tabella abbinamenti, nomi con cui riconoscere l'ingrediente)."""
    table = pairings()["abbinamenti"]
    f = fold(ingrediente).strip()
    k = resolve(ingrediente)
    names = _names(k) if k else [f]
    for n in [f] + names:
        if fold(n) in table:
            return fold(n), names
    q = _key(ingrediente)
    for t in table:
        if _key(t) == q:
            return t, names
    return None, names


def _fg_name(k: Optional[str], raw: str) -> str:
    e = foods().get(k or "") or {}
    if e.get("fg"):
        return e["fg"]
    if e.get("en"):
        return e["en"].split(",")[0].strip().lower().replace(" ", "_")
    return fold(raw).strip().replace(" ", "_")


@lru_cache(maxsize=1)
def _fg_reverse() -> Dict[str, str]:
    return {e["fg"]: k for k, e in foods().items() if e.get("fg")}


def flavorgraph(name: str, n: int = 8) -> List[Tuple[str, float, int]]:
    """Dal DB del manuale (costruito da build_manuale): (partner, punteggio,
    composti aromatici in comune). Lista vuota se la tabella non c'è."""
    try:
        m = sapere.get()
        with m.lock:
            rows = list(m.db.execute("SELECT partner, score, shared FROM fg_pairs WHERE ing=? "
                                     "ORDER BY score DESC LIMIT ?", (name, n)))
    except sqlite3.OperationalError:
        return []
    return [(r[0], float(r[1]), int(r[2] or 0)) for r in rows]


def abbinamenti_text(ingrediente: str, limite: int) -> str:
    key, names = _pair_key(ingrediente)
    table = pairings()
    out: List[str] = []
    sources: List[str] = []
    if key:
        out.append(f"Abbinamenti per «{key}»:")
        for partner, tipo, why in table["abbinamenti"][key][:limite]:
            out.append(f"- {partner} — {TIPI.get(tipo, tipo)}: {why}")
        sources.append("tabella curata ERI Chef (MIT)")
    folded = {fold(x) for x in names} | {fold(ingrediente).strip()}
    stem_names = {_key(x) for x in folded}
    classics = [c for c in table["classici"]
                if any(fold(i) in folded or _key(i) in stem_names for i in c["ingredienti"])]
    if classics:
        out.append("Piatti classici con questo ingrediente:")
        for c in classics[:6]:
            out.append(f"- {c['nome']} ({c['origine']}): {', '.join(c['ingredienti'])}")
        if not sources:
            sources.append("tabella curata ERI Chef (MIT)")
    fg = flavorgraph(_fg_name(resolve(ingrediente), ingrediente), n=max(6, limite))
    if fg:
        rev = _fg_reverse()
        items = []
        for partner, _score, shared in fg:
            label = rev.get(partner, partner.replace("_", " "))
            items.append(label + (f" ({shared} composti aromatici in comune)" if shared else ""))
        out.append("Dal grafo FlavorGraph (ricorrenza nelle ricette + composti aromatici; nomi inglesi "
                   "dove manca la traduzione): " + "; ".join(items))
        sources.append("FlavorGraph, Park et al. 2021, Apache-2.0 — https://github.com/lamypark/FlavorGraph")
    if not out:
        return (f"Non ho abbinamenti per «{ingrediente}». Ragiona con i principi (stagione, contrasto "
                "grasso/acido e dolce/salato, sinergia umami): cerca_manuale «principi di abbinamento».")
    out.append("Fonti: " + " · ".join(sources))
    return "\n".join(out)


# ── API ──────────────────────────────────────────────────────────────────────

router = APIRouter()


@router.get("/alimenti/info", operation_id="info_alimento", response_class=PlainTextResponse,
            summary="Scheda di un alimento: valori nutrizionali per 100 g, allergeni, stagionalità in Italia, "
                    "conservazione, usi. nome='stagione' = cosa è di stagione questo mese")
async def info_alimento(nome: str = Query(..., min_length=2, description="es. zucca, branzino, ceci; "
                                          "anche un prodotto confezionato o un codice a barre"),
                        confezionato: bool = Query(False, description="cerca anche fra i prodotti "
                                                   "confezionati (Open Food Facts)"),
                        mese: Optional[int] = Query(None, ge=1, le=12, description="solo con nome='stagione'")):
    n = nome.strip()
    if re.search(r"\bstagione\b", fold(n)) and not resolve(n):
        return testo(stagione_text(mese or _month()))
    return testo(await scheda(n, confezionato))


@router.get("/alimenti/abbinamenti", operation_id="abbinamenti", response_class=PlainTextResponse,
            summary="Con cosa sta bene un ingrediente: abbinamenti con il perché (classico, aromi in comune, "
                    "contrasto, umami, stagione) e piatti classici italiani e internazionali")
async def abbinamenti(ingrediente: str = Query(..., min_length=2, description="es. zucca, salmone, fragole"),
                      limite: int = Query(10, ge=3, le=20)):
    return testo(abbinamenti_text(ingrediente.strip(), limite))
