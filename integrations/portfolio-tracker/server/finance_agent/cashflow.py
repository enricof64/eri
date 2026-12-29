# SPDX-License-Identifier: MPL-2.0
"""Cash flow over the bank feed: normalisation, categories, analytics.

LLM-free and deterministic: the agent gets numbers it can trust and explain.

Normalisation (the feed has known quirks, see the PR investigation):
- SIGN. Rows backfilled from Wealthfolio (`provider = wealthfolio_backfill`)
  store the amount as a positive number plus the activity type; rows from
  Enable Banking are signed. Outflows (WITHDRAWAL, TRANSFER_OUT, FEE, TAX) are
  made negative. BUY/SELL rows with amount 0 (securities trades of a PEA) are
  not cash flow and are dropped.
- DUPLICATES. The same bank movement can arrive from two sources: the
  backfill and Enable Banking overlap in June/July, and a bank re-link hands
  out new account uids, so the boundary day comes twice. Rows of the same
  account, day and signed amount coming from DIFFERENT sources
  (provider + account uid) are the same movement: per such group we keep as
  many rows as the richest single source has (two identical coffees from one
  source stay two).
- INTERNAL TRANSFERS. A movement matched by an opposite movement of the same
  amount within 4 days on another account in scope, or a transfer keyword, or
  a transfer from/to the holder's own name, is a transfer: never income,
  never expense.
"""
from __future__ import annotations

import json
import os
import re
import statistics
import unicodedata
from collections import defaultdict
from dataclasses import dataclass, replace
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from . import fmt
from .scopes import Conto

OUT_KINDS = {"WITHDRAWAL", "TRANSFER_OUT", "FEE", "TAX"}
SKIP_KINDS = {"BUY", "SELL", "SPLIT"}
DATA = Path(__file__).resolve().parent / "data"
ALTRO_OUT, ALTRO_IN = "Altro", "Altre entrate"
INVEST_CAT, TRANSFER_CAT = "Investimenti e risparmio", "Trasferimenti interni"

# SPEC §877: a bank outflow that pays for securities is an internal transfer to the investment account, never spending.
# Generic descriptions of such outflows (English, French, Italian); the operator's own bank wording goes in
# FINANCE_LINK_RULES_FILE -> outflow_patterns. Deliberately specific: a bare "souscription" is also an insurance policy.
SECURITIES_PATTERNS = (
    r"\bPURCHASE\s+OF\s+(?:SECURITIES|BONDS|SHARES|FUNDS)", r"\bSECURITIES?\s+(?:PURCHASE|SUBSCRIPTION)",
    r"\b(?:BOND|FUND|ETF)\s+(?:PURCHASE|SUBSCRIPTION)", r"\bSUBSCRIPTION\s+(?:OF\s+)?(?:FUND|UNITS|SHARES|BONDS)",
    r"\bACHAT\s+(?:DE\s+)?(?:TITRES|VALEURS|OPCVM|PARTS|OBLIGATIONS)", r"\bORDRE\s+(?:DE\s+)?BOURSE",
    r"\bSOUSCRIPTION\s+(?:DE\s+)?(?:PARTS|TITRES|OPCVM|FONDS|SICAV|SCPI|OBLIGATIONS)",
    r"\bACQUISTO\s+(?:DI\s+)?(?:TITOLI|AZIONI|FONDI|QUOTE|OBBLIGAZIONI)",
    r"\bSOTTOSCRIZIONE\s+(?:DI\s+)?(?:QUOTE|FONDO|FONDI|TITOLI|AZIONI|OBBLIGAZIONI)",
)
# A note some rows carry from the manual fix of 2026-12-11 («[Classificata come trasferimento interno: titoli in ingresso in …]»), folded.
_RECLASS_FOLDED = "CLASSIFICATA COME TRASFERIMENTO INTERNO"


def _rx(patterns: Iterable[str]):
    good = []
    for p in patterns:
        try:
            re.compile(p)
            good.append(p)
        except re.error:
            continue
    return re.compile("|".join(f"(?:{p})" for p in good), re.I) if good else None


def securities_rx(env: Optional[Dict[str, str]] = None):
    """Compiled regex of the descriptions that mean "paid for securities": generic defaults + the operator's outflow_patterns."""
    env = os.environ if env is None else env
    pats = list(SECURITIES_PATTERNS)
    path = (env.get("FINANCE_LINK_RULES_FILE") or "").strip()
    if path:
        try:
            raw = json.loads(Path(path).expanduser().read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                pats += [x for x in (raw.get("outflow_patterns") or []) if isinstance(x, str) and x]
        except (OSError, ValueError):
            pass
    return _rx(pats)


@dataclass(frozen=True)
class Tx:
    date: date
    amount: float
    account: str
    desc: str
    source: str
    merchant: str = ""
    categoria: str = ""
    tipo: str = ""            # entrata | uscita | trasferimento | investimento
    cointestato: bool = False
    currency: str = "EUR"

    @property
    def mese(self) -> str:
        return self.date.strftime("%Y-%m")


# ── text normalisation, merchants ───────────────────────────────────────────

def fold(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "")
    s = "".join(c for c in s if not unicodedata.combining(c))
    return " ".join(s.upper().split())


_MERCHANT_RX = [
    re.compile(r"^FACTURE CARTE DU \d{6} (.+?)(?: CARTE \d{4}X*.*)?$"),
    re.compile(r"^PRLV SEPA (.+?)(?: (?:MDT|ECH|ID EMETTEUR)/.*)?$"),
    re.compile(r"^VIR SEPA (?:INST )?RECU /DE (.+?)(?: /.*)?$"),
    re.compile(r"^VIR SEPA (?:INST )?EMIS .*?/BEN (.+?)(?: /.*)?$"),
    re.compile(r"^VIR (?:SEPA )?(?:INST )?EMIS /MOTIF (.+?)(?: /.*)?$"),
    re.compile(r"^VIR CPTE A CPTE (?:RECU|EMIS) /DE (.+?)(?: /.*)?$"),
    re.compile(r"^(?:PAGAMENTO POS|PAGAMENTO|ADDEBITO SDD|ADDEBITO DIRETTO|BONIFICO (?:A|DA)?) ?(.+)$"),
]
_NOISE = re.compile(r"\b(PENDING|PAYLI\w*|PARIS|CARTE|FRA|FR|IT|SA|SAS|SARL|SPA|SRL|S\.A\.)\b|[*#]|\d+")


def merchant(desc: str) -> str:
    """'FACTURE CARTE DU 010126 EXEMPLEMART PARIS 99 CARTE 4000XXXX' -> 'EXEMPLEMART'."""
    d = fold(desc)
    if not d:
        return "(senza descrizione)"
    for rx in _MERCHANT_RX:
        m = rx.match(d)
        if m and m.group(1).strip():
            d = m.group(1)
            break
    d = d.split(" | ")[0]
    d = re.sub(r"\d+", " ", d)
    d = _NOISE.sub(" ", d)
    d = re.sub(r"[^A-Z&.' -]", " ", d)
    toks: List[str] = []
    for t in d.split():
        if (len(t) > 1 or t == "&") and (not toks or toks[-1] != t):
            toks.append(t)
    return " ".join(toks[:3]) or "(senza descrizione)"


def mkey(m: str) -> str:
    """Grouping key of a merchant: banks truncate names differently
    ("FINAXY BANCASSU" / "FINAXY BANCASSURANCES", "AMAZON PAYMENTS PARIS")."""
    return " ".join(t[:8] for t in m.split()[:2])


# ── categories ──────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Regola:
    categoria: str
    tipo: str
    segno: str
    rx: Any


def _compile(words: Iterable[str]):
    alts = []
    for w in words:
        w = fold(w)
        if not w:
            continue
        if w.endswith("*"):
            alts.append(r"(?<![A-Z0-9])" + re.escape(w[:-1]))
        else:
            alts.append(r"(?<![A-Z0-9])" + re.escape(w) + r"(?![A-Z0-9])")
    return re.compile("|".join(alts)) if alts else None


def parse_rules(doc: Any) -> List[Regola]:
    out = []
    for r in (doc or {}).get("regole") or []:
        if not isinstance(r, dict) or not r.get("categoria"):
            continue
        tipo = str(r.get("tipo") or "uscita").lower()
        if tipo not in ("entrata", "uscita", "trasferimento", "investimento"):
            tipo = "uscita"
        rx = _compile(r.get("parole") or [])
        if rx is not None:
            out.append(Regola(str(r["categoria"])[:40], tipo, str(r.get("segno") or ""), rx))
    return out


def load_rules(env: Optional[Dict[str, str]] = None) -> List[Regola]:
    """Operator rules (FINANCE_CATEGORIES_FILE) first, then the defaults."""
    env = os.environ if env is None else env
    rules: List[Regola] = []
    path = (env.get("FINANCE_CATEGORIES_FILE") or "").strip()
    if path:
        try:
            rules += parse_rules(json.loads(Path(path).read_text(encoding="utf-8")))
        except (OSError, ValueError):
            pass
    rules += parse_rules(json.loads((DATA / "categorie.json").read_text(encoding="utf-8")))
    return rules


def categorize(desc: str, amount: float, rules: Sequence[Regola]) -> Tuple[str, str]:
    d = fold(desc)
    sign = "+" if amount > 0 else "-"
    for r in rules:
        if r.segno and r.segno != sign:
            continue
        if r.rx.search(d):
            return r.categoria, r.tipo
    return (ALTRO_IN, "entrata") if amount > 0 else (ALTRO_OUT, "uscita")


# ── normalisation ───────────────────────────────────────────────────────────

def _signed(row: Dict[str, Any]) -> Optional[float]:
    amt = float(row.get("amount") or 0)
    kind = str(row.get("kind") or "").upper()
    if kind in SKIP_KINDS and amt == 0:
        return None
    if amt == 0:
        return None
    if kind in OUT_KINDS and amt > 0:
        return -amt
    return amt


BASE_CURRENCY = "EUR"


def _cur(r: Dict[str, Any]) -> str:
    return (str(r.get("currency") or "").strip().upper()) or BASE_CURRENCY


def dedupe(rows: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], int]:
    """Drop the copies of one movement that came from a second source.
    Returns (rows, number dropped)."""
    groups: Dict[tuple, Dict[str, List[Dict[str, Any]]]] = defaultdict(lambda: defaultdict(list))
    order = []
    for r in rows:
        k = (r["wealthfolio_account_id"], r["date"], round(r["_amount"], 2), _cur(r))
        if k not in groups:
            order.append(k)
        groups[k][f"{r['provider']}:{r.get('src_uid') or ''}"].append(r)
    out, dropped = [], 0
    for k in order:
        by_src = groups[k]
        if len(by_src) == 1:
            out += next(iter(by_src.values()))
            continue
        # richest source: most rows, then a live bank feed, then the longest text
        best = max(by_src.values(), key=lambda rs: (len(rs), rs[0]["provider"] == "enable_banking",
                                                     max(len(x.get("description") or "") for x in rs),
                                                     rs[0].get("src_uid") or ""))
        out += best
        dropped += sum(len(v) for v in by_src.values()) - len(best)
    return out, dropped


def investment_outflow(desc: str, kind: str, amount: float, cat: str, tipo: str, sec_rx: Any) -> Optional[Tuple[str, str]]:
    """SPEC §877: (category, tipo) when this outflow is not spending: a securities purchase paid from a bank account (counted as
    invested) or a row Wealthfolio already holds as TRANSFER_OUT (an internal transfer). None = leave the categorisation alone.
    A row some rule already called a transfer or an investment is never touched, and a row a rule called a specific
    spending category stays spending (only the uncategorised «Altro» is reclassified on the description alone)."""
    if amount >= 0 or tipo in ("trasferimento", "investimento"):
        return None
    d = fold(desc)
    says_securities = bool(sec_rx is not None and sec_rx.search(d)) or _RECLASS_FOLDED + ": TITOLI" in d \
        or _RECLASS_FOLDED + ": ACQUISTO DI TITOLI" in d
    if str(kind).upper() == "TRANSFER_OUT":
        return (INVEST_CAT, "investimento") if says_securities else (TRANSFER_CAT, "trasferimento")
    if says_securities and cat == ALTRO_OUT:
        return INVEST_CAT, "investimento"
    return None


def normalize(rows: List[Dict[str, Any]], conti: Dict[str, Conto], rules: Sequence[Regola],
              own_names: Sequence[str] = (), sec_rx: Any = None, pair: bool = True,
              base: str = BASE_CURRENCY) -> Tuple[List[Tx], Dict[str, int]]:
    """Rows in a currency other than `base` are NOT summed with it (no FX here): they are left out and counted in
    stats["valuta_diversa"] so the caller can say so."""
    stats = {"righe": len(rows), "duplicati": 0, "scartate": 0, "trasferimenti_abbinati": 0, "valuta_diversa": 0}
    keep = []
    for r in rows:
        if _cur(r) != base.upper():
            stats["valuta_diversa"] += 1
            continue
        a = _signed(r)
        if a is None:
            stats["scartate"] += 1
            continue
        r = dict(r)
        r["_amount"] = a
        keep.append(r)
    keep, stats["duplicati"] = dedupe(keep)
    owners = [fold(n) for n in own_names if n]
    sec_rx = sec_rx if sec_rx is not None else securities_rx({})
    txs = []
    for r in keep:
        desc = r.get("description") or ""
        cat, tipo = categorize(desc, r["_amount"], rules)
        d = fold(desc)
        if tipo in ("entrata", "uscita") and owners and d.startswith("VIR") and any(o in d for o in owners):
            cat, tipo = TRANSFER_CAT, "trasferimento"
        inv = investment_outflow(desc, r.get("kind") or "", r["_amount"], cat, tipo, sec_rx)
        if inv:
            cat, tipo = inv
        c = conti.get(r["wealthfolio_account_id"])
        txs.append(Tx(r["date"], round(r["_amount"], 2), r["wealthfolio_account_id"], desc,
                      f"{r['provider']}:{r.get('src_uid') or ''}", merchant(desc), cat, tipo,
                      bool(c and c.cointestato), _cur(r)))
    if pair:                       # SPEC 943: with the plan's transfer links on, `plan.filters.exclude_transfers` replaces this greedy pairing
        txs, stats["trasferimenti_abbinati"] = pair_transfers(txs)
    return txs, stats


def pair_transfers(txs: List[Tx], days: int = 4) -> Tuple[List[Tx], int]:
    """Opposite movements of the same amount on two different accounts in
    scope within `days`: both are internal transfers."""
    out = list(txs)
    by_amt: Dict[float, List[int]] = defaultdict(list)
    for i, t in enumerate(out):
        by_amt[round(abs(t.amount), 2)].append(i)
    used, n = set(), 0
    for i, t in enumerate(out):
        if i in used or t.amount >= 0:
            continue
        for j in by_amt[round(abs(t.amount), 2)]:
            u = out[j]
            if j in used or j == i or u.amount <= 0 or u.account == t.account or u.currency != t.currency:
                continue
            if abs((u.date - t.date).days) <= days:
                used |= {i, j}
                for k in (i, j):
                    if out[k].tipo not in ("trasferimento", "investimento"):
                        out[k] = replace(out[k], categoria="Trasferimenti interni", tipo="trasferimento")
                n += 1
                break
    return out, n


# ── analytics ───────────────────────────────────────────────────────────────

def filtra(txs: Iterable[Tx], ambito: str = "tutti", conto: str = "") -> List[Tx]:
    out = []
    for t in txs:
        if ambito == "personale" and t.cointestato:
            continue
        if ambito == "cointestato" and not t.cointestato:
            continue
        if conto and t.account != conto:
            continue
        out.append(t)
    return out


REVIEW_SKIP = ("da_rivedere", "escluso")               # the tipos `plan.income_review_read.review_txs` gives a credit it does not count; absent unless that runs


def totals(txs: Iterable[Tx]) -> Dict[str, float]:
    tot = {"entrate": 0.0, "uscite": 0.0, "investito": 0.0, "trasferimenti": 0.0}
    for t in txs:
        if t.tipo in REVIEW_SKIP:                      # a credit waiting for review, or one the person said is not income: in no total (income review)
            continue
        if t.tipo == "rimborso":                       # a refund nets against spending
            tot["uscite"] -= t.amount
            continue
        if t.tipo == "trasferimento":
            tot["trasferimenti"] += t.amount
        elif t.tipo == "investimento":
            tot["investito"] += -t.amount
        elif t.amount > 0:
            tot["entrate"] += t.amount
        else:
            tot["uscite"] += -t.amount
    tot["uscite"] = max(0.0, tot["uscite"])
    return tot


def monthly(txs: List[Tx], dal: str, al: str) -> List[Dict[str, Any]]:
    by: Dict[str, List[Tx]] = defaultdict(list)
    for t in txs:
        by[t.mese].append(t)
    out = []
    for m in fmt.months_between(dal, al):
        tot = totals(by.get(m, []))
        net = tot["entrate"] - tot["uscite"]
        rate = (net / tot["entrate"]) if tot["entrate"] > 0 else None
        out.append({"mese": m, **tot, "netto": net, "tasso_risparmio": rate, "n": len(by.get(m, []))})
    return out


def by_category(txs: Iterable[Tx]) -> Dict[str, float]:
    out: Dict[str, float] = defaultdict(float)
    for t in txs:
        if t.tipo == "uscita":
            out[t.categoria] += -t.amount
    return dict(out)


def top_merchants(txs: Iterable[Tx], n: int = 15, entrate: bool = False) -> List[Tuple[str, float, int, str]]:
    agg: Dict[str, List[float]] = defaultdict(list)
    cat: Dict[str, str] = {}
    label: Dict[str, str] = {}
    for t in txs:
        if (t.tipo == "entrata") if entrate else (t.tipo == "uscita"):
            k = mkey(t.merchant)
            agg[k].append(abs(t.amount))
            cat[k] = t.categoria
            label[k] = min(label.get(k, t.merchant), t.merchant, key=len)
    rows = [(label[k], sum(v), len(v), cat[k]) for k, v in agg.items()]
    return sorted(rows, key=lambda r: -r[1])[:n]


FREQ = [("settimanale", 5, 9, 52), ("mensile", 25, 36, 12), ("bimestrale", 55, 66, 6),
        ("trimestrale", 80, 100, 4), ("semestrale", 170, 195, 2), ("annuale", 340, 390, 1)]


def recurring(txs: List[Tx], oggi: date, min_count: int = 3) -> List[Dict[str, Any]]:
    """Recurring payments: same merchant, ≥ min_count outflows (≥2 for
    annual), regular intervals. Amount 'fisso' when within ±15% of the median."""
    groups: Dict[str, List[Tx]] = defaultdict(list)
    for t in txs:
        if t.tipo in ("uscita",) and t.amount < 0:
            groups[mkey(t.merchant)].append(t)
    out = []
    for _, ts in groups.items():
        ts = sorted(ts, key=lambda t: t.date)
        m = min((t.merchant for t in ts), key=len)
        # one per day (several debits the same day are one payment)
        days: Dict[date, float] = defaultdict(float)
        for t in ts:
            days[t.date] += -t.amount
        ds = sorted(days)
        if len(ds) < 2:
            continue
        gaps = [(b - a).days for a, b in zip(ds, ds[1:])]
        med_gap = statistics.median(gaps)
        freq = next((f for f in FREQ if f[1] <= med_gap <= f[2]), None)
        if freq is None:
            continue
        need = 2 if freq[0] in ("semestrale", "annuale") else min_count
        regular = sum(1 for g in gaps if freq[1] * 0.8 <= g <= freq[2] * 1.2)
        if len(ds) < need or regular < max(1, len(gaps) * 0.6):
            continue
        amounts = [days[d] for d in ds]
        med = statistics.median(amounts)
        fisso = all(abs(a - med) <= 0.15 * med for a in amounts[-4:])
        last = ds[-1]
        nxt = last + timedelta(days=round(med_gap))
        attivo = (oggi - last).days <= med_gap * 1.6 + 5
        out.append({"esercente": m, "categoria": ts[-1].categoria, "frequenza": freq[0],
                    "importo": amounts[-1] if fisso else med, "fisso": fisso,
                    "annuo": med * freq[3], "volte": len(ds), "ultimo": last, "prossimo": nxt,
                    "attivo": attivo, "cointestato": ts[-1].cointestato, "conto": ts[-1].account})
    return sorted(out, key=lambda r: (not r["attivo"], -r["annuo"]))


def anomalies(txs: List[Tx], dal: date, soglia_min: float = 100.0) -> List[Dict[str, Any]]:
    """Outflows in [dal, …] far above their category's own history (the
    period BEFORE `dal`): > 3× the median and > median + 4·MAD, at least
    `soglia_min` €. Also the largest first-time merchants."""
    hist: Dict[str, List[float]] = defaultdict(list)
    seen = set()
    for t in txs:
        if t.date < dal and t.tipo == "uscita":
            hist[t.categoria].append(-t.amount)
            seen.add(t.merchant)
    out = []
    for t in txs:
        if t.date < dal or t.tipo != "uscita" or -t.amount < soglia_min:
            continue
        a = -t.amount
        h = hist.get(t.categoria) or []
        why = ""
        if len(h) >= 5:
            med = statistics.median(h)
            mad = statistics.median([abs(x - med) for x in h]) or med * 0.25
            if a > 3 * med and a > med + 4 * mad:
                why = f"{fmt.num(a / med, 1)}× la mediana di «{t.categoria}» ({fmt.eur(med)})"
        if not why and t.merchant not in seen and a >= max(soglia_min * 3, 300):
            why = "esercente mai visto prima, importo alto"
        if why:
            out.append({"tx": t, "perche": why})
    return sorted(out, key=lambda r: r["tx"].amount)
