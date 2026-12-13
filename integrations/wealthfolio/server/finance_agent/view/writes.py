# SPDX-License-Identifier: AGPL-3.0-only
"""ERI Finance native writes for the apps (SPEC §919): link a bank, upload a statement, add an account without a feed.

The operations were ready since SPEC §904 (`native/service.py`); this module is their HTTP face. Every route acts ONLY for
the caller (identity from the signed header, never from a parameter) and only on the caller's own accounts. They are called
by brain-assist AFTER the person approved a card on the phone (frozen arguments, SPEC §919.1): this service does not ask
for the approval itself, exactly as the Wealthfolio writes (SPEC §879) leave the card to the caller. Hidden from the OpenAPI
document, so none of them is an agent tool. Off unless the view and the native store are on.

The bank provider is the operator's choice (`FINANCE_BANK_PROVIDER`: the id of a registered `BankFeedProvider`) and the page the
bank sends the person back to is `FINANCE_LINK_REDIRECT_URL`; neither is set by default, so nothing can be linked until the
operator decides.
"""
from __future__ import annotations

import hashlib
import logging
import os
import re
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from ..identity import Caller
from ..native import importer, providers, service, wiring as native
from ..native.providers import ProviderError
from ..native.store import StoreError
from . import routes as R

router = APIRouter(prefix="/app/view/v1/native", include_in_schema=False)
log = logging.getLogger("finance-agent.view.writes")
COUNTRY_RX = re.compile(r"^[A-Za-z]{2}$")
ID_RX = re.compile(r"^[A-Za-z0-9:_.\- ]{1,120}$")
STATE_RX = re.compile(r"^[A-Za-z0-9_\-]{8,200}$")
CODE_RX = re.compile(r"^[^\x00-\x1f]{1,2000}$")
SHA_RX = re.compile(r"^[0-9a-f]{64}$")
KINDS = ("bank", "savings", "cash", "investment", "loan")


async def _caller(request: Request) -> Caller:
    return R._A().identity.identify(request)


def _store(request: Request):
    st = native.get_store(request)
    if st is None:
        raise HTTPException(404, "the native mode is not enabled on this server (FINANCE_NATIVE_ENABLED)")
    return st


def _provider(request: Request) -> providers.BankFeedProvider:
    """The operator's provider. A test (or a deployment with a custom one) may put a factory on `app.state`."""
    f = getattr(request.app.state, "bank_provider", None)
    if f is not None:
        return f()
    pid = (os.environ.get("FINANCE_BANK_PROVIDER") or "").strip()
    if not pid:
        raise HTTPException(404, "no bank-feed provider is selected on this server (FINANCE_BANK_PROVIDER)")
    try:
        return providers.build(pid)
    except ProviderError as e:
        raise HTTPException(404, str(e)[:200])


def capabilities(request: Request) -> Dict[str, bool]:
    """What the Data tab may offer this person (`/status`): a statement needs the native store; linking a bank also needs the operator's provider
    and return page. Whether brain-assist lets the apps write at all is its own switch (`app_writes`, SPEC §919)."""
    on = native.get_store(request) is not None
    linkable = bool(getattr(request.app.state, "bank_provider", None) or (os.environ.get("FINANCE_BANK_PROVIDER") or "").strip())
    redirect = (os.environ.get("FINANCE_LINK_REDIRECT_URL") or "").strip().startswith(("https://", "http://"))
    return {"statement_import": on, "bank_link": on and linkable and redirect}


def _redirect() -> str:
    u = (os.environ.get("FINANCE_LINK_REDIRECT_URL") or "").strip()
    if not u.startswith(("https://", "http://")):
        raise HTTPException(404, "the page the bank returns to is not set (FINANCE_LINK_REDIRECT_URL)")
    return u


class _Start(BaseModel):
    model_config = ConfigDict(extra="forbid")
    institution_id: str = Field(min_length=1, max_length=120)
    country: str = Field(min_length=2, max_length=2)


class _Complete(BaseModel):
    model_config = ConfigDict(extra="forbid")
    state: str
    code: str


class _NewAccount(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=60)
    kind: str = "bank"
    currency: str = Field(default="EUR", min_length=3, max_length=3)
    balance: Optional[float] = None


def _guard(rx: re.Pattern, v: str, what: str) -> str:
    if not rx.match(v or ""):
        raise HTTPException(422, f"{what}: invalid")
    return v


@router.get("/institutions", dependencies=[Depends(R._on)])
async def institutions(request: Request, country: str = Query(..., min_length=2, max_length=2),
                       who: Caller = Depends(_caller)):
    """The banks the operator's provider can link in a country. The logo is the URL the provider gives, never shipped."""
    _store(request)
    _guard(COUNTRY_RX, country, "country")
    p = _provider(request)
    try:
        rows = await p.institutions(country.upper())
    except ProviderError as e:
        raise HTTPException(502, str(e)[:200])
    finally:
        await p.aclose()
    return {"provider": p.id, "country": country.upper(), "institutions": [
        {"id": i.id, "name": i.name, "country": i.country, "logo_url": i.logo_url,
         "max_consent_days": i.max_consent_days} for i in rows[:500]]}


@router.post("/link/start", dependencies=[Depends(R._on)])
async def link_start(body: _Start, request: Request, who: Caller = Depends(_caller)):
    st = _store(request)
    _guard(ID_RX, body.institution_id, "institution_id")
    _guard(COUNTRY_RX, body.country, "country")
    redirect = _redirect()
    p = _provider(request)
    try:
        s = await service.start_link(st, p, who.user.lower(), body.institution_id, body.country.upper(), redirect)
    except ProviderError as e:
        raise HTTPException(502, str(e)[:200])
    finally:
        await p.aclose()
    return {"url": s.url, "state": s.state, "valid_until": s.valid_until.isoformat() if s.valid_until else None}


@router.post("/link/complete", dependencies=[Depends(R._on)])
async def link_complete(body: _Complete, request: Request, who: Caller = Depends(_caller)):
    st = _store(request)
    _guard(STATE_RX, body.state, "state")
    _guard(CODE_RX, body.code, "code")
    p = _provider(request)
    try:
        conn, accs = await service.complete_link(st, p, who.user.lower(), body.state, body.code)
    except ProviderError as e:
        raise HTTPException(422, str(e)[:200])
    finally:
        await p.aclose()
    return {"institution": conn.institution_name, "consent_expires_at":
            conn.consent_expires_at.isoformat() if conn.consent_expires_at else None,
            "accounts": [{"id": a.id, "name": a.name, "kind": a.kind, "mask": a.mask} for a in accs]}


@router.post("/accounts", dependencies=[Depends(R._on)])
async def add_account(body: _NewAccount, request: Request, who: Caller = Depends(_caller)):
    """An account with no feed, for statement files. Always the caller's own and personal: a joint account is declared by the
    operator in the scope file (SPEC §917), never by self-service."""
    st = _store(request)
    if body.kind not in KINDS:
        raise HTTPException(422, "kind: " + " | ".join(KINDS))
    a = await service.add_manual_account(st, who.user.lower(), body.name.strip(), body.kind, body.currency,
                                         "personale", (), body.balance, None)
    return {"id": a.id, "name": a.name, "kind": a.kind, "currency": a.currency}


async def _file(request: Request) -> bytes:
    n = request.headers.get("content-length")
    if n and n.isdigit() and int(n) > importer.MAX_BYTES:
        raise HTTPException(413, f"the file is larger than {importer.MAX_BYTES // (1024 * 1024)} MB")
    data = await request.body()
    if not data:
        raise HTTPException(422, "the statement file is empty")
    if len(data) > importer.MAX_BYTES:
        raise HTTPException(413, f"the file is larger than {importer.MAX_BYTES // (1024 * 1024)} MB")
    return data


async def _own(st, who: Caller, account: str):
    a = next((x for x in await st.accounts(who.user.lower()) if x.id == account), None)
    if a is None:
        raise HTTPException(404, "unknown account")                # somebody else's account is just as unknown
    return a


@router.post("/statement/check", dependencies=[Depends(R._on)])
async def statement_check(request: Request, account: str = Query(..., max_length=100),
                          format: str = Query("", max_length=4), who: Caller = Depends(_caller)):
    """Reads the file and says what an import would do; writes nothing. This is what the approval card shows."""
    st = _store(request)
    a = await _own(st, who, account)
    data = await _file(request)
    try:
        res = importer.parse(data, a.id, format)
    except importer.ImportError_ as e:
        raise HTTPException(422, str(e)[:300])
    days = sorted(t.booked_at for t in res.rows)
    return {"account": a.id, "account_name": a.name, "format": res.format, "rows": len(res.rows),
            "first": days[0].isoformat() if days else None, "last": days[-1].isoformat() if days else None,
            "errors": len(res.errors), "balance_in_file": res.balance is not None,
            "sha256": hashlib.sha256(data).hexdigest()}


@router.post("/statement", dependencies=[Depends(R._on)])
async def statement_import(request: Request, account: str = Query(..., max_length=100),
                           sha256: str = Query(..., max_length=64), format: str = Query("", max_length=4),
                           who: Caller = Depends(_caller)):
    """Imports the file. `sha256` is the digest the person approved: another file under the same card is refused."""
    st = _store(request)
    _guard(SHA_RX, sha256, "sha256")
    data = await _file(request)
    if hashlib.sha256(data).hexdigest() != sha256:
        raise HTTPException(409, "the file is not the one that was approved")
    await _own(st, who, account)
    try:
        return await service.import_statement(st, who.user.lower(), account, data, format, None, True, R._A().oggi())
    except importer.ImportError_ as e:
        raise HTTPException(422, str(e)[:300])
    except StoreError as e:
        raise HTTPException(404 if "unknown account" in str(e) else 503, str(e)[:200])
