# SPDX-License-Identifier: MPL-2.0
"""ERI Finance participations and companies (SPEC 926): the reads of entities, registers, stakes and shareholder loans, and the hooks that make
a stake part of the assets layer (its sidecar in the snapshot, the net worth without the held items, returns instead of rental yields).

Everything answers 404 `finance.entity_disabled` unless `FINANCE_ENTITIES_ENABLED` AND `FINANCE_ASSETS_ENABLED` are on; with the flag off the
assets answer exactly what they did (no capability, no route in the OpenAPI document, no `equity_stake` category, no entity ops).
The writes are the approved ops of `entities/ops.py`, served by the assets `prepare|write` routes (one pair of write routes for the whole
Beni tab). A non-member of an entity gets the same 404 as a missing one; nothing here logs a name, a label, a percentage or an amount."""
from __future__ import annotations

import logging
from datetime import date, timedelta
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import PlainTextResponse
from fastapi.routing import APIRoute

from .. import fmt
from ..assets import model as M
from ..assets import service as AS
from ..entities import calc, enabled as flag_enabled, service as S
from ..entities.model import Holding
from ..entities.store import EntityStore, MemoryEntities, NOT_FOUND, PgEntities
from ..identity import Caller
from ..native import wiring as native
from ..native.store import StoreError, dsn_from_env
from ..wealthfolio import Wealthfolio
from . import assets_native as N
from . import contract as C
from . import routes as R

log = logging.getLogger("finance-agent.view.entities")
router = APIRouter(prefix="/app/view/v1", include_in_schema=False)
visible = APIRouter()
NOT_ENABLED = "finance.entity_disabled"


def enabled() -> bool:
    return flag_enabled()


def listed() -> bool:
    """The visible read joins the agent's tool list only with both flags AND a store: otherwise the OpenAPI document is byte-identical."""
    return enabled() and bool(dsn_from_env())


def caps() -> Dict[str, bool]:
    """Merged into the assets' capabilities: ABSENT (not false) while the flag is off, so every asset body's `meta` is what it was."""
    return {"entities": True, "equity_stakes": True, "shareholder_loans": True} if enabled() else {}


async def _on() -> None:
    if not enabled():
        raise HTTPException(404, NOT_ENABLED)


class EntityRoute(APIRoute):
    @property
    def include_in_schema(self) -> bool:
        return bool(self._listed) and listed()

    @include_in_schema.setter
    def include_in_schema(self, value: bool) -> None:
        self._listed = value


async def estore_of(request: Request) -> Optional[EntityStore]:
    """`app.state.entities_store` (tests), else Postgres from the native DSN, its schema ensured once per process; None without a database."""
    st = request.app.state
    s = getattr(st, "entities_store", None)
    if s is None:
        dsn = dsn_from_env()
        if not dsn:
            return None
        s = PgEntities(dsn)
        st.entities_store = s
    if not getattr(st, "entities_store_ready", False):
        try:
            await s.ensure_schema()
        except StoreError as e:
            raise HTTPException(503, f"the entities store is not available ({str(e)[:80]})") from None
        st.entities_store_ready = True
    return s


async def _need(request: Request) -> EntityStore:
    s = await estore_of(request)
    if s is None:
        raise HTTPException(503, "the entities store is not available: FINANCE_NATIVE_PG_DSN is not set")
    return s


async def _g(coro):
    try:
        return await coro
    except StoreError as e:
        raise HTTPException(404 if str(e) == NOT_FOUND else 503, str(e)[:80] if str(e) == NOT_FOUND else "the entities store is not available") from None


def _meta(request: Request, today: date, warnings: Optional[List[str]] = None) -> C.Meta:
    return C.Meta(provider="eri", as_of=today, currency=N._base(), sources=[C.Source(id="eri-entities", label="ERI entities", kind="manual", as_of=today)],
                  warnings=warnings or [], assumptions=["a stake counts once, as its value times the owner share; the entity's own content is never added"],
                  capabilities=N._caps(request))


# ── the net worth ───────────────────────────────────────────────────────────

class EntitiesNetWorth:
    """What the entities layer changes in the NATIVE net worth (SPEC 926.1): the assets and accounts an entity holds are counted through the stake,
    so they leave the personal total, and a `historical_cost` stake is valued at its adjusted basis. Only built while the flag is on."""

    def __init__(self, get_store):
        self._get = get_store

    async def adjust(self, person: str, recs, today: Optional[date] = None):
        """`(ids of held assets, {asset id: [synthetic valuation]})`."""
        s = await self._get()
        if s is None:
            return set(), {}
        held, stakes = await s.held(person, "asset"), await s.stakes(person)
        flows = await s.flows(person) if stakes else []
        extra: Dict[str, list] = {}
        for r in recs:
            st = stakes.get(r.id)
            v = S.historical_cost_valuation(r, st, [f for f in flows if f.asset_id == r.id], today or date.today()) if st else None
            if v is not None:
                extra[r.id] = [v]
        return held, extra

    async def held_accounts(self, person: str) -> set:
        s = await self._get()
        return await s.held(person, "account") if s is not None else set()


def net_worth_hook(request: Request) -> Optional[EntitiesNetWorth]:
    if not enabled():
        return None

    async def get():
        try:
            return await estore_of(request)
        except HTTPException:
            return None
    return EntitiesNetWorth(get)


# ── the snapshot hook ───────────────────────────────────────────────────────

async def augment(request: Request, snap) -> None:
    """Puts the entities' view of the caller on the assets snapshot: their stakes (with the register rows of the entities they belong to), the
    flows of those stakes and what entities hold. Never raises: a store that is down leaves the assets as plain assets and says so."""
    snap.stakes, snap.flows, snap.reg, snap.held = {}, {}, {}, set()
    try:
        s = await estore_of(request)
        if s is None:
            return
        snap.stakes = await s.stakes(snap.person)
        for f in await s.flows(snap.person):
            snap.flows.setdefault(f.asset_id, []).append(f)
        for st in snap.stakes.values():
            if st.entity_id and st.entity_id not in snap.reg:
                snap.reg[st.entity_id] = await s.register(snap.person, st.entity_id)
        snap.held = await s.held(snap.person, "asset")
    except (StoreError, HTTPException):
        snap.warnings = ["participations are unavailable right now: stakes are shown as plain assets"]
        return
    for r in snap.recs:
        st = snap.stakes.get(r.id)
        hv = S.historical_cost_valuation(r, st, snap.flows.get(r.id, []), snap.today) if st else None
        if hv is not None:
            snap.vals[r.id] = list(snap.vals.get(r.id, [])) + [hv]

    def hook(r, composed: C.Asset) -> C.Asset:
        st = snap.stakes.get(r.id)
        if st is None:
            return composed
        return composed.model_copy(update={"stake": S.stake_model(st, snap.reg.get(st.entity_id or ""), snap.flows.get(r.id, []))})
    snap.stake_hook = hook


def held_note(snap) -> List[str]:
    """What the asset totals leave out because an entity holds it (named in `basis.excludes`, SPEC 926.1)."""
    names = [r.name for r in snap.recs if r.id in getattr(snap, "held", set())]
    return [f"{n} (held by an entity: counted through the stake)" for n in names]


# ── returns of a stake ──────────────────────────────────────────────────────

def stake_profit(request: Request, snap, r, d1: date, d2: date) -> C.AssetProfitability:
    a = snap.compose(r)
    st = snap.stakes[r.id]
    fl = snap.flows.get(r.id, [])
    flows = [calc.Flow(f.day, f.amount, f.kind) for f in fl]
    p = calc.returns(flows, d1, d2, st.cost_basis, a.value, r.acquired_on, snap.today)
    basis = C.TotalBasis(includes=[f"{len([f for f in fl if f.kind not in calc.LOAN_KINDS])} confirmed movement(s) of the stake"],
                         excludes=["shareholder loans (a receivable listed apart: their principal is not a return)", "tax"], source="ERI stake movements", as_of=snap.today,
                         note="dividends are income received, net, no tax computed; a capital return lowers the cost basis and a contribution raises it, neither is income or cost; "
                              "the money-weighted return is annualised and needs two flows with opposite signs")
    return C.AssetProfitability(meta=_meta(request, snap.today, p.warnings), asset_id=a.id, date_from=d1, date_to=d2, currency=r.currency,
                                n_confirmed=len([f for f in flows if d1 <= f.day <= d2 and f.kind not in calc.LOAN_KINDS]), n_unconfirmed=0,
                                distributions_received=p.distributions_received, yield_on_cost=p.yield_on_cost, yield_on_value=p.yield_on_value,
                                total_gain=p.total_gain, multiple=p.multiple, money_weighted_return=p.money_weighted_return, basis=basis)


# ── reads ───────────────────────────────────────────────────────────────────

async def _caller(request: Request) -> Caller:
    return R._A().identity.identify(request)


async def _look(request: Request, who: Caller, w: Optional[Wealthfolio], rec, holdings: List[Holding]) -> C.EntityLookThrough:
    """The held items as far as the CALLER can read them: their own assets (the whole asset's value) and accounts; another member's is a row with no name and no value."""
    snap = await N._guard(N.snapshot(request, who, w))
    items: List[C.EntityHeld] = []
    totals: Dict[str, List[float]] = {}
    accounts: Dict[str, Any] = {}
    nat = R._is_native(request, who, w)
    if nat:
        st = native.get_store(request)
        accounts = {a.id: a for a in (await st.accounts(who.user))} if st is not None else {}
    for h in holdings:
        if h.kind == "asset":
            mine = snap.rec(h.ref_id) if snap else None
            if mine is None or h.person != who.user:
                items.append(C.EntityHeld(kind="asset", id="", mine=False))
                continue
            c = snap.compose(mine)
            items.append(C.EntityHeld(kind="asset", id=c.id, name=c.name, value=c.value_total, currency=c.currency, mine=True))
            if c.value_total is not None:
                totals.setdefault(c.currency, []).append(c.value_total)
        else:
            acc = accounts.get(h.ref_id) if h.person == who.user else None
            if acc is None:
                items.append(C.EntityHeld(kind="account", id="", mine=False))
                continue
            items.append(C.EntityHeld(kind="account", id=acc.id, name=acc.name, value=acc.balance, currency=acc.currency, mine=True))
            if acc.balance is not None:
                totals.setdefault(acc.currency, []).append(acc.balance)
    basis = C.TotalBasis(includes=[i.name for i in items if i.mine and i.value is not None], excludes=["items of other members (names and values are theirs)", "any personal total"],
                         source="ERI entities", as_of=snap.today if snap else None,
                         note="information beside your totals: what an entity holds is counted through the stake and never added; only what you can read is shown")
    return C.EntityLookThrough(items=items, totals=[C.AssetTotal(currency=c, value=round(sum(v), 2), count=len(v)) for c, v in sorted(totals.items())], basis=basis)


@router.get("/entities", dependencies=[Depends(R._on), Depends(_on)], response_model=C.Entities)
async def entities_list(request: Request, who: Caller = Depends(_caller)):
    s = await _need(request)
    today = R._A().oggi()
    rows: List[C.Entity] = []
    for rec, m in await _g(s.entities(who.user)):
        reg = await _g(s.register(who.user, rec.id)) if m.accepted else []
        mem = await _g(s.members(who.user, rec.id)) if m.accepted else []
        rows.append(S.entity_model(rec, m, reg, mem, who.user, detail=False))
    basis = C.TotalBasis(includes=[e.name for e in rows if e.accepted], excludes=["invitations not yet accepted", "the content of any entity (counted through a stake)"], source="ERI entities", as_of=today,
                         note="an entity you do not belong to does not exist for you; a pending invitation shows its name only")
    return C.Entities(meta=_meta(request, today), entities=rows, basis=basis)


async def _entity_or_404(request: Request, who: Caller, entity_id: str):
    s = await _need(request)
    got = await _g(s.entity(who.user, entity_id))
    if got is None:
        raise HTTPException(404, NOT_FOUND)
    return s, got[0], got[1]


@router.get("/entities/{entity_id}", dependencies=[Depends(R._on), Depends(_on)], response_model=C.EntityDetail)
async def entity_one(request: Request, entity_id: str, who: Caller = Depends(_caller), w: Optional[Wealthfolio] = Depends(R._wf)):
    s, rec, m = await _entity_or_404(request, who, entity_id)
    reg, mem, hold = await _g(s.register(who.user, rec.id)), await _g(s.members(who.user, rec.id)), await _g(s.holdings(who.user, rec.id))
    look = await _look(request, who, w, rec, hold) if hold else None
    return C.EntityDetail(meta=_meta(request, R._A().oggi()), entity=S.entity_model(rec, m, reg, mem, who.user), look_through=look)


@router.get("/entities/{entity_id}/register", dependencies=[Depends(R._on), Depends(_on)], response_model=C.EntityRegister)
async def entity_register(request: Request, entity_id: str, who: Caller = Depends(_caller)):
    s, rec, _m = await _entity_or_404(request, who, entity_id)
    reg = await _g(s.register(who.user, rec.id))
    rows, unl = S.register_rows(reg, who.user)
    return C.EntityRegister(meta=_meta(request, R._A().oggi()), entity_id=rec.id, register=rows, unlisted_percent=unl, basis=S.entity_basis(rec, reg))


@router.get("/entities/{entity_id}/accounts", dependencies=[Depends(R._on), Depends(_on)], response_model=C.EntityAccounts)
async def entity_accounts(request: Request, entity_id: str, who: Caller = Depends(_caller), w: Optional[Wealthfolio] = Depends(R._wf)):
    s, rec, _m = await _entity_or_404(request, who, entity_id)
    return C.EntityAccounts(meta=_meta(request, R._A().oggi()), entity_id=rec.id, look_through=await _look(request, who, w, rec, await _g(s.holdings(who.user, rec.id))))


async def _stake_one(request: Request, who: Caller, w: Optional[Wealthfolio], asset_id: str):
    snap, r = await N._one(request, who, w, asset_id)
    st = snap.stakes.get(r.id) if hasattr(snap, "stakes") else None
    if st is None:
        raise HTTPException(404, "finance.asset_not_found")          # not a stake: the same answer as a missing asset
    return snap, r, st


@router.get("/assets/{asset_id}/stake", dependencies=[Depends(R._on), Depends(N._on), Depends(_on)], response_model=C.StakeDetail)
async def stake_detail(request: Request, asset_id: str, who: Caller = Depends(_caller), w: Optional[Wealthfolio] = Depends(R._wf)):
    snap, r, st = await _stake_one(request, who, w, asset_id)
    a = snap.compose(r)
    reg = snap.reg.get(st.entity_id or "", [])
    est = None
    if st.entity_id:
        got = await (await _need(request)).entity(who.user, st.entity_id)
        est = calc.net_equity_estimate(got[0].equity, S.stake_percent(st, reg)) if got else None
    basis = C.TotalBasis(includes=[f"{r.name} ({a.value_as_of.isoformat() if a.value_as_of else 'no date'})"] if a.value is not None else [], excludes=([r.name] if a.value is None else []) + ["the entity's own accounts and assets (counted through the stake)"],
                         source="ERI stakes", as_of=a.value_as_of,
                         note=f"counted once: the value of the holding times your owner share ({a.my_share_percent if a.my_share_percent is not None else 100:g}%), never times the stake percentage as well; "
                              "a net-equity value is only ever offered as an estimate you approve")
    return C.StakeDetail(meta=_meta(request, snap.today, snap.warnings if hasattr(snap, "warnings") else None), asset_id=a.id, stake=a.stake, value_total=a.value_total, value=a.value, currency=r.currency,
                         net_equity_estimate=est, basis=basis)


@router.get("/assets/{asset_id}/shareholder-loans", dependencies=[Depends(R._on), Depends(N._on), Depends(_on)], response_model=C.ShareholderLoans)
async def stake_loans(request: Request, asset_id: str, who: Caller = Depends(_caller), w: Optional[Wealthfolio] = Depends(R._wf)):
    snap, r, _st = await _stake_one(request, who, w, asset_id)
    loans = await (await _need(request)).loans(who.user, r.id)
    total = round(sum(l.principal_residual for l in loans), 2) if loans else None
    return C.ShareholderLoans(meta=_meta(request, snap.today), asset_id=snap.cid()[r.id], currency=r.currency, loans=[S.loan_model(l, snap.today) for l in loans],
                              total_residual=total, basis=S.loans_basis(loans))


# ── the visible agent read ──────────────────────────────────────────────────

def _money(v: Optional[float], ccy: str) -> str:
    return "n.d." if v is None else f"{fmt.num(v, 0)} {ccy}"


@visible.get("/native/entities", operation_id="native_entities", response_class=PlainTextResponse, dependencies=[Depends(R._caller), Depends(R._on), Depends(_on)],
             summary="The person's companies and other entities they belong to (register, equity) and their equity stakes with value, cost basis, returns and shareholder loans. view=list|entity|stake|loans; item = id or part of the name")
async def native_entities(request: Request, view: str = Query("list", pattern="^(list|entity|stake|loans)$"), item: str = Query("", max_length=100),
                          who: Caller = Depends(_caller), w: Optional[Wealthfolio] = Depends(R._wf)):
    s = await _need(request)
    L: List[str] = []
    q = item.strip().lower()
    if view in ("list", "entity"):
        rows = [(e, m) for e, m in await _g(s.entities(who.user)) if m.accepted and (view == "list" or e.id == item or (q and q in e.name.lower()))]
        for e, m in rows:
            reg = await _g(s.register(who.user, e.id))
            mine = next((r.percent for r in reg if r.person == who.user), None)
            L.append(f"- {e.name} [{e.id}] {e.kind}, {e.status}, {m.role}: " + (f"equity {_money(e.equity, e.currency)} as of {e.equity_as_of or 'n/a'}, " if e.equity is not None else "no equity declared, ")
                     + (f"your row {mine:g}%, " if mine is not None else "no row of yours, ") + S.summary(reg))
            if view == "entity":
                rrows, _u = S.register_rows(reg, who.user)
                L += [f"  {x.kind}: {x.holder_label} {x.percent:g}%" + (" (third party)" if x.third_party else "") for x in rrows]
        if not rows:
            L.append("No such entity among the ones the person belongs to. Say you do not see it; never say it does not exist.")
        if view == "list":
            invited = [e for e, m in await _g(s.entities(who.user)) if not m.accepted]
            if invited:
                L.append(f"{len(invited)} invitation(s) waiting for the person.")
        L.append("Percentages are as typed by the members, never normalised; under 100 the rest is not listed. The content of an entity is counted through the stake, never added.")
    else:
        snap = await N._guard(N.snapshot(request, who, w))
        stakes = getattr(snap, "stakes", {}) if snap else {}
        recs = [r for r in (snap.recs if snap else []) if r.id in stakes and (not q or r.id == item or r.provider_asset_id == item or q in r.name.lower())]
        for r in recs:
            a = snap.compose(r)
            st = a.stake
            if view == "stake":
                L.append(f"- {a.name} [{a.id}] {_money(a.value, a.currency)} (my share of {_money(a.value_total, a.currency)}, as of {a.value_as_of or 'n/a'}), stake {st.stake_percent if st.stake_percent is not None else 'n/a'}% of the entity, "
                         f"cost basis {_money(st.cost_basis, a.currency)}, method {st.valuation_method}" + (", estimate waiting for approval" if a.pending_estimate else ""))
                p = stake_profit(request, snap, r, date(snap.today.year, 1, 1), snap.today)
                L.append(f"  distributions this year {_money(p.distributions_received, p.currency)}, yield on cost {p.yield_on_cost}%, yield on value {p.yield_on_value}%, total gain {_money(p.total_gain, p.currency)}, "
                         f"multiple {p.multiple}, money-weighted return {p.money_weighted_return}%")
                L += ["  " + w_ for w_ in p.meta.warnings]
            else:
                for l in await s.loans(who.user, r.id):
                    L.append(f"- {a.name}: loan to the company, owed {_money(l.principal_residual, a.currency)} as of {l.residual_as_of}" + (f", rate {l.rate_annual}%" if l.rate_annual is not None else "")
                             + (", subordinated" if l.subordinated else ""))
        if not recs:
            L.append("No such stake among the person's own. Say you do not see it; never say it does not exist.")
        L.append("A stake counts once: the holding's value times the owner share. Loans are receivables listed apart, not discounted, with the credit risk of the company.")
    return PlainTextResponse(fmt.clip("\n".join(L)))


def install(app: Any) -> None:
    app.include_router(router)
    for r in visible.routes:
        app.router.add_api_route(r.path, r.endpoint, methods=sorted(r.methods or {"GET"}), operation_id=r.operation_id, summary=r.summary,
                                 dependencies=list(r.dependencies), response_class=r.response_class, route_class_override=EntityRoute)
