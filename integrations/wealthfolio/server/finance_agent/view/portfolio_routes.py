# SPDX-License-Identifier: MPL-2.0
"""The native portfolio's routes for the apps (SPEC 942, slice P6): status, the per-person source switch, the five approved writes
of 942.8.2 and the export. HIDDEN from the OpenAPI document, so none of them is an agent tool.

Every route acts ONLY for the caller (the signed identity, never a parameter). The writes and the switch are called by brain-assist
AFTER the person approved a card on the phone (frozen arguments); this service re-checks what it can (the flag, the probation, that
every row it touches is the caller's) and never asks for the approval itself, exactly as `view/writes.py`. The export is a read of
the caller's own data: it is audited, and its content is never logged.

Everything answers 404 unless `FINANCE_PORTFOLIO_ENABLED` is on (it needs `FINANCE_NATIVE_ENABLED`).
"""
from __future__ import annotations

import base64
import logging
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from ..identity import Caller
from ..native import wiring as native
from ..native.portfolio import entry, export as exp, switch as sw
from ..native.portfolio.store import PgPortfolioStore, PortfolioError, PortfolioStore, portfolio_enabled
from ..native.store import StoreError, dsn_from_env
from . import routes as R

router = APIRouter(prefix="/app/view/v1/native/portfolio", include_in_schema=False)
log = logging.getLogger("finance-agent.view.portfolio")


async def _caller(request: Request) -> Caller:
    return R._A().identity.identify(request)


async def _on(request: Request) -> None:
    if not portfolio_enabled():
        raise HTTPException(404, "the native portfolio is not enabled on this server (FINANCE_PORTFOLIO_ENABLED)")
    await R._on(request)


async def _stores(request: Request):
    """(portfolio store, switch store) of this process. Tests and deployments put theirs on `app.state`; otherwise they are built from
    the native database. The schema is ensured once per process (idempotent)."""
    st = request.app.state
    ps = getattr(st, "portfolio_store", None)
    if ps is None:
        ps = PgPortfolioStore(dsn_from_env())
        st.portfolio_store = ps
    ss = getattr(st, "portfolio_switch", None)
    if ss is None:
        ss = sw.switch_store_from_env()
        st.portfolio_switch = ss
    if not getattr(st, "portfolio_schema_ready", False):
        await ps.ensure_schema()
        await ss.ensure_schema()
        st.portfolio_schema_ready = True
    return ps, ss


def _who(who: Caller) -> str:
    return who.user.lower()


def _today() -> Any:
    return R._A().oggi()


@router.get("/status", dependencies=[Depends(_on)])
async def portfolio_status(request: Request, who: Caller = Depends(_caller)) -> Dict[str, Any]:
    ps, ss = await _stores(request)
    return await sw.status(ss, ps, _who(who), _today())


class SourceIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source: str = Field(max_length=10)
    override_reason: str = Field(default="", max_length=sw.MAX_NOTE)


@router.post("/source", dependencies=[Depends(_on)])
async def portfolio_source(body: SourceIn, request: Request, who: Caller = Depends(_caller)) -> Dict[str, Any]:
    """Flip the caller's investment source. A refusal says why in plain words (409); the same call switches back."""
    ps, ss = await _stores(request)
    try:
        return await sw.switch(ss, ps, _who(who), body.source, _today(), override_reason=body.override_reason)
    except sw.SwitchRefused as e:
        raise HTTPException(409 if e.code != "invalid" else 422, e.message[:200])


class WriteIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    operation: str = Field(max_length=40)
    args: Dict[str, Any]


@router.post("/write", dependencies=[Depends(_on)])
async def portfolio_write(body: WriteIn, request: Request, who: Caller = Depends(_caller)) -> Dict[str, Any]:
    """One of the five approved operations of SPEC 942.8.2, as the card's owner. Unknown operations and fields are refused."""
    if body.operation not in entry.AGENT_OPERATIONS:
        raise HTTPException(422, "unknown operation")
    ps, _ss = await _stores(request)
    try:
        return await entry.execute_approved(ps, body.operation, _who(who), body.args)
    except PortfolioError as e:
        raise HTTPException(422, str(e)[:200])
    except ValueError as e:                                      # pydantic's ValidationError: say which field, never its value
        raise HTTPException(422, _fields(e))


def _fields(e: Exception) -> str:
    errs = getattr(e, "errors", None)
    if callable(errs):
        try:
            return "invalid fields: " + ", ".join(sorted({".".join(str(x) for x in er.get("loc", ())) or "?" for er in errs()}))[:180]
        except Exception:  # noqa: BLE001
            pass
    return "invalid arguments"


@router.post("/export", dependencies=[Depends(_on)])
async def portfolio_export(request: Request, who: Caller = Depends(_caller), provider_prices: bool = False) -> Dict[str, Any]:
    """The caller's whole portfolio in the documented format, as one zip (base64) plus its manifest. Audited first: when the trail
    cannot be written nothing is exported. The content is never logged."""
    ps, ss = await _stores(request)
    try:
        await sw.record_export(ss, _who(who))
    except sw.SwitchRefused as e:
        raise HTTPException(503, e.message[:200])
    files = await exp.build_package(ps, _who(who), include_provider_prices=provider_prices)
    return {"format": exp.FORMAT, "zip_base64": base64.b64encode(exp.to_zip(files)).decode("ascii"),
            "files": {n: len(b) for n, b in sorted(files.items())}}
