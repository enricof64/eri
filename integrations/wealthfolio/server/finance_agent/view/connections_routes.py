# SPDX-License-Identifier: MPL-2.0
"""The «Connections» page of ERI Finance: what each bank connection and account is doing, and removing a connection.

Hidden from the OpenAPI document (so none of it is an agent tool) and gated by the view flag like SPEC §919; the apps reach it
through brain-assist (`GET /v1/finance/view/native/connections`, and a card for the write).

* `GET  /app/view/v1/native/connections`        read only. For the caller's OWN, non-pending connections: bank, provider, last good
  sync, next planned run, the last error as a CODE plus plain words (never the bank's own text), the pause of the call guard (a 429
  block, an exhausted allowance, a policy), today's calls used and allowed, the consent end with a warning window and an `expired`
  state, and per account the last movement and a stale flag (`FINANCE_PLAN_STALE_DAYS`). Account numbers are never returned: only
  the last four characters the store already holds, masked. A connection is named by an opaque `ref`, never by the provider session id.
* `POST /app/view/v1/native/connections/remove` `{ref}`: stops a bank feed. The accounts and every movement stay (they become accounts
  fed by statement files); only the connection and its future calls go. brain-assist calls it after the person approved a card.

Renewing a consent is NOT a new route: the page starts `link/start` again with the connection's own provider and bank
(`institution_id`, `country`) and finishes with `link/complete` (SPEC §919, §933), so the existing card and return page apply.
Each connection carries `renew: {can, code, message}`: it is false for a bank flagged «one session per user» and for a connection
another feed still reads, because a new consent would end that live session; `link/start` refuses the first case too (409).
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from ..identity import Caller
from ..native import budget, syncjob
from ..native.model import Connection, StoredAccount
from ..native.store import StoreError
from ..plan import flags
from . import routes as R
from .status_routes import explain, ledger_for, next_allowed, now_utc, stamp
from .syncjob_routes import _opaque

router = APIRouter(prefix="/app/view/v1/native/connections", include_in_schema=False)
log = logging.getLogger("finance-agent.view.connections")

WARN_DAYS = syncjob.THRESHOLDS[0]                     # 14: the first consent alarm of the scheduled job, the same one the page shows
PAUSED = ("blocked", "rate_limited", "external_consumer", "endpoint_not_allowed")
EXHAUSTED = ("daily_budget", "already_synced_today")

# What a stored error class means, in words a person can act on. The page translates by CODE; this is the English fallback.
ERRORS = {
    "consent_expired": "the bank consent is over: link the bank again",
    "rate_limited": "the bank asked ERI to slow down; ERI waits before trying again",
    "provider_error": "the bank did not answer properly; ERI will try again",
    "provider_unconfigured": "this bank provider is not set up on this server",
    "ledger_unavailable": "the call counter is unavailable, so ERI makes no bank call for now",
    "raw_ledger": "the movements could not be stored; nothing was lost, ERI will try again",
    "unexpected": "something unexpected stopped the last sync",
}

# Why «Renew» is not offered. The page translates by CODE; this is the English fallback.
RENEW_WORDS = {
    "new_consent_blocked": "this bank allows one authorisation per person: a new one would end the live one. ERI does not start it",
    "external_consumer": "another feed still reads this connection: renewing here could end its session, so ERI waits",
}


async def _caller(request: Request) -> Caller:
    return R._A().identity.identify(request)


def _iso(v: Optional[datetime]) -> Optional[str]:
    return v.astimezone(timezone.utc).isoformat() if v else None


def masked(mask: str) -> str:
    """Only what is already stored (the last characters), masked. An empty mask stays empty: nothing is invented."""
    m = "".join(ch for ch in str(mask or "") if ch.isalnum())[-4:]
    return "•••• " + m if m else ""


def consent_state(c: Connection, now: datetime) -> Dict[str, Any]:
    end = c.consent_expires_at
    left = syncjob.days_left(end, now)
    if c.state == "expired" or (left is not None and left <= 0):
        state = "expired"
    elif left is None:
        state = "unknown"
    elif left <= WARN_DAYS:
        state = "expiring"
    else:
        state = "ok"
    return {"expires_at": _iso(end), "days_left": left, "state": state, "warn_days": WARN_DAYS}


def country_of(institution_id: str) -> str:
    """The two-letter country a provider puts before the bank's name or id (`FR:Name`); '' when it did not."""
    cc, sep, _ = str(institution_id or "").partition(":")
    return cc.upper() if sep and len(cc) == 2 and cc.isalpha() else ""


async def renew_state(ledger, pol, c: Connection) -> Dict[str, Any]:
    """Whether «Renew» may start a NEW consent for this connection. A bank flagged «one session per user», or a connection another
    feed still reads (`external_consumer`), must not be renewed this way: the new authorisation would end the live session and
    both feeds would stop. The page shows `message` in place of the button; with no answer from the ledger it fails closed."""
    if ledger is None:
        return {"can": False, "code": "ledger_unavailable", "message": explain("ledger_unavailable")}
    try:
        one = await ledger.one_session(c.provider, c.institution_id)
    except StoreError:
        return {"can": False, "code": "ledger_unavailable", "message": explain("ledger_unavailable")}
    if one:
        return {"can": False, "code": "new_consent_blocked", "message": RENEW_WORDS["new_consent_blocked"]}
    if pol is not None and pol.external_consumer:
        return {"can": False, "code": "external_consumer", "message": RENEW_WORDS["external_consumer"]}
    return {"can": True, "code": "", "message": ""}


async def _account_rows(st, ledger, conn: Connection, accts: List[StoredAccount], pol, now: datetime, today, stale: int) -> Dict[str, Any]:
    fresh = {f["wealthfolio_account_id"]: f for f in await st.freshness([a.id for a in accts])} if accts else {}
    rows, used, allowed, worst, until = [], 0, 0, "ok", None
    for a in accts:
        last = (fresh.get(a.id) or {}).get("last")
        behind = (today - last).days if last else None
        row: Dict[str, Any] = {"id": a.id, "name": a.name, "kind": a.kind, "mask": masked(a.mask), "last_data_at": last.isoformat() if last else None,
                               "days_behind": behind, "stale": behind is None or behind > stale, "budget": None}
        if ledger is not None and pol is not None:
            try:
                b = await budget.budget_status(ledger, pol, conn.id, a.source_uid, now)
            except StoreError:
                b = None
            if b is not None:
                row["budget"] = {"used_today": b["used_today"], "allowed_today": b["allowed_today"], "state": b["state"]}
                used += b["used_today"]
                allowed += b["allowed_today"]
                if b["state"] != "ok" and worst == "ok":
                    worst = b["state"]
                if b["blocked_until"]:
                    u = datetime.fromisoformat(b["blocked_until"])
                    until = u if until is None or u > until else until
        rows.append(row)
    return {"accounts": rows, "used": used, "allowed": allowed, "state": worst, "until": until, "known": ledger is not None and pol is not None}


@router.get("", dependencies=[Depends(R._on)])
async def connections(request: Request, who: Caller = Depends(_caller)) -> Dict[str, Any]:
    from .writes import _store
    st = _store(request)
    person = who.user.lower()
    now, today, stale = now_utc(request), R._A().oggi(), flags.stale_days()
    try:
        conns = sorted([c for c in await st.connections(person) if c.state != "pending"], key=lambda c: c.id)
        accts = [a for a in await st.accounts(person) if a.active and a.connection_id]
    except StoreError:
        raise HTTPException(503, "the connections are not available right now") from None
    ledger = await ledger_for(request)
    rows: Dict[str, Dict[str, Any]] = {}
    try:                                                    # a missing sync log must not blank the whole page: those fields are null
        from .syncjob_routes import status_store_for
        rows = {r["connection_id"]: r for r in await status_store_for(request).rows(person)}
    except (HTTPException, StoreError):
        rows = {}
    out = []
    for c in conns:
        mine = [a for a in accts if a.connection_id == c.id]
        try:
            pol = await ledger.policy(c.id) if ledger is not None else None
        except StoreError:
            pol = None
        b = await _account_rows(st, ledger, c, mine, pol, now, today, stale)
        r = rows.get(c.id) or {}
        last_ok = r.get("last_success_at") or c.last_ok_at
        code = r.get("last_error_class") or ("consent_expired" if c.state == "expired" else "")
        consent = consent_state(c, now)
        if consent["state"] == "expired":
            code = "consent_expired"
        paused = None
        if b["known"] and b["state"] in PAUSED:
            paused = {"code": b["state"], "message": explain(b["state"]), "until": stamp(next_allowed(b["state"], b["until"], now)) or None}
        remaining = max(0, b["allowed"] - b["used"]) if b["known"] else None
        if not b["known"]:
            sync = {"can": False, "code": "ledger_unavailable", "message": explain("ledger_unavailable")}
        elif consent["state"] == "expired":
            sync = {"can": False, "code": "consent_expired", "message": explain("consent_expired")}
        elif not mine:
            sync = {"can": False, "code": "no_accounts", "message": "this connection has no account to sync"}
        elif b["state"] != "ok" or remaining == 0:
            sync = {"can": False, "code": b["state"] if b["state"] != "ok" else "daily_budget",
                    "message": explain(b["state"] if b["state"] != "ok" else "daily_budget"),
                    "next_allowed": stamp(next_allowed(b["state"] if b["state"] != "ok" else "daily_budget", b["until"], now)) or None}
        else:
            sync = {"can": True, "code": "", "message": ""}
        out.append({
            "ref": _opaque(c.id), "provider": c.provider, "bank": c.institution_name or "", "institution_id": c.institution_id,
            "country": country_of(c.institution_id), "state": c.state,
            "last_ok_at": _iso(last_ok), "last_run_at": _iso(r.get("last_run_at")), "next_run_at": _iso(r.get("next_run_at")),
            "failure_streak": int(r.get("failure_streak") or 0),
            "last_error": {"code": code, "message": ERRORS.get(code, "the last sync did not finish") if code else ""} if code else None,
            "paused": paused, "consent": consent,
            "stale": last_ok is None or (now - last_ok).days > stale,
            "budget": {"used_today": b["used"], "allowed_today": b["allowed"], "remaining": remaining} if b["known"] else None,
            "sync": sync, "renew": await renew_state(ledger, pol, c), "accounts": b["accounts"],
        })
    manual = [a for a in await st.accounts(person) if a.active and not a.connection_id]
    return {"stale_days": stale, "warn_days": WARN_DAYS, "connections": out, "without_feed": len(manual)}


class _Remove(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ref: str = Field(min_length=12, max_length=12, pattern=r"^[0-9a-f]{12}$")


@router.post("/remove", dependencies=[Depends(R._on)])
async def remove(body: _Remove, request: Request, who: Caller = Depends(_caller)) -> Dict[str, Any]:
    """Stops one bank feed of the caller's. Accounts and movements stay; they become accounts fed by statement files."""
    from .writes import _store
    st = _store(request)
    person = who.user.lower()
    try:
        conn = next((c for c in await st.connections(person) if c.state != "pending" and _opaque(c.id) == body.ref), None)
        if conn is None:
            raise HTTPException(404, "unknown connection")             # somebody else's connection is just as unknown
        mine = [a for a in await st.accounts(person) if a.connection_id == conn.id]
        for a in mine:                                                 # explicit: a store without the foreign key must not keep a dangling link
            a.connection_id = ""
            await st.save_account(a)
        await st.delete_connection(conn.id)
    except StoreError:
        raise HTTPException(503, "the connection could not be removed right now") from None
    log.info("connection removed person=%s conn=%s accounts=%d", syncjob.ref(person), syncjob.ref(conn.id), len(mine))
    return {"removed": True, "bank": conn.institution_name or "", "provider": conn.provider, "accounts_kept": len(mine)}
