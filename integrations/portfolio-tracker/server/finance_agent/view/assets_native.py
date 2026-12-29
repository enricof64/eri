# SPDX-License-Identifier: MPL-2.0
"""ERI Finance assets, the ERI-stored part (SPEC 922 phases 1-8): the native store and the wrapper sidecar behind the SAME routes.

Everything answers 404 unless `FINANCE_ASSETS_ENABLED` is on (the slice-1 flag); the store needs the native database (`FINANCE_NATIVE_PG_DSN`,
or `app.state.assets_store` in tests). With no store a wrapper person gets EXACTLY the slice-1 pass-through. Hidden routes only, except ONE
visible read (`native_assets`) that joins the agent's tool list only while the flag and a store are on.

Who sees what: the caller's own assets (owner rows), never another person's: a missing and a foreign asset are the same 404.
Writes are approved ops (`assets/prepare` + `assets/write`, SPEC 922.8): frozen arguments and a revision, `StaleRequest` -> 409."""
from __future__ import annotations

import logging
import os
from datetime import date, timedelta
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import PlainTextResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, Field

from .. import fmt
from ..assets import calc, ops_assets, recon, service, valuation
from ..assets.model import AssetRec
from ..assets.service import LoanInfo
from ..assets.store import AssetStore, PgAssets
from ..identity import Caller
from ..native import wiring as native
from ..native.store import StoreError, dsn_from_env
from ..plan.opsbase import Ctx, OpError, StaleRequest
from ..plan.types import tx_ids
from ..wealthfolio import Wealthfolio, WealthfolioError
from . import contract as C
from . import routes as R
from .adapters import ReadOnlyWealthfolio
from .assets import read_assets, read_liabilities

log = logging.getLogger("finance-agent.view.assets")
router = APIRouter(prefix="/app/view/v1", include_in_schema=False)
visible = APIRouter()


def enabled() -> bool:
    return (os.environ.get("FINANCE_ASSETS_ENABLED") or "").strip().lower() in ("1", "true", "yes", "on")


async def _on() -> None:
    if not enabled():
        raise HTTPException(404, "assets are off on this server (FINANCE_ASSETS_ENABLED)")


def _base() -> str:
    return os.environ.get("FINANCE_BASE_CURRENCY") or "EUR"


def listed() -> bool:
    """The visible read joins the agent's tool list only with the flag AND a store: otherwise the document is byte-identical."""
    return enabled() and bool(dsn_from_env())


class AssetRoute(APIRoute):
    @property
    def include_in_schema(self) -> bool:
        return bool(self._listed) and listed()

    @include_in_schema.setter
    def include_in_schema(self, value: bool) -> None:
        self._listed = value


async def store_of(request: Request) -> Optional[AssetStore]:
    """`app.state.assets_store` (tests), else Postgres from the native DSN, its schema ensured once per process; None without a database."""
    st = request.app.state
    s = getattr(st, "assets_store", None)
    if s is None:
        dsn = dsn_from_env()
        if not dsn:
            return None
        s = PgAssets(dsn)
        st.assets_store = s
    if not getattr(st, "assets_store_ready", False):
        try:
            await s.ensure_schema()
        except StoreError as e:
            raise HTTPException(503, f"the assets store is not available ({str(e)[:80]})") from None
        st.assets_store_ready = True
    return s


def net_worth_source(request: Request):
    """The assets for the NATIVE net worth, or None while the flag is off (then the adapter is exactly what it was)."""
    if not enabled():
        return None
    from ..assets.networth import AssetsNetWorth

    async def get():
        try:
            return await store_of(request)
        except HTTPException:
            return None
    from . import entities_routes as ER
    return AssetsNetWorth(get, _base(), ER.net_worth_hook(request))             # None while the entities flag is off (SPEC 926)


async def household_block(request: Request, members, agreed) -> List[C.HouseholdAsset]:
    """The co-owned assets of the household for the household screen; empty with the flag off, no store or a store that is down."""
    if not enabled() or not agreed:
        return []
    try:
        s = await store_of(request)
        if s is None:
            return []
        from ..assets import household as H
        return H.block(await s.household_assets(list(members)), set(agreed), H.rule())
    except (HTTPException, StoreError):
        return []


async def _caller(request: Request) -> Caller:
    return R._A().identity.identify(request)


def _reader(request: Request):
    """The document reader: one injected on `app.state.assets_documents` (tests), else the Paperless one the operator opted into, else None."""
    st = request.app.state
    r = getattr(st, "assets_documents", None)
    if r is None:
        from ..assets import paperless
        r = paperless.from_env()
        if r is not None:
            st.assets_documents = r
    return r


def _caps(request: Request) -> Dict[str, bool]:
    from . import entities_routes as ER
    return {"assets": True, "liabilities": True, "asset_valuations": True, "rental_profitability": True,
            "asset_documents": _reader(request) is not None,
            "valuation_providers": valuation.enabled() and bool(valuation.REGISTRY), **ER.caps()}      # SPEC 926: keys only while the entities flag is on


def _meta(request: Request, today: date, warnings: Optional[List[str]] = None, provider: str = "eri") -> C.Meta:
    return C.Meta(provider=provider, as_of=today, currency=_base(),
                  sources=[C.Source(id="eri-assets", label="ERI assets", kind="manual", as_of=today)], warnings=warnings or [],
                  assumptions=["each value is the latest accepted valuation, my share of it, in the asset's own currency, not converted"],
                  capabilities=_caps(request))


async def _guard(coro):
    try:
        return await coro
    except WealthfolioError as e:
        raise HTTPException(502, f"Wealthfolio refused the read ({e.status})") from None
    except StoreError as e:
        raise HTTPException(503, f"the assets store is not available ({str(e)[:80]})") from None


class Snap:
    """What one request needs, loaded once: the caller's records and the loans they may link."""
    def __init__(self, store: AssetStore, person: str, today: date, native_mode: bool, recs: List[AssetRec], vals, links, terms, loans):
        self.store, self.person, self.today, self.native, self.recs, self.vals, self.links, self.terms, self.loans = (
            store, person, today, native_mode, recs, vals, links, terms, loans)

    def cid(self) -> Dict[str, str]:
        return {r.id: (r.provider_asset_id or r.id) for r in self.recs}

    def rec(self, asset_id: str) -> Optional[AssetRec]:
        return next((r for r in self.recs if r.id == asset_id or r.provider_asset_id == asset_id), None)

    def compose(self, r: AssetRec, base_value=None) -> C.Asset:
        projects = None
        resolver = getattr(self, "projects", None)
        if resolver is not None:
            projects = resolver
        c = service.compose(r, self.vals.get(r.id, []), [l for l in self.links if l.asset_id == r.id], self.terms, self.loans, self.person,
                            self.today, base_value, projects)
        hook = getattr(self, "stake_hook", None)               # SPEC 926: set by `entities_routes.augment` only while the entities flag is on
        return hook(r, c) if hook is not None else c


async def loans_for(request: Request, who: Caller, w: Optional[Wealthfolio], native_mode: bool, today: date) -> Dict[str, LoanInfo]:
    out: Dict[str, LoanInfo] = {}
    if native_mode:
        st = native.get_store(request)
        for a in (await st.accounts(who.user)) if st is not None else []:
            if a.kind == "loan":
                out[a.id] = LoanInfo(a.id, a.name, a.currency, None if a.balance is None else abs(a.balance), a.balance_at,
                                     "manual" if a.manual else "bank")
    elif w is not None:
        for l in (await read_liabilities(ReadOnlyWealthfolio(w), today, _base())).liabilities:
            out[l.id] = LoanInfo(l.id, l.name, l.currency, l.principal_residual, l.residual_as_of, "wealthfolio")
    return out


async def snapshot(request: Request, who: Caller, w: Optional[Wealthfolio]) -> Optional[Snap]:
    s = await store_of(request)
    if s is None:
        return None
    today = R._A().oggi()
    nat = R._is_native(request, who, w)
    recs = await s.assets(who.user)
    vals = {r.id: await s.valuations(who.user, r.id) for r in recs}
    snap = Snap(s, who.user, today, nat, recs, vals, await s.links(who.user), await s.terms(who.user), await loans_for(request, who, w, nat, today))
    res = getattr(request.app.state, "assets_projects", None)
    if res is not None:
        snap.projects = list(await res(who.user))
    from . import entities_routes as ER
    if ER.enabled():
        await ER.augment(request, snap)
    return snap


def _counted(snap: Snap, rows: List[C.Asset]) -> List[C.Asset]:
    """SPEC 926.1: an asset an entity holds is counted through the stake, so it is in the list and out of the totals. No entity: the rows as they were."""
    held = getattr(snap, "held", None)
    return [a for a in rows if a.id not in held] if held else rows


def _with_held(snap: Snap, out: C.Assets, rows: List[C.Asset]) -> C.Assets:
    held = getattr(snap, "held", None)
    if not held:
        return out
    names = [a.name for a in rows if a.id in held]
    return out.model_copy(update={"basis": out.basis.model_copy(update={"excludes": out.basis.excludes + [f"{n} (held by an entity: counted through the stake)" for n in names]})})


def _filter(rows: List[C.Asset], category: str, status: str) -> List[C.Asset]:
    return [a for a in rows if (not category or a.category == category) and (not status or a.status == status)]


async def list_native(request: Request, snap: Snap, category: str, status: str) -> C.Assets:
    rows = _filter(sorted((snap.compose(r) for r in snap.recs), key=lambda a: (a.category, a.name.lower())), category, status)
    return _with_held(snap, C.Assets(meta=_meta(request, snap.today, service.warnings(rows)), assets=rows, totals=service.totals(_counted(snap, rows)),
                                     basis=service.basis(_counted(snap, rows), "ERI assets"),
                                     groups=service.groups(rows, _counted(snap, rows))), rows)


async def list_overlay(request: Request, snap: Snap, base: C.Assets, category: str, status: str) -> C.Assets:
    """Wrapper: the provider's rows, each completed by its sidecar row when there is one, plus the person's ERI-only assets."""
    by = {r.provider_asset_id: r for r in snap.recs if r.provider == service.PROVIDER and r.provider_asset_id}
    rows: List[C.Asset] = []
    for a in base.assets:
        r = by.get(a.id)
        if r is None:
            rows.append(a)
            continue
        r.name, r.currency = a.name, a.currency
        c = snap.compose(r, (a.value, a.value_as_of, a.value_source, a.value_kind))
        rows.append(c.model_copy(update={"provider_kind": a.provider_kind, "status": a.status if a.status != "held" else c.status}))
    rows += [snap.compose(r) for r in snap.recs if r.provider is None]
    rows = _filter(sorted(rows, key=lambda a: (a.category, a.name.lower())), category, status)
    meta = base.meta.model_copy(update={"capabilities": {**base.meta.capabilities, **_caps(request)}})
    return _with_held(snap, C.Assets(meta=meta, assets=rows, totals=service.totals(_counted(snap, rows)) if any(a.scope for a in rows) else base.totals,
                                     basis=service.basis(_counted(snap, rows), "Wealthfolio and ERI assets") if any(a.scope for a in rows) else base.basis,
                                     groups=service.groups(rows, _counted(snap, rows))), rows)


async def liabilities_view(request: Request, snap: Snap) -> C.Liabilities:
    rows = service.liabilities(snap.loans, snap.terms, snap.links, snap.today)
    cid = snap.cid()
    for r in rows:
        r.asset_ids = sorted({cid.get(i, i) for i in r.asset_ids})
    tot: Dict[str, List[float]] = {}
    for r in rows:
        if r.principal_residual is not None:
            tot.setdefault(r.currency, []).append(r.principal_residual)
    dates = [r.residual_as_of for r in rows if r.residual_as_of]
    basis = C.TotalBasis(includes=[r.name for r in rows if r.principal_residual is not None], excludes=[r.name for r in rows if r.principal_residual is None],
                         source="ERI accounts and loan terms", as_of=min(dates) if dates else None,
                         note="the residual is the one typed in the loan terms, else the latest balance of the account; equity of an asset is its value minus the share of the residual linked to it")
    return C.Liabilities(meta=_meta(request, snap.today), liabilities=rows, totals=[C.AssetTotal(currency=c, value=round(sum(v), 2), count=len(v)) for c, v in sorted(tot.items())], basis=basis)


# ── approved writes ─────────────────────────────────────────────────────────

class OpIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    operation: str = Field(max_length=40)
    args: Dict[str, Any] = Field(default_factory=dict)
    via: str = Field(default="screen", pattern="^(screen|card)$")


async def _ctx(request: Request, who: Caller, w: Optional[Wealthfolio], store: AssetStore, via: str, entities: bool = False) -> Ctx:
    A = R._A()
    nat = R._is_native(request, who, w)
    today = A.oggi()
    stores: Dict[str, Any] = {"assets": store}
    from . import entities_routes as ER
    if entities and ER.enabled():                            # SPEC 926: the entity ops find their store by name (the plain asset ops never touch it)
        stores["entities"] = await ER._need(request)
    ctx = Ctx(stores, request=request, actor="agent_card" if via == "card" else "person")

    async def loans(person: str):
        return await loans_for(request, who, w, nat, today)

    async def accounts(person: str):
        try:
            return {c.id: c for c in A._conti(who)[1]}
        except HTTPException:
            return {}

    async def joint(person: str):
        try:
            return [c.id for c in A._conti(who)[1] if c.cointestato]
        except HTTPException:
            return []

    async def txs(person: str, days: int = 400):
        try:
            rows, _s, _c = await A._load_txs(request, who, today - timedelta(days=days), today)
            return rows
        except HTTPException:
            return []
    ctx.loans_loader, ctx.joint_loader, ctx.accounts_loader, ctx.tx_loader, ctx.today = loans, joint, accounts, txs, lambda: today  # type: ignore[attr-defined]
    return ctx


def _op(name: str):
    op = ops_assets.ASSET_OPS.get(name)
    if op is None:
        from ..entities import enabled as _ent_on, ops as _eops
        op = _eops.ENTITY_OPS.get(name) if _ent_on() else None
    if op is None:
        raise HTTPException(422, "unknown operation")
    return op


def _err(e: Exception) -> HTTPException:
    if isinstance(e, StaleRequest):
        return HTTPException(409, "the data changed since the request: " + str(e)[:160])
    msg = str(e)[:200]
    code = 404 if msg.startswith(("finance.asset_not_found", "finance.entity_not_found")) else 403 if msg.startswith("finance.entity_forbidden") else 422
    return HTTPException(code, msg)


def _entity_op_names():
    from ..entities import ops as _eops
    return _eops.ENTITY_OPS


def _entity_card(name: str) -> str:
    from ..entities import ops as _eops
    return _eops.CARD_TEXT[name]


async def _need_store(request: Request) -> AssetStore:
    s = await store_of(request)
    if s is None:
        raise HTTPException(503, "the assets store is not available: FINANCE_NATIVE_PG_DSN is not set")
    return s


@router.post("/native/assets/prepare", dependencies=[Depends(R._on), Depends(_on)], include_in_schema=False)     # the path brain-assist's writes use
@router.post("/assets/prepare", dependencies=[Depends(R._on), Depends(_on)])
async def assets_prepare(body: OpIn, request: Request, who: Caller = Depends(_caller), w: Optional[Wealthfolio] = Depends(R._wf)) -> Dict[str, Any]:
    op = _op(body.operation)
    ctx = await _ctx(request, who, w, await _need_store(request), body.via, op.name in _entity_op_names())
    try:
        clean = op.validate(dict(body.args))
        prep = await op.prepare(ctx, who.user, clean)
    except (OpError, StaleRequest, StoreError) as e:
        raise _err(e) from None
    return {"operation": op.name, "args": {k: v for k, v in clean.items() if k != "rev"}, "rev": prep.rev, "preview": prep.preview,
            "card": ops_assets.CARD_TEXT.get(op.name) or _entity_card(op.name)}


@router.post("/native/assets/write", dependencies=[Depends(R._on), Depends(_on)], include_in_schema=False)
@router.post("/assets/write", dependencies=[Depends(R._on), Depends(_on)])
async def assets_write(body: OpIn, request: Request, who: Caller = Depends(_caller), w: Optional[Wealthfolio] = Depends(R._wf)) -> Dict[str, Any]:
    op = _op(body.operation)
    ctx = await _ctx(request, who, w, await _need_store(request), body.via, op.name in _entity_op_names())
    try:
        rev = body.args.get("rev")
        clean = op.validate({k: v for k, v in body.args.items() if k != "rev"})
        if rev:
            clean["rev"] = rev
        done = await op.execute(ctx, who.user, clean)
    except (OpError, StaleRequest, StoreError) as e:
        raise _err(e) from None
    log.info("assets: %s done", op.name)                     # never an id, a name or an amount in a log line
    return {"ok": True, "message": done}


# ── reads ───────────────────────────────────────────────────────────────────

async def _one(request: Request, who: Caller, w: Optional[Wealthfolio], asset_id: str) -> Tuple[Snap, AssetRec]:
    snap = await _guard(snapshot(request, who, w))
    r = snap.rec(asset_id) if snap else None
    if snap is None or r is None:
        raise HTTPException(404, "finance.asset_not_found")
    return snap, r


@router.get("/assets/reconciliation", dependencies=[Depends(R._on), Depends(_on)], response_model=C.Reconciliation)
async def reconciliation(request: Request, asset: str = Query("", max_length=100), tolerance: float = Query(recon.DEFAULT_TOLERANCE, ge=0, le=10),
                         window: int = Query(recon.DEFAULT_WINDOW, ge=1, le=120), who: Caller = Depends(_caller),
                         w: Optional[Wealthfolio] = Depends(R._wf)):
    snap = await _guard(snapshot(request, who, w))
    if snap is None:
        raise HTTPException(404, "finance.asset_not_found")
    recs = [snap.rec(asset)] if asset else list(snap.recs)
    if asset and recs[0] is None:
        raise HTTPException(404, "finance.asset_not_found")
    reader = _reader(request)
    idx = await _tx_index(request, who, snap.today - timedelta(days=800), snap.today)
    docs: List[recon.DocRef] = []
    txs: List[recon.PayTx] = []
    paid = set()
    for r in recs:
        links = [l for l in snap.links if l.asset_id == r.id]
        ids = [l.target_id for l in links if l.kind == "document" and l.role in ("invoice", "other", "")]
        if reader is not None and ids:
            got = await reader.refs(ids)
            docs += [got[i] for i in ids if i in got]
        for l in links:
            if l.kind == "transaction" and l.confirmed and l.cost_kind in calc.COST_KINDS and l.target_id in idx:
                d, a, t = idx[l.target_id]
                if a < 0:
                    txs.append(recon.PayTx(l.target_id, d, -a, t))
            if l.kind == "invoice_payment" and "|" in l.target_id:
                paid.add(tuple(l.target_id.split("|", 1)))
    pairs, unpaid, unmatched = recon.pair(docs, txs, paid, tolerance, window)
    return C.Reconciliation(meta=_meta(request, snap.today), asset_id=(recs[0].provider_asset_id or recs[0].id) if asset else None,
                            pairs=[C.ReconciliationPair(**p) for p in pairs], unpaid_documents=unpaid, unmatched_transactions=unmatched,
                            tolerance_percent=tolerance, window_days=window)


@router.get("/assets/resolve", dependencies=[Depends(R._on), Depends(_on)])
async def resolve(request: Request, ids: str = Query("", max_length=1200), who: Caller = Depends(_caller), w: Optional[Wealthfolio] = Depends(R._wf)) -> Dict[str, Any]:
    """SPEC 922.3/922.6, for the project page and the Brain: what a link to an asset reads as FOR THE CALLER. An asset of the caller gives its name
    and category (never a value); anything else, missing or somebody else's, reads the same «unavailable», so existence is not revealed.
    A project member who is not an owner therefore gets only the fact of a link (stricter than the spec's optional «name visible to members»)."""
    want = [i for i in (x.strip() for x in ids.split(",")) if i][:50]
    snap = await _guard(snapshot(request, who, w))
    out = {}
    for i in want:
        r = snap.rec(i) if snap else None
        out[i] = {"available": True, "name": r.name, "category": r.category} if r else {"available": False}
    return {"assets": out}


@router.get("/assets/household", dependencies=[Depends(R._on), Depends(_on)], response_model=C.HouseholdAssets)
async def household_assets(request: Request, who: Caller = Depends(_caller)):
    """SPEC 922.3: the co-owned assets of the caller's household, for the household screen. A route of its own, so the household body of §917 is untouched."""
    st, _sc, (hid, members) = R._household_ctx(request, who)
    shares = {s.person: s for s in await st.household_shares(list(members))}
    rows = await household_block(request, members, {m for m, s in shares.items() if s.include})
    return C.HouseholdAssets(meta=C.Meta(provider="eri-household", as_of=R._A().oggi(), currency=_base(), capabilities=_caps(request)), household_id=hid, assets=rows)


class HintIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    subject: str = Field(max_length=200)


@router.post("/assets/intake-hint", dependencies=[Depends(R._on), Depends(_on)])
async def intake_hint(body: HintIn, request: Request, who: Caller = Depends(_caller), w: Optional[Wealthfolio] = Depends(R._wf)) -> Dict[str, Any]:
    """SPEC 922.7 (§858): how many of the CALLER'S OWN assets does a forwarded mail's subject name? A count, never a name or an id: the mail
    reply and its notification must carry no asset name. Reads only; nothing is linked (a link is a card the person approves)."""
    snap = await _guard(snapshot(request, who, w))
    if snap is None:
        return {"matches": 0}
    return {"matches": len(recon.name_matches(body.subject, {r.id: r.name for r in snap.recs}))}


@router.get("/assets/providers", dependencies=[Depends(R._on), Depends(_on)])
async def providers(request: Request, category: str = Query("", max_length=20), asset: str = Query("", max_length=100), who: Caller = Depends(_caller),
                    w: Optional[Wealthfolio] = Depends(R._wf)) -> Dict[str, Any]:
    """The installed providers (what each needs, whether the installer suggests it for a category, its last health) and the switch state."""
    health = {}
    try:
        s = await store_of(request)
        health = {h["provider"]: h for h in (await s.provider_health())} if s is not None else {}
    except (HTTPException, StoreError):
        pass
    pm = valuation.provider_map()
    on: Dict[str, Dict[str, Any]] = {}
    if asset:                                              # this asset's own opt-ins (a missing or foreign asset: none)
        snap = await _guard(snapshot(request, who, w))
        r = snap.rec(asset) if snap else None
        on = {x["provider"]: x for x in (await snap.store.val_settings(who.user, r.id) if r else [])}
    return {"enabled": valuation.enabled(), "providers": [
        {"id": p.id, "categories": list(p.categories), "needs": list(p.needs), "suggested": bool(category) and p.id in pm.get(category, []),
         "on": bool(on.get(p.id, {}).get("enabled")), "auto_accept": bool(on.get(p.id, {}).get("auto_accept")),
         "health": {k: health[p.id][k] for k in ("state", "last_ok_at", "last_error")} if p.id in health else None}
        for _, p in sorted(valuation.REGISTRY.items()) if not category or category in p.categories]}


@router.get("/assets/{asset_id}/valuations", dependencies=[Depends(R._on), Depends(_on)], response_model=C.AssetValuations)
async def valuations(request: Request, asset_id: str, who: Caller = Depends(_caller), w: Optional[Wealthfolio] = Depends(R._wf)):
    snap, r = await _one(request, who, w, asset_id)
    vs = [service._val(v) for v in reversed(snap.vals.get(r.id, []))]
    a = snap.compose(r)
    basis = C.TotalBasis(includes=[f"{v.source} ({v.date.isoformat()})" for v in vs if v.accepted], excludes=[f"{v.source} (waiting for approval)" for v in vs if not v.accepted],
                         source="ERI assets", as_of=a.value_as_of, note="a manual value dated after an estimate always wins; an estimate counts once approved")
    return C.AssetValuations(meta=_meta(request, snap.today), asset_id=a.id, valuations=vs, basis=basis)


@router.post("/assets/{asset_id}/valuations/refresh", dependencies=[Depends(R._on), Depends(_on)])
async def valuations_refresh(request: Request, asset_id: str, who: Caller = Depends(_caller), w: Optional[Wealthfolio] = Depends(R._wf)) -> Dict[str, Any]:
    """The person asks the providers they opted into for this asset (a screen button). Nothing runs on a schedule here."""
    snap, r = await _one(request, who, w, asset_id)
    if not valuation.enabled():
        raise HTTPException(404, "valuation providers are off on this server (FINANCE_ASSETS_VALUATION_ENABLED)")
    return await _guard(valuation.refresh(snap.store, who.user, r, snap.today))


async def _tx_index(request: Request, who: Caller, d1: date, d2: date) -> Dict[str, Tuple[date, float, str]]:
    try:
        rows, _s, _c = await R._A()._load_txs(request, who, d1, d2)
    except HTTPException:
        return {}
    return {i: (t.date, t.amount, t.desc) for i, t in zip(tx_ids(rows), rows)}


@router.get("/assets/{asset_id}/transactions", dependencies=[Depends(R._on), Depends(_on)], response_model=C.AssetTransactions)
async def asset_transactions(request: Request, asset_id: str, confirmed: Optional[bool] = Query(None), who: Caller = Depends(_caller),
                             w: Optional[Wealthfolio] = Depends(R._wf)):
    snap, r = await _one(request, who, w, asset_id)
    idx = await _tx_index(request, who, snap.today - timedelta(days=800), snap.today)
    links = [l for l in snap.links if l.asset_id == r.id and l.kind == "transaction"]
    rows = [C.AssetTransaction(id=l.target_id, link_id=l.id, day=idx[l.target_id][0] if l.target_id in idx else None,
                               amount=idx[l.target_id][1] if l.target_id in idx else None, description=idx[l.target_id][2][:120] if l.target_id in idx else None,
                               cost_kind=l.cost_kind, origin=l.origin, confirmed=l.confirmed)  # type: ignore[arg-type]
            for l in links if confirmed is None or l.confirmed == confirmed]
    return C.AssetTransactions(meta=_meta(request, snap.today), asset_id=r.provider_asset_id or r.id, transactions=rows,
                               n_confirmed=sum(1 for l in links if l.confirmed), n_unconfirmed=sum(1 for l in links if not l.confirmed))


async def profit_of(request: Request, snap: Snap, who: Caller, r: AssetRec, d1: date, d2: date) -> C.AssetProfitability:
    if r.id in getattr(snap, "stakes", {}):                  # SPEC 926: the returns of a stake, not rental yields
        from . import entities_routes as ER
        return ER.stake_profit(request, snap, r, d1, d2)
    a = snap.compose(r)
    idx = await _tx_index(request, who, d1, d2)
    links = [l for l in snap.links if l.asset_id == r.id and l.kind == "transaction"]
    entries, n_un = [], 0
    for l in links:
        got = idx.get(l.target_id)
        if got is None or not d1 <= got[0] <= d2:
            continue
        if not l.confirmed:
            n_un += 1
            continue
        amt = got[1] if l.cost_kind in calc.INCOME_KINDS else -got[1]
        entries.append(calc.Entry(got[0], amt, l.cost_kind))
    rental = r.rental or {}
    pu = r.purchase or {}
    avg = service.average_equity(snap.vals.get(r.id, []), a.my_share_percent, a.debt, d1, d2)
    p = calc.profitability(entries, d1, d2, a.value, pu.get("price"), pu.get("down_payment"), a.equity, rental.get("rent_expected_monthly") if r.subtype == "rental" else None,
                           service.calc_day(rental.get("lease_start")), service.calc_day(rental.get("lease_end")), avg)
    warns = list(p.warnings)
    if n_un:
        warns.append(f"{n_un} proposed movement(s) are not confirmed and are left out")
    if r.currency != _base():
        warns.append("movements are in the base currency and are not converted to the asset's currency")
    basis = C.TotalBasis(includes=[f"{len(entries)} confirmed movement(s)"], excludes=[f"{n_un} unconfirmed movement(s)", "tax"], source="ERI asset links", as_of=snap.today,
                         note="yields are on " + (p.reference or "no reference") + "; cash-on-cash is on the " + (p.cash_base or "no base").replace("_", " ") + (" (the debt is today's residual for every month)" if p.cash_base == "average_equity" else "") + "; mortgage principal is a transfer, not a cost; no tax is computed (verify with a tax advisor)")
    return C.AssetProfitability(meta=_meta(request, snap.today, warns), asset_id=a.id, date_from=d1, date_to=d2, currency=r.currency,
                                rent_received=p.rent_received, costs_by_kind=p.costs_by_kind, noi=p.noi, gross_yield=p.gross_yield, net_yield=p.net_yield,
                                gross_yield_purchase=p.gross_yield_purchase, net_yield_purchase=p.net_yield_purchase, cash_on_cash=p.cash_on_cash,
                                cash_base=p.cash_base, versus_expected=p.versus_expected, reference=p.reference, vacancy_months=p.vacancy_months,  # type: ignore[arg-type]
                                n_confirmed=len(entries), n_unconfirmed=n_un, basis=basis,
                                income_by_kind=p.income_by_kind, monthly=[C.AssetMonth(**m) for m in p.monthly], months=p.months or None,
                                months_with_income=p.months_with_income if p.months else None, financing=p.financing, cash_flow=p.cash_flow,
                                monthly_avg_noi=p.monthly_avg_noi)


def _period(snap: Snap, d_from: str, d_to: str) -> Tuple[date, date]:
    try:
        t = date.fromisoformat(d_to) if d_to else snap.today
        f = date.fromisoformat(d_from) if d_from else date(t.year, 1, 1)
    except ValueError:
        raise HTTPException(422, "from and to are YYYY-MM-DD") from None
    if f > t or (t - f).days > 3700:
        raise HTTPException(422, "from is before to, within ten years")
    return f, t


@router.get("/assets/{asset_id}/profitability", dependencies=[Depends(R._on), Depends(_on)], response_model=C.AssetProfitability)
async def asset_profitability(request: Request, asset_id: str, d_from: str = Query("", alias="from", max_length=10), d_to: str = Query("", alias="to", max_length=10),
                              who: Caller = Depends(_caller), w: Optional[Wealthfolio] = Depends(R._wf)):
    snap, r = await _one(request, who, w, asset_id)
    f, t = _period(snap, d_from, d_to)
    return await _guard(profit_of(request, snap, who, r, f, t))


async def return_of(request: Request, snap: Snap, who: Caller, r: AssetRec) -> C.AssetReturn:
    """SPEC 922.13: acquisition breakdown + confirmed movements + typed lines, over the whole holding (`calc.return_summary`)."""
    pu = r.purchase or {}
    lines_pu = list(pu.get("lines") or [])
    acq = calc.acquisition(pu.get("price"), pu.get("fees"), lines_pu)
    start = r.acquired_on or service.calc_day(pu.get("date"))
    end = min(r.disposed_on, snap.today) if r.disposed_on else snap.today
    first = start or (snap.today - timedelta(days=3650))
    typed = await snap.store.lines(who.user, r.id)
    entries, n_conf = [], 0
    idx = await _tx_index(request, who, first, end)
    for l in (x for x in snap.links if x.asset_id == r.id and x.kind == "transaction" and x.confirmed):
        got = idx.get(l.target_id)
        if got is None or not first <= got[0] <= end:
            continue
        n_conf += 1
        entries.append(calc.Entry(got[0], got[1] if l.cost_kind in calc.INCOME_KINDS else -got[1], l.cost_kind))
    for x in typed:
        entries += calc.expand_line(x.on_date, x.until, x.every, x.amount, x.kind, first, end)
    has_loan = any(x.asset_id == r.id and x.kind == "liability" for x in snap.links)
    p = calc.return_summary(entries, acq, start, end, has_loan, pu.get("down_payment"), calc.EXPECTED_RUNNING if r.subtype == "rental" else ("condominium",))
    costs: Dict[str, float] = {}
    inc: Dict[str, float] = {}
    for e in entries:
        if e.kind in calc.COST_KINDS and e.kind not in calc.FINANCING:
            costs[e.kind] = calc.r2(costs.get(e.kind, 0.0) + e.amount)
        elif e.kind in calc.INCOME_KINDS:
            inc[e.kind] = calc.r2(inc.get(e.kind, 0.0) + e.amount)
    year_ago = end - timedelta(days=365)
    last12 = [e for e in entries if year_ago < e.day <= end and e.kind in calc.COST_KINDS and e.kind not in calc.FINANCING]
    yearly = calc.r2(sum(e.amount for e in last12)) if last12 else None
    warns = list(p.warnings)
    if typed and n_conf:
        warns.append("typed lines and linked movements are added together: do not enter a cost in both places")
    if r.currency != _base():
        warns.append("movements are in the base currency and are not converted to the asset's currency")
    basis = C.TotalBasis(includes=[f"{n_conf} confirmed movement(s)", f"{len(typed)} typed line(s)", "acquisition breakdown"], excludes=["unconfirmed movements", "tax"], source="ERI asset",
                         as_of=snap.today, note="yields are on the acquisition cost; the long-run yields are an average per year; loan principal is a transfer, not a cost; "
                         "payback counts the whole debt service against the cash invested; no tax is computed (verify with a tax advisor)")
    return C.AssetReturn(
        meta=_meta(request, snap.today, warns), asset_id=r.provider_asset_id or r.id, currency=r.currency,
        acquisition=C.AssetAcquisition(price=acq.price, fees=acq.fees, lines_total=acq.lines_total, total=acq.total, complete=acq.complete, missing=acq.missing,
                                       lines=[C.AcquisitionLine(kind=x["kind"], amount=x.get("amount"), date=service.calc_day(x.get("date")), note=x.get("note")) for x in lines_pu]),
        start=p.start, end=end, years_held=p.years_held, has_loan=has_loan, income=p.income, income_by_kind=inc, operating_costs=p.operating_costs, costs_by_kind=costs,
        interest=p.interest, noi=p.noi, net_after_interest=p.net_after_interest, avg_gross_yield=p.avg_gross_yield, avg_net_yield=p.avg_net_yield,
        avg_net_yield_after_interest=p.avg_net_yield_after_interest, cash_invested=p.cash_invested, cash_on_cash=p.cash_on_cash,
        cumulative_cash_flow=p.cumulative_cash_flow, payback_progress=p.payback_progress, payback_date=p.payback_date, payback_years_remaining=p.payback_years_remaining,
        by_year=[C.AssetReturnYear(**{k: getattr(y, k) for k in C.AssetReturnYear.model_fields}) for y in p.by_year], missing=p.missing,
        lines=[C.AssetLine(id=x.id, section=x.section, kind=x.kind, amount=x.amount, date=x.on_date, until=x.until, every=x.every, note=x.note or None) for x in typed],  # type: ignore[arg-type]
        monthly_running_cost=calc.r2(yearly / 12) if yearly is not None else None, yearly_running_cost=yearly, n_confirmed=n_conf, n_lines=len(typed), basis=basis)


@router.get("/assets/{asset_id}/return", dependencies=[Depends(R._on), Depends(_on)], response_model=C.AssetReturn)
async def asset_return(request: Request, asset_id: str, who: Caller = Depends(_caller), w: Optional[Wealthfolio] = Depends(R._wf)):
    """Cost and return of one property over its whole holding and per year (SPEC 922.13). Additive: `/profitability` is untouched."""
    snap, r = await _one(request, who, w, asset_id)
    if r.id in getattr(snap, "stakes", {}):
        raise HTTPException(404, "finance.asset_not_found")
    return await _guard(return_of(request, snap, who, r))


async def docs_of(request: Request, snap: Snap, who: Caller, r: AssetRec) -> List[C.AssetDocument]:
    reader = _reader(request)
    links = [l for l in snap.links if l.asset_id == r.id]
    dl = [l for l in links if l.kind == "document"]
    got = await reader.refs([l.target_id for l in dl]) if reader is not None and dl else {}
    idx = await _tx_index(request, who, snap.today - timedelta(days=800), snap.today) if dl else {}
    paid = {}
    for l in links:
        if l.kind == "invoice_payment" and "|" in l.target_id:
            d, t = l.target_id.split("|", 1)
            paid[d] = idx[t][0] if t in idx else None
    out = []
    for l in dl:
        ref = got.get(l.target_id)
        if ref is None:
            out.append(C.AssetDocument(id=l.target_id, role=l.role or "other", available=False))
            continue
        isp = l.target_id in paid
        out.append(C.AssetDocument(id=l.target_id, role=l.role or "other", title=ref.title, date=ref.day, amount=ref.amount, due_date=ref.due_date,
                                   state=("paid" if isp else "unpaid") if ref.amount else None, paid_on=paid.get(l.target_id)))  # type: ignore[arg-type]
    return out


@router.get("/assets/{asset_id}/documents", dependencies=[Depends(R._on), Depends(_on)], response_model=C.AssetDocuments)
async def asset_documents(request: Request, asset_id: str, who: Caller = Depends(_caller), w: Optional[Wealthfolio] = Depends(R._wf)):
    snap, r = await _one(request, who, w, asset_id)
    return C.AssetDocuments(meta=_meta(request, snap.today), asset_id=r.provider_asset_id or r.id, documents=await docs_of(request, snap, who, r))


# ── the visible agent read ──────────────────────────────────────────────────

def _money(v: Optional[float], ccy: str) -> str:
    return "n.d." if v is None else f"{fmt.num(v, 0)} {ccy}"


@visible.get("/native/assets", operation_id="native_assets", response_class=PlainTextResponse, dependencies=[Depends(R._caller), Depends(R._on), Depends(_on)],
             summary="The person's assets (property, vehicles, watches, metals, art...) with value, debt, equity, rental yield and linked documents. view=list|detail|profitability|documents|liabilities; asset = id or part of the name")
async def native_assets(request: Request, view: str = Query("list", pattern="^(list|detail|profitability|return|documents|liabilities)$"), asset: str = Query("", max_length=100),
                        who: Caller = Depends(_caller), w: Optional[Wealthfolio] = Depends(R._wf)):
    snap = await _guard(snapshot(request, who, w))
    if snap is None:
        return PlainTextResponse("Assets are not available on this server.")
    rows = [snap.compose(r) for r in snap.recs]
    L: List[str] = []
    if view == "liabilities":
        lv = await liabilities_view(request, snap)
        for x in lv.liabilities:
            L.append(f"- {x.name}: owed {_money(x.principal_residual, x.currency)}" + (f", rate {x.rate_annual}% {x.rate_kind or ''}" if x.rate_annual is not None else "")
                     + (f", instalment {_money(x.instalment, x.currency)}/{x.instalment_every}" if x.instalment else "") + (f", linked to {len(x.asset_ids)} asset(s)" if x.asset_ids else ""))
        L.append(lv.basis.note)
    elif view == "list":
        for a in rows:
            L.append(f"- {a.name} [{a.id}] {a.category}: {_money(a.value, a.currency)} as of {a.value_as_of or 'n/a'}" + (" (overdue for a new value)" if a.stale else "")
                     + (f", debt {_money(a.debt, a.currency)}, equity {_money(a.equity, a.currency)}, LTV {a.ltv}%" if a.debt is not None else "")
                     + (", estimate waiting for approval" if a.pending_estimate else ""))
        L.append("Values are my share, per currency, never converted. Basis: " + service.basis(rows, "ERI assets").note)
    else:
        q = asset.strip().lower()
        r = next((r for r in snap.recs if (r.id == asset or r.provider_asset_id == asset)), None) or next((r for r in snap.recs if q and q in r.name.lower()), None)
        if r is None:
            return PlainTextResponse("No such asset among the person's own. Say you do not see it; never say it does not exist.")
        a = snap.compose(r)
        if view == "detail":
            L.append(f"{a.name} [{a.id}] {a.category}{'/' + a.subtype if a.subtype else ''}, {a.status}: value {_money(a.value, a.currency)} ({a.value_source or 'n/a'}, {a.value_as_of or 'n/a'}), share {a.my_share_percent}%")
            if a.debt is not None:
                L.append(f"debt {_money(a.debt, a.currency)}, equity {_money(a.equity, a.currency)}, LTV {a.ltv}%")
            L.append(f"links: {len(a.links.liabilities)} loan(s), {len(a.links.documents)} document(s), {len(a.links.projects)} project(s)" if a.links else "")
            for v in list(reversed(snap.vals.get(r.id, [])))[:6]:
                L.append(f"- {v.on_date} {v.amount} {v.currency} {v.source}{'' if v.accepted else ' (waiting for approval)'}")
        elif view == "profitability":
            p = await _guard(profit_of(request, snap, who, r, date(snap.today.year, 1, 1), snap.today))
            L.append(f"{a.name} {p.date_from} to {p.date_to}: rent {_money(p.rent_received, p.currency)}, NOI {_money(p.noi, p.currency)}, gross yield {p.gross_yield}%, net yield {p.net_yield}%, "
                     f"cash-on-cash {p.cash_on_cash}%, vs expected {p.versus_expected}; {p.n_confirmed} confirmed, {p.n_unconfirmed} unconfirmed movements.")
            L += p.meta.warnings + [p.basis.note]
        elif view == "return":
            x = await _guard(return_of(request, snap, who, r))
            L.append(f"{a.name} over the holding since {x.start or 'n/a'}: acquisition {_money(x.acquisition.total, x.currency)}" + ("" if x.acquisition.complete else " (incomplete)")
                     + f", income {_money(x.income, x.currency)}, running costs {_money(x.operating_costs, x.currency)}, average gross yield {x.avg_gross_yield}% per year, "
                     f"net {x.avg_net_yield}%, cash-on-cash {x.cash_on_cash}%, payback progress {x.payback_progress}%.")
            L += x.meta.warnings
        else:
            for d in await docs_of(request, snap, who, r):
                L.append(f"- {d.role}: " + (f"{d.title or d.id}, {d.amount if d.amount is not None else 'no amount'}, {d.state or ''}" if d.available else f"{d.id} unavailable"))
    return PlainTextResponse(fmt.clip("\n".join(x for x in L if x)) if L else "Nothing to show.")


def install(app: Any) -> None:
    app.include_router(router)
    from . import entities_routes as ER
    ER.install(app)                                          # SPEC 926: its routes answer 404 `finance.entity_disabled` while the flag is off
    for r in visible.routes:
        app.router.add_api_route(r.path, r.endpoint, methods=sorted(r.methods or {"GET"}), operation_id=r.operation_id, summary=r.summary,
                                 dependencies=list(r.dependencies), response_class=r.response_class, route_class_override=AssetRoute)
