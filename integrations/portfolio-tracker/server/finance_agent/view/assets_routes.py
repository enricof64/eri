# SPDX-License-Identifier: MPL-2.0
"""ERI Finance: assets («Beni») and liabilities, read only (SPEC 922 slice 1, wrapper).

Two surfaces over ONE read (`assets.py`, a pass-through of the person's own Wealthfolio):

* the screens: `GET /app/view/v1/assets[?category=&status=]`, `assets/{id}`, `liabilities` (hidden from OpenAPI, like every §900 route);
* the agent: NO new tool name (the cap on names is tight): the existing GET `patrimonio` appends every asset one by one (a property,
  a car, each watch) and the liabilities with what is still owed, and with `cerca` («garage», «mortgage») answers just those items.

OFF unless `FINANCE_ASSETS_ENABLED` is truthy: the routes answer 404 `finance.asset_disabled`, `patrimonio` is byte-for-byte what it was, the capability `assets` is absent from `/status`. Nothing here writes, nothing is stored (no schema change in this slice).
Wrapper only: a person on the native store gets 501 until the native adapter supplies assets (a later phase).
"""
from __future__ import annotations

import os
from datetime import date
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import PlainTextResponse

from .. import fmt
from ..identity import Caller
from ..wealthfolio import Wealthfolio, WealthfolioError
from . import routes as R
from .adapters import ReadOnlyWealthfolio
from .assets import CATEGORY, read_asset, read_assets, read_liabilities
from .contract import AssetDetail, Assets, Liabilities
from . import assets_native as N

router = APIRouter(prefix="/app/view/v1", include_in_schema=False)
CATEGORIES = tuple(sorted(set(CATEGORY.values())))


def enabled() -> bool:
    return (os.environ.get("FINANCE_ASSETS_ENABLED") or "").strip().lower() in ("1", "true", "yes", "on")


def capabilities() -> Dict[str, bool]:
    """Merged into `/status`: present (true) only when the flag is on; absent when off, so an old client and a flag-off body are unchanged.
    With the ERI store (a native database DSN) the valuation history and the rental figures are declared too (SPEC 922.1)."""
    if not enabled():
        return {}
    out = {"assets": True, "liabilities": True}
    from ..native.store import dsn_from_env
    if dsn_from_env():
        out.update({"asset_valuations": True, "rental_profitability": True})
        from ..assets import valuation
        if valuation.enabled() and valuation.REGISTRY:
            out["valuation_providers"] = True
        from . import entities_routes as ER
        out.update(ER.caps())                                 # SPEC 926: only while FINANCE_ENTITIES_ENABLED
    return out


async def _on() -> None:
    if not enabled():
        raise HTTPException(404, "assets are off on this server (FINANCE_ASSETS_ENABLED)")


def _ro(request: Request, who: Caller, w: Optional[Wealthfolio]) -> ReadOnlyWealthfolio:
    if w is None:
        raise HTTPException(401, "Wealthfolio is not linked for this person: link it in Settings → Connected modules")
    return ReadOnlyWealthfolio(w)


def _base() -> str:
    return os.environ.get("FINANCE_BASE_CURRENCY") or "EUR"


async def _guard(coro):
    try:
        return await coro
    except WealthfolioError as e:
        raise HTTPException(502, f"Wealthfolio refused the read ({e.status})") from None


async def _snap(request: Request, who: Caller, w: Optional[Wealthfolio]):
    """The ERI store's view of the caller, or None. A WRAPPER person whose store is down still gets the plain pass-through of slice 1;
    a native person gets the 503."""
    try:
        return await _guard(N.snapshot(request, who, w))
    except HTTPException as e:
        if e.status_code == 503 and not R._is_native(request, who, w):
            return None
        raise


@router.get("/assets", dependencies=[Depends(R._on), Depends(_on)], response_model=Assets)
async def assets_list(request: Request, category: str = Query("", max_length=20), status: str = Query("", max_length=10),
                      who: Caller = Depends(R._caller), w: Optional[Wealthfolio] = Depends(R._wf)):
    if category and category not in CATEGORIES:
        raise HTTPException(400, "category: " + " | ".join(CATEGORIES))
    if status and status not in ("held", "sold", "archived"):
        raise HTTPException(400, "status: held | sold | archived")
    snap = await _snap(request, who, w)
    if snap is not None and snap.native:                 # SPEC 922: the native store supplies the assets (no longer 501)
        return await _guard(N.list_native(request, snap, category, status))
    if snap is None and R._is_native(request, who, w):
        raise HTTPException(503, "the assets store is not available: FINANCE_NATIVE_PG_DSN is not set")
    base = await _guard(read_assets(_ro(request, who, w), R._A().oggi(), _base(), category, status))
    return await _guard(N.list_overlay(request, snap, base, category, status)) if snap is not None else base


@router.get("/assets/{asset_id}", dependencies=[Depends(R._on), Depends(_on)], response_model=AssetDetail)
async def asset_one(request: Request, asset_id: str, who: Caller = Depends(R._caller), w: Optional[Wealthfolio] = Depends(R._wf)):
    got = await assets_list(request, "", "", who, w)
    hit = next((a for a in got.assets if a.id == asset_id), None)
    if hit is None:
        raise HTTPException(404, "finance.asset_not_found")
    return AssetDetail(meta=got.meta, asset=hit)


@router.get("/liabilities", dependencies=[Depends(R._on), Depends(_on)], response_model=Liabilities)
async def liabilities_list(request: Request, who: Caller = Depends(R._caller), w: Optional[Wealthfolio] = Depends(R._wf)):
    snap = await _snap(request, who, w)
    if snap is not None and snap.native:
        return await N.liabilities_view(request, snap)
    if snap is None and R._is_native(request, who, w):
        raise HTTPException(503, "the assets store is not available: FINANCE_NATIVE_PG_DSN is not set")
    base = await _guard(read_liabilities(_ro(request, who, w), R._A().oggi(), _base()))
    if snap is None or not snap.links and not snap.terms:
        return base
    rows = await N.liabilities_view(request, snap)           # the provider's rows completed by the person's terms and links
    return base.model_copy(update={"liabilities": rows.liabilities})


# ── the agent tool ──────────────────────────────────────────────────────────

def _money(v: Optional[float], ccy: str) -> str:
    return "n.d." if v is None else f"{fmt.num(v, 0)} {ccy}"


def _age(stale: bool, days: Optional[int]) -> str:
    return "nessuna data" if days is None else (f"{days} gg fa" + (" ⚠ vecchia" if stale else ""))


def render(a: Assets, l: Liabilities, cerca: str, categoria: str) -> str:
    q = cerca.strip().lower()
    rows = [x for x in a.assets if (not categoria or x.category == categoria) and (not q or q in x.name.lower())]
    debts = [x for x in l.liabilities if not categoria and (not q or q in x.name.lower())]
    out = []
    if rows:
        out.append(fmt.table(["Bene", "Tipo", "Valore", "Valutazione"],
                             [[x.name, x.provider_kind or x.category, _money(x.value, x.currency), _age(x.stale, x.stale_days)] for x in rows]))
        tot = ", ".join(f"{_money(t.value, t.currency)} ({t.count})" for t in a.totals) if not q and not categoria else ""
        if tot:
            out.append(f"Totale beni valutati: {tot}. Valute non convertite.")
    elif not debts:
        out.append("Nessun bene o passività corrisponde" + (f" a «{cerca}»" if cerca else "") + ". Se manca, non è registrato in Wealthfolio "
                   "come bene a sé (può essere dentro un altro): non dire che non esiste, dì che non lo vedi.")
    if debts:
        out.append("Passività (residuo da pagare):\n" + fmt.table(["Passività", "Residuo", "Aggiornato"], [
            [x.name, _money(x.principal_residual, x.currency), _age(x.stale, x.stale_days)] for x in debts]))
    notes = [] if (q or categoria) else a.meta.warnings + l.meta.warnings      # a filtered answer never names an item it left out
    if notes:
        out.append("Note: " + "; ".join(notes))
    out.append("Fonte: Wealthfolio, ultima valutazione di ciascun bene. Non letti: proprietari e quote, rata, tasso, a quale bene è legato "
               "un mutuo; residenza/affitto e orologio non si distinguono dal tipo. Il residuo di un mutuo non è l'equity del bene.")
    return fmt.clip("\n\n".join(out))


async def agent_block(w: Any, today: date, cerca: str = "") -> str:
    """The text the agent tool `patrimonio` appends (or, with `cerca`, returns alone). Never raises: a refused read says so in a line."""
    ro = ReadOnlyWealthfolio(w)
    try:
        a = await read_assets(ro, today, _base())
        l = await read_liabilities(ro, today, _base())
    except WealthfolioError as e:
        return f"Dettaglio dei singoli beni non disponibile: Wealthfolio ha rifiutato la lettura ({e.status})."
    return ("Beni e passività uno per uno:\n" if not cerca else "") + render(a, l, cerca, "")




def install(app: Any) -> None:
    N.install(app)                  # first: `assets/reconciliation` and `assets/providers` must match before `assets/{asset_id}`
    app.include_router(router)
