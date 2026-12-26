# SPDX-License-Identifier: MPL-2.0
"""ERI Finance native writes for the apps (SPEC §919): link a bank, upload a statement, add an account without a feed.

The operations were ready since SPEC §904 (`native/service.py`); this module is their HTTP face. Every route acts ONLY for
the caller (identity from the signed header, never from a parameter) and only on the caller's own accounts. They are called
by brain-assist AFTER the person approved a card on the phone (frozen arguments, SPEC §919.1): this service does not ask
for the approval itself, exactly as the Wealthfolio writes (SPEC §879) leave the card to the caller. Hidden from the OpenAPI
document, so none of them is an agent tool. Off unless the view and the native store are on.

The bank provider is chosen PER LINK (`provider` on `link/start`; Enable Banking and Powens can sit side by side, each connection keeps
its own and sync follows it). With none given the operator's default applies (`FINANCE_BANK_PROVIDER`, or the only configured
provider). The page the bank sends the person back to is `FINANCE_LINK_REDIRECT_URL`; with no provider and no return page
configured nothing can be linked.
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
from ..native.providers import AdoptionError, ProviderError, error_code
from ..native.store import StoreError
from . import routes as R
from .status_routes import ledger_for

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


PROVIDER_RX = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
CONN_RX = re.compile(r"^[A-Za-z0-9_\-]{1,100}$")


def _factories(request: Request) -> Dict[str, Any]:
    """Provider factories a test (or a deployment with custom ones) put on `app.state.bank_providers` ({id: factory})."""
    f = getattr(request.app.state, "bank_providers", None)
    return dict(f) if isinstance(f, dict) else {}


def _configured(request: Request) -> List[str]:
    """Ids of the providers that can be built right now (credentials present). Builds no connection and calls nobody."""
    ids = set(_factories(request)) | set(providers.available())
    out = []
    for pid in sorted(ids):
        try:
            (_factories(request).get(pid) or (lambda pid=pid: providers.build(pid)))()    # never opens a connection
        except ProviderError:
            continue
        out.append(pid)
    return out


def _default_id(request: Request) -> str:
    """The operator's default (`FINANCE_BANK_PROVIDER`); with none set, the only configured provider; else ''."""
    pid = (os.environ.get("FINANCE_BANK_PROVIDER") or "").strip().lower()
    if pid:
        return pid
    if getattr(request.app.state, "bank_provider", None) is not None:
        return ""
    on = _configured(request)
    return on[0] if len(on) == 1 else ""


def _provider(request: Request, pid: Optional[str] = None) -> providers.BankFeedProvider:
    """The provider for ONE link or connection. `pid` (the caller's choice, or the provider a pending link was started with)
    wins over the operator's default; an unknown or unconfigured id is a 404 that says so and never names a credential."""
    pid = (pid or "").strip().lower()
    if pid:
        _guard(PROVIDER_RX, pid, "provider")
    elif getattr(request.app.state, "bank_provider", None) is not None:
        return request.app.state.bank_provider()
    else:
        pid = _default_id(request)
        if not pid:
            raise HTTPException(404, "no bank-feed provider is selected on this server (send `provider`, or the operator sets FINANCE_BANK_PROVIDER)")
    f = _factories(request).get(pid)
    legacy = getattr(request.app.state, "bank_provider", None)         # the single-provider seam kept for deployments and tests
    try:
        if f is None and legacy is not None:
            q = legacy()
            if q.id == pid:
                return q
        return f() if f is not None else providers.build(pid)
    except ProviderError:
        raise HTTPException(404, f"the bank provider {pid!r} is unknown or not configured on this server")


def capabilities(request: Request) -> Dict[str, bool]:
    """What the Data tab may offer this person (`/status`): a statement needs the native store; linking a bank also needs a usable provider
    and the return page. Whether brain-assist lets the apps write at all is its own switch (`app_writes`, SPEC §919)."""
    on = native.get_store(request) is not None
    linkable = bool(getattr(request.app.state, "bank_provider", None) or _factories(request)
                    or (os.environ.get("FINANCE_BANK_PROVIDER") or "").strip() or _configured(request))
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
    provider: Optional[str] = Field(default=None, max_length=40)       # this link only; default = the operator's


class _Complete(BaseModel):
    """What the bank sent the person back with. Enable Banking: `state` + `code`. Powens: `connection_id`, and `state` only if it
    echoes it (not promised): without `state` the person's single waiting request is used."""
    model_config = ConfigDict(extra="forbid")
    state: Optional[str] = None
    code: Optional[str] = None
    connection_id: Optional[str] = None


class _Adopt(BaseModel):
    model_config = ConfigDict(extra="forbid")
    institution_id: str = Field(default="", max_length=120)
    provider: str = Field(default="enable_banking", max_length=40)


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
                       provider: Optional[str] = Query(None, max_length=40), who: Caller = Depends(_caller)):
    """The banks a provider (default: the operator's) can link in a country. The logo is the URL the provider gives, never shipped."""
    _store(request)
    _guard(COUNTRY_RX, country, "country")
    p = _provider(request, provider)
    try:
        rows = await p.institutions(country.upper())
    except ProviderError as e:
        raise HTTPException(502, error_code(e))
    finally:
        await p.aclose()
    return {"provider": p.id, "country": country.upper(), "institutions": [
        {"id": i.id, "name": i.name, "country": i.country, "logo_url": i.logo_url,
         "max_consent_days": i.max_consent_days} for i in rows[:500]]}


@router.get("/providers", dependencies=[Depends(R._on)])
async def provider_list(request: Request, who: Caller = Depends(_caller)):
    """The bank providers this server knows and which of them can be used now. No credential, path or URL is ever returned."""
    _store(request)
    dflt = (os.environ.get("FINANCE_BANK_PROVIDER") or "").strip().lower()
    on = set(_configured(request))
    out = []
    for pid in sorted(on | set(providers.available())):
        row = {"id": pid, "configured": pid in on, "default": pid == dflt, "caps": {}}
        if pid in on:
            p = _provider(request, pid)
            row["caps"] = dict(p.caps)
            await p.aclose()
        out.append(row)
    return {"providers": out}


@router.post("/link/start", dependencies=[Depends(R._on)])
async def link_start(body: _Start, request: Request, who: Caller = Depends(_caller)):
    st = _store(request)
    _guard(ID_RX, body.institution_id, "institution_id")
    _guard(COUNTRY_RX, body.country, "country")
    redirect = _redirect()
    p = _provider(request, body.provider)
    ledger = await ledger_for(request)                          # None = unavailable: start_link then fails closed
    try:
        s = await service.start_link(st, p, who.user.lower(), body.institution_id, body.country.upper(), redirect, ledger=ledger)
    except AdoptionError as e:
        raise HTTPException(409 if e.code == "new_consent_blocked" else 503, f"{e.code}: {str(e)[:180]}")
    except ProviderError as e:
        raise HTTPException(502, error_code(e))
    finally:
        await p.aclose()
    return {"url": s.url, "state": s.state, "provider": p.id, "valid_until": s.valid_until.isoformat() if s.valid_until else None}


@router.post("/link/complete", dependencies=[Depends(R._on)])
async def link_complete(body: _Complete, request: Request, who: Caller = Depends(_caller)):
    st = _store(request)
    if body.state:
        _guard(STATE_RX, body.state, "state")
    if body.code:
        _guard(CODE_RX, body.code, "code")
    if body.connection_id:
        _guard(CONN_RX, body.connection_id, "connection_id")
    if not (body.code or body.connection_id):
        raise HTTPException(422, "the bank's answer needs a `code` or a `connection_id`")
    person = who.user.lower()
    try:
        pend = await service.find_pending(st, person, body.state or "")
    except ProviderError as e:
        raise HTTPException(422, str(e)[:200])
    p = _provider(request, pend.provider)                    # the provider this request STARTED with, whatever the default is now
    try:
        conn, accs = await service.complete_link(st, p, person, body.state or "", body.code or "", body.connection_id or "")
    except ProviderError as e:
        raise HTTPException(422, str(e)[:200])
    finally:
        await p.aclose()
    return _linked(conn, accs)


def _linked(conn, accs) -> Dict[str, Any]:
    return {"institution": conn.institution_name, "provider": conn.provider, "consent_expires_at":
            conn.consent_expires_at.isoformat() if conn.consent_expires_at else None,
            "accounts": [{"id": a.id, "name": a.name, "kind": a.kind, "mask": a.mask} for a in accs]}


@router.post("/connections/{session_id}/adopt", dependencies=[Depends(R._on)])
async def connection_adopt(session_id: str, body: _Adopt, request: Request, who: Caller = Depends(_caller)):
    """Takes over a bank session that already exists, with no new consent (SPEC §932 does the work; this is its route)."""
    st = _store(request)
    _guard(CONN_RX, session_id, "session id")
    if body.institution_id:
        _guard(ID_RX, body.institution_id, "institution_id")
    p = _provider(request, body.provider)
    try:
        conn, accs = await service.adopt_session(st, p, who.user.lower(), session_id, body.institution_id,
                                                 getattr(request.app.state, "session_adopter", None))
    except service.AdoptionUnavailable as e:
        raise HTTPException(501, str(e)[:200])
    except ProviderError as e:
        raise HTTPException(422, str(e)[:200])
    finally:
        await p.aclose()
    return _linked(conn, accs)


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
                          format: str = Query("", max_length=4), allow_feed_overlap: bool = Query(False), who: Caller = Depends(_caller)):
    """Reads the file and says what an import would do; writes nothing. This is what the approval card shows: the row count, the totals in and out and the
    largest movement. An account that already has a bank feed is refused (409) unless the overlap check is asked for."""
    st = _store(request)
    a = await _own(st, who, account)
    if a.connection_id and not allow_feed_overlap:
        raise HTTPException(409, "account_has_feed: this account already has a bank feed, so a statement would count the same movements twice")
    data = await _file(request)
    try:
        res = importer.parse(data, a.id, format)
    except importer.ImportError_ as e:
        raise HTTPException(422, str(e)[:300])
    days = sorted(t.booked_at for t in res.rows)
    money_in = round(sum(t.amount for t in res.rows if t.amount > 0), 2)
    money_out = round(-sum(t.amount for t in res.rows if t.amount < 0), 2)
    return {"total_in": money_in, "total_out": money_out, "largest": round(max((abs(t.amount) for t in res.rows), default=0.0), 2),
            "currency": next((t.currency for t in res.rows), ""), "feed_overlap_check": bool(a.connection_id), "account": a.id, "account_name": a.name, "format": res.format, "rows": len(res.rows),
            "first": days[0].isoformat() if days else None, "last": days[-1].isoformat() if days else None,
            "errors": len(res.errors), "balance_in_file": res.balance is not None,
            "sha256": hashlib.sha256(data).hexdigest()}


@router.post("/statement", dependencies=[Depends(R._on)])
async def statement_import(request: Request, account: str = Query(..., max_length=100),
                           sha256: str = Query(..., max_length=64), format: str = Query("", max_length=4),
                           allow_feed_overlap: bool = Query(False), who: Caller = Depends(_caller)):
    """Imports the file. `sha256` is the digest the person approved: another file under the same card is refused."""
    st = _store(request)
    _guard(SHA_RX, sha256, "sha256")
    data = await _file(request)
    if hashlib.sha256(data).hexdigest() != sha256:
        raise HTTPException(409, "the file is not the one that was approved")
    await _own(st, who, account)
    try:
        return await service.import_statement(st, who.user.lower(), account, data, format, None, True, R._A().oggi(), allow_feed_overlap)
    except service.AccountHasFeed as e:
        raise HTTPException(409, "account_has_feed: " + str(e)[:200])
    except importer.ImportError_ as e:
        raise HTTPException(422, str(e)[:300])
    except StoreError as e:
        raise HTTPException(404 if "unknown account" in str(e) else 503, str(e)[:200])
