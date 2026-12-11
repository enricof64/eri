# SPDX-License-Identifier: AGPL-3.0-only
"""ERI Finance — OpenAPI tool server: portfolio (Wealthfolio) + cash flow
(bank feed) + what-if arithmetic.

ERI Chat connects it as an OpenAPI tool server (agent-only): every operation
becomes a tool `oapi__finance__<operationId>` offered only to «ERI Finance».
Same conventions as chef-agent:
- GET = reading or arithmetic: runs at once. POST = a write: ERI asks the
  person's approval on the phone (scripts/register.py keeps
  `registra_operazione` NOT trusted). The only POST writes ONE activity to the
  caller's own Wealthfolio, in ONE call: the owner's approval card (arguments
  frozen, shown on the phone) is the confirmation. A `conferma=true` flag that the
  model sets itself, plus a second approval for the preview call, protected
  nothing and cost the user two taps (V3-H2). `conferma=false` stays as a dry
  run for agent presets written for the old two-step.
- Answers are compact Italian text with markdown tables, never raw JSON.

Who acts: the person talking to ERI (identity.py). Their Wealthfolio comes
from their own connector; the bank movements they may see come from the
operator's scope file (scopes.py), read through a SELECT-only role
(txsource.py). Operations that need no Wealthfolio are marked
`x-second-brain: {"connector": "optional"}` (derived from the route's
dependencies, so it cannot drift).
"""
from __future__ import annotations

import logging
import os
import re
import sys
from collections import defaultdict
from datetime import date, datetime, timedelta
from typing import Any, AsyncIterator, Callable, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.openapi.utils import get_openapi
from fastapi.responses import JSONResponse, PlainTextResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel, Field

from . import cashflow, fmt, identity, portfolio, scenari, scopes
from .cashflow import Tx
from .identity import Caller
from .txsource import MemorySource, PgSource, SourceError, dsn_from_env
from .wealthfolio import Wealthfolio, WealthfolioError

log = logging.getLogger("finance-agent")

app = FastAPI(title="ERI Finance", version="1.0.0",
              description="ERI's financial analyst: net worth and investments (Wealthfolio), cash flows from bank accounts, simulations.",
              docs_url=None, redoc_url=None)


def _tz() -> ZoneInfo:
    try:
        return ZoneInfo(os.environ.get("TZ") or "Europe/Paris")
    except Exception:  # noqa: BLE001
        return ZoneInfo("Europe/Paris")


def oggi() -> date:
    fixed = os.environ.get("FINANCE_TODAY", "").strip()       # tests / reproducible demos
    if fixed:
        return date.fromisoformat(fixed)
    return datetime.now(_tz()).date()


def _env_note(env: str, default: str) -> str:
    """Nota in coda a una simulazione: generica di default; un impianto che
    vuole quella del proprio paese la mette nella variabile (testo libero)."""
    return (os.environ.get(env) or "").strip() or default


def _text(s: str) -> PlainTextResponse:
    return PlainTextResponse(fmt.clip(s))


@app.exception_handler(WealthfolioError)
async def _wf_error(_: Request, e: WealthfolioError):
    status = e.status if 400 <= e.status < 600 else 502
    return JSONResponse({"detail": e.message}, status_code=status)


@app.exception_handler(SourceError)
async def _src_error(_: Request, e: SourceError):
    return JSONResponse({"detail": str(e)}, status_code=503)


@app.get("/health", include_in_schema=False)
async def health() -> Dict[str, str]:
    return {"ok": "yes"}


# ── dependencies ─────────────────────────────────────────────────────────────

async def persona(request: Request) -> Caller:
    """The caller (service key + broker identity): EVERY operation."""
    return identity.identify(request)


def default_wf_factory(base: str, password: str) -> Wealthfolio:
    return Wealthfolio(base, password)


def _open_wf(request: Request, who: Caller) -> Optional[Wealthfolio]:
    cfg = who.wealthfolio()
    if cfg is None:
        return None
    if cfg["url"] not in identity.allowed_wf():
        raise HTTPException(400, "l'URL Wealthfolio del connettore non è fra quelli autorizzati sul server "
                                 "(WEALTHFOLIO_URL / WEALTHFOLIO_ALLOWED_URLS)")
    factory: Callable[[str, str], Wealthfolio] = (getattr(request.app.state, "wf_factory", None)
                                                 or default_wf_factory)
    return factory(cfg["url"], cfg["password"])


async def wf_client(request: Request, who: Caller = Depends(persona)) -> AsyncIterator[Wealthfolio]:
    """The CALLER's Wealthfolio, for this request only. Required."""
    w = _open_wf(request, who)
    if w is None:
        raise HTTPException(401, f"Wealthfolio non collegato per {who.user}: collegalo in Impostazioni → "
                                 "Moduli collegati → Wealthfolio (URL e password della tua istanza)")
    try:
        yield w
    finally:
        await w.aclose()


async def wf_facoltativo(request: Request, who: Caller = Depends(persona)) -> AsyncIterator[Optional[Wealthfolio]]:
    w = _open_wf(request, who)
    try:
        yield w
    finally:
        if w is not None:
            await w.aclose()


def _source(request: Request):
    src = getattr(request.app.state, "tx_source", None)
    if src is None:
        src = PgSource(dsn_from_env())
        request.app.state.tx_source = src
    return src


_RULES: Dict[str, Any] = {}


def _rules() -> List[cashflow.Regola]:
    key = os.environ.get("FINANCE_CATEGORIES_FILE", "")
    if key not in _RULES:
        _RULES.clear()
        _RULES[key] = cashflow.load_rules()
    return _RULES[key]


def reset_caches() -> None:
    _RULES.clear()
    identity.reset()


def _conti(who: Caller) -> Tuple[scopes.Scopes, List[scopes.Conto]]:
    sc = scopes.load()
    mine = sc.per(who.user)
    if not mine:
        raise HTTPException(403, f"nessun conto bancario abilitato per {who.user}: l'amministratore deve "
                                 "assegnarli nel file degli ambiti (FINANCE_SCOPES_FILE). Nulla è stato letto.")
    return sc, mine


async def _load_txs(request: Request, who: Caller, dal: date, al: date) -> Tuple[List[Tx], Dict[str, int], Dict]:
    sc, mine = _conti(who)
    conti = {c.id: c for c in mine}
    rows = await _source(request).transactions(list(conti), dal, al)
    txs, stats = cashflow.normalize(rows, conti, _rules(), sc.nomi_di(who.user))
    return txs, stats, conti


def _month_start(d: date, back: int = 0) -> date:
    y, m = d.year, d.month - back
    while m <= 0:
        y, m = y - 1, m + 12
    return date(y, m, 1)


def _parse_day(s: str, end: bool = False) -> Optional[date]:
    s = (s or "").strip()
    if not s:
        return None
    try:
        if re.fullmatch(r"\d{4}-\d{2}", s):
            d = date(int(s[:4]), int(s[5:7]), 1)
            if end:
                d = _month_start(d, -1) - timedelta(days=1)
            return d
        if re.fullmatch(r"\d{4}", s):
            return date(int(s), 12, 31) if end else date(int(s), 1, 1)
        return date.fromisoformat(s[:10])
    except ValueError:
        raise HTTPException(400, f"data non valida: {s!r} (usa AAAA-MM-GG, AAAA-MM o AAAA)") from None


def _period(dal: str, al: str, months: int) -> Tuple[date, date]:
    t = oggi()
    a = _parse_day(al, end=True) or t
    d = _parse_day(dal) or _month_start(a, months - 1)
    if d > a:
        raise HTTPException(400, "'dal' viene dopo 'al'")
    return d, a


AMBITI = ("tutti", "personale", "cointestato")


def _ambito(a: str) -> str:
    a = (a or "tutti").strip().lower()
    if a not in AMBITI:
        raise HTTPException(400, "ambito: tutti | personale | cointestato")
    return a


def _conto_id(conti: Dict[str, scopes.Conto], conto: str) -> str:
    conto = (conto or "").strip()
    if not conto:
        return ""
    if conto in conti:
        return conto
    hits = [c for c in conti.values() if conto.lower() in c.nome.lower()]
    if len(hits) == 1:
        return hits[0].id
    raise HTTPException(400, "conto non trovato o ambiguo; i tuoi conti: " + ", ".join(c.nome for c in conti.values()))


def _note(stats: Dict[str, int], txs: List[Tx]) -> str:
    bits = []
    if stats.get("duplicati"):
        bits.append(f"{stats['duplicati']} doppioni fra fonti scartati")
    if stats.get("trasferimenti_abbinati"):
        bits.append(f"{stats['trasferimenti_abbinati']} giroconti fra tuoi conti esclusi da entrate/uscite")
    altro = sum(1 for t in txs if t.categoria in (cashflow.ALTRO_OUT, cashflow.ALTRO_IN))
    if altro:
        bits.append(f"{altro} movimenti senza categoria («Altro»)")
    return ("Note dati: " + "; ".join(bits) + ".") if bits else ""


# ── common params ────────────────────────────────────────────────────────────

P = dict(dependencies=[Depends(persona)], response_class=PlainTextResponse)   # identity only
W = dict(dependencies=[Depends(wf_client)], response_class=PlainTextResponse)  # caller's Wealthfolio


async def _wf_accounts(w: Wealthfolio) -> Tuple[List[Dict[str, Any]], Dict[str, str]]:
    accs = await w.accounts()
    return accs, {a["id"]: a.get("name") or a["id"] for a in accs}


def _wf_account(accs: List[Dict[str, Any]], conto: str) -> str:
    conto = (conto or "").strip()
    if not conto:
        return ""
    for a in accs:
        if a.get("id") == conto:
            return conto
    hits = [a for a in accs if conto.lower() in str(a.get("name") or "").lower()]
    exact = [a for a in hits if str(a.get("name") or "").lower() == conto.lower()]
    if len(exact) == 1 or len(hits) == 1:
        return (exact or hits)[0]["id"]
    raise HTTPException(400, "conto Wealthfolio non trovato o ambiguo; conti: "
                        + ", ".join(str(a.get("name")) for a in accs))


# ══ PATRIMONIO E PORTAFOGLIO (Wealthfolio) ════════════════════════════════════

@app.get("/patrimonio", operation_id="patrimonio", **W,
         summary="Net worth today: assets by category, liabilities, cash vs invested, currencies")
async def patrimonio(w: Wealthfolio = Depends(wf_client)):
    nw = await w.net_worth()
    cur = (await w.current()).get("summary") or {}
    assets = nw.get("assets") or {}
    tot_a = portfolio.f(assets.get("total"))
    rows = []
    for c in assets.get("breakdown") or []:
        v = portfolio.f(c.get("value"))
        rows.append([c.get("name") or c.get("category"), fmt.eur(v), fmt.pct(v / tot_a if tot_a else 0)])
    out = [f"Patrimonio netto al {nw.get('date')}: **{fmt.eur(nw.get('netWorth'))}** "
           f"(attività {fmt.eur(tot_a)}, passività {fmt.eur((nw.get('liabilities') or {}).get('total'))}).",
           fmt.table(["Categoria", "Valore", "% attività"], rows)]
    liab = (nw.get("liabilities") or {}).get("breakdown") or []
    if liab:
        out.append("Passività: " + "; ".join(f"{x.get('name')} {fmt.eur(x.get('value'))}" for x in liab))
    cash, inv = portfolio.f(cur.get("cashBalanceBase")), portfolio.f(cur.get("investmentMarketValueBase"))
    if cash or inv:
        out.append(f"Conti finanziari: liquidità {fmt.eur(cash)} ({fmt.pct(cash / (cash + inv) if cash + inv else 0)}), "
                   f"investito {fmt.eur(inv)} ({fmt.pct(inv / (cash + inv) if cash + inv else 0)}).")
    split = cur.get("currencySplit") or []
    if split:
        out.append("Valute (conti finanziari): " + ", ".join(
            f"{s.get('currency')} {fmt.pct(portfolio.f(s.get('percentage')) / 100)}" for s in split))
    stale = nw.get("staleAssets") or []
    if stale:
        worst = max(stale, key=lambda s: portfolio.f(s.get("daysStale")))
        out.append(f"⚠ {len(stale)} beni con valutazione vecchia (il peggiore: {worst.get('name')}, "
                   f"{int(portfolio.f(worst.get('daysStale')))} giorni). Immobili e beni sono stime inserite a mano.")
    return _text("\n\n".join(out))


@app.get("/patrimonio/storico", operation_id="storico_patrimonio", **W,
         summary="Net worth over time (by month/quarter/year) with net contributions and changes")
async def storico_patrimonio(dal: str = Query("", description="YYYY-MM-DD or YYYY-MM; empty = 24 months ago"),
                             al: str = Query("", description="empty = today"),
                             passo: str = Query("mese", description="granularity: mese | trimestre | anno (month | quarter | year)"),
                             w: Wealthfolio = Depends(wf_client)):
    d, a = _period(dal, al, 24)
    hist = await w.net_worth_history(d.isoformat(), a.isoformat())
    if not hist:
        return _text("Nessuno storico del patrimonio in questo periodo.")
    key = {"mese": lambda s: s[:7], "trimestre": lambda s: f"{s[:4]}-T{(int(s[5:7]) - 1) // 3 + 1}",
           "anno": lambda s: s[:4]}.get(passo.strip().lower())
    if key is None:
        raise HTTPException(400, "passo: mese | trimestre | anno")
    last: Dict[str, Dict[str, Any]] = {}
    for p in sorted(hist, key=lambda p: p.get("date") or ""):
        last[key(str(p.get("date")))] = p
    rows, prev = [], None
    for k, p in last.items():
        nwv = portfolio.f(p.get("netWorth"))
        rows.append([k, fmt.eur(nwv), fmt.eur(p.get("portfolioValue")), fmt.eur(p.get("alternativeAssetsValue")),
                     fmt.eur(p.get("totalLiabilities")), fmt.eur(p.get("netContribution")),
                     fmt.eur(nwv - prev, 0) if prev is not None else "—"])
        prev = nwv
    first, end = next(iter(last.values())), list(last.values())[-1]
    n0, n1 = portfolio.f(first.get("netWorth")), portfolio.f(end.get("netWorth"))
    yrs = max((portfolio.day(end.get("date")) - portfolio.day(first.get("date"))).days / 365.25, 0.0)
    dc = portfolio.f(end.get("netContribution")) - portfolio.f(first.get("netContribution"))
    head = (f"Patrimonio netto {first.get('date')} → {end.get('date')}: {fmt.eur(n0)} → {fmt.eur(n1)} "
            f"({fmt.eur(n1 - n0)}; contributi netti nel periodo {fmt.eur(dc)}, quindi variazione non spiegata dai "
            f"versamenti {fmt.eur(n1 - n0 - dc)}).")
    if yrs >= 1 and n0 > 0 and n1 > 0:
        head += f" Crescita media annua composta: {fmt.pct((n1 / n0) ** (1 / yrs) - 1)} (versamenti inclusi)."
    return _text(head + "\n\n" + fmt.table(["Periodo", "Netto", "Portafoglio", "Altri beni", "Passività",
                                            "Contributi", "Δ"], rows))


@app.get("/conti", operation_id="conti", **W,
         summary="Wealthfolio accounts with cash, invested, total, tax wrapper and date of the data")
async def conti(w: Wealthfolio = Depends(wf_client)):
    accs, _ = await _wf_accounts(w)
    cur = await w.current()
    per = {x.get("accountId"): x for x in cur.get("accounts") or []}
    rows = []
    for a in sorted(accs, key=lambda a: (str(a.get("group") or ""), str(a.get("name")))):
        v = per.get(a["id"], {})
        rows.append([a.get("name"), a.get("accountType"), portfolio.wrapper(a), a.get("currency"),
                     fmt.eur(v.get("cashBalanceBase")), fmt.eur(v.get("investmentMarketValueBase")),
                     fmt.eur(v.get("totalValueBase")), str(v.get("sourceDataAsOf") or "")[:10] or "—",
                     "" if a.get("isActive", True) else "inattivo"])
    s = cur.get("summary") or {}
    return _text(f"{len(accs)} conti; totale conti finanziari {fmt.eur(s.get('totalValueBase'))} "
                 f"(liquidità {fmt.eur(s.get('cashBalanceBase'))}, investito {fmt.eur(s.get('investmentMarketValueBase'))}).\n\n"
                 + fmt.table(["Conto", "Tipo", "Contenitore", "Valuta", "Liquidità", "Investito", "Totale",
                              "Dati al", ""], rows))


@app.get("/portafoglio/posizioni", operation_id="posizioni", **W,
         summary="Holdings (stocks/ETFs/funds) with value, weight, cost, gain/loss and concentration")
async def posizioni(conto: str = Query("", description="name or id of the account; empty = all"),
                    limite: int = Query(25, ge=1, le=60), w: Wealthfolio = Depends(wf_client)):
    accs, names = await _wf_accounts(w)
    acc = _wf_account(accs, conto)
    rows = portfolio.holding_rows(await w.holdings(acc), names)
    if not rows:
        return _text("Nessuna posizione aperta" + (f" in {names.get(acc)}" if acc else "") +
                     ". (Le posizioni si inseriscono in Wealthfolio a mano o con registra_operazione.)")
    tot = sum(r["valore"] for r in rows) or 1.0
    c = portfolio.concentration([r["valore"] for r in rows])
    tbl = fmt.table(["Simbolo", "Nome", "Conto", "Valore", "Peso", "Costo", "P/L", "P/L %", "Valuta"],
                    [[r["simbolo"], fmt.short(r["nome"], 28), fmt.short(r["conto"], 16), fmt.eur(r["valore"]),
                      fmt.pct(r["valore"] / tot), fmt.eur(r["costo"]), fmt.eur(r["pl"]), fmt.pct(r["pl_pct"], 1, True),
                      r["valuta"]] for r in rows[:limite]])
    cost = sum(r["costo"] for r in rows)
    head = (f"{len(rows)} posizioni, valore {fmt.eur(tot)}, costo {fmt.eur(cost)}, P/L non realizzato "
            f"{fmt.eur(tot - cost)} ({fmt.pct((tot / cost - 1) if cost else 0, 1, True)}).\n"
            f"Concentrazione: prima posizione {fmt.pct(c['top1'])}, prime 5 {fmt.pct(c['top5'])}, "
            f"HHI {fmt.num(c['hhi'], 3)} ≈ {fmt.num(c['effettive'], 1)} posizioni equivalenti.")
    return _text(fmt.lines(head, portfolio.stale_note([r["asof"] for r in rows], oggi()), "", tbl))


DIMENSIONI = {"classi": "assetClasses", "regioni": "regions", "settori": "sectors",
              "strumenti": "securityTypes", "rischio": "riskCategory"}


@app.get("/portafoglio/allocazione", operation_id="allocazione", **W,
         summary="Allocation by class, region, sector, instrument, currency and tax wrapper")
async def allocazione(conto: str = Query("", description="name or id; empty = all"),
                      dimensione: str = Query("tutte", description="tutte|classi|regioni|settori|strumenti|valute|contenitori"),
                      w: Wealthfolio = Depends(wf_client)):
    dim = dimensione.strip().lower()
    if dim not in ("tutte", "valute", "contenitori", *DIMENSIONI):
        raise HTTPException(400, "dimensione: tutte|classi|regioni|settori|strumenti|valute|contenitori")
    accs, _ = await _wf_accounts(w)
    acc = _wf_account(accs, conto)
    out = []
    if dim in ("tutte", *DIMENSIONI):
        al = await w.allocations(acc)
        for k, key in DIMENSIONI.items():
            if dim not in ("tutte", k) or (dim == "tutte" and k == "rischio"):
                continue
            rows = portfolio.alloc_rows(al.get(key) or {})
            if rows:
                out.append(f"**{k.capitalize()}**\n" + fmt.table(["Voce", "Valore", "%"],
                                                                [[n, fmt.eur(v), fmt.pct(p)] for n, v, p in rows[:12]]))
    if dim in ("tutte", "valute"):
        cur = await w.current(acc)
        split = portfolio.currency_split(await w.holdings(acc), (cur.get("summary") or {}).get("cashCurrencySplit") or [])
        tot = sum(split.values()) or 1.0
        out.append("**Valute** (esposizione per valuta di quotazione; un ETF in EUR può avere sottostanti in USD)\n"
                   + fmt.table(["Valuta", "Valore", "%"], [[k, fmt.eur(v), fmt.pct(v / tot)]
                                                          for k, v in sorted(split.items(), key=lambda x: -x[1])]))
    if dim in ("tutte", "contenitori") and not acc:
        cur = await w.current()
        per = {x.get("accountId"): portfolio.f(x.get("totalValueBase")) for x in cur.get("accounts") or []}
        agg: Dict[str, float] = defaultdict(float)
        for a in accs:
            agg[portfolio.wrapper(a)] += per.get(a["id"], 0.0)
        tot = sum(v for v in agg.values() if v > 0) or 1.0
        out.append("**Contenitori fiscali**\n" + fmt.table(["Contenitore", "Valore", "%"],
                                                           [[k, fmt.eur(v), fmt.pct(v / tot)] for k, v in
                                                            sorted(agg.items(), key=lambda x: -x[1]) if v]))
    return _text("\n\n".join(out) or "Nessun dato di allocazione (portafoglio vuoto?).")


@app.get("/portafoglio/rendimento", operation_id="rendimento", **W,
         summary="Return per account: gain, simple, annualised TWR and MWR (IRR), with data quality")
async def rendimento(conto: str = Query("", description="name or id; empty = all investment accounts"),
                     dal: str = Query("", description="YYYY-MM-DD; empty = from the start"),
                     al: str = Query("", description="empty = today"), w: Wealthfolio = Depends(wf_client)):
    accs, names = await _wf_accounts(w)
    acc = _wf_account(accs, conto)
    cur = await w.current()
    per = {x.get("accountId"): x for x in cur.get("accounts") or []}
    vals = {v.get("accountId"): v for v in await w.req("GET", "/valuations/latest") or []}
    targets = [a for a in accs if (a["id"] == acc) or (not acc and a.get("accountType") == "SECURITIES")]
    rows, warns, t = [], [], oggi()
    tot_v = tot_c = 0.0
    for a in targets:
        value = portfolio.f(per.get(a["id"], {}).get("totalValueBase"))
        contrib = portfolio.f(vals.get(a["id"], {}).get("netContributionBase"))
        if not value and not contrib:
            continue
        tot_v += value
        tot_c += contrib
        twr = irr = None
        try:
            twr, irr, wn = portfolio.returns_line(await w.performance(a["id"], dal, al))
            warns += [f"{a.get('name')}: {x}" for x in wn[:1]]
        except WealthfolioError as e:
            warns.append(f"{a.get('name')}: {e.message[:160]}")
        how = "Wealthfolio"
        if irr is None:
            flows = portfolio.flows_from_activities(await w.activities(a["id"], ["DEPOSIT", "WITHDRAWAL",
                                                                                "TRANSFER_IN", "TRANSFER_OUT"]))
            irr = portfolio.xirr(flows + [(t, value)])
            how = "calcolato (XIRR sui versamenti)" if irr is not None else "n.d."
        rows.append([a.get("name"), fmt.eur(value), fmt.eur(contrib), fmt.eur(value - contrib),
                     fmt.pct((value / contrib - 1) if contrib > 0 else 0, 1, True),
                     fmt.pct(twr, 1, True) if twr is not None else "n.d.",
                     fmt.pct(irr, 1, True) if irr is not None else "n.d.", how])
    if not rows:
        return _text("Nessun conto investimento con valore o versamenti: niente da misurare.")
    head = (f"Totale: valore {fmt.eur(tot_v)}, versato netto {fmt.eur(tot_c)}, guadagno {fmt.eur(tot_v - tot_c)} "
            f"({fmt.pct((tot_v / tot_c - 1) if tot_c > 0 else 0, 1, True)}). TWR = rendimento del gestore "
            "(neutro ai versamenti); MWR/IRR = rendimento dei TUOI soldi (pesa i tempi dei versamenti).")
    body = fmt.table(["Conto", "Valore", "Versato netto", "Guadagno", "Semplice", "TWR ann.", "MWR ann.", "Fonte"], rows)
    tail = ("Avvisi di Wealthfolio:\n- " + "\n- ".join(fmt.short(x, 220) for x in warns[:4])) if warns else ""
    return _text(fmt.lines(head, "", body, "", tail))


@app.get("/portafoglio/redditi", operation_id="redditi_da_investimenti", **W,
         summary="Dividends and interest per year, per account and per security")
async def redditi(anni: int = Query(3, ge=1, le=15), w: Wealthfolio = Depends(wf_client)):
    accs, names = await _wf_accounts(w)
    dal = date(oggi().year - anni + 1, 1, 1).isoformat()
    acts = await w.activities(types=["DIVIDEND", "INTEREST"], dal=dal, limit=2000)
    if not acts:
        return _text(f"Nessun dividendo o interesse registrato dal {dal}. (Se ne ricevi, registrali: "
                     "registra_operazione tipo DIVIDEND o INTEREST.)")
    by_year: Dict[str, Dict[str, float]] = defaultdict(lambda: defaultdict(float))
    by_sym: Dict[str, float] = defaultdict(float)
    for a in acts:
        y = str(a.get("date"))[:4]
        amt = abs(portfolio.f(a.get("amount")))
        by_year[y][str(a.get("activityType"))] += amt
        by_sym[a.get("assetSymbol") or names.get(a.get("accountId"), "?")] += amt
    rows = [[y, fmt.eur(v.get("DIVIDEND", 0), 2), fmt.eur(v.get("INTEREST", 0), 2), fmt.eur(sum(v.values()), 2)]
            for y, v in sorted(by_year.items())]
    top = sorted(by_sym.items(), key=lambda x: -x[1])[:8]
    return _text(fmt.table(["Anno", "Dividendi", "Interessi", "Totale"], rows) + "\n\nPer fonte: "
                 + ", ".join(f"{k} {fmt.eur(v, 2)}" for k, v in top)
                 + "\n(Importi lordi come registrati; la fiscalità dipende dal contenitore e dalla residenza.)")


@app.get("/portafoglio/costi", operation_id="costi_e_commissioni", **W,
         summary="Fees and taxes paid per year and account; list of the funds/ETFs whose TER should be checked")
async def costi(anni: int = Query(3, ge=1, le=15), w: Wealthfolio = Depends(wf_client)):
    accs, names = await _wf_accounts(w)
    dal = date(oggi().year - anni + 1, 1, 1).isoformat()
    acts = await w.activities(dal=dal, limit=3000)
    fees: Dict[Tuple[str, str], Dict[str, float]] = defaultdict(lambda: defaultdict(float))
    for a in acts:
        t = str(a.get("activityType"))
        k = (str(a.get("date"))[:4], names.get(a.get("accountId"), "?"))
        if t in ("FEE", "TAX"):
            fees[k][t] += abs(portfolio.f(a.get("amount")) or portfolio.f(a.get("fee")))
        elif portfolio.f(a.get("fee")):
            fees[k]["COMM"] += abs(portfolio.f(a.get("fee")))
    rows = [[y, c, fmt.eur(v.get("COMM", 0), 2), fmt.eur(v.get("FEE", 0), 2), fmt.eur(v.get("TAX", 0), 2)]
            for (y, c), v in sorted(fees.items())]
    funds = [h for h in portfolio.holding_rows(await w.holdings(), names)]
    out = [fmt.table(["Anno", "Conto", "Commissioni su ordini", "Spese (FEE)", "Tasse (TAX)"], rows) if rows
           else f"Nessuna commissione o tassa registrata dal {dal}."]
    if funds:
        out.append("Wealthfolio NON conosce il TER (costo annuo dei fondi/ETF): verificalo sul KID/sito "
                   "dell'emittente (web_search) per: " + ", ".join(f"{h['simbolo']} ({fmt.eur(h['valore'])})"
                                                                for h in funds[:12]))
    return _text("\n\n".join(out))


@app.get("/obiettivi", operation_id="obiettivi", **W, summary="Financial goals and progress")
async def obiettivi(w: Wealthfolio = Depends(wf_client)):
    gs = await w.goals()
    if not gs:
        return _text("Nessun obiettivo in Wealthfolio. Proponine (fondo emergenza, casa, pensione) e "
                     "l'utente può crearli nell'app.")
    return _text(fmt.table(["Obiettivo", "Attuale", "Target", "Avanz.", "Scadenza", "Raggiunto"],
                           [portfolio.goal_line(g) for g in gs]))


@app.get("/operazioni", operation_id="cerca_operazioni", **W,
         summary="Cerca le operazioni registrate in Wealthfolio (acquisti, vendite, dividendi, versamenti…)")
async def cerca_operazioni(conto: str = Query(""), tipo: str = Query("", description="e.g. BUY, SELL, DIVIDEND, DEPOSIT"),
                           dal: str = Query(""), al: str = Query(""),
                           testo: str = Query("", description="symbol or text of the note"),
                           limite: int = Query(30, ge=1, le=100), w: Wealthfolio = Depends(wf_client)):
    accs, names = await _wf_accounts(w)
    acc = _wf_account(accs, conto)
    d = _parse_day(dal)
    a = _parse_day(al, end=True)
    types = [x.strip().upper() for x in tipo.split(",") if x.strip()] or None
    acts = await w.activities(acc, types, d.isoformat() if d else "", a.isoformat() if a else "",
                              limit=limite if not testo else 1000)
    q = testo.strip().lower()
    if q:
        acts = [x for x in acts if q in f"{x.get('assetSymbol')} {x.get('assetName')} {x.get('comment')}".lower()]
    acts = acts[:limite]
    if not acts:
        return _text("Nessuna operazione trovata.")
    return _text(fmt.table(["Data", "Conto", "Tipo", "Simbolo", "Q.tà", "Prezzo", "Importo", "Comm.", "Nota"],
                           [[str(x.get("date"))[:10], fmt.short(x.get("accountName") or names.get(x.get("accountId")), 16),
                             x.get("activityType"), x.get("assetSymbol") or "", fmt.qty(x.get("quantity")),
                             fmt.qty(x.get("unitPrice")), fmt.num(x.get("amount"), 2), fmt.num(x.get("fee"), 2),
                             fmt.short(x.get("comment"), 30)] for x in acts]))


TIPI_OP = {"BUY": "BUY", "ACQUISTO": "BUY", "SELL": "SELL", "VENDITA": "SELL", "DIVIDEND": "DIVIDEND",
           "DIVIDENDO": "DIVIDEND", "DEPOSIT": "DEPOSIT", "VERSAMENTO": "DEPOSIT", "WITHDRAWAL": "WITHDRAWAL",
           "PRELIEVO": "WITHDRAWAL", "INTEREST": "INTEREST", "INTERESSI": "INTEREST", "FEE": "FEE",
           "COMMISSIONE": "FEE", "TAX": "TAX", "TASSA": "TAX"}


class OperazioneIn(BaseModel):
    conto: str = Field(..., description="name or id of the Wealthfolio account")
    tipo: str = Field(..., description="BUY|SELL|DIVIDEND|DEPOSIT|WITHDRAWAL|INTEREST|FEE|TAX")
    data: str = Field(..., description="YYYY-MM-DD")
    simbolo: str = Field("", description="ticker as in Wealthfolio (e.g. CW8.PA); for BUY/SELL/DIVIDEND")
    quantita: Optional[float] = Field(None, gt=0)
    prezzo: Optional[float] = Field(None, gt=0, description="unit price")
    importo: Optional[float] = Field(None, gt=0, description="for DIVIDEND/DEPOSIT/WITHDRAWAL/INTEREST/FEE/TAX")
    commissioni: float = Field(0, ge=0)
    valuta: str = Field("", description="empty = the account's currency")
    nota: str = Field("", max_length=300)
    conferma: Optional[bool] = Field(None, description="legacy, leave it out; false = dry run, writes nothing")


def build_activity(b: OperazioneIn, account: Dict[str, Any], today: date) -> Dict[str, Any]:
    t = TIPI_OP.get(b.tipo.strip().upper())
    if not t:
        raise HTTPException(400, "tipo: BUY|SELL|DIVIDEND|DEPOSIT|WITHDRAWAL|INTEREST|FEE|TAX")
    d = _parse_day(b.data)
    if d is None or d > today or d.year < 1990:
        raise HTTPException(400, "data mancante, futura o implausibile")
    sym = b.simbolo.strip().upper()
    ccy = (b.valuta or account.get("currency") or "EUR").strip().upper()
    act: Dict[str, Any] = {"accountId": account["id"], "date": d.isoformat(), "activityType": t, "currency": ccy,
                           "fee": b.commissioni, "comment": b.nota.strip() or None, "isDraft": False, "isValid": True,
                           "symbol": sym}
    if t in ("BUY", "SELL"):
        if not sym or not b.quantita or not b.prezzo:
            raise HTTPException(400, f"{t} richiede simbolo, quantita e prezzo")
        act.update(quantity=b.quantita, unitPrice=b.prezzo, amount=round(b.quantita * b.prezzo, 6))
    elif t == "DIVIDEND":
        if not sym or not b.importo:
            raise HTTPException(400, "DIVIDEND richiede simbolo e importo")
        act.update(amount=b.importo)
    else:
        if not b.importo:
            raise HTTPException(400, f"{t} richiede importo")
        act.update(symbol="", quantity=1, unitPrice=b.importo, amount=b.importo)
    return act


def describe(act: Dict[str, Any], name: str) -> str:
    t = act["activityType"]
    if t in ("BUY", "SELL"):
        what = (f"{'Acquisto' if t == 'BUY' else 'Vendita'} di {fmt.qty(act['quantity'])} {act['symbol']} a "
                f"{fmt.qty(act['unitPrice'])} {act['currency']} = {fmt.num(act['amount'], 2)} {act['currency']}")
    else:
        what = f"{t} {act.get('symbol') or ''} di {fmt.num(act['amount'], 2)} {act['currency']}".replace("  ", " ")
    fee = f", commissioni {fmt.num(act['fee'], 2)}" if act.get("fee") else ""
    return f"{what}{fee}, conto «{name}», data {act['date']}" + (f", nota «{act['comment']}»" if act.get("comment") else "")


@app.post("/operazioni/registra", operation_id="registra_operazione", **W,
          summary="Record ONE transaction in Wealthfolio (buy, sell, dividend, deposit…). Writes at once: the user confirms on the ERI approval card")
async def registra_operazione(body: OperazioneIn, w: Wealthfolio = Depends(wf_client)):
    accs, _ = await _wf_accounts(w)
    acc = next(a for a in accs if a["id"] == _wf_account(accs, body.conto)) if body.conto.strip() else None
    if acc is None:
        raise HTTPException(400, "conto obbligatorio")
    act = build_activity(body, acc, oggi())
    text = describe(act, acc.get("name") or acc["id"])
    checked = await w.check_import(act)
    first = checked[0] if checked else {}
    errs = [f"{k}: {', '.join(v)}" for k, v in (first.get("errors") or {}).items() if v]
    if errs or first.get("isValid") is False:
        return _text(f"NON registrata. Wealthfolio rifiuta: {text}\nErrori: " + "; ".join(errs or ["non valida"]))
    if first.get("duplicateOfId"):
        return _text(f"NON registrata: sembra un DOPPIONE di un'operazione già presente ({text}). "
                     "Controlla con cerca_operazioni.")
    warns = [f"{k}: {', '.join(v)}" for k, v in (first.get("warnings") or {}).items() if v]
    if body.conferma is False:
        return _text(f"ANTEPRIMA (conferma=false) — nulla è stato scritto.\n{text}"
                     + (f"\nAvvisi: {'; '.join(warns)}" if warns else "")
                     + "\nPer registrare richiama la stessa operazione, SENZA conferma: la conferma "
                       "dell'utente è la richiesta di approvazione di ERI.")
    send = dict(first) if first else act
    send.update({"accountId": act["accountId"], "isDraft": False})
    res = await w.do_import(send)
    s = res.get("summary") or {}
    if int(s.get("imported") or 0) < 1:
        return _text(f"NON registrata ({text}). Esito Wealthfolio: importate {s.get('imported', 0)}, "
                     f"doppioni {s.get('duplicates', 0)}, scartate {s.get('skipped', 0)}.")
    log.info("activity imported for an account (type %s)", act["activityType"])
    return _text(f"Registrata in Wealthfolio: {text}. (import {res.get('importRunId', '')})")


# ══ FLUSSI DI CASSA (movimenti bancari, sola lettura) ═════════════════════════

@app.get("/flussi/conti", operation_id="conti_bancari", **P,
         summary="The bank accounts you can see, personal or joint, with how fresh the data is")
async def conti_bancari(request: Request, who: Caller = Depends(persona)):
    _, mine = _conti(who)
    fresh = await _source(request).freshness([c.id for c in mine])
    by: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for f in fresh:
        by[f["wealthfolio_account_id"]].append(f)
    t = oggi()
    rows = []
    for c in mine:
        fs = by.get(c.id, [])
        last = max((f["last"] for f in fs), default=None)
        n = sum(int(f["n"]) for f in fs)
        lag = (t - last).days if last else None
        flag = "⚠ nessun dato" if last is None else ("⚠ fermo" if lag > 14 else "ok")
        rows.append([c.nome, c.tipo, n, str(min((f["first"] for f in fs), default="—")), str(last or "—"),
                     f"{lag} gg" if lag is not None else "—", len(fs), flag])
    return _text(fmt.table(["Conto", "Tipo", "Movimenti", "Dal", "Ultimo", "Ritardo", "Fonti", "Stato"], rows)
                 + "\n\n«fermo» = nessun movimento da più di 14 giorni: conto inattivo oppure feed bancario "
                   "interrotto (consenso non rinnovato). Più fonti = storico + ricollegamenti (i doppioni sono "
                   "scartati in automatico).")


def _ambito_txs(txs: List[Tx], ambito: str, conti: Dict[str, scopes.Conto], conto: str) -> List[Tx]:
    return cashflow.filtra(txs, _ambito(ambito), _conto_id(conti, conto))


@app.get("/flussi/mensile", operation_id="flussi_mensili", **P,
         summary="Income, spending, net, invested and savings rate month by month")
async def flussi_mensili(request: Request, dal: str = Query("", description="YYYY-MM; empty = 12 months ago"),
                         al: str = Query("", description="YYYY-MM; empty = current month"),
                         ambito: str = Query("tutti", description="tutti|personale|cointestato"),
                         conto: str = Query(""), who: Caller = Depends(persona)):
    d, a = _period(dal, al, 12)
    txs, stats, conti_ = await _load_txs(request, who, d, a)
    txs = _ambito_txs(txs, ambito, conti_, conto)
    ms = cashflow.monthly(txs, d.strftime("%Y-%m"), a.strftime("%Y-%m"))
    rows, prev = [], None
    for m in ms:
        delta = fmt.pct(m["uscite"] / prev - 1, 0, True) if prev else "—"
        rows.append([m["mese"], fmt.eur(m["entrate"]), fmt.eur(m["uscite"]), fmt.eur(m["netto"]),
                     fmt.eur(m["investito"]), fmt.pct(m["tasso_risparmio"], 0) if m["tasso_risparmio"] is not None else "—",
                     delta, m["n"]])
        prev = m["uscite"] or None
    full = [m for m in ms if m["mese"] != oggi().strftime("%Y-%m") and m["n"]]
    tot = cashflow.totals(txs)
    head = (f"Periodo {d} → {a}, ambito {ambito}. Totale entrate {fmt.eur(tot['entrate'])}, uscite "
            f"{fmt.eur(tot['uscite'])}, netto {fmt.eur(tot['entrate'] - tot['uscite'])}, investito "
            f"{fmt.eur(tot['investito'])}.")
    if full:
        inc = sum(m["entrate"] for m in full) / len(full)
        out = sum(m["uscite"] for m in full) / len(full)
        head += (f" Media sui {len(full)} mesi completi: entrate {fmt.eur(inc)}, uscite {fmt.eur(out)}, "
                 f"risparmio {fmt.pct((inc - out) / inc if inc else 0, 0)}.")
    return _text(fmt.lines(head, "", fmt.table(["Mese", "Entrate", "Uscite", "Netto", "Investito", "Risparmio",
                                                "Δ uscite", "Mov."], rows), "", _note(stats, txs),
                           "Il mese corrente è parziale." if a >= oggi().replace(day=1) else ""))


@app.get("/flussi/categorie", operation_id="spese_per_categoria", **P,
         summary="Spending by category in the period, compared with the previous period of equal length")
async def spese_per_categoria(request: Request, dal: str = Query("", description="empty = 3 months ago"),
                              al: str = Query(""), ambito: str = Query("tutti"), conto: str = Query(""),
                              who: Caller = Depends(persona)):
    d, a = _period(dal, al, 3)
    span = (a - d).days + 1
    pd, pa = d - timedelta(days=span), d - timedelta(days=1)
    txs, stats, conti_ = await _load_txs(request, who, pd, a)
    txs = _ambito_txs(txs, ambito, conti_, conto)
    now = cashflow.by_category(t for t in txs if t.date >= d)
    before = cashflow.by_category(t for t in txs if t.date < d)
    tot = sum(now.values()) or 1.0
    rows = [[k, fmt.eur(v), fmt.pct(v / tot), fmt.eur(before.get(k, 0)),
             fmt.pct(v / before[k] - 1, 0, True) if before.get(k) else "nuova"]
            for k, v in sorted(now.items(), key=lambda x: -x[1])]
    head = (f"Uscite {d} → {a} (ambito {ambito}): {fmt.eur(sum(now.values()))} "
            f"vs {fmt.eur(sum(before.values()))} nel periodo precedente ({pd} → {pa}).")
    return _text(fmt.lines(head, "", fmt.table(["Categoria", "Spesa", "%", "Prima", "Δ"], rows), "",
                           _note(stats, [t for t in txs if t.date >= d]),
                           "Categorie da regole sulle descrizioni bancarie: «Carta di credito (saldo)» è il saldo "
                           "mensile di una carta il cui dettaglio non è nel feed."))


@app.get("/flussi/esercenti", operation_id="top_esercenti", **P,
         summary="Merchants/counterparties with the most spending (or most income) in the period")
async def top_esercenti(request: Request, dal: str = Query("", description="empty = 12 months ago"), al: str = Query(""),
                        ambito: str = Query("tutti"), entrate: bool = Query(False, description="true = who you receive from"),
                        limite: int = Query(15, ge=1, le=40), who: Caller = Depends(persona)):
    d, a = _period(dal, al, 12)
    txs, stats, conti_ = await _load_txs(request, who, d, a)
    txs = _ambito_txs(txs, ambito, conti_, "")
    top = cashflow.top_merchants(txs, limite, entrate)
    if not top:
        return _text("Nessun movimento nel periodo.")
    return _text(f"{'Entrate' if entrate else 'Spese'} per controparte, {d} → {a}:\n\n"
                 + fmt.table(["Controparte", "Totale", "Volte", "Media", "Categoria"],
                             [[m, fmt.eur(v), n, fmt.eur(v / n), c] for m, v, n, c in top]))


@app.get("/flussi/ricorrenti", operation_id="abbonamenti_ricorrenti", **P,
         summary="Subscriptions and recurring payments: frequency, amount, yearly cost, next charge")
async def abbonamenti_ricorrenti(request: Request, mesi: int = Query(13, ge=3, le=36),
                                 ambito: str = Query("tutti"), solo_attivi: bool = Query(True),
                                 who: Caller = Depends(persona)):
    t = oggi()
    d = _month_start(t, mesi - 1)
    txs, stats, conti_ = await _load_txs(request, who, d, t)
    txs = _ambito_txs(txs, ambito, conti_, "")
    rec = [r for r in cashflow.recurring(txs, t) if r["attivo"] or not solo_attivi]
    if not rec:
        return _text("Nessun pagamento ricorrente riconosciuto.")
    annual = sum(r["annuo"] for r in rec if r["attivo"])
    rows = [[r["esercente"], r["categoria"], r["frequenza"], fmt.eur(r["importo"], 2) + ("" if r["fisso"] else " ~"),
             fmt.eur(r["annuo"]), r["volte"], str(r["ultimo"]), str(r["prossimo"]) if r["attivo"] else "—",
             ("attivo" if r["attivo"] else "cessato?") + (" · comune" if r["cointestato"] else "")]
            for r in rec[:40]]
    return _text(f"{len(rec)} ricorrenti; costo annuo stimato di quelli attivi: {fmt.eur(annual)} "
                 f"({fmt.eur(annual / 12)}/mese).\n\n"
                 + fmt.table(["Esercente", "Categoria", "Frequenza", "Importo", "Annuo", "Volte", "Ultimo",
                              "Prossimo", "Stato"], rows)
                 + "\n\n«~» = importo variabile (mediana). Mutuo e assicurazioni compaiono qui: non sono "
                   "abbonamenti da tagliare, ma costi fissi da rinegoziare.")


@app.get("/flussi/anomalie", operation_id="spese_anomale", **P,
         summary="Recent unusual expenses compared with the history of their category")
async def spese_anomale(request: Request, giorni: int = Query(60, ge=7, le=365),
                        soglia: float = Query(100, ge=0, description="importo minimo in €"),
                        ambito: str = Query("tutti"), who: Caller = Depends(persona)):
    t = oggi()
    dal = t - timedelta(days=giorni)
    txs, stats, conti_ = await _load_txs(request, who, _month_start(dal, 12), t)
    txs = _ambito_txs(txs, ambito, conti_, "")
    an = cashflow.anomalies(txs, dal, soglia)
    if not an:
        return _text(f"Nessuna spesa anomala negli ultimi {giorni} giorni (soglia {fmt.eur(soglia)}).")
    names = {c.id: c.nome for c in conti_.values()}
    return _text(fmt.table(["Data", "Importo", "Esercente", "Categoria", "Conto", "Perché"],
                           [[str(x["tx"].date), fmt.eur(-x["tx"].amount, 2), fmt.short(x["tx"].merchant, 24),
                             x["tx"].categoria, fmt.short(names.get(x["tx"].account), 16), x["perche"]] for x in an[:25]]))


@app.get("/flussi/movimenti", operation_id="cerca_movimenti", **P,
         summary="Search bank transactions by text, category, amount, period, account")
async def cerca_movimenti(request: Request, testo: str = Query(""), categoria: str = Query(""),
                          dal: str = Query("", description="empty = 3 months ago"), al: str = Query(""),
                          minimo: Optional[float] = Query(None, description="minimum absolute amount"),
                          massimo: Optional[float] = Query(None), ambito: str = Query("tutti"), conto: str = Query(""),
                          limite: int = Query(40, ge=1, le=100), who: Caller = Depends(persona)):
    d, a = _period(dal, al, 3)
    txs, stats, conti_ = await _load_txs(request, who, d, a)
    txs = _ambito_txs(txs, ambito, conti_, conto)
    q, c = cashflow.fold(testo), categoria.strip().lower()
    hits = [t for t in txs if (not q or q in cashflow.fold(t.desc) or q in t.merchant)
            and (not c or c in t.categoria.lower())
            and (minimo is None or abs(t.amount) >= minimo) and (massimo is None or abs(t.amount) <= massimo)]
    if not hits:
        return _text("Nessun movimento trovato.")
    names = {x.id: x.nome for x in conti_.values()}
    s = sum(t.amount for t in hits)
    rows = [[str(t.date), fmt.eur(t.amount, 2), fmt.short(t.desc, 46), t.categoria, fmt.short(names.get(t.account), 16)]
            for t in sorted(hits, key=lambda t: t.date, reverse=True)[:limite]]
    return _text(f"{len(hits)} movimenti, somma {fmt.eur(s, 2)}.\n\n"
                 + fmt.table(["Data", "Importo", "Descrizione", "Categoria", "Conto"], rows))


# ══ SCENARI (aritmetica con ipotesi esplicite) ════════════════════════════════

def _frac(x: float) -> float:
    """Percent parameters are always percent: 7 -> 0.07, 0.2 -> 0.002."""
    return (x or 0.0) / 100


@app.get("/scenari/pac", operation_id="simula_pac", **P,
         summary="Simulate an accumulation plan (PAC/DCA): paid in, nominal and real value year by year")
async def simula_pac(mensile: float = Query(..., ge=0), anni: int = Query(..., ge=1, le=60),
                     rendimento: float = Query(..., description="assumed gross annual %, e.g. 6"),
                     capitale: float = Query(0, ge=0), costi: float = Query(0.2, description="annual % (TER), e.g. 0.2"),
                     inflazione: float = Query(2, description="annual %"),
                     crescita_versamento: float = Query(0, description="annual % increase of the instalment"),
                     who: Caller = Depends(persona)):
    rows = scenari.pac(capitale, mensile, anni, _frac(rendimento), _frac(costi),
                       _frac(inflazione), _frac(crescita_versamento))
    pick = [r for r in rows if r["anno"] in (1, 3, 5) or r["anno"] % 5 == 0 or r["anno"] == anni]
    end = rows[-1]
    return _text(f"Ipotesi: {fmt.eur(capitale)} iniziali + {fmt.eur(mensile)}/mese per {anni} anni, rendimento "
                 f"{fmt.pct(_frac(rendimento))} lordo, costi {fmt.pct(_frac(costi), 2)}, inflazione "
                 f"{fmt.pct(_frac(inflazione))}. Rendimento costante = semplificazione: "
                 "i mercati reali oscillano (sequenza dei rendimenti).\n\n"
                 + fmt.table(["Anno", "Versato", "Valore", "Valore reale", "Guadagno"],
                             [[r["anno"], fmt.eur(r["versato"]), fmt.eur(r["valore"]), fmt.eur(r["reale"]),
                               fmt.eur(r["guadagno"])] for r in pick])
                 + f"\n\nA fine piano: {fmt.eur(end['valore'])} nominali ≈ {fmt.eur(end['reale'])} di oggi; "
                   f"tasse sulle plusvalenze NON incluse.")


@app.get("/scenari/fire", operation_id="simula_fire", **P,
         summary="Years to financial independence (FIRE) with a withdrawal rule, in today's euros")
async def simula_fire(patrimonio: float = Query(..., ge=0, description="capital invested today"),
                      risparmio_annuo: float = Query(..., ge=0), spesa_annua: float = Query(..., gt=0),
                      rendimento_reale: float = Query(4, description="annual %, net of inflation and costs"),
                      prelievo: float = Query(3.5, description="% sustainable withdrawal, e.g. 3.5"),
                      who: Caller = Depends(persona)):
    r = scenari.fire(patrimonio, risparmio_annuo, spesa_annua, _frac(rendimento_reale), _frac(prelievo))
    marks = [(i, v) for i, v in enumerate(r["path"]) if i % 5 == 0 or i == len(r["path"]) - 1]
    res = (f"indipendenza in **{r['anni']} anni**" if r["anni"] is not None
           else "obiettivo NON raggiunto in 60 anni con queste ipotesi")
    return _text(f"Obiettivo = spesa {fmt.eur(spesa_annua)} / prelievo {fmt.pct(_frac(prelievo))} = "
                 f"{fmt.eur(r['obiettivo'])}. Con {fmt.eur(patrimonio)} investiti, {fmt.eur(risparmio_annuo)}/anno di "
                 f"risparmio e {fmt.pct(_frac(rendimento_reale))} reale: {res}.\n\n"
                 + fmt.table(["Anno", "Capitale (€ di oggi)"], [[i, fmt.eur(v)] for i, v in marks])
                 + "\n\nIpotesi semplici: rendimento costante, nessuna tassa, nessuna pensione pubblica, spesa fissa. "
                 + _env_note("FINANCE_FIRE_NOTE", "Considera anche la pensione pubblica futura e la tassazione dei "
                                                  "prelievi nel tuo paese di residenza."))


def _kv(s: str, what: str) -> Dict[str, float]:
    out: Dict[str, float] = {}
    for part in (s or "").split(","):
        if not part.strip():
            continue
        k, sep, v = part.partition("=")
        try:
            out[k.strip()] = float(v.strip().replace("%", ""))
        except ValueError:
            raise HTTPException(400, f"{what}: formato «Azioni=70,Obbligazioni=20,Liquidità=10»") from None
        if not sep or not k.strip():
            raise HTTPException(400, f"{what}: formato «Azioni=70,Obbligazioni=20,Liquidità=10»")
    return out


@app.get("/scenari/ribilanciamento", operation_id="simula_ribilanciamento", **P,
         summary="Trades to get back to a target allocation (also with new contributions only)")
async def simula_ribilanciamento(target: str = Query(..., description="e.g. Equity=70,Fixed Income=20,Cash=10"),
                                 attuale: str = Query("", description="e.g. Equity=50000,Cash=20000; empty = asset classes from Wealthfolio"),
                                 nuovo: float = Query(0, ge=0, description="new cash to invest"),
                                 solo_acquisti: bool = Query(False, description="true = niente vendite"),
                                 commissione_pct: float = Query(0, ge=0, le=5, description="broker fee, % of each trade"),
                                 commissione_fissa: float = Query(0, ge=0, description="fixed fee per trade, in the account currency"),
                                 quota_plusvalenza_pct: float = Query(0, ge=0, le=100, description="share of each SOLD amount that is taxable gain, %"),
                                 aliquota_pct: float = Query(0, ge=0, le=60, description="tax rate on the gain, % (see tax_wrapper_info)"),
                                 w: Optional[Wealthfolio] = Depends(wf_facoltativo)):
    tgt = _kv(target, "target")
    cur = _kv(attuale, "attuale")
    src = "indicata"
    if not cur:
        if w is None:
            raise HTTPException(400, "manca 'attuale' e Wealthfolio non è collegato")
        al = await w.allocations()
        cur = {n: v for n, v, _ in portfolio.alloc_rows(al.get("assetClasses") or {})}
        src = "Wealthfolio (classi di attivo)"
    if not cur and not nuovo:
        return _text("Niente da ribilanciare: allocazione attuale vuota.")
    rows = scenari.ribilancia(cur, tgt, nuovo, solo_acquisti)
    costs = scenari.costi_ribilanciamento(rows, commissione_pct, commissione_fissa, quota_plusvalenza_pct, aliquota_pct)
    cost_note = ""
    if costs["operazioni"] and (commissione_pct or commissione_fissa or aliquota_pct):
        cost_note = (f"\n\nCosti stimati ({costs['operazioni']} operazioni, movimentato {fmt.eur(costs['movimentato'])}): "
                     f"commissioni {fmt.eur(costs['commissioni'], 2)}, imposte su vendite {fmt.eur(costs['imposte'], 2)}, "
                     f"totale **{fmt.eur(costs['totale'], 2)}** ({fmt.pct(costs['pct_movimentato'], 2)} del movimentato). "
                     "Ipotesi tue: la quota di plusvalenza va stimata dal prezzo medio di carico.")
    return _text(f"Allocazione attuale: {src}. Nuova liquidità {fmt.eur(nuovo)}"
                 + (" (solo acquisti)" if solo_acquisti else "") + ".\n\n"
                 + fmt.table(["Classe", "Attuale", "Peso", "Target", "Operazione", "Dopo", "Peso dopo"],
                             [[r["classe"], fmt.eur(r["attuale"]), fmt.pct(r["peso_attuale"]), fmt.pct(r["target"]),
                               ("compra " if r["operazione"] >= 0 else "vendi ") + fmt.eur(abs(r["operazione"])),
                               fmt.eur(r["dopo"]), fmt.pct(r["peso_dopo"])] for r in rows])
                 + cost_note + "\n\n" + _env_note("FINANCE_REBALANCE_NOTE",
                                      "Prima di vendere: tasse sulle plusvalenze e contenitore (in alcuni contenitori "
                                      "agevolati vendere al loro interno non è tassato; in un conto titoli ordinario sì). "
                                      "Ribilanciare con i nuovi versamenti evita costi e tasse."))


@app.get("/scenari/fondo-emergenza", operation_id="fondo_emergenza", **P,
         summary="How many months of spending the cash covers, on the real average spending of the last 12 months")
async def fondo_emergenza(request: Request, mesi_obiettivo: int = Query(6, ge=1, le=24),
                          liquidita: Optional[float] = Query(None, description="empty = cash from Wealthfolio"),
                          ambito: str = Query("tutti"), who: Caller = Depends(persona),
                          w: Optional[Wealthfolio] = Depends(wf_facoltativo)):
    t = oggi()
    a = t.replace(day=1) - timedelta(days=1)
    d = _month_start(a, 11)
    txs, stats, conti_ = await _load_txs(request, who, d, a)
    txs = _ambito_txs(txs, ambito, conti_, "")
    ms = [m for m in cashflow.monthly(txs, d.strftime("%Y-%m"), a.strftime("%Y-%m")) if m["n"]]
    if not ms:
        return _text("Nessun movimento negli ultimi 12 mesi completi: impossibile stimare la spesa.")
    spesa = sum(m["uscite"] for m in ms) / len(ms)
    src = "indicata"
    if liquidita is None:
        if w is None:
            raise HTTPException(400, "indica 'liquidita' oppure collega Wealthfolio")
        liquidita = portfolio.f(((await w.current()).get("summary") or {}).get("cashBalanceBase"))
        src = "Wealthfolio (somma dei conti liquidità: verifica che i saldi siano allineati)"
    cop = liquidita / spesa if spesa else 0
    target = spesa * mesi_obiettivo
    verdict = ("coperto" if liquidita >= target else f"mancano {fmt.eur(target - liquidita)}")
    return _text(f"Spesa media mensile ({len(ms)} mesi completi, ambito {ambito}): {fmt.eur(spesa)}. "
                 f"Liquidità {fmt.eur(liquidita)} ({src}) = **{fmt.num(cop, 1)} mesi** di spese. "
                 f"Obiettivo {mesi_obiettivo} mesi = {fmt.eur(target)}: {verdict}. Il di più oltre l'obiettivo "
                 "è liquidità che perde contro l'inflazione: valuta libretti/Livret A o investimento.")


# ── market and advisory tools (read-only; provider layer in finance_agent/market) ──
from .market import api as _market_api  # noqa: E402

_market_api.register(app, sys.modules[__name__])


# ── a lean OpenAPI document ──────────────────────────────────────────────────

def _strip(node: Any) -> Any:
    if isinstance(node, dict):
        return {k: _strip(v) for k, v in node.items() if k != "title" or not isinstance(v, str)}
    if isinstance(node, list):
        return [_strip(x) for x in node]
    return node


def _depends_on(dep: Any, target: Callable[..., Any]) -> bool:
    return any(d.call is target or _depends_on(d, target) for d in dep.dependencies)


def connector_optional_ops() -> set:
    """operationIds that work WITHOUT the caller's Wealthfolio: every route
    whose dependency tree lacks `wf_client` (derived, never listed by hand)."""
    routes = [r for r in app.routes if isinstance(r, APIRoute) and r.include_in_schema and r.operation_id]
    return {r.operation_id for r in routes if not _depends_on(r.dependant, wf_client)}


CONNECTOR_OPTIONAL = {"connector": "optional"}
DECLARATION = {"connectors": ["wealthfolio"]}


def lean_openapi() -> Dict[str, Any]:
    if app.openapi_schema:
        return app.openapi_schema
    doc = get_openapi(title=app.title, version=app.version, description=app.description, routes=app.routes)
    optional = connector_optional_ops()
    for item in doc.get("paths", {}).values():
        for op in item.values():
            if isinstance(op, dict):
                op.get("responses", {}).pop("422", None)
                if op.get("operationId") in optional:
                    op["x-second-brain"] = dict(CONNECTOR_OPTIONAL)
    comps = doc.get("components", {}).get("schemas", {})
    for k in ("HTTPValidationError", "ValidationError"):
        comps.pop(k, None)
    info = doc["info"]
    doc = _strip(doc)
    doc["info"] = info
    doc["x-second-brain"] = dict(DECLARATION)
    app.openapi_schema = doc
    return doc


app.openapi = lean_openapi  # type: ignore[method-assign]

__all__ = ["app", "MemorySource"]
