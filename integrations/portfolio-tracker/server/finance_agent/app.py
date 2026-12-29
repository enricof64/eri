# SPDX-License-Identifier: MPL-2.0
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

import json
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

from . import accesslog, cashflow, fmt, identity, portfolio, purchases, scenari, scopes, wfmcp, wfswitch
from .cashflow import Tx
from .identity import Caller
from .native import legacy_ops, wfexport
from .native.rawcrypto import RawLedgerUnavailable
from .native.store import StoreError as native_store_error
from .purchases import PurchaseError
from .txsource import MemorySource, PgSource, SourceError, dsn_from_env
from .wealthfolio import NoQuoteError, Wealthfolio, WealthfolioError
from .wfmcp import WfMcp

log = logging.getLogger("finance-agent")

async def _bind_scopes(request: Request) -> None:
    from .native import wiring as native_wiring
    await native_wiring.bind_scopes(request)
    await native_wiring.bind_source_choice(request)         # SPEC §937: the stored per-person source, once per request


app = FastAPI(title="ERI Finance", version="1.0.0", dependencies=[Depends(_bind_scopes)],
              description="ERI's financial analyst: net worth and investments (Wealthfolio), cash flows from bank accounts, simulations.",
              docs_url=None, redoc_url=None)
accesslog.install()                                                 # no query string, no body in any access log line (docs/operate/finance-native.md)
app.add_middleware(accesslog.AccessLogMiddleware)


def _tz() -> ZoneInfo:
    try:
        return ZoneInfo(os.environ.get("TZ") or "UTC")
    except Exception:  # noqa: BLE001
        return ZoneInfo("UTC")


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


async def _native_input(request: Request, who: Caller, fn: Callable[..., Any]) -> Any:
    """A default input (cash, asset classes) from the person's native ledger; 410 «source is off» when there is none."""
    from .view import routes as view_routes
    from .view.adapters import AdapterError
    ad = view_routes._provider(request, who, None)
    try:
        return await fn(ad, oggi())
    except AdapterError as e:
        raise HTTPException(400, str(e)) from None


async def _twin(request: Request, who: Caller, fn: Callable[..., Any], *args: Any) -> PlainTextResponse:
    """The native twin of a legacy read (wrapper source off): the same text, from the person's own ledger through the view contract.
    `_provider` answers 410 «source is off» when this person has no native ledger to read."""
    from .view import routes as view_routes
    from .view.adapters import AdapterError
    ad = view_routes._provider(request, who, None)
    try:
        return _text(await fn(ad, oggi(), *args))
    except AdapterError as e:
        raise HTTPException(400, str(e)) from None


@app.exception_handler(WealthfolioError)
async def _wf_error(_: Request, e: WealthfolioError):
    status = e.status if 400 <= e.status < 600 else 502
    return JSONResponse({"detail": e.message}, status_code=status)


@app.exception_handler(SourceError)
async def _src_error(_: Request, e: SourceError):
    return JSONResponse({"detail": str(e)}, status_code=503)


@app.exception_handler(RawLedgerUnavailable)
async def _raw_unavailable(_: Request, e: RawLedgerUnavailable):
    """SPEC §925: a missing or wrong key file stops the raw ledger and what needs it, with a stable code; every other route
    (wrapper, native reads, health) is untouched. The message never carries a key, a row or a payload."""
    return JSONResponse({"detail": e.message, "code": e.code}, status_code=503)


from . import addon as _addon  # noqa: E402  the add-on manifest, /.well-known/eri-addon.json (SPEC «Add-on manifest»)
app.include_router(_addon.router)


@app.get("/health", include_in_schema=False)
async def health() -> Dict[str, str]:
    """`wf_mcp`: off | on | unreadable (FINANCE_WF_MCP_TOKEN_FILE is set but the file cannot be read: REST is used, loudly)."""
    return {"ok": "yes", "wf_mcp": wfmcp.token_status()}


# ── dependencies ─────────────────────────────────────────────────────────────

async def persona(request: Request) -> Caller:
    """The caller (service key + broker identity): EVERY operation."""
    return identity.identify(request)


def default_wf_factory(base: str, password: str) -> Wealthfolio:
    """The caller's Wealthfolio; with the native MCP token bound to THIS instance (FINANCE_WF_MCP_TOKEN_FILE) its writes go through
    Wealthfolio's own prepare/commit tools, otherwise through REST (SPEC §879)."""
    url = wfmcp.native_url(base)
    return Wealthfolio(base, password, mcp=WfMcp(url, wfmcp.token_from_env()) if url else None)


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
    if w is None and not wfswitch.enabled():
        op = getattr(request.scope.get("route"), "operation_id", "") or ""
        if op in legacy_ops.NATIVE_TWINS:           # answered from the native ledger by the handler (`w is None`)
            yield None  # type: ignore[misc]
            return
        raise HTTPException(410, wfswitch.SOURCE_OFF + ". " + (legacy_ops.obsolete_text(op) if op in legacy_ops.OBSOLETE else
                            "This operation read that source; use the native Finance tools and views instead"))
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
    from .native import wiring as native_wiring
    ns = native_wiring.get_store(request)           # None unless FINANCE_NATIVE_ENABLED (SPEC §904)
    return native_wiring.CompositeSource(src, ns) if ns is not None else src


_RULES: Dict[str, Any] = {}


def _rules() -> List[cashflow.Regola]:
    key = os.environ.get("FINANCE_CATEGORIES_FILE", "")
    if key not in _RULES:
        _RULES.clear()
        _RULES[key] = cashflow.load_rules()
    return _RULES[key]


_SEC: Dict[str, Any] = {}


def _sec_rx() -> Any:
    key = os.environ.get("FINANCE_LINK_RULES_FILE", "")
    if key not in _SEC:
        _SEC.clear()
        _SEC[key] = cashflow.securities_rx()
    return _SEC[key]


def reset_caches() -> None:
    _RULES.clear()
    _SEC.clear()
    identity.reset()


def _conti(who: Caller) -> Tuple[scopes.Scopes, List[scopes.Conto]]:
    sc = scopes.load()
    mine = sc.per(who.user)
    if not mine and scopes.store_down():
        raise HTTPException(503, "the native store is not available")
    if not mine:
        raise HTTPException(403, f"nessun conto bancario abilitato per {who.user}: l'amministratore deve "
                                 "assegnarli nel file degli ambiti (FINANCE_SCOPES_FILE). Nulla è stato letto.")
    return sc, mine


async def _load_txs(request: Request, who: Caller, dal: date, al: date, overlay: bool = True, pairs: bool = True, force_pairs: bool = False) -> Tuple[List[Tx], Dict[str, int], Dict]:
    sc, mine = _conti(who)
    conti = {c.id: c for c in mine}
    rows = await _source(request).transactions(list(conti), dal, al)
    from .plan import runtime as plan_runtime
    plan_on = await plan_runtime.is_on(request, who.user, "TRANSFERS")      # SPEC 943: master flag + FINANCE_PLAN_TRANSFERS + the person's switch
    txs, stats = cashflow.normalize(rows, conti, _rules(), sc.nomi_di(who.user), _sec_rx(), pair=not plan_on)
    if plan_on and overlay:
        from .plan import loaders, transfer_service
        try:
            from .books import allocated_cents
            txs = await transfer_service.overlay(await loaders.link_store(request), who.user, txs, await allocated_cents(request, who.user))
            stats["trasferimenti_abbinati"] = sum(1 for t in txs if t.categoria == cashflow.TRANSFER_CAT) // 2
        except native_store_error:                      # the overlay store is down: fall back to the greedy pairing, never a broken screen
            txs, stats["trasferimenti_abbinati"] = cashflow.pair_transfers(txs)
    # CF1b (cashflow 24.1): own-to-own transfers are neither spend nor income. `force_pairs` is for a cash-flow read route that is already gated (CF3 occurrences,
    # CF4 reserves): it must leave internal transfers out of its totals even when only its own part of the layer is on, not the ROLES one.
    if overlay and pairs and (force_pairs or await plan_runtime.cashflow_on(request, who.user, "ROLES")):
        txs = await _own_pairs_overlay(request, who, txs, dal, al, plan_on)
    if await plan_runtime.is_on(request, who.user, "RULES"):          # SPEC 943.6: own category > rules > merchant definition
        from .plan import category_overlay, ops_rules, registry
        try:
            subs = (await plan_runtime.store(request, "subs", registry.FACTORIES["subs"])
                    if await plan_runtime.is_on(request, who.user, "SUBSCRIPTIONS") else None)
            txs = await category_overlay.apply(txs, who.user, await plan_runtime.store(request, "rules", registry.FACTORIES["rules"]), subs)
        except native_store_error:
            pass                                          # the rule store is down: the feed's own categories, never a broken screen
    return txs, stats, conti


async def _own_pairs_overlay(request: Request, who: Caller, txs: List[Tx], dal: date, al: date, links_applied: bool) -> List[Tx]:
    """With the cash-flow layer on: the person's CONFIRMED links reach every number even while the transfers feature is off (the one filter), and the
    unambiguous own-to-own pairs are retagged the same way. The pairs are proposed on a WIDER raw range (the other leg and any competitor are a few days
    away, maybe in the next month), so a pair is neutral in every window that shows one of its legs and a candidate set is ambiguous the same way in a
    month view and in a year view. A store that is down leaves the rows as they are, never a broken screen."""
    from datetime import timedelta
    from .plan import cashflow_pairs, loaders, registry, runtime
    from .plan.cashflow_period import PAIR_MAX_WINDOW
    from .plan.types import tx_ids
    try:
        links, roles = await loaders.link_store(request), await runtime.store(request, "roles", registry.FACTORIES["roles"])
        if not links_applied:
            from .plan import filters
            txs = filters.exclude_transfers(txs, await links.links(who.user, ("auto", "confirmed")), tx_ids(txs))
        pad = timedelta(days=2 * PAIR_MAX_WINDOW)
        wide, _s, _c = await _load_txs(request, who, dal - pad, al + pad, overlay=False)
        return await cashflow_pairs.overlay(links, roles, who.user, txs, await loaders.accounts_of(request, who.user), oggi(), wide=wide)
    except native_store_error:
        return txs


def _month_start(d: date, back: int = 0) -> date:
    y, m0 = divmod(d.year * 12 + d.month - 1 - back, 12)         # divmod wraps the year both ways: December + 1 is January
    if not 1 <= y <= 9999:
        raise ValueError("month out of range")
    return date(y, m0 + 1, 1)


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
    if stats.get("valuta_diversa"):
        bits.append(f"{stats['valuta_diversa']} movimenti in valuta diversa da {cashflow.BASE_CURRENCY} esclusi dai totali (nessuna conversione)")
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
         summary="Net worth today: assets by category, liabilities, cash vs invested, currencies. Where enabled it also lists each "
                 "manually valued asset one by one (each property, vehicle, watch) with value and date, and the liabilities with what "
                 "is owed; `cerca` (garage, mortgage, watch) returns just the matching items. The category lines fold items together.")
async def patrimonio(request: Request, who: Caller = Depends(persona), cerca: str = Query("", max_length=60, description="part of an asset/liability name; empty = net worth plus every item"),
                     w: Wealthfolio = Depends(wf_client)):
    if w is None:                                   # FINANCE_WEALTHFOLIO_ENABLED=0: the native ledger answers
        return await _twin(request, who, legacy_ops.patrimonio)
    from .view import assets_routes                         # SPEC 922 slice 1: the per-asset detail, flag FINANCE_ASSETS_ENABLED
    cerca = cerca.strip()
    if cerca and assets_routes.enabled():
        return _text(await assets_routes.agent_block(w, oggi(), cerca))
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
    if assets_routes.enabled():
        out.append(await assets_routes.agent_block(w, oggi(), ""))
    return _text("\n\n".join(out))


@app.get("/patrimonio/storico", operation_id="storico_patrimonio", **W,
         summary="Net worth over time (by month/quarter/year) with net contributions and changes")
async def storico_patrimonio(request: Request, who: Caller = Depends(persona), dal: str = Query("", description="YYYY-MM-DD or YYYY-MM; empty = 24 months ago"),
                             al: str = Query("", description="empty = today"),
                             passo: str = Query("mese", description="granularity: mese | trimestre | anno (month | quarter | year)"),
                             w: Wealthfolio = Depends(wf_client)):
    if w is None:                                   # FINANCE_WEALTHFOLIO_ENABLED=0: the native ledger answers
        d, a = _period(dal, al, 24)
        return await _twin(request, who, legacy_ops.storico, d, a, passo)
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
async def conti(request: Request, who: Caller = Depends(persona), w: Wealthfolio = Depends(wf_client)):
    if w is None:                                   # FINANCE_WEALTHFOLIO_ENABLED=0: the native ledger answers
        return await _twin(request, who, legacy_ops.conti)
    accs, names = await _wf_accounts(w)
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
    neg = _negative_cash(cur)
    warn = (f"ATTENZIONE: liquidità negativa in {', '.join(str(names.get(x.get('accountId'), x.get('accountId'))) for x in neg)}: "
            "controlla_cassa dice perché.\n") if neg else ""
    return _text(warn + f"{len(accs)} conti; totale conti finanziari {fmt.eur(s.get('totalValueBase'))} "
                 f"(liquidità {fmt.eur(s.get('cashBalanceBase'))}, investito {fmt.eur(s.get('investmentMarketValueBase'))}).\n\n"
                 + fmt.table(["Conto", "Tipo", "Contenitore", "Valuta", "Liquidità", "Investito", "Totale",
                              "Dati al", ""], rows))


def _negative_cash(cur: Dict[str, Any]) -> List[Dict[str, Any]]:
    return [x for x in cur.get("accounts") or [] if _num(x.get("cashBalanceBase", x.get("cashBalance"))) < -0.005]


_CASH_IN = ("DEPOSIT", "SELL", "DIVIDEND", "INTEREST")
_CASH_OUT = ("BUY", "WITHDRAWAL", "FEE", "TAX")


@app.get("/conti/controlla-cassa", operation_id="controlla_cassa", **W,
         summary="Accounts with NEGATIVE cash and the activities that caused it (fees on securities transfers, missing deposits)")
async def controlla_cassa(w: Wealthfolio = Depends(wf_client)):
    accs, names = await _wf_accounts(w)
    bad = _negative_cash(await w.current())
    if not bad:
        return _text("Nessun conto con liquidità negativa.")
    out = [f"{len(bad)} conti con liquidità negativa."]
    for x in bad:
        acc = x.get("accountId")
        rows = await w.activities(account=acc, limit=3000)
        tf = [a for a in rows if a.get("activityType") in _TRASFERIMENTI and _num(a.get("fee")) > 0]
        cin = sum(_num(a.get("amount")) for a in rows if a.get("activityType") in _CASH_IN)
        cout = sum(_num(a.get("amount")) + (_num(a.get("fee")) if a.get("activityType") == "BUY" else 0)
                   for a in rows if a.get("activityType") in _CASH_OUT)
        out += ["", f"{names.get(acc, acc)}: liquidità {fmt.num(_num(x.get('cashBalanceBase', x.get('cashBalance'))), 2)} €"]
        for a in tf:
            out.append(f"- commissione {fmt.num(_num(a.get('fee')), 2)} su {a.get('activityType')} {a.get('assetSymbol') or ''} del "
                       f"{_day(a)} (id {str(a.get('id'))[:8]}): senza gamba di cassa. Rimedio: modifica_operazione con "
                       "ripiega_commissioni=true")
        if cout > cin + 0.005:
            out.append(f"- entrate di cassa registrate {fmt.num(cin, 2)} contro uscite {fmt.num(cout, 2)} (acquisti, commissioni, "
                       f"prelievi): mancano versamenti? Se il denaro è uscito da un altro conto usa TRANSFER_IN, "
                       f"altrimenti registra il versamento")
    return _text("\n".join(out))


@app.get("/portafoglio/posizioni", operation_id="posizioni", **W,
         summary="Holdings (stocks/ETFs/funds) with value, weight, cost, gain/loss and concentration")
async def posizioni(request: Request, who: Caller = Depends(persona), conto: str = Query("", description="name or id of the account; empty = all"),
                    limite: int = Query(25, ge=1, le=60), w: Wealthfolio = Depends(wf_client)):
    if w is None:                                   # FINANCE_WEALTHFOLIO_ENABLED=0: the native ledger answers
        return await _twin(request, who, legacy_ops.posizioni, conto, limite)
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
async def allocazione(request: Request, who: Caller = Depends(persona), conto: str = Query("", description="name or id; empty = all"),
                      dimensione: str = Query("tutte", description="tutte|classi|regioni|settori|strumenti|valute|contenitori"),
                      w: Wealthfolio = Depends(wf_client)):
    if w is None:                                   # FINANCE_WEALTHFOLIO_ENABLED=0: the native ledger answers
        return await _twin(request, who, legacy_ops.allocazione, dimensione)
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
async def rendimento(request: Request, who: Caller = Depends(persona), conto: str = Query("", description="name or id; empty = all investment accounts"),
                     dal: str = Query("", description="YYYY-MM-DD; empty = from the start"),
                     al: str = Query("", description="empty = today"), w: Wealthfolio = Depends(wf_client)):
    if w is None:                                   # FINANCE_WEALTHFOLIO_ENABLED=0: the native ledger answers
        return await _twin(request, who, legacy_ops.rendimento, conto)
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
async def redditi(request: Request, who: Caller = Depends(persona), anni: int = Query(3, ge=1, le=15), w: Wealthfolio = Depends(wf_client)):
    if w is None:                                   # FINANCE_WEALTHFOLIO_ENABLED=0: the native ledger answers
        return await _twin(request, who, legacy_ops.redditi, anni)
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
async def costi(request: Request, who: Caller = Depends(persona), anni: int = Query(3, ge=1, le=15), w: Wealthfolio = Depends(wf_client)):
    if w is None:                                   # FINANCE_WEALTHFOLIO_ENABLED=0: the native ledger answers
        return await _twin(request, who, legacy_ops.costi, anni)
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
async def obiettivi(request: Request, who: Caller = Depends(persona), w: Wealthfolio = Depends(wf_client)):
    if w is None:                                   # FINANCE_WEALTHFOLIO_ENABLED=0: the native ledger answers
        return await _twin(request, who, legacy_ops.obiettivi)
    gs = await w.goals()
    if not gs:
        return _text("Nessun obiettivo in Wealthfolio. Proponine (fondo emergenza, casa, pensione) e "
                     "l'utente può crearli nell'app.")
    return _text(fmt.table(["Obiettivo", "Attuale", "Target", "Avanz.", "Scadenza", "Raggiunto"],
                           [portfolio.goal_line(g) for g in gs]))


@app.get("/operazioni", operation_id="cerca_operazioni", **W,
         summary="Cerca le operazioni registrate in Wealthfolio (acquisti, vendite, dividendi, versamenti…)")
async def cerca_operazioni(request: Request, who: Caller = Depends(persona), conto: str = Query(""), tipo: str = Query("", description="e.g. BUY, SELL, DIVIDEND, DEPOSIT"),
                           dal: str = Query(""), al: str = Query(""),
                           testo: str = Query("", description="symbol or text of the note"),
                           limite: int = Query(30, ge=1, le=100), w: Wealthfolio = Depends(wf_client)):
    if w is None:                                   # FINANCE_WEALTHFOLIO_ENABLED=0: the native ledger answers
        return await _twin(request, who, legacy_ops.cerca_operazioni, conto, tipo, _parse_day(dal), _parse_day(al, end=True), testo, limite)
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
           "COMMISSIONE": "FEE", "TAX": "TAX", "TASSA": "TAX",
           # securities that arrive from / leave for another account without a cash leg in THIS account
           "TRANSFER_IN": "TRANSFER_IN", "VERSAMENTO_TITOLI": "TRANSFER_IN",
           "TRANSFER_OUT": "TRANSFER_OUT", "PRELIEVO_TITOLI": "TRANSFER_OUT"}
_POSIZIONALI = ("BUY", "SELL", "TRANSFER_IN", "TRANSFER_OUT")     # carry symbol, quantity, unit price
_TRASFERIMENTI = ("TRANSFER_IN",)                                   # no cash leg here: a `fee` would be charged to this account's cash (TRANSFER_OUT keeps its fee: a real charge on the source)
OWN_TAG = "[ERI Finance]"            # in the comment of what these tools write: the only way to tell it from bank-imported rows


_STRUMENTI = {"BOND": "BOND", "EQUITY": "EQUITY", "ETF": "EQUITY", "FUND": "EQUITY"}   # Wealthfolio types seen live: EQUITY, BOND
_ISIN = re.compile(r"^[A-Z]{2}[A-Z0-9]{9}[0-9]$")
_MIC = re.compile(r"^[A-Z]{4}$")


class OperazioneIn(BaseModel):
    conto: str = Field(..., description="name or id of the Wealthfolio account")
    tipo: str = Field(..., description="BUY|SELL|DIVIDEND|DEPOSIT|WITHDRAWAL|INTEREST|FEE|TAX|TRANSFER_IN|TRANSFER_OUT. TRANSFER_IN = securities that ARRIVE from another broker (no cash involved). Securities paid with cash that left a BANK account: BUY with uscita_collegata")
    data: str = Field(..., description="YYYY-MM-DD")
    simbolo: str = Field("", description="ticker as in Wealthfolio (e.g. CW8.PA) or, for an instrument no provider covers "
                                         "(government bonds), its ISIN; for BUY/SELL/DIVIDEND")
    quantita: Optional[float] = Field(None, gt=0, description="units; for a bond the NOMINAL amount (e.g. 50000)")
    prezzo: Optional[float] = Field(None, gt=0, description="unit price; for a bond the price in % of nominal (e.g. 99.30)")
    importo: Optional[float] = Field(None, gt=0, description="for DIVIDEND/DEPOSIT/WITHDRAWAL/INTEREST/FEE/TAX")
    commissioni: float = Field(0, ge=0)
    uscita_collegata: str = Field("", description="BUY only, when the cash that paid for it LEFT ANOTHER ACCOUNT: auto = find that bank outflow, or its id "
                                                  "(cerca_uscita_collegata). The outflow becomes a linked internal transfer to this account (it stops "
                                                  "counting as spending) and the BUY fee absorbs accrued interest and rounding so the cash lands at 0. "
                                                  "Empty = paid with this account's own cash")
    valuta: str = Field("", description="empty = the account's currency")
    nota: str = Field("", max_length=300)
    strumento: str = Field("", description="BOND|EQUITY|ETF|FUND; empty = let Wealthfolio decide. Say BOND for bonds")
    quotazione: str = Field("auto", description="auto = market data, falling back to a manual price if no provider "
                                                "knows an ISIN or the instrument is a BOND; manuale = manual price from the start")
    borsa: str = Field("", description="MIC of the exchange to look an ISIN up on when no provider knows it (default XFRA, "
                                       "Borse Frankfurt, which prices bonds, ETFs and stocks; XETR also works)")
    prezzo_percentuale: Optional[bool] = Field(None, description="price is a % of nominal (bonds): the unit price recorded "
                                                                 "is prezzo/100 and the amount is nominal*prezzo/100. "
                                                                 "Empty = true for strumento BOND, false otherwise")
    fonte_prezzo: str = Field("", description="BUY/TRANSFER_IN of an instrument identified by ISIN: also bind it to an automatic price "
                                              "source after recording (auto = bf-isin-frac for a BOND, bf-isin otherwise; or bf-isin | "
                                              "bf-isin-frac). Empty = still automatic: if no quote arrives after the import, the source auto would pick is bound in the "
                                              "same write. nessuna = never bind (price source untouched)")
    conferma: Optional[bool] = Field(None, description="legacy, leave it out; false = dry run, writes nothing")


def _extras(b: OperazioneIn) -> Dict[str, Any]:
    """quoteMode/instrumentType to send with the activity; manual from the start only if asked."""
    st = b.strumento.strip().upper()
    if st and st not in _STRUMENTI:
        raise HTTPException(400, "strumento: BOND|EQUITY|ETF|FUND")
    if b.borsa.strip() and not _MIC.match(b.borsa.strip().upper()):
        raise HTTPException(400, "borsa: MIC di 4 lettere (es. XFRA, XETR)")
    q = (b.quotazione or "auto").strip().lower()
    if q not in ("auto", "manuale"):
        raise HTTPException(400, "quotazione: auto|manuale")
    out: Dict[str, Any] = {}
    if st:
        out["instrumentType"] = _STRUMENTI[st]
    if q == "manuale":
        out["quoteMode"] = "MANUAL"
    return out


def _is_pct(b: OperazioneIn) -> bool:
    return b.prezzo_percentuale if b.prezzo_percentuale is not None else b.strumento.strip().upper() == "BOND"


def fold_fees(act: Dict[str, Any], fees: float, quoted: float, pct: bool) -> None:
    """SPEC §875: on a TRANSFER_IN/OUT the fees never travel as `fee` (Wealthfolio would debit them from this account's cash, which
    has no leg to fund them); they go into unitPrice/amount so the cost basis carries them and the cash stays untouched."""
    qty = float(act["quantity"])
    total = round(qty * float(act["unitPrice"]) + fees, 6)
    act.update(fee=0, amount=total, unitPrice=round(total / qty, 8))
    said = f"quoted price {fmt.qty(quoted)}{'%' if pct else ''}, fees {fmt.num(fees, 2)} folded into the cost basis"
    c = str(act.get("comment") or "")
    act["comment"] = (c[:-len(OWN_TAG)].rstrip() + f" {said} {OWN_TAG}").strip() if c.endswith(OWN_TAG) else f"{c} {said}".strip()


def build_activity(b: OperazioneIn, account: Dict[str, Any], today: date) -> Dict[str, Any]:
    t = TIPI_OP.get(b.tipo.strip().upper())
    if not t:
        raise HTTPException(400, "tipo: BUY|SELL|DIVIDEND|DEPOSIT|WITHDRAWAL|INTEREST|FEE|TAX|TRANSFER_IN|TRANSFER_OUT")
    d = _parse_day(b.data)
    if d is None or d > today or d.year < 1990:
        raise HTTPException(400, "data mancante, futura o implausibile")
    sym = b.simbolo.strip().upper()
    ccy = (b.valuta or account.get("currency") or "EUR").strip().upper()
    act: Dict[str, Any] = {"accountId": account["id"], "date": d.isoformat(), "activityType": t, "currency": ccy,
                           "fee": b.commissioni, "comment": f"{b.nota.strip()} {OWN_TAG}".strip(), "isDraft": False, "isValid": True,
                           "symbol": sym}
    if t in _POSIZIONALI:
        if not sym or not b.quantita or not b.prezzo:
            raise HTTPException(400, f"{t} richiede simbolo, quantita e prezzo")
        unit = round(b.prezzo / 100, 8) if _is_pct(b) else b.prezzo          # a bond: 99,30 % of nominal = 0,993 per unit
        act.update(quantity=b.quantita, unitPrice=unit, amount=round(b.quantita * unit, 6))
        if t == "TRANSFER_IN" and b.commissioni:
            fold_fees(act, b.commissioni, b.prezzo, _is_pct(b))
        act.update(_extras(b))
    elif t == "DIVIDEND":
        if not sym or not b.importo:
            raise HTTPException(400, "DIVIDEND richiede simbolo e importo")
        act.update(amount=b.importo)
    else:
        if not b.importo:
            raise HTTPException(400, f"{t} richiede importo")
        act.update(symbol="", quantity=1, unitPrice=b.importo, amount=b.importo)
    return act


def describe(act: Dict[str, Any], name: str, pct: Optional[float] = None) -> str:
    t = act["activityType"]
    if t in _POSIZIONALI:
        verb = {"BUY": "Acquisto", "SELL": "Vendita", "TRANSFER_IN": "Titoli in ingresso (da altro conto)",
                "TRANSFER_OUT": "Titoli in uscita (verso altro conto)"}[t]
        if pct is not None:      # bond: nominal and % price, as the bank shows them
            what = (f"{verb} di nominale {fmt.qty(act['quantity'])} {act['symbol']} a {fmt.qty(pct)}% = "
                    f"{fmt.num(act['amount'], 2)} {act['currency']}")
        else:
            what = (f"{verb} di {fmt.qty(act['quantity'])} {act['symbol']} a "
                    f"{fmt.qty(act['unitPrice'])} {act['currency']} = {fmt.num(act['amount'], 2)} {act['currency']}")
    else:
        what = f"{t} {act.get('symbol') or ''} di {fmt.num(act['amount'], 2)} {act['currency']}".replace("  ", " ")
    fee = f", commissioni {fmt.num(act['fee'], 2)}" if act.get("fee") else ""
    note = (act.get("comment") or "").replace(OWN_TAG, "").strip()
    return f"{what}{fee}, conto «{name}», data {act['date']}" + (f", nota «{note}»" if note else "")


@app.post("/operazioni/registra", operation_id="registra_operazione", **W,
          summary="Record ONE transaction in Wealthfolio (buy, sell, dividend, deposit…). Writes at once: the user confirms on the ERI approval card")
async def registra_operazione(body: OperazioneIn, w: Wealthfolio = Depends(wf_client)):
    accs, _ = await _wf_accounts(w)
    acc = next(a for a in accs if a["id"] == _wf_account(accs, body.conto)) if body.conto.strip() else None
    if acc is None:
        raise HTTPException(400, "conto obbligatorio")
    act = build_activity(body, acc, oggi())
    fonte = _fonte_in(body.fonte_prezzo, allow_manual=False, allow_none=True)
    folded = act["activityType"] == "TRANSFER_IN" and body.commissioni > 0
    pct = body.prezzo if act["activityType"] in _POSIZIONALI and _is_pct(body) and not folded else None
    text = describe(act, acc.get("name") or acc["id"], pct)
    link_note = ""
    plan: Optional[Dict[str, Any]] = None             # SPEC §877: the bank outflow that paid for this BUY
    uc = body.uscita_collegata.strip()
    if uc and act["activityType"] != "BUY":
        raise HTTPException(400, "uscita_collegata vale solo per tipo BUY")
    if uc:
        try:
            plan = await _plan_funding(w, act, body, uc, acc)
        except PurchaseError as e:
            return _text(f"NON registrata: {e}")
        act["fee"] = plan["fee"]
        act["comment"] = f"{act['comment'][:-len(OWN_TAG)].rstrip()} [{plan['note']}] {OWN_TAG}".strip() if act["comment"].endswith(OWN_TAG) \
            else f"{act['comment']} [{plan['note']}]".strip()
        text = describe(act, acc.get("name") or acc["id"], pct)
        link_note = plan["announce"]
    elif act["activityType"] == "TRANSFER_IN":
        link = await _best_outflow(w, act, body)
        if link:
            link_note = (f"ATTENZIONE: l'uscita {link['conto']} {link['data']} {fmt.num(link['importo'], 2)} (id {link['id'][:8]}) sembra "
                         "aver pagato questi titoli. Un TRANSFER_IN la lascerebbe contata come SPESA in Wealthfolio: se il denaro è uscito "
                         f"da lì NON registrare così, richiama con tipo BUY e uscita_collegata={link['id'][:8]}. TRANSFER_IN solo per titoli "
                         "arrivati da un altro broker")
    checked = await w.check_import(act)
    first = checked[0] if checked else {}
    manual = act.get("quoteMode") == "MANUAL"
    auto_mic = ""
    typed = act.get("instrumentType")           # what the caller asked for; rung 2 guesses BOND, rung 3 must not keep the guess
    if _symbol_unknown(first) and not manual and _ISIN.match(act.get("symbol") or ""):
        # rung 2: Wealthfolio's own Frankfurt provider prices bonds/ETFs/stocks by ISIN with no key: auto-priced, nothing manual
        auto_mic = (body.borsa.strip() or "XFRA").upper()
        act.update({"exchangeMic": auto_mic, "instrumentType": act.get("instrumentType") or "BOND"})
        checked = await w.check_import(act)
        first = checked[0] if checked else {}
        if _symbol_unknown(first):
            act.pop("exchangeMic", None)
            auto_mic = ""
            if typed:
                act["instrumentType"] = typed
            else:
                act.pop("instrumentType", None)
    if _symbol_unknown(first) and not manual and not auto_mic and _may_go_manual(body, act):
        # rung 3: only the symbol is wrong and no exchange knows it: record it as a manually priced instrument, openly
        act.update({"quoteMode": "MANUAL"})
        checked = await w.check_import(act)
        first = checked[0] if checked else {}
        manual = True
    errs = [f"{k}: {', '.join(v)}" for k, v in (first.get("errors") or {}).items() if v]
    if errs or first.get("isValid") is False:
        return _text(f"NON registrata. Wealthfolio rifiuta: {text}\nErrori: " + "; ".join(errs or ["non valida"]))
    if first.get("duplicateOfId"):
        return _text(f"NON registrata: sembra un DOPPIONE di un'operazione già presente ({text}). "
                     "Controlla con cerca_operazioni.")
    warns = [f"{k}: {', '.join(v)}" for k, v in (first.get("warnings") or {}).items() if v]
    if folded:
        warns.append(f"commissioni {fmt.num(body.commissioni, 2)} NON inviate come fee: incluse nel costo, prezzo unitario "
                     f"{fmt.num(act['unitPrice'], 6)}, totale {fmt.num(act['amount'], 2)} {act['currency']}; nessun movimento di "
                     "cassa in questo conto (le spese sono già nell'uscita collegata)")
    if act["activityType"] == "TRANSFER_OUT" and body.commissioni > 0:
        warns.append(f"commissioni {fmt.num(body.commissioni, 2)} inviate come fee: verranno addebitate alla liquidità di questo "
                     "conto (la sorgente), come spesa reale")
    if link_note:
        warns.append(link_note)
    if auto_mic:
        warns.append(f"ISIN non trovato dai fornitori usuali: cercato su {auto_mic} (Borsa di Francoforte), prezzo automatico "
                     f"come {act['instrumentType']}; dopo la registrazione controllo che il prezzo arrivi davvero")
    if manual:
        warns.append("strumento a PREZZO MANUALE (nessun fornitore di mercati lo copre): Wealthfolio non lo aggiorna da solo, "
                     "usa aggiorna_prezzo_manuale con il prezzo attuale" + ("" if act.get("instrumentType")
                                                                           else "; tipo di strumento non indicato"))
    bindable = act["activityType"] in ("BUY", "TRANSFER_IN") and bool(_ISIN.match(act.get("symbol") or ""))
    itype = act.get("instrumentType") or _STRUMENTI.get(body.strumento.strip().upper())
    if fonte == "nessuna":
        warns.append("fonte_prezzo=nessuna: nessuna fonte di prezzo verrà collegata")
    elif fonte and not bindable:
        warns.append("fonte_prezzo ignorata: serve un BUY o TRANSFER_IN di uno strumento indicato con l'ISIN")
    elif bindable and (fonte or not manual):
        # explicit source: bound after the import; none given: bound only if no quote arrives (SPEC §874)
        code = _fonte_code(fonte or "auto", itype) if (fonte or itype) else "bf-isin-frac per un BOND, altrimenti bf-isin"
        warns.append(f"dopo la registrazione lego {act['symbol']} alla fonte di prezzo automatica «{code}» "
                     + ("(stessa approvazione)" if fonte else
                        "se nessun prezzo arriva dai fornitori incorporati (stessa approvazione, nessun passo manuale)"))
        if not await _provider_codes(w, fonte or "auto", itype):
            warns.append("ATTENZIONE: il fornitore di prezzo non esiste in questo Wealthfolio, il collegamento non riuscirà: "
                         + _HOW_TO_CREATE)
    if body.conferma is False:
        return _text(f"ANTEPRIMA (conferma=false) — nulla è stato scritto.\n{text}"
                     + (f"\nAvvisi: {'; '.join(warns)}" if warns else "")
                     + "\nPer registrare richiama la stessa operazione, SENZA conferma: la conferma "
                       "dell'utente è la richiesta di approvazione di ERI.")
    send = dict(first) if first else act
    send.update({"accountId": act["accountId"], "isDraft": False})
    send.update({k: act[k] for k in ("quoteMode", "instrumentType", "exchangeMic") if k in act})
    saved = ""
    if plan:
        try:
            saved = await w.backup()
        except Exception as e:  # noqa: BLE001 - nothing was written yet
            return _text(f"NON registrata: la copia di sicurezza del database è fallita ({purchases.guard(e)}); nulla è stato scritto.")
    res = await w.do_import(send)
    s = res.get("summary") or {}
    if int(s.get("imported") or 0) < 1:
        return _text(f"NON registrata ({text}). Esito Wealthfolio: importate {s.get('imported', 0)}, "
                     f"doppioni {s.get('duplicates', 0)}, scartate {s.get('skipped', 0)}.")
    log.info("activity imported for an account (type %s)", act["activityType"])
    tail = " Prezzo manuale: aggiornalo con aggiorna_prezzo_manuale." if manual else ""
    if plan:
        done = await _convert_after_buy(w, plan, res, acc, saved)
        if done.startswith("NON registrata"):
            return _text(done)
        tail += "\n" + done
    if bindable and fonte != "nessuna" and (fonte or not manual):
        tail += await _ensure_price(w, act["symbol"], fonte, auto_mic)
    elif bindable and manual:
        tail += (" Per un prezzo automatico che non vada inserito a mano chiama imposta_fonte_prezzo "
                 f"(simbolo {act['symbol']}, fonte auto).")
    return _text(f"Registrata in Wealthfolio: {text}. (import {res.get('importRunId', '')}){tail}")


# ── reconciling a bank outflow with the investment, editing and deleting rows ─
# Generic by design: amount, date window, and the instrument name / ISIN / quantity in the bank description. Anything specific to ONE
# bank (its description patterns, tolerances) lives in the operator's optional FINANCE_LINK_RULES_FILE (JSON, next to the categories
# file), never in the repository: {"amount_tolerance_pct": 1.0, "days_window": 7, "outflow_patterns": ["regex", ...] (only matching
# WITHDRAWAL descriptions are candidates), "name_patterns": ["regex with group 1 = instrument name", ...], "quantity_patterns":
# ["regex with group 1 = quantity", ...]}. A missing or invalid file means the generic defaults.

def link_rules() -> Dict[str, Any]:
    out: Dict[str, Any] = {"amount_tolerance_pct": 1.0, "days_window": 7, "outflow_patterns": [], "name_patterns": [],
                           "quantity_patterns": []}
    path = os.environ.get("FINANCE_LINK_RULES_FILE", "").strip()
    if not path:
        return out
    try:
        with open(os.path.expanduser(path), encoding="utf-8") as f:
            raw = json.load(f)
        if isinstance(raw, dict):
            for k in ("amount_tolerance_pct", "days_window"):
                if isinstance(raw.get(k), (int, float)) and not isinstance(raw.get(k), bool) and raw[k] >= 0:
                    out[k] = raw[k]
            for k in ("outflow_patterns", "name_patterns", "quantity_patterns"):
                pats = [x for x in (raw.get(k) or []) if isinstance(x, str) and x]
                good = []
                for x in pats:
                    try:
                        re.compile(x)
                        good.append(x)
                    except re.error:
                        log.warning("link rules: bad regex ignored in %s", k)
                out[k] = good
    except (OSError, ValueError):
        log.warning("link rules file unreadable: generic defaults")
    return out


def _qty_text(x: str) -> Optional[float]:
    """«37.000» / «37 000,5» / «37,000.5» to a float, whatever the thousands separator."""
    x = re.sub(r"[\s']", "", x or "")
    if "," in x and "." in x:
        x = x.replace(".", "").replace(",", ".") if x.rfind(",") > x.rfind(".") else x.replace(",", "")
    elif "," in x:
        x = x.replace(",", ".") if len(x.rsplit(",", 1)[1]) != 3 else x.replace(",", "")
    elif x.count(".") > 1 or ("." in x and len(x.rsplit(".", 1)[1]) == 3):
        x = x.replace(".", "")
    try:
        return float(x)
    except ValueError:
        return None


def _hint_match(comment: str, hints: List[str], quantity: Optional[float], rules: Dict[str, Any]) -> bool:
    """True when the bank description names the instrument (ISIN, a word of the name) or carries the same quantity."""
    low = comment.lower()
    if any(h and h.lower() in low for h in hints):
        return True
    for pat in rules["name_patterns"]:
        for m in re.finditer(pat, comment, re.I):
            got = (m.group(1) if m.groups() else m.group(0)).strip().lower()
            if got and any(h and (h.lower() in got or got in h.lower()) for h in hints):
                return True
    if quantity:
        for pat in rules["quantity_patterns"]:
            for m in re.finditer(pat, comment, re.I):
                if m.groups() and _qty_text(m.group(1)) == quantity:
                    return True
    return False


def _num(x: Any) -> float:
    try:
        return float(x)
    except (TypeError, ValueError):
        return 0.0


def _day(a: Dict[str, Any]) -> str:
    return str(a.get("date") or a.get("activityDate") or "")[:10]


async def _outflows(w: Wealthfolio, importo: float, giorno: date, hints: List[str], giorni: int, tol_pct: float,
                    escludi_conto: str = "", quantita: Optional[float] = None, only_patterns: bool = False
                    ) -> List[Dict[str, Any]]:
    """WITHDRAWAL rows of ANY account near the amount and the date, best first. A coupon bond's cash value is higher than
    price x quantity + fees (accrued interest), hence a percentage tolerance, never an exact match."""
    rules = link_rules()
    accs, names = await _wf_accounts(w)
    rows = await w.activities("", ["WITHDRAWAL"], (giorno - timedelta(days=giorni)).isoformat(),
                              (giorno + timedelta(days=giorni)).isoformat(), limit=1000)
    out = []
    for a in rows:
        if escludi_conto and a.get("accountId") == escludi_conto:
            continue
        amt = _num(a.get("amount"))
        if amt <= 0 or abs(amt - importo) / importo * 100 > tol_pct:
            continue
        cm = str(a.get("comment") or "")
        if only_patterns and rules["outflow_patterns"] and not any(re.search(x, cm, re.I) for x in rules["outflow_patterns"]):
            continue
        out.append({"id": str(a.get("id", "")), "conto": a.get("accountName") or names.get(a.get("accountId")) or "",
                    "data": _day(a), "importo": amt, "diff_pct": (amt - importo) / importo * 100,
                    "nome": _hint_match(f"{cm} {a.get('assetSymbol') or ''}", hints, quantita, rules), "causale": cm, "row": a})
    out.sort(key=lambda c: (not c["nome"], abs(c["diff_pct"]), c["data"]))
    return out


async def _outflow_candidates(w: Wealthfolio, act: Dict[str, Any], b: OperazioneIn) -> List[Dict[str, Any]]:
    """The probable bank outflows behind a TRANSFER_IN, best first: amount = price x quantity + fees within the tolerance, in the
    date window, in another account; the instrument name / ISIN / quantity in the description ranks a candidate first."""
    try:
        target = float(act["amount"]) + float(act.get("fee") or 0)
        if target <= 0:
            return []
        rules = link_rules()
        hints = [act.get("symbol") or ""] + [x for x in re.split(r"\W+", b.nota) if len(x) >= 4]
        return await _outflows(w, target, date.fromisoformat(act["date"]), hints, int(rules["days_window"]),
                               float(rules["amount_tolerance_pct"]), act["accountId"], act.get("quantity"), True)
    except (WealthfolioError, ValueError):
        return []                            # a missing link must never block recording what happened


async def _best_outflow(w: Wealthfolio, act: Dict[str, Any], b: OperazioneIn) -> Optional[Dict[str, Any]]:
    found = await _outflow_candidates(w, act, b)
    return found[0] if found else None


def _cands_text(cands: List[Dict[str, Any]], n: int = 5) -> str:
    return "; ".join(f"{c['conto']} {c['data']} {fmt.num(c['importo'], 2)} id {c['id'][:8]}" for c in cands[:n]) \
        + (f"; … altre {len(cands) - n}" if len(cands) > n else "")


# ── SPEC §877: securities bought with cash from ANOTHER account (see purchases.py for the verified model) ──
# BUY + `uscita_collegata`: the bank outflow becomes a LINKED internal cash transfer to the investment account (the Spending view
# stops counting it) and the BUY fee absorbs accrued interest and rounding so the cash lands at 0 and the cost is what left the bank.

async def _plan_funding(w: Wealthfolio, act: Dict[str, Any], b: OperazioneIn, uc: str, acc: Dict[str, Any]) -> Dict[str, Any]:
    if uc.lower() == "auto":
        cands = [c for c in await _outflow_candidates(w, act, b) if purchases.is_plain_outflow(c["row"])]
        if not cands:
            raise PurchaseError("nessuna uscita (prelievo non ancora collegato) corrisponde per importo e data in un altro conto: cerca con "
                                "cerca_uscita_collegata, oppure è un acquisto pagato dalla liquidità di questo conto (ometti uscita_collegata)")
        if len(cands) > 1:
            raise PurchaseError(f"{len(cands)} uscite compatibili, la scelta è ambigua ({_cands_text(cands)}): richiama con "
                                "uscita_collegata=<id> dell'uscita giusta. Non ho modificato nulla")
        out = cands[0]["row"]
    else:
        out = await purchases.find_outflow(w, uc)
    if not purchases.is_plain_outflow(out):
        raise PurchaseError("la riga indicata non è un prelievo semplice non collegato (già trasferimento, o ha uno strumento)")
    if out.get("accountId") == act["accountId"]:
        raise PurchaseError("l'uscita è nello stesso conto dell'acquisto: se il denaro è di questo conto ometti uscita_collegata")
    if (out.get("currency") or "EUR") != act["currency"]:
        raise PurchaseError(f"valuta diversa fra uscita ({out.get('currency')}) e acquisto ({act['currency']}): non lo collego da solo")
    o_amt = _num(out.get("amount"))
    f = purchases.funding(o_amt, round(float(act["amount"]), 6), float(act.get("fee") or 0), float(link_rules()["amount_tolerance_pct"]))
    conto = out.get("accountName") or out.get("accountId")
    day = _day(out)
    ann = (f"pagato con l'uscita {conto} {day} {fmt.num(o_amt, 2)} (id {str(out['id'])[:8]}): la converto in trasferimento interno "
           f"collegato verso «{acc.get('name') or acc['id']}» (non conta più come spesa; importo, data e descrizione invariati); "
           f"{purchases.fee_note(f['fee'], float(act.get('fee') or 0), f['extra'])}; prima copia di sicurezza del database")
    return {"out": out, "fee": f["fee"], "extra": f["extra"], "announce": ann, "conto": conto, "day": day, "amount": o_amt,
            "note": f"Pagato con l'uscita {conto} {day} {fmt.num(o_amt, 2)}; commissioni totali {fmt.num(f['fee'], 2)} incl. rateo e arrotondamenti"}


async def _convert_after_buy(w: Wealthfolio, plan: Dict[str, Any], res: Dict[str, Any], acc: Dict[str, Any], saved: str) -> str:
    """After the BUY import: convert the outflow. If that fails the BUY is removed again (cash would be negative): nothing changes."""
    out = plan["out"]
    try:
        await purchases.convert_outflow(w, out, acc["id"])
    except Exception as e:  # noqa: BLE001 - roll the BUY back, never leave a purchase without its funding
        log.warning("outflow conversion failed (%s)", type(e).__name__)
        rows = res.get("persistedRows") or []
        try:
            if len(rows) != 1:
                raise PurchaseError("id dell'acquisto non noto")
            await w.delete_activity(str(rows[0]["activityId"]))
            undone = "L'acquisto appena registrato è stato annullato: nulla è cambiato."
        except Exception as e2:  # noqa: BLE001
            undone = (f"ATTENZIONE: non sono riuscito ad annullare l'acquisto ({purchases.guard(e2)}): eliminalo con elimina_operazione "
                      "(id da cerca_operazioni) o ripristina la copia di sicurezza.")
        return (f"NON registrata: la conversione dell'uscita {plan['conto']} {plan['day']} {fmt.num(plan['amount'], 2)} è fallita "
                f"({purchases.guard(e)}). {undone}")
    log.info("bank outflow converted into an internal transfer")
    return (f"Uscita convertita in trasferimento interno collegato verso «{acc.get('name') or acc['id']}» (id {str(out['id'])[:8]}, non conta più "
            f"come spesa); liquidità del conto titoli a 0, costo = uscita. Copia di sicurezza del database prima della modifica: {saved or 'n.d.'}.")


@app.get("/operazioni/uscita-collegata", operation_id="cerca_uscita_collegata", **W,
         summary="Find the bank outflow (WITHDRAWAL) that paid for an investment, across all accounts, by amount, date and name. "
                 "Use it before recording securities bought with cash that already left another account")
async def cerca_uscita_collegata(importo: float = Query(..., gt=0, description="amount paid, fees and accrued interest included"),
                                 data: str = Query(..., description="YYYY-MM-DD of the trade"),
                                 nome: str = Query("", description="security name, ISIN or a word of the bank description"),
                                 tolleranza_giorni: Optional[int] = Query(None, ge=0, le=30, description="default 7"),
                                 tolleranza_importo: Optional[float] = Query(None, ge=0, le=10, description="percent, default 1"),
                                 w: Wealthfolio = Depends(wf_client)):
    d = _parse_day(data)
    if d is None:
        raise HTTPException(400, "data non valida")
    rules = link_rules()
    gg = int(rules["days_window"]) if tolleranza_giorni is None else tolleranza_giorni
    tol = float(rules["amount_tolerance_pct"]) if tolleranza_importo is None else tolleranza_importo
    cs = await _outflows(w, importo, d, [x for x in re.split(r"\W+", nome) if x] + ([nome.strip()] if nome.strip() else []), gg, tol)
    if not cs:
        return _text(f"Nessuna uscita (WITHDRAWAL) vicina a {fmt.num(importo, 2)} entro {gg} giorni dal {d.isoformat()}.")
    return _text(fmt.table(["Id", "Conto", "Data", "Importo", "Diff %", "Nome", "Causale"],
                           [[c["id"][:8], fmt.short(c["conto"], 18), c["data"], fmt.num(c["importo"], 2),
                             fmt.num(c["diff_pct"], 2), "sì" if c["nome"] else "—", fmt.short(c["causale"], 50)] for c in cs[:15]])
                 + "\n\nLa differenza positiva può essere il rateo di interessi di un'obbligazione con cedola.")


class ModificaIn(BaseModel):
    id: str = Field(..., description="activity id (the 8-character prefix printed by cerca_operazioni is enough)")
    data: str = Field("", description="YYYY-MM-DD; empty = unchanged")
    quantita: Optional[float] = Field(None, gt=0)
    prezzo: Optional[float] = Field(None, gt=0, description="unit price (with prezzo_percentuale: % of nominal)")
    importo: Optional[float] = Field(None, gt=0)
    commissioni: Optional[float] = Field(None, ge=0)
    nota: Optional[str] = Field(None, max_length=300, description="new note; empty = keep the current one")
    prezzo_percentuale: bool = Field(False, description="prezzo is a % of nominal (bonds)")
    ripiega_commissioni: bool = Field(False, description="TRANSFER_IN/OUT with fees: move the fees into the unit price and amount "
                                                         "(cost basis) and set fee to 0, so the account's cash is not debited")
    riga_non_mia: bool = Field(False, description="set ONLY if the user explicitly asked to change a row these tools did not write "
                                                  "(bank import); never by default")
    conferma: Optional[bool] = Field(None, description="legacy, leave it out; false = dry run, writes nothing")


class EliminaIn(BaseModel):
    id: str = Field(..., description="activity id (8-character prefix is enough)")
    riga_non_mia: bool = Field(False, description="set ONLY if the user explicitly asked to delete a row these tools did not write")
    conferma: Optional[bool] = Field(None, description="legacy, leave it out; false = dry run, writes nothing")


def _row_text(a: Dict[str, Any]) -> str:
    return (f"{_day(a)} {a.get('accountName') or a.get('accountId')} {a.get('activityType')} {a.get('assetSymbol') or ''} "
            f"q.tà {fmt.qty(a.get('quantity'))} prezzo {fmt.qty(a.get('unitPrice'))} importo {fmt.num(a.get('amount'), 2)} "
            f"comm. {fmt.num(a.get('fee'), 2)} nota «{fmt.short(a.get('comment'), 80)}» (id {str(a.get('id'))[:8]})").replace("  ", " ")


def _is_own(comment: Any) -> bool:
    """Written by these tools: carries the tag and is NOT a bank-feed row (those end in `[eri-feed:...]`, and the
    payer's free text can contain anything, tag included)."""
    c = str(comment or "")
    return OWN_TAG in c and not wfexport.TAG_RE.search(c)


async def _own_row(w: Wealthfolio, ident: str, riga_non_mia: bool) -> Tuple[Optional[Dict[str, Any]], str]:
    a = await w.find_activity(ident)
    if not a:
        return None, "Operazione non trovata (o id ambiguo): usa cerca_operazioni e passa almeno 8 caratteri dell'id."
    if not _is_own(a.get("comment")) and not riga_non_mia:
        return None, ("NON toccata: non l'ho scritta io (probabile import dalla banca). Se l'utente vuole davvero modificarla "
                      f"o eliminarla chiedilo esplicitamente e ripeti con riga_non_mia=true. Riga: {_row_text(a)}")
    return a, ""


@app.post("/operazioni/modifica", operation_id="modifica_operazione", **W,
          summary="Change ONE Wealthfolio transaction (date, quantity, price, amount, fees, note). Shows before/after; "
                  "writes at once after the user confirms on the ERI approval card. Rows imported from the bank are refused")
async def modifica_operazione(body: ModificaIn, w: Wealthfolio = Depends(wf_client)):
    a, err = await _own_row(w, body.id, body.riga_non_mia)
    if not a:
        return _text(err)
    typ = a["activityType"]
    d = _parse_day(body.data) if body.data.strip() else _parse_day(_day(a))
    if d is None or d > oggi() or d.year < 1990:
        raise HTTPException(400, "data futura o implausibile")
    qta = body.quantita if body.quantita is not None else _num(a.get("quantity"))
    unit = _num(a.get("unitPrice"))
    if body.prezzo is not None:
        unit = round(body.prezzo / 100, 8) if body.prezzo_percentuale else body.prezzo
    fee = body.commissioni if body.commissioni is not None else _num(a.get("fee"))
    if body.importo is not None:
        amount = body.importo
    elif typ in _POSIZIONALI and (body.quantita is not None or body.prezzo is not None):
        amount = round(qta * unit, 6)
    else:
        amount = _num(a.get("amount"))
    if typ in ("DEPOSIT", "WITHDRAWAL", "FEE", "TAX") and not a.get("assetId") and body.importo is not None:
        qta, unit = 1, amount                  # a cash row is stored as quantity 1 x unitPrice = amount
    own = _is_own(a.get("comment"))
    note = a.get("comment") if body.nota is None else (f"{body.nota.strip()} {OWN_TAG}".strip() if own else body.nota.strip())
    new = {"id": a["id"], "accountId": a["accountId"], "activityType": typ, "activityDate": d.isoformat(), "quantity": qta,
           "unitPrice": unit, "amount": amount, "currency": a.get("currency") or "EUR", "fee": fee, "comment": note,
           "isDraft": False}
    if a.get("assetId"):
        new["symbol"] = {"id": a["assetId"]}
    warn = ""
    if typ == "TRANSFER_IN" and fee > 0:
        base = round(qta * unit, 6)
        tot = round(base + fee, 6)
        if body.ripiega_commissioni:
            tmp = {"quantity": qta, "unitPrice": unit, "comment": note or ""}
            tmp["amount"] = base
            fold_fees(tmp, fee, unit, False)
            unit, amount, note, fee = tmp["unitPrice"], tmp["amount"], tmp["comment"], 0
            warn = "\nCommissioni ripiegate nel costo: nessun movimento di cassa."
        else:
            warn = (f"\nATTENZIONE: un trasferimento di titoli non ha una gamba di cassa: la commissione {fmt.num(fee, 2)} verrebbe "
                    f"addebitata alla liquidità del conto (negativa). Ripiegala nel costo: ripeti con ripiega_commissioni=true "
                    f"(prezzo unitario {fmt.num(tot / qta, 6)}, totale {fmt.num(tot, 2)}, fee 0).")
            if body.commissioni:             # asked to ADD a fee here: refuse to recreate the incident
                return _text("NON modificata." + warn)
    new["unitPrice"], new["amount"], new["fee"], new["comment"] = unit, amount, fee, note
    after = dict(a, date=d.isoformat(), quantity=qta, unitPrice=unit, amount=amount, fee=fee, comment=note)
    preview = f"Prima: {_row_text(a)}\nDopo:  {_row_text(after)}{warn}"
    if body.conferma is False:
        return _text("ANTEPRIMA (conferma=false) — nulla è stato scritto.\n" + preview)
    saved = await w.backup()
    await w.update_activity(new)
    return _text(f"Modificata.\n{preview}\nCopia di sicurezza del database prima della modifica: {saved or 'n.d.'}.")


@app.post("/operazioni/elimina", operation_id="elimina_operazione", **W,
          summary="Delete ONE Wealthfolio transaction. Shows the row; deletes after the user confirms on the ERI approval card. "
                  "Rows imported from the bank are refused")
async def elimina_operazione(body: EliminaIn, w: Wealthfolio = Depends(wf_client)):
    a, err = await _own_row(w, body.id, body.riga_non_mia)
    if not a:
        return _text(err)
    if body.conferma is False:
        return _text(f"ANTEPRIMA (conferma=false) — nulla è stato eliminato.\nDa eliminare: {_row_text(a)}")
    saved = await w.backup()
    await w.delete_activity(str(a["id"]))
    return _text(f"Eliminata: {_row_text(a)}.\nCopia di sicurezza del database prima dell'eliminazione: {saved or 'n.d.'}.")


class RiclassificaIn(BaseModel):
    id: str = Field(..., description="id (8-character prefix is enough) of the BANK outflow still counted as spending (cerca_trasferimenti_mancanti), "
                                    "or, to undo, of the outflow already converted")
    verso: str = Field("TRANSFER_OUT", description="TRANSFER_OUT = it paid for securities: make it a linked internal transfer to the investment "
                                                   "account (and, if the securities were recorded as a transfer-in, replace that with a BUY); "
                                                   "WITHDRAWAL = undo the conversion")
    conto_titoli: str = Field("", description="name or id of the investment account that received the securities; empty = taken from the "
                                              "matching purchase")
    conferma: Optional[bool] = Field(None, description="legacy, leave it out; false = dry run, writes nothing")


async def _investment_matches(w: Wealthfolio, outs: List[Dict[str, Any]], dal: date, al: date) -> Dict[str, List[Dict[str, Any]]]:
    """For each outflow row: the TRANSFER_IN / BUY of ANOTHER account that it probably paid for (an investment note that names the outflow's
    id, or the same amount within the tolerance and the date window). Best first."""
    rules = link_rules()
    gg, tol = int(rules["days_window"]), float(rules["amount_tolerance_pct"])
    inv = await w.activities("", ["TRANSFER_IN", "BUY"], (dal - timedelta(days=gg)).isoformat(),
                             (al + timedelta(days=gg)).isoformat(), limit=3000)
    out: Dict[str, List[Dict[str, Any]]] = {}
    for o in outs:
        oid, amt = str(o.get("id", "")), _num(o.get("amount"))
        dd = _parse_day(purchases.day(o))
        hits = []
        for i in inv:
            if i.get("accountId") == o.get("accountId"):
                continue
            ref = any(oid.startswith(r) for r in purchases.refs(str(i.get("comment") or "")))
            tot = _num(i.get("amount")) + (_num(i.get("fee")) if i.get("activityType") == "BUY" else 0)
            near = amt > 0 and abs(tot - amt) / amt * 100 <= tol
            try:
                close = dd is not None and abs((date.fromisoformat(_day(i)) - dd).days) <= gg
            except ValueError:
                close = False
            if ref or (near and close):
                hits.append((not ref, abs(tot - amt), i))
        out[oid] = [i for _, _, i in sorted(hits, key=lambda x: x[:2])]
    return out


def _inv_text(i: Dict[str, Any]) -> str:
    return (f"{_day(i)} {i.get('activityType')} {i.get('assetSymbol') or ''} {fmt.num(i.get('amount'), 2)} in "
            f"{i.get('accountName') or i.get('accountId')} (id {str(i.get('id'))[:8]})").replace("  ", " ")


@app.post("/operazioni/riclassifica", operation_id="riclassifica_trasferimento", **W,
          summary="Stop counting ONE bank outflow that paid for securities as spending: it becomes a linked internal transfer to the investment "
                  "account (Wealthfolio's own transfer model). Securities recorded as a transfer-in are replaced by a BUY whose fee closes the gap, "
                  "so cash is 0 and cost = outflow. Dry run shows every step; backup first; verso=WITHDRAWAL undoes the conversion")
async def riclassifica_trasferimento(body: RiclassificaIn, w: Wealthfolio = Depends(wf_client)):
    verso = body.verso.strip().upper()
    if verso not in ("TRANSFER_OUT", "WITHDRAWAL"):
        raise HTTPException(400, "verso: TRANSFER_OUT|WITHDRAWAL")
    a = await w.find_activity(body.id)
    if not a:
        return _text("Operazione non trovata (o id ambiguo): usa cerca_trasferimenti_mancanti o cerca_operazioni e passa almeno 8 "
                     "caratteri dell'id.")
    if verso == "WITHDRAWAL":
        pair = await w.transfer_pair(str(a["id"]))
        if not pair:
            return _text(f"NON toccata: la riga non fa parte di un trasferimento collegato. Riga: {_row_text(a)}")
        leg = pair.get("transferIn") or {}
        pre = (f"Annullo il trasferimento collegato: la riga {_row_text(a)} torna un prelievo (conta di nuovo come spesa) e tolgo la "
               f"gamba in ingresso {fmt.num(_num(leg.get('amount')), 2)} dal conto di destinazione. Se lì c'è un acquisto pagato con questa "
               "liquidità, la liquidità diventa negativa: riporta prima l'acquisto come era.")
        if body.conferma is False:
            return _text("ANTEPRIMA (conferma=false) — nulla è stato scritto.\n" + pre)
        saved = await w.backup()
        try:
            await purchases.undo_conversion(w, str(a["id"]))
        except PurchaseError as e:
            return _text(f"NON annullato: {e}. Copia di sicurezza già presa: {saved or 'n.d.'}; nulla è stato modificato.")
        return _text(f"Annullato: {_row_text(a)} è di nuovo un prelievo. Copia di sicurezza del database prima della modifica: {saved or 'n.d.'}.")
    if not purchases.is_plain_outflow(a):
        return _text(f"NON toccata: posso convertire solo un prelievo di sola liquidità non ancora collegato. Riga: {_row_text(a)}")
    day = _parse_day(purchases.day(a))
    matches = (await _investment_matches(w, [a], day, day)).get(str(a["id"]), []) if day else []
    accs, _ = await _wf_accounts(w)
    dest = next((x for x in accs if x["id"] == _wf_account(accs, body.conto_titoli)), None) if body.conto_titoli.strip() else None
    ti = next((m for m in matches if m.get("activityType") == "TRANSFER_IN" and not purchases.is_cash(m)), None)
    if ti is not None and len([m for m in matches if m.get("activityType") == "TRANSFER_IN" and not purchases.is_cash(m)]) > 1:
        return _text("NON toccata: più trasferimenti di titoli compatibili con questa uscita: " + "; ".join(_inv_text(m) for m in matches[:5]))
    if dest is None:
        tgt = ti or (matches[0] if matches else None)
        dest = next((x for x in accs if tgt and x["id"] == tgt.get("accountId")), None)
    if dest is None:
        return _text("NON toccata: non so in quale conto titoli mettere il denaro: nessun acquisto corrispondente trovato. Richiama con "
                     "conto_titoli (oppure registra l'acquisto con registra_operazione tipo BUY e uscita_collegata).")
    if dest["id"] == a.get("accountId"):
        return _text("NON toccata: il conto di destinazione è quello dell'uscita.")
    lines = [f"Uscita: {_row_text(a)}",
             f"1. copia di sicurezza del database;",
             f"2. converto l'uscita in trasferimento interno collegato verso «{dest.get('name')}» (importo, data e descrizione invariati; non conta più come spesa)"]
    buy: Optional[Dict[str, Any]] = None
    first: Dict[str, Any] = {}
    if ti is not None and ti.get("accountId") == dest["id"]:
        try:
            tol = float(link_rules()["amount_tolerance_pct"])
            f = purchases.funding(_num(a.get("amount")), _num(ti.get("quantity")) * _num(ti.get("unitPrice")), 0.0, tol)
            asset = await w.find_asset(str(ti.get("assetSymbol") or ""))
            buy = purchases.buy_from_transfer_in(ti, f["fee"], a, asset)
            chk = await w.check_import(buy)
            first = chk[0] if chk else {}
            errs = [f"{k}: {', '.join(v)}" for k, v in (first.get("errors") or {}).items() if v]
            if errs:
                return _text("NON toccata: Wealthfolio rifiuta il BUY sostitutivo: " + "; ".join(errs))
        except (PurchaseError, WealthfolioError) as e:
            return _text(f"NON toccata: {purchases.guard(e)}")
        lines += [f"3. registro il BUY che sostituisce il trasferimento di titoli: {fmt.qty(buy['quantity'])} {buy['symbol']} a {fmt.qty(buy['unitPrice'])}, "
                  f"commissioni {fmt.num(buy['fee'], 2)} (rateo e arrotondamenti) → costo {fmt.num(_num(a.get('amount')), 2)}, liquidità del conto 0",
                  f"4. elimino il trasferimento di titoli sostituito: {_inv_text(ti)}; lo strumento e la sua fonte di prezzo restano"]
    else:
        lines.append("Nessun trasferimento di titoli da sostituire: la liquidità arriva nel conto titoli e resta ferma finché un BUY non la usa "
                     "(registra_operazione tipo BUY, senza uscita_collegata: l'uscita è già convertita)."
                     + (f" Acquisto già presente: {_inv_text(matches[0])}." if matches else ""))
    if body.conferma is False:
        return _text("ANTEPRIMA (conferma=false) — nulla è stato scritto.\n" + "\n".join(lines))
    saved = await w.backup()
    done = [f"copia di sicurezza: {saved or 'n.d.'}"]
    try:
        new_id = ""
        if buy is not None:
            send = dict(first) if first else buy
            send.update({"accountId": buy["accountId"], "isDraft": False})
            send.update({k: buy[k] for k in ("quoteMode", "instrumentType") if k in buy})
            res = await w.do_import(send)
            rows = res.get("persistedRows") or []
            if int((res.get("summary") or {}).get("imported") or 0) < 1 or len(rows) != 1:
                raise PurchaseError("il BUY sostitutivo non è stato importato")
            new_id = str(rows[0]["activityId"])
            done.append(f"BUY registrato (id {new_id[:8]})")
            try:
                await w.delete_activity(str(ti["id"]))
            except Exception:
                await w.delete_activity(new_id)
                raise
            done.append("trasferimento di titoli eliminato")
        await purchases.convert_outflow(w, a, dest["id"])
        done.append("uscita convertita")
    except Exception as e:  # noqa: BLE001
        log.warning("reclassification failed (%s)", type(e).__name__)
        return _text(f"INTERROTTA: {purchases.guard(e)}. Fatto finora: {'; '.join(done)}. Ripristino dalla copia di sicurezza se lo stato non "
                     "torna coerente; controlla con cerca_operazioni e conti.")
    return _text(f"Fatto: {'; '.join(done)}. L'uscita {_row_text(a)} è ora un trasferimento interno collegato verso «{dest.get('name')}» "
                 "(non conta più come spesa)." + ("" if buy else "\n" + lines[-1]))


@app.get("/operazioni/trasferimenti-mancanti", operation_id="cerca_trasferimenti_mancanti", **W,
         summary="READ ONLY: bank outflows that Wealthfolio's Spending view still counts as SPENDING but look like securities purchases, with the "
                 "matching investment activity, so OLD purchases can be fixed one by one with riclassifica_trasferimento")
async def cerca_trasferimenti_mancanti(dal: str = Query("", description="YYYY-MM-DD, YYYY-MM or YYYY; empty = 12 months ago"),
                                       al: str = Query("", description="empty = today"),
                                       limite: int = Query(40, ge=1, le=100), w: Wealthfolio = Depends(wf_client)):
    d, a = _period(dal, al, 12)
    rx = cashflow.securities_rx()
    accs, names = await _wf_accounts(w)
    rows = [r for r in await w.spending_rows(d.isoformat(), a.isoformat())
            if r.get("cashFlowBucket") == "spending" and r.get("activityType") in ("WITHDRAWAL", "TRANSFER_OUT")
            and _num(r.get("amount")) > 0 and not r.get("assetId") and r.get("transferLinkStatus") != "linked"]
    rows = [dict(r, accountName=names.get(r.get("accountId"), r.get("accountId")), comment=r.get("notes") or "") for r in rows]
    inv = await _investment_matches(w, rows, d, a) if rows else {}
    out = []
    for r in rows:
        hits = inv.get(str(r.get("id", "")), [])
        by_text = bool(rx and rx.search(cashflow.fold(str(r.get("comment") or ""))))
        if by_text or any(any(str(r["id"]).startswith(x) for x in purchases.refs(str(i.get("comment") or ""))) for i in hits):
            out.append((r, hits))
    if not out:
        return _text(f"Nessuna uscita che sembri un acquisto di titoli ancora contata come spesa nella vista Spese di Wealthfolio, dal "
                     f"{d.isoformat()} al {a.isoformat()}. (Solo lettura: nulla è stato modificato.)")
    out.sort(key=lambda x: (not x[1], _day(x[0])))

    def action(r, h):
        if not h:
            return "verifica con l'utente"
        return ("riclassifica_trasferimento (sostituisce il trasferimento di titoli con un BUY)"
                if h[0].get("activityType") == "TRANSFER_IN" and not purchases.is_cash(h[0]) else "riclassifica_trasferimento")
    table = fmt.table(["Id", "Conto", "Data", "Importo", "Causale", "Titoli corrispondenti", "Azione"],
                      [[str(r.get("id"))[:8], fmt.short(r.get("accountName"), 16), _day(r), fmt.num(_num(r.get("amount")), 2),
                        fmt.short(r.get("comment"), 36),
                        (_inv_text(h[0]) + (f" (+{len(h) - 1})" if len(h) > 1 else "")) if h else "—", action(r, h)] for r, h in out[:limite]])
    return _text(f"{len(out)} uscite contate come SPESA che sembrano acquisti di titoli (solo lettura: nulla è stato modificato)"
                 + (f"; mostro le prime {limite}" if len(out) > limite else "") + ".\n\n" + table
                 + "\n\nPer ognuna con titolo corrispondente: riclassifica_trasferimento con l'id dell'uscita (anteprima di tutti i passi, copia di "
                   "sicurezza, conferma dell'utente). Senza titolo corrispondente verifica prima con l'utente: potrebbe essere un acquisto non "
                   "ancora registrato (registralo con tipo BUY e uscita_collegata) o un'altra spesa.")


async def _ensure_price(w: Wealthfolio, symbol: str, fonte: str, mic: str) -> str:
    """After EVERY import of an ISIN-symbol BUY/TRANSFER_IN (whichever rung accepted it): make sure a price source works.
    An explicit `fonte` is always bound. Without one: sync, look for a quote; none arrived = bind the source `auto` picks, inside the
    same approved write. Never turns a recorded activity into an error and never leaves the model to improvise (SPEC §874)."""
    if not fonte:
        try:
            asset = await w.find_asset(symbol)
            if asset and (asset.get("quoteMode") or "").upper() == "MANUAL":
                return (" Strumento a prezzo manuale (scelta esplicita in Wealthfolio): fonte automatica NON collegata; "
                        f"se la vuoi chiama imposta_fonte_prezzo (simbolo {symbol}, fonte auto).")
            if asset:
                q = await w.latest_quote(asset["id"])
                if not (q and q.get("close") is not None):
                    await w.sync_asset(asset["id"])
                    q = await w.latest_quote(asset["id"])
                if q and q.get("close") is not None:
                    return (f" Prezzo automatico attivo{f' ({mic})' if mic else ''}: ultima quotazione {fmt.qty(q['close'])} "
                            f"al {str(q.get('timestamp') or '')[:10]}.")
        except WealthfolioError:
            pass
        fonte = "auto"
        head = " Nessun prezzo dai fornitori incorporati: lego da solo la fonte automatica.\n"
    else:
        head = "\n"
    res = await _bind_after_import(w, symbol, fonte)
    if "NON" in res or "nessuna quotazione" in res:
        res += f" Chiama imposta_fonte_prezzo (simbolo {symbol}, fonte auto); NON usare aggiorna_prezzo_manuale su questo strumento."
    return head + res


def _symbol_unknown(first: Dict[str, Any]) -> bool:
    """True when the ONLY thing wrong is that no market-data provider knows the symbol."""
    errs = {k: v for k, v in (first.get("errors") or {}).items() if v}
    if set(errs) != {"symbol"}:
        return False
    return all(re.search(r"could not find|not found", m, re.I) for m in errs["symbol"])


def _may_go_manual(b: OperazioneIn, act: Dict[str, Any]) -> bool:
    return bool(_ISIN.match(act.get("symbol") or "") or b.strumento.strip().upper() == "BOND")


class PrezzoManualeIn(BaseModel):
    simbolo: str = Field(..., description="symbol or ISIN of an instrument that is ALREADY in Wealthfolio with a manual price")
    prezzo: float = Field(..., gt=0, description="current price; for a bond the price in % of nominal (e.g. 99.44)")
    data: str = Field("", description="YYYY-MM-DD of the price; empty = today")
    prezzo_percentuale: Optional[bool] = Field(None, description="price is a % of nominal: empty = true when the instrument is a BOND")
    conferma: Optional[bool] = Field(None, description="legacy, leave it out; false = dry run, writes nothing")


@app.post("/operazioni/prezzo-manuale", operation_id="aggiorna_prezzo_manuale", **W,
          summary="Set today's price of an instrument that has manual pricing in Wealthfolio (a bond no provider covers). "
                  "Writes at once: the user confirms on the ERI approval card")
async def aggiorna_prezzo_manuale(body: PrezzoManualeIn, w: Wealthfolio = Depends(wf_client)):
    d = _parse_day(body.data) if body.data.strip() else oggi()
    if d is None or d > oggi() or d.year < 1990:
        raise HTTPException(400, "data futura o implausibile")
    asset = await w.find_asset(body.simbolo)
    if not asset:
        return _text(f"Strumento «{body.simbolo.strip().upper()}» non trovato in Wealthfolio: registra prima un acquisto "
                     "con registra_operazione.")
    if (asset.get("quoteMode") or "").upper() != "MANUAL":
        return _text(f"«{body.simbolo.strip().upper()}» ha i prezzi automatici in Wealthfolio: il prezzo manuale non serve "
                     "e non lo scrivo.")
    pct = body.prezzo_percentuale if body.prezzo_percentuale is not None else (asset.get("instrumentType") == "BOND")
    unit = round(body.prezzo / 100, 8) if pct else body.prezzo
    ccy = (asset.get("quoteCcy") or "EUR").upper()
    what = (f"Prezzo manuale di {asset.get('displayCode') or body.simbolo.strip().upper()}: "
            f"{fmt.qty(body.prezzo)}{'%' if pct else ' ' + ccy} al {d.isoformat()}")
    if body.conferma is False:
        return _text(f"ANTEPRIMA (conferma=false) — nulla è stato scritto.\n{what}")
    await w.put_manual_quote(asset["id"], d.isoformat(), unit, ccy)
    return _text(f"Registrato in Wealthfolio: {what}. Le posizioni si ricalcolano da sole in qualche secondo.")


# ── automatic price source for an instrument (Wealthfolio custom providers, SPEC §873) ──
# Built-in BOERSE_FRANKFURT cannot price bonds and Yahoo skips them, so `integrations/portfolio-tracker/providers/` defines two
# CUSTOM_SCRAPER providers on the Frankfurt price_information JSON: bf-isin (price as quoted) and bf-isin-frac (x 0.01).
# Valuation is quantity x latest quote with no /100: our bond convention is quantity = nominal, unitPrice = pct/100, so bonds
# MUST use bf-isin-frac (a % quote on a nominal quantity values the bond 100 times too high).
FONTI = ("bf-isin", "bf-isin-frac")
_HOW_TO_CREATE = ("creali con integrations/portfolio-tracker/providers/install_providers.py (--apply), o in Wealthfolio: "
                  "Impostazioni → Market data → Custom providers")


def _fonte_in(raw: str, allow_manual: bool, allow_none: bool = False) -> str:
    f = (raw or "").strip().lower()
    ok = ("auto",) + FONTI + (("manuale",) if allow_manual else ()) + (("nessuna",) if allow_none else ())
    if f and f not in ok:
        raise HTTPException(400, "fonte: " + "|".join(ok))
    return f


def _fonte_code(fonte: str, instrument_type: Optional[str]) -> str:
    return fonte if fonte in FONTI else ("bf-isin-frac" if (instrument_type or "").upper() == "BOND" else "bf-isin")


async def _provider_codes(w: Wealthfolio, fonte: str, instrument_type: Optional[str]) -> bool:
    code = _fonte_code(fonte, instrument_type)
    return code in await w.custom_provider_codes()


def _scale_warning(instrument_type: Optional[str], close: Any, qty: Any, value: Any) -> str:
    """A bond held as nominal EUR must be quoted as a fraction (~1). ~100 = the % quote came through (bf-isin): 100x too high;
    ~0.01 = the fraction was applied to a quantity already in units of 100: 100x too low."""
    if (instrument_type or "").upper() != "BOND":
        return ""
    cands = [x for x in (close, (value / qty) if qty and value is not None else None) if x is not None]
    if any(x > 5 for x in cands):
        return ("ATTENZIONE, valore 100 VOLTE TROPPO ALTO: la quotazione è in % del nominale (≈100) ma la quantità è il nominale in euro. "
                "Questo strumento deve usare bf-isin-frac: richiama imposta_fonte_prezzo con fonte bf-isin-frac.")
    if any(0 < x < 0.05 for x in cands):
        return ("ATTENZIONE, valore 100 VOLTE TROPPO BASSO: la quotazione è ≈0,01 per unità. Controlla che la quantità sia il nominale in euro "
                "(non in tagli da 100) e la fonte (bf-isin-frac vale per quantità = nominale).")
    return ""


async def _position_value(w: Wealthfolio, symbol: str) -> Tuple[float, Optional[float]]:
    """(quantity, market value in the holding's currency) of an instrument summed over every account; value None if unknown."""
    sym = symbol.upper()
    qty, val = 0.0, None
    for h in await w.holdings():
        if (((h.get("instrument") or {}).get("symbol")) or "").upper() == sym:
            qty += float(h.get("quantity") or 0)
            mv = (h.get("marketValue") or {}).get("local")
            if mv is not None:
                val = (val or 0.0) + float(mv)
    return qty, val


async def _apply_source(w: Wealthfolio, asset: Dict[str, Any], code: str) -> str:
    """Bind the asset to the provider and sync; return what Wealthfolio now shows, with the 100x check."""
    aid = asset["id"]
    name = asset.get("displayCode") or asset.get("instrumentSymbol") or aid
    try:
        await w.bind_source(asset, code)               # REST: mode + profile PUT; native: one checked asset update
    except NoQuoteError:
        return (f"{name}: fonte «{code}» NON impostata, nessuna quotazione dal fornitore per questo strumento: Wealthfolio non ha "
                "salvato nulla (controlla ISIN, simbolo e che il fornitore lo copra).")
    today = oggi().isoformat()
    for q in await w.quote_history(aid):               # a same-day quote of another source blocks the incremental sync
        if q.get("dataSource") != f"CUSTOM_SCRAPER:{code}" and str(q.get("timestamp") or "")[:10] == today and q.get("id"):
            await w.delete_quote(str(q["id"]))
    await w.sync_asset(aid)
    ours = [q for q in await w.quote_history(aid) if q.get("dataSource") == f"CUSTOM_SCRAPER:{code}"]
    if not ours:
        return (f"{name} legato alla fonte «{code}», ma nessuna quotazione è ancora arrivata: la sincronizzazione può metterci un po'. "
                "Riprova tra poco con la stessa chiamata (è sicura da ripetere); se resta vuota, l'ISIN potrebbe non essere quotato a Francoforte.")
    q = max(ours, key=lambda x: str(x.get("timestamp") or ""))
    close = q.get("close")
    out = f"{name} legato alla fonte «{code}»: prima quotazione {fmt.qty(close)} al {str(q.get('timestamp') or '')[:10]}."
    try:
        qty, val = await _position_value(w, name)
    except WealthfolioError:
        qty, val = 0.0, None
    if qty and val is not None:
        out += f" Posizione: quantità {fmt.qty(qty)}, valore {fmt.num(val, 2)} {asset.get('quoteCcy') or ''}.".replace("  ", " ")
    else:
        out += " Il valore della posizione si ricalcola da solo in qualche secondo: controllalo con posizioni."
    warn = _scale_warning(asset.get("instrumentType"), float(close) if close is not None else None, qty, val)
    return out + (f"\n{warn}" if warn else "")


async def _bind_after_import(w: Wealthfolio, symbol: str, fonte: str) -> str:
    """Part of the same approved write as registra_operazione: never turns a recorded activity into an error."""
    try:
        asset = await w.find_asset(symbol)
        if not asset:
            return f"Fonte di prezzo NON impostata: {symbol} non è ancora visibile in Wealthfolio, richiama imposta_fonte_prezzo."
        code = _fonte_code(fonte, asset.get("instrumentType"))
        if code not in await w.custom_provider_codes():
            return f"Fonte di prezzo NON impostata: il fornitore «{code}» non esiste in questo Wealthfolio; {_HOW_TO_CREATE}."
        return await _apply_source(w, asset, code)
    except WealthfolioError as e:
        return f"Operazione registrata ma fonte di prezzo NON impostata ({e.message}); richiama imposta_fonte_prezzo."


class FontePrezzoIn(BaseModel):
    simbolo: str = Field(..., description="symbol or ISIN of an instrument ALREADY in Wealthfolio")
    fonte: str = Field("auto", description="auto = bf-isin-frac for a BOND (quantity = nominal, price as a fraction), bf-isin for "
                                           "funds/ETFs not on Yahoo | bf-isin | bf-isin-frac | manuale = manual prices")
    conferma: Optional[bool] = Field(None, description="legacy, leave it out; false = dry run, writes nothing")


@app.post("/operazioni/fonte-prezzo", operation_id="imposta_fonte_prezzo", **W,
          summary="Bind an instrument already in Wealthfolio to an automatic price source (Boerse Frankfurt by ISIN) so nobody types "
                  "prices by hand; reports the first quote and the position value. Writes at once: the user confirms on the ERI approval card")
async def imposta_fonte_prezzo(body: FontePrezzoIn, w: Wealthfolio = Depends(wf_client)):
    fonte = _fonte_in(body.fonte or "auto", allow_manual=True)
    sym = body.simbolo.strip().upper()
    asset = await w.find_asset(sym)
    if not asset:
        return _text(f"Strumento «{sym}» non trovato in Wealthfolio: registra prima un acquisto con registra_operazione.")
    name = asset.get("displayCode") or sym
    if fonte == "manuale":
        what = f"{name}: passa a prezzi manuali (poi aggiorna_prezzo_manuale)"
        if body.conferma is False:
            return _text(f"ANTEPRIMA (conferma=false) — nulla è stato scritto.\n{what}")
        await w.set_quote_mode(asset["id"], "MANUAL")
        return _text(f"Fatto: {what}. Wealthfolio non lo aggiornerà più da solo.")
    code = _fonte_code(fonte or "auto", asset.get("instrumentType"))
    if code not in await w.custom_provider_codes():
        return _text(f"NON impostata: il fornitore «{code}» non esiste in questo Wealthfolio; {_HOW_TO_CREATE}. Poi richiama questo strumento.")
    if not _ISIN.match((asset.get("instrumentSymbol") or asset.get("displayCode") or "").upper()):
        if not (await w.asset_profile(asset["id"])).get("isin"):
            return _text(f"NON impostata: «{name}» non ha un ISIN e le fonti {', '.join(FONTI)} cercano per ISIN.")
    notes = []
    if code == "bf-isin" and (asset.get("instrumentType") or "").upper() == "BOND":
        notes.append("ATTENZIONE: bf-isin su un'obbligazione dà il prezzo in % (≈100): con quantità = nominale il valore verrebbe 100 volte troppo alto")
    if code == "bf-isin-frac" and (asset.get("instrumentType") or "").upper() != "BOND":
        notes.append("bf-isin-frac divide il prezzo per 100: va bene solo per obbligazioni a quantità = nominale")
    if (asset.get("quoteMode") or "").upper() == "MANUAL":
        notes.append("passa da prezzo manuale ad automatico")
    what = f"{name} ({asset.get('instrumentType') or 'tipo n.d.'}): fonte di prezzo «{code}»"
    if body.conferma is False:
        return _text(f"ANTEPRIMA (conferma=false) — nulla è stato scritto.\n{what}"
                     + (f"\nAvvisi: {'; '.join(notes)}" if notes else "")
                     + "\nScrive: profilo dell'asset, eventuale quotazione dello stesso giorno di un'altra fonte (cancellata), sincronizzazione.")
    res = await _apply_source(w, asset, code)
    return _text(f"Fatto: {res}" + (f"\nAvvisi: {'; '.join(notes)}" if notes else ""))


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
    from .books import attribution as _attr                    # the person's part of their joint accounts (flag FINANCE_BOOKS_ATTRIBUTION, off = today)
    txs = await _attr.apply_for(request, who.user, txs, "cash")
    txs = _ambito_txs(txs, ambito, conti_, conto)
    from .plan import income_review_read as _ir
    txs, waiting = await _ir.review_txs(request, who.user, txs)       # large unexplained credits are not income until reviewed (FINANCE_PLAN_CASHFLOW_INCOME)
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
                           "Il mese corrente è parziale." if a >= oggi().replace(day=1) else "",
                           _ir.note(waiting)))


@app.get("/flussi/categorie", operation_id="spese_per_categoria", **P,
         summary="Spending by category in the period, compared with the previous period of equal length")
async def spese_per_categoria(request: Request, dal: str = Query("", description="empty = 3 months ago"),
                              al: str = Query(""), ambito: str = Query("tutti"), conto: str = Query(""),
                              who: Caller = Depends(persona)):
    d, a = _period(dal, al, 3)
    span = (a - d).days + 1
    pd, pa = d - timedelta(days=span), d - timedelta(days=1)
    txs, stats, conti_ = await _load_txs(request, who, pd, a)
    from .books import attribution as _attr                    # the person's part of their joint accounts (flag FINANCE_BOOKS_ATTRIBUTION, off = today)
    txs = await _attr.apply_for(request, who.user, txs, "cash")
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
    from .books import attribution as _attr                    # the person's part of their joint accounts (flag FINANCE_BOOKS_ATTRIBUTION, off = today)
    txs = await _attr.apply_for(request, who.user, txs, "cash")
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
    from .books import attribution as _attr                    # the person's part of their joint accounts (flag FINANCE_BOOKS_ATTRIBUTION, off = today)
    txs = await _attr.apply_for(request, who.user, txs, "cash")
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
                 + _env_note("FINANCE_FIRE_NOTE", "Also consider your future public pension and how withdrawals "
                                                  "are taxed in your country of residence."))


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
async def simula_ribilanciamento(request: Request, who: Caller = Depends(persona), target: str = Query(..., description="e.g. Equity=70,Fixed Income=20,Cash=10"),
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
        if w is None and not wfswitch.enabled():            # the default input comes from the native ledger
            cur = await _native_input(request, who, legacy_ops.class_values)
            src = "ERI Finance (classi di attivo)"
        elif w is None:
            raise HTTPException(400, "manca 'attuale' e Wealthfolio non è collegato")
        else:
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
                                      "Before selling, check capital-gains tax and the account wrapper (in some "
                                      "tax-advantaged wrappers selling inside them is not taxed; in an ordinary "
                                      "brokerage account it is). Rebalancing with new contributions avoids costs and tax."))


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
    from .books import attribution as _attr                    # the person's part of their joint accounts (flag FINANCE_BOOKS_ATTRIBUTION, off = today)
    txs = await _attr.apply_for(request, who.user, txs, "cash")
    txs = _ambito_txs(txs, ambito, conti_, "")
    from .plan import income_review_read as _ir
    txs, _w = await _ir.review_txs(request, who.user, txs)
    ms = [m for m in cashflow.monthly(txs, d.strftime("%Y-%m"), a.strftime("%Y-%m")) if m["n"]]
    if not ms:
        return _text("Nessun movimento negli ultimi 12 mesi completi: impossibile stimare la spesa.")
    spesa = sum(m["uscite"] for m in ms) / len(ms)
    src = "indicata"
    if liquidita is None:
        if w is None and not wfswitch.enabled():            # the default input comes from the native ledger
            liquidita = await _native_input(request, who, legacy_ops.cash_total)
            src = "ERI Finance (somma dei conti correnti e di risparmio: verifica che i saldi siano allineati)"
        elif w is None:
            raise HTTPException(400, "indica 'liquidita' oppure collega Wealthfolio")
        else:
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
    return {r.operation_id for r in routes if not _depends_on(r.dependant, wf_client)} | set(legacy_ops.NATIVE_TWINS)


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

# SPEC §900: the neutral read contract for the screens (`/app/view/v1`, hidden from OpenAPI, off by default)
from .view import routes as _view_routes  # noqa: E402

_view_routes.install(app)

# SPEC 942: the native portfolio as a read source (the store, its per-person switch and the gate). Off unless FINANCE_PORTFOLIO_ENABLED
# and FINANCE_NATIVE_ENABLED: then nothing is installed and the screens read the wrapper exactly as before.
from .native.portfolio.store_source import install_from_env as _install_portfolio  # noqa: E402

_install_portfolio(app)

__all__ = ["app", "MemorySource"]
