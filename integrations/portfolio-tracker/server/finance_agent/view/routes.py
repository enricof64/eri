# SPDX-License-Identifier: MPL-2.0
"""ERI Finance: `/app/view/v1/*`, the read contract over HTTP (SPEC §900).

JSON for the screens (brain-assist forwards each call with the caller's signed
identity, exactly as `/app/spesa` does for ERI Chef). Hidden from the OpenAPI
document on purpose: these are not agent tools. OFF unless
`FINANCE_VIEW_ENABLED` is truthy: with the flag off every route answers 404.

Who sees what is unchanged: the person's own Wealthfolio (their connector), the
bank accounts their scope file lists. Nothing here writes.
"""
from __future__ import annotations

import logging
import os
from datetime import date, timedelta
from typing import Any, AsyncIterator, Dict, List, Optional, Tuple

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict

from .. import cashflow, wfswitch
from ..identity import Caller
from ..wealthfolio import Wealthfolio
from . import bank, engine, household
from ..native import wiring as native
from ..native.adapter import NativeAdapter
from ..native.portfolio.source import source_from as portfolio_source
from ..native.portfolio.store import portfolio_enabled
from ..native.store import StoreError
from ..native.sync import health_cards
from .adapters import AdapterError, ReadOnlyWealthfolio, ViewAdapter, WealthfolioAdapter
from .contract import (CONTRACT_VERSION, PERIODS, Accounts, Allocation, Attention, BankAccount, Budget, Cashflow,
                       Categories, Goals, Household, InvestmentAccount, Meta, Movers, NetWorth, Overview, Recurring, Sankey,
                       Source, json_schema)

router = APIRouter(prefix="/app/view/v1", include_in_schema=False)
log = logging.getLogger("finance-agent.view")


def enabled() -> bool:
    return (os.environ.get("FINANCE_VIEW_ENABLED") or "").strip().lower() in ("1", "true", "yes", "on")


async def _on(request: Request) -> None:
    if not enabled():
        raise HTTPException(404, "the finance view is not enabled on this server (FINANCE_VIEW_ENABLED)")


def _A():
    """The legacy module with the shared helpers (identity, scopes, bank feed). Imported on use: it imports us."""
    from .. import app as appmod
    return appmod


async def _caller(request: Request) -> Caller:
    return _A().identity.identify(request)


async def _wf(request: Request, who: Caller = Depends(_caller)) -> AsyncIterator[Optional[Wealthfolio]]:
    A = _A()
    w = A._open_wf(request, who)
    try:
        yield w
    finally:
        if w is not None:
            await w.aclose()


def _adapter(w: Optional[Wealthfolio]) -> ViewAdapter:
    if w is None and not wfswitch.enabled():
        raise HTTPException(410, wfswitch.SOURCE_OFF)
    if w is None:
        raise HTTPException(401, "Wealthfolio is not linked for this person: link it in Settings → Connected modules")
    return WealthfolioAdapter(ReadOnlyWealthfolio(w))


def _is_native(request: Request, who: Caller, w: Optional[Wealthfolio]) -> bool:
    return native.get_store(request) is not None and native.mode_for(who.user, w is not None) == "native"


def _assets_nw(request: Request):
    from . import assets_native
    return assets_native.net_worth_source(request)


def _provider(request: Request, who: Caller, w: Optional[Wealthfolio]) -> ViewAdapter:
    """Wrapper (the person's Wealthfolio) or native (ERI's own store): one contract, two backends (SPEC §904)."""
    if _is_native(request, who, w):
        return NativeAdapter(native.get_store(request), who.user, os.environ.get("FINANCE_BASE_CURRENCY") or "EUR",
                             portfolio=portfolio_source(request),      # None unless FINANCE_PORTFOLIO_ENABLED (SPEC 942)
                             assets=_assets_nw(request),              # None unless FINANCE_ASSETS_ENABLED (SPEC 922)
                             wrapper=w,                               # the person's Wealthfolio: its investments until the portfolio is native
                             aliases=_alias_source(),
                             anchors=_anchor_source())              # typed anchors for a feed with no balance (computed balance)
    return _adapter(w)


def _alias_source():
    """The reader of `finance.account_alias` (wrapper account id -> native id); it fails closed to «no aliases»."""
    try:
        from ..native.feedstore import alias_source_from_env
        return alias_source_from_env()
    except Exception:  # noqa: BLE001 - no DSN configured: no aliases
        return None


def _anchor_source():
    """The reader of `finance.balance_anchor`; None without a DSN (then no balance is ever computed)."""
    try:
        from ..native.balance_anchor import anchor_source_from_env
        return anchor_source_from_env()
    except Exception:  # noqa: BLE001
        return None


def _period(code: str) -> str:
    c = (code or "1M").upper()
    if c not in PERIODS:
        raise HTTPException(400, "period: " + " | ".join(PERIODS))
    return c


def _range(dal: str, al: str, months: int) -> Tuple[date, date]:
    try:
        d, a = _A()._period(dal, al, months)
    except (ValueError, OverflowError):
        raise HTTPException(400, "date out of range") from None
    if d.year < 1900 or a.year > 2100:                   # the helpers go back a year and more: keep clear of date's own limits
        raise HTTPException(400, "date out of range (years 1900-2100)")
    return d, a


def _bank_meta(today: date) -> Meta:
    return Meta(provider="eri-bank-feed", as_of=today, currency=os.environ.get("FINANCE_BASE_CURRENCY") or "EUR",
                sources=[Source(id="bank-feed", label="Bank feed", kind="bank_feed", as_of=today)],
                capabilities={"bank_feed": True})


async def _txs(request: Request, who: Caller, start: date, end: date, ambito: str = "tutti", conto: str = "", attributed: bool = True):
    A = _A()
    txs, stats, conti = await A._load_txs(request, who, start, end)
    if attributed:                              # docs/dev/eri-finance-settings.md 3.4: the person's part of their joint accounts, off = today's numbers
        from ..books import attribution
        txs = await attribution.apply_for(request, who.user, txs, "cash")
    return cashflow.filtra(txs, A._ambito(ambito), A._conto_id(conti, conto)), stats, conti


def _note(stats: Dict[str, int]) -> List[str]:
    out = []
    if stats.get("duplicati"):
        out.append(f"{stats['duplicati']} duplicates between sources dropped")
    if stats.get("trasferimenti_abbinati"):
        out.append(f"{stats['trasferimenti_abbinati']} transfers between the person's own accounts left out")
    if stats.get("valuta_diversa"):
        out.append(f"{stats['valuta_diversa']} movements in a currency other than EUR left out of the totals (no conversion)")
    return out


def _has_bank(who: Caller) -> bool:
    try:
        _A()._conti(who)
        return True
    except HTTPException:
        return False


# ── status and schema ───────────────────────────────────────────────────────

@router.get("/status", dependencies=[Depends(_on)])
async def status(request: Request, who: Caller = Depends(_caller)) -> Dict[str, Any]:
    from . import assets_routes, shares_routes, writes   # SPEC §919, 922: imported here, they import this module
    from ..plan import runtime as plan_runtime   # SPEC 943: capability flags, empty while the plan is off
    A = _A()
    linked = who.wealthfolio() is not None
    st = native.get_store(request)
    if st is not None and native.mode_for(who.user, linked) == "native":
        nat = NativeAdapter(st, who.user, os.environ.get("FINANCE_BASE_CURRENCY") or "EUR", portfolio=portfolio_source(request))
        await nat.prepare(A.oggi())               # capabilities flip only when this person has portfolio data
        out = {"enabled": True, "contract_version": CONTRACT_VERSION, "provider": nat.id, "mode": "native",
               "capabilities": {**nat.meta(A.oggi()).capabilities, "household": await _household_available(request, who),
                                **writes.capabilities(request), **assets_routes.capabilities(), **shares_routes.capabilities(),
                                **await plan_runtime.capabilities(request, who.user)},
               "periods": list(PERIODS),
               "reason": None if await st.accounts(who.user) else "nothing_linked"}
        label = await _portfolio_label(request, who) if portfolio_enabled() else None
        from . import portfolio_screen             # docs/dev/eri-finance-app-writes.md: the forms show only for a person whose source IS the native ledger
        if portfolio_screen.capability() and label == "native":     # absent = false: a body without the feature is the old body
            out["capabilities"]["app_portfolio_writes"] = True
        if label:                                 # SPEC 942.11: `portfolio: wrapper|native|preparing`, once the person has chosen
            out["portfolio"] = label              # (absent = the default, the wrapper: the flag-off and never-chosen body is unchanged)
        return out
    caps = WealthfolioAdapter(ReadOnlyWealthfolio(object())).meta(A.oggi()).capabilities if linked else {}
    bank_on = _has_bank(who)
    caps = {**caps, "bank_feed": bank_on, "household": await _household_available(request, who), **writes.capabilities(request),
            **(assets_routes.capabilities() if linked else {}), **shares_routes.capabilities(), **await plan_runtime.capabilities(request, who.user)}
    if portfolio_enabled():                        # docs/dev/eri-finance-app-writes.md: a person can have chosen the native ledger without the native bank mode
        from . import portfolio_screen
        if portfolio_screen.capability() and await _portfolio_label(request, who) == "native":
            caps["app_portfolio_writes"] = True
    return {"enabled": True, "contract_version": CONTRACT_VERSION, "provider": "wealthfolio" if linked else None,
            "mode": "wrapper", "capabilities": caps, "periods": list(PERIODS),
            "reason": None if (linked or bank_on) else "nothing_linked"}


async def _portfolio_label(request: Request, who: Caller) -> Optional[str]:
    """`wrapper`, `native` or `preparing` for the caller's investments once they have a stored choice; None for somebody who never
    chose (the default, the wrapper). Never raises: a store that is down says nothing."""
    from ..native.portfolio import switch as sw
    ss = getattr(request.app.state, "portfolio_switch", None)
    if ss is None:
        return None
    try:
        row = await ss.get(who.user)
    except StoreError:
        return None
    if row is None:
        return None
    return "preparing" if row.get("state") == "preparing" else await sw.source_of(ss, who.user)


async def _household_available(request: Request, who: Caller) -> bool:
    return native.get_store(request) is not None and _A().scopes.load().household_of(who.user) is not None


@router.get("/schema", dependencies=[Depends(_on)])
async def schema() -> Dict[str, Any]:
    return json_schema()


# ── portfolio (provider) ────────────────────────────────────────────────────

@router.get("/net-worth", dependencies=[Depends(_on)], response_model=NetWorth)
async def net_worth(request: Request, period: str = Query("1M"), who: Caller = Depends(_caller),
                    w: Optional[Wealthfolio] = Depends(_wf)):
    return await _provider(request, who, w).net_worth(_period(period), _A().oggi())


@router.get("/allocation", dependencies=[Depends(_on)], response_model=Allocation)
async def allocation(request: Request, dimension: str = Query("class"), who: Caller = Depends(_caller),
                     w: Optional[Wealthfolio] = Depends(_wf)):
    try:
        return await _provider(request, who, w).allocation(dimension, _A().oggi())
    except AdapterError as e:
        raise HTTPException(400, str(e)) from None


@router.get("/accounts", dependencies=[Depends(_on)], response_model=Accounts)
async def accounts(request: Request, who: Caller = Depends(_caller), w: Optional[Wealthfolio] = Depends(_wf)):
    return await _with_tags(request, who, await _provider(request, who, w).accounts(_A().oggi()))


async def _with_tags(request: Request, who: Caller, res: Accounts) -> Accounts:
    """Badges for the lists: `shared` (a joint account), `card`, `rental` (the rent account of an asset). Best effort: a store that
    is off or down leaves the list exactly as it was."""
    try:
        person = who.user.lower()
        tags: Dict[str, List[str]] = {}
        st = native.get_store(request)
        if st is not None:
            for a in await st.accounts(person):
                if a.tipo == "cointestato":
                    tags.setdefault(a.id, []).append("shared")
            try:
                from ..plan.loaders import link_store
                for aid, (card, _role) in (await (await link_store(request)).account_flags(person)).items():
                    if card:
                        tags.setdefault(aid, []).append("card")
            except Exception:  # noqa: BLE001 - the plan layer is optional
                pass
            try:
                from ..assets.store import PgAssets
                from ..assets.wf_migrate import enabled as assets_enabled
                from ..plan import runtime
                if not assets_enabled(None):
                    raise StoreError("assets off")
                for rec in await (await runtime.store(request, "assets", PgAssets)).assets(person):
                    ra = (rec.rental or {}).get("rent_account")
                    if ra:
                        tags.setdefault(str(ra), []).append("rental")
            except Exception:  # noqa: BLE001 - the assets layer is optional
                pass
        return res.model_copy(update={"accounts": [a.model_copy(update={"tags": tags[a.id]}) if a.id in tags else a for a in res.accounts]})
    except Exception:  # noqa: BLE001
        return res


@router.get("/accounts/{account_id}/investment", dependencies=[Depends(_on)], response_model=InvestmentAccount)
async def investment_account(request: Request, account_id: str, period: str = Query("ALL"),
                             who: Caller = Depends(_caller), w: Optional[Wealthfolio] = Depends(_wf)):
    try:
        return await _provider(request, who, w).investment_account(account_id, _period(period), _A().oggi())
    except AdapterError as e:
        raise HTTPException(404, str(e)) from None


@router.get("/movers", dependencies=[Depends(_on)], response_model=Movers)
async def movers(request: Request, period: str = Query("ALL"), who: Caller = Depends(_caller),
                 w: Optional[Wealthfolio] = Depends(_wf)):
    return await _provider(request, who, w).movers(_period(period), _A().oggi())


@router.get("/goals", dependencies=[Depends(_on)], response_model=Goals)
async def goals(request: Request, who: Caller = Depends(_caller), w: Optional[Wealthfolio] = Depends(_wf)):
    return await _provider(request, who, w).goals(_A().oggi())


# ── bank feed ───────────────────────────────────────────────────────────────

@router.get("/accounts/{account_id}/bank", dependencies=[Depends(_on)], response_model=BankAccount)
async def bank_account(request: Request, account_id: str, q: str = Query("", max_length=100),
                       category: str = Query("", max_length=80), direction: str = Query("all", pattern="^(all|in|out)$"),
                       dal: str = Query(""), al: str = Query(""), limit: int = Query(200, ge=1, le=500),
                       offset: int = Query(0, ge=0), who: Caller = Depends(_caller),
                       w: Optional[Wealthfolio] = Depends(_wf)):
    A = _A()
    if account_id not in {c.id for c in A._conti(who)[1]}:
        raise HTTPException(404, "unknown account")
    d, a = _range(dal, al, 3)
    txs, stats, conti = await _txs(request, who, d, a, conto=account_id, attributed=False)      # the movements of ONE account keep their real amounts
    fresh = await A._source(request).freshness([account_id])
    last = max((f["last"] for f in fresh if f.get("last")), default=None)
    balance = None
    if _is_native(request, who, w):
        row = next((a for a in await native.get_store(request).accounts(who.user) if a.id == account_id), None)
        balance = None if row is None or row.balance is None else round(row.balance, 2)
    elif w is not None:
        cur = await ReadOnlyWealthfolio(w).current(account_id)
        row = next((x for x in cur.get("accounts") or [] if x.get("accountId") == account_id), None)
        balance = None if row is None else round(float(row.get("totalValueBase") or 0), 2)
    meta = _bank_meta(A.oggi())
    meta.warnings.extend(_note(stats))
    return bank.bank_account(meta, txs, account_id, conti[account_id].nome, balance, last, q, category, direction,
                             limit, offset)


@router.get("/cashflow", dependencies=[Depends(_on)], response_model=Cashflow)
async def cashflow_route(request: Request, dal: str = Query(""), al: str = Query(""), ambito: str = Query("tutti"),
                         conto: str = Query(""), who: Caller = Depends(_caller)):
    A = _A()
    d, a = _range(dal, al, 12)
    txs, stats, _ = await _txs(request, who, d, a, ambito, conto)
    meta = _bank_meta(A.oggi())
    meta.warnings.extend(_note(stats))
    from ..plan import income_review_read as _ir
    txs, waiting = await _ir.review_txs(request, who.user, txs)       # large unexplained credits are not income until reviewed (FINANCE_PLAN_CASHFLOW_INCOME)
    if waiting:
        meta.warnings.append(_ir.note(waiting))
    return bank.cashflow_view(meta, txs, d, a, A.oggi())


@router.get("/categories", dependencies=[Depends(_on)], response_model=Categories)
async def categories(request: Request, dal: str = Query(""), al: str = Query(""), ambito: str = Query("tutti"),
                     conto: str = Query(""), who: Caller = Depends(_caller)):
    A = _A()
    d, a = _range(dal, al, 1)
    span = (a - d).days + 1
    load_from = min(d - timedelta(days=span), engine.month_back(a.replace(day=1), 5))
    txs, stats, _ = await _txs(request, who, load_from, a, ambito, conto)
    meta = _bank_meta(A.oggi())
    meta.warnings.extend(_note(stats))
    return bank.categories_view(meta, txs, d, a, A.oggi())


@router.get("/sankey", dependencies=[Depends(_on)], response_model=Sankey)
async def sankey(request: Request, dal: str = Query(""), al: str = Query(""), ambito: str = Query("tutti"),
                 conto: str = Query(""), top: int = Query(8, ge=3, le=15), who: Caller = Depends(_caller)):
    A = _A()
    d, a = _range(dal, al, 1)
    txs, stats, _ = await _txs(request, who, d, a, ambito, conto)
    meta = _bank_meta(A.oggi())
    meta.warnings.extend(_note(stats))
    return bank.sankey_view(meta, txs, d, a, A.oggi(), top)


@router.get("/recurring", dependencies=[Depends(_on)], response_model=Recurring)
async def recurring(request: Request, ambito: str = Query("tutti"), who: Caller = Depends(_caller)):
    A = _A()
    t = A.oggi()
    txs, stats, _ = await _txs(request, who, A._month_start(t, 12), t, ambito, attributed=False)     # the share is cut per payment below, never twice
    meta = _bank_meta(t)
    meta.warnings.extend(_note(stats))
    from . import recurring_shares
    return bank.recurring_view(meta, txs, t, await recurring_shares.load(request, who.user, t))


_YEAR_MONTH = "^((19|20)\\d{2}-(0[1-9]|1[0-2]))?$"       # a real month of a sane year: anything else is a 422, never a 500


@router.get("/budget", dependencies=[Depends(_on)], response_model=Budget)
async def budget(request: Request, month: str = Query("", pattern=_YEAR_MONTH), ambito: str = Query("tutti"),
                 who: Caller = Depends(_caller)):
    A = _A()
    t = A.oggi()
    m = month or t.strftime("%Y-%m")
    start = date(int(m[:4]), int(m[5:7]), 1)
    txs, stats, _ = await _txs(request, who, engine.month_back(start, 13), t, ambito)
    meta = _bank_meta(t)
    meta.warnings.extend(_note(stats))
    out = bank.budget_view(meta, txs, m, t)
    from ..plan import runtime as plan_runtime
    if await plan_runtime.is_on(request, who.user, "ENVELOPES"):      # SPEC 943.7: the person's limits, off unless the plan is on for them
        from . import plan_env_routes
        try:
            out.envelopes = (await plan_env_routes._status(request, who, m))["envelopes"]
            meta.capabilities["envelopes"] = True
        except StoreError:
            pass                                                        # a store that is down leaves the budget as it was
    return out


# ── the Today screen ────────────────────────────────────────────────────────

@router.get("/attention", dependencies=[Depends(_on)], response_model=Attention)
async def attention(request: Request, who: Caller = Depends(_caller), w: Optional[Wealthfolio] = Depends(_wf)):
    A = _A()
    return await _attention(request, who, w, A.oggi())


async def _attention(request: Request, who: Caller, w: Optional[Wealthfolio], t: date, ad: Optional[ViewAdapter] = None) -> Attention:
    A = _A()
    stale: List[tuple] = []
    neg: List[tuple] = []
    if w is not None:
        ro = ReadOnlyWealthfolio(w)
        nw = await ro.net_worth()
        stale = [(str(s.get("name") or "?"), int(float(s.get("daysStale") or 0))) for s in nw.get("staleAssets") or []]
        cur = await ro.current()
        accs = {str(a.get("id")): str(a.get("name")) for a in await ro.accounts()}
        neg = [(x.get("accountId"), accs.get(x.get("accountId"), str(x.get("accountId"))),
                float(x.get("cashBalanceBase", x.get("cashBalance")) or 0)) for x in cur.get("accounts") or []
               if float(x.get("cashBalanceBase", x.get("cashBalance")) or 0) < -0.005]
    txs: List = []
    fresh: List = []
    names: Dict[str, str] = {}
    if _has_bank(who):
        _, mine = A._conti(who)
        names = {c.id: c.nome for c in mine}
        txs, _, _ = await _txs(request, who, A._month_start(t, 12), t)
        fresh = await A._source(request).freshness(list(names))
    att = bank.attention(_bank_meta(t), txs, fresh, names, t, stale, neg)
    if _is_native(request, who, w):                     # consent ending / over, feed in error (SPEC §904)
        att.cards.extend(await health_cards(native.get_store(request), who.user, t))
        att.cards.extend(await (ad or _provider(request, who, w)).attention_cards(t))      # prices and cash of the portfolio (SPEC 942)
    return att


@router.get("/overview", dependencies=[Depends(_on)], response_model=Overview)
async def overview(request: Request, period: str = Query("1M"), who: Caller = Depends(_caller),
                   w: Optional[Wealthfolio] = Depends(_wf)):
    A = _A()
    t = A.oggi()
    ad = _provider(request, who, w)
    nw = await ad.net_worth(_period(period), t)
    gl = await ad.goals(t)
    mv = await ad.movers("ALL", t)
    att = await _attention(request, who, w, t, ad)
    st = native.get_store(request)
    if st is not None and _A().scopes.load().household_of(who.user) is not None:      # keep the shared figures fresh
        await _publish(request, who, w, st, _A().scopes.load(), t, nw=nw, ad=ad)
    return Overview(meta=ad.meta(t, nw.meta.sources, nw.meta.warnings), net_worth=nw, goals=gl.goals,
                    attention=att.cards, movers=mv)


# ── household (SPEC §917) ───────────────────────────────────────────────────

class _Consent(BaseModel):
    model_config = ConfigDict(extra="forbid")
    include: bool


def _household_ctx(request: Request, who: Caller):
    st = native.get_store(request)
    if st is None:
        raise HTTPException(404, "the household view needs the native store (FINANCE_NATIVE_ENABLED)")
    from .. import scopes
    sc = scopes.load()
    h = sc.household_of(who.user)
    if h is None:
        raise HTTPException(404, "no household is set up for this person")
    return st, sc, h


async def _publish(request: Request, who: Caller, w: Optional[Wealthfolio], st, sc, t: date, nw=None, ad=None) -> None:
    """Refresh THIS person's shared figures from their own reads. Best effort: a read that fails leaves the previous
    figures (their date says how old they are). Does nothing unless the person turned sharing on."""
    try:
        mine = await st.household_shares([who.user.lower()])
        if not mine or not mine[0].include:
            return
        ad = ad or _provider(request, who, w)
        nw = nw or await ad.net_worth("1M", t)
        acc = await ad.accounts(t)
        await st.household_publish(household.snapshot(who.user, nw, acc, sc, nw.meta.currency))
    except Exception as e:  # noqa: BLE001 - never break the screen that asked
        log.warning("household: could not refresh the shared figures (%s)", type(e).__name__)


async def _household_view(request: Request, who: Caller, st, hid: str, members, t: date) -> Household:
    shares = {s.person: s for s in await st.household_shares(list(members))}
    meta = Meta(provider="eri-household", as_of=t, currency=os.environ.get("FINANCE_BASE_CURRENCY") or "EUR")
    return household.build(meta, hid, members, who.user, shares, t)


@router.get("/household", dependencies=[Depends(_on)], response_model=Household)
async def household_view(request: Request, who: Caller = Depends(_caller), w: Optional[Wealthfolio] = Depends(_wf)):
    st, sc, (hid, members) = _household_ctx(request, who)
    t = _A().oggi()
    await _publish(request, who, w, st, sc, t)
    return await _household_view(request, who, st, hid, members, t)


@router.put("/household/consent", dependencies=[Depends(_on)], response_model=Household)
async def household_consent(body: _Consent, request: Request, who: Caller = Depends(_caller),
                            w: Optional[Wealthfolio] = Depends(_wf)):
    """The caller turns THEIR OWN sharing on or off (identity from the signed header, never from the body). Off
    deletes their figures at once; on starts from nothing and then publishes what their own reads show."""
    st, sc, (hid, members) = _household_ctx(request, who)
    t = _A().oggi()
    await st.household_consent(who.user.lower(), body.include)
    if body.include:
        await _publish(request, who, w, st, sc, t)
    return await _household_view(request, who, st, hid, members, t)


def install(app: Any) -> None:
    from . import assets_routes, setup_routes, split_routes, status_routes, sync_routes, writes   # SPEC §919, §920, §936, §937: imported here, they import this module
    app.include_router(router)
    app.include_router(writes.router)
    from . import raw_import_routes             # SPEC §925 R4: statement import through the raw ledger (preview, commit; hidden)
    app.include_router(raw_import_routes.router)
    app.include_router(split_routes.router)
    app.include_router(sync_routes.router)      # SPEC §936: sync now through the call guard (hidden)
    from . import syncjob_routes                # G4: per-person status of the scheduled sync and its health check (hidden)
    app.include_router(syncjob_routes.router)
    from . import connections_routes            # the Connections page: sync state of each bank connection and the removal of one (hidden)
    app.include_router(connections_routes.router)
    app.include_router(setup_routes.router)     # SPEC §937: setup status and guide for the configuring agent
    assets_routes.install(app)                  # SPEC 922 slice 1: per-asset read (flag FINANCE_ASSETS_ENABLED), tool `beni`
    from . import shares_routes                 # shared ownership (flag FINANCE_SHARES_ENABLED): reads and the approved writes of shared items
    shares_routes.install(app)
    status_routes.install(app)                  # SPEC §936: read-only native status and bank listing, agent tools (visible)
    from . import portfolio_routes             # SPEC 942 slice P6: status, switch, approved writes and export of the native portfolio
    app.include_router(portfolio_routes.router)
    from . import portfolio_screen             # docs/dev/eri-finance-app-writes.md: the person's own screen edits of the native ledger (hidden, off by default)
    app.include_router(portfolio_screen.router)
    from . import plan_routes                  # SPEC 943: transfers list and the approved-write family native/plan/{prepare,write}
    app.include_router(plan_routes.router)
    plan_routes.install_visible(app)
    from . import plan_env_routes               # SPEC 943 B2/B5/B6: envelopes, daily spend, waterfall, affordability
    app.include_router(plan_env_routes.router)
    plan_env_routes.install_visible(app)
    from . import cashflow_routes               # docs/dev/eri-finance-cashflow.md CF0: status of the cash-flow layer (hidden, off by default)
    app.include_router(cashflow_routes.router)
    from . import cashflow_forecast_routes      # CF6: the projected cash, hidden behind FINANCE_PLAN_CASHFLOW_FORECAST
    app.include_router(cashflow_forecast_routes.router)
    from . import cashflow_appendix_routes      # CF13: the goal and debt what-ifs, hidden behind FINANCE_PLAN_CASHFLOW_APPENDIX
    app.include_router(cashflow_appendix_routes.router)
    from . import cashflow_activity_routes      # CF14: the activity ledger, hidden behind FINANCE_PLAN_CASHFLOW_ACTIVITY
    app.include_router(cashflow_activity_routes.router)
    from . import cashflow_year_routes          # CF7: the year view and the trend alerts, hidden behind FINANCE_PLAN_CASHFLOW_YEAR / _ALERTS
    app.include_router(cashflow_year_routes.router)
    from . import cashflow_allocation_routes     # CF8: the Allocation of the spendable month, hidden behind FINANCE_PLAN_CASHFLOW_PLAN
    app.include_router(cashflow_allocation_routes.router)
    from . import cashflow_report_routes         # CF9: the monthly report and the best month, hidden behind FINANCE_PLAN_CASHFLOW_PLAN
    app.include_router(cashflow_report_routes.router)
    from . import plan_rules_routes              # SPEC 943 B3/B4: rules, subscriptions, merchant lookup
    app.include_router(plan_rules_routes.router)
    plan_rules_routes.install_visible(app)
    from . import books_routes                   # docs/dev/eri-finance-settings.md: the person's own settings and workflows (flag FINANCE_BOOKS_ENABLED)
    app.include_router(books_routes.router)
    from . import tax_routes                    # docs/dev/eri-finance-cashflow.md 27: ERI Fiscale (hidden, FINANCE_PLAN_CASHFLOW_TAX, off by default)
    app.include_router(tax_routes.router)

    from . import audit_routes                  # G5: the person's own read audit (hidden); the records come from readaudit's middleware
    app.include_router(audit_routes.router)
    from .. import readaudit
    readaudit.install(app)

    @app.exception_handler(StoreError)
    async def _store_down(request: Request, exc: StoreError):
        from fastapi.responses import JSONResponse
        return JSONResponse({"detail": "the native store is not available"}, status_code=503)
