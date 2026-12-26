# SPDX-License-Identifier: MPL-2.0
"""ERI Finance native status for the agent (SPEC §936): what is linked, how fresh it is, what the bank call budget allows today.

Two READ-ONLY routes, visible in the OpenAPI document, so the Finance agent can call them with no approval (every write the agent
asks for goes through a phone card in brain-assist instead):

* `native_status`       the person's mode (native or wrapper), the bank providers that can be used now, the bank connections with
                        their state and consent end, every account with how fresh its data is and, for a bank feed, today's call
                        budget (used / allowed / why a sync would be deferred and when it may run again).
* `native_institutions` the banks a provider can link in a country (the ids the link tool needs), filtered by name.

Both answer in plain text with counts, names and dates only: no account number, IBAN, payload, secret, consent address or code.
They work in both modes: with the native store off they say so and stop (the wrapper's own tools keep answering).
"""
from __future__ import annotations

import logging
import os
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import PlainTextResponse

from .. import fmt
from ..identity import Caller
from ..native import budget, providers, wiring as native
from ..native.providers import ProviderError, error_code
from ..native.store import StoreError, dsn_from_env
from . import routes as R

router = APIRouter()


def install(app) -> None:
    """Registers the routes on the app itself, not through `include_router`: the connector-optional marker of the OpenAPI document
    is derived from the app's own routes (`app.connector_optional_ops`), and an included router would hide these from it."""
    for r in router.routes:
        app.add_api_route(r.path, r.endpoint, methods=sorted(r.methods or {"GET"}), operation_id=r.operation_id, summary=r.summary,
                          dependencies=list(r.dependencies), response_class=r.response_class)


log = logging.getLogger("finance-agent.view.status")
MAX_BANKS = 40

# What each stable `deferred` code of the call guard (SPEC §932) means, in words a person can act on.
EXPLAIN = {
    "blocked": "the bank refused with a rate limit, so ERI makes no call until the block ends",
    "daily_budget": "today's bank call allowance for this account is used up",
    "already_synced_today": "this account was already synced today and the bank allows one run a day",
    "external_consumer": "another workflow still fetches this bank session, so ERI makes no bank calls for now",
    "endpoint_not_allowed": "the connection's policy allows no call that could fetch movements",
    "ledger_unavailable": "the call counter is unavailable, so no bank call is made (fail closed)",
    "min_interval": "the last call to this bank was too recent",
    "rate_limited": "the bank answered with a rate limit; no more calls are made until the block ends",
    "consent_expired": "the bank consent is over: the bank must be linked again",
}


def explain(code: str) -> str:
    return EXPLAIN.get(code, "the call guard deferred it")


def now_utc(request: Request) -> datetime:
    clock = getattr(request.app.state, "clock", None)
    return clock() if callable(clock) else datetime.now(timezone.utc)


async def ledger_for(request: Request) -> Optional[budget.CallLedger]:
    """The call ledger of this process: a test's (`app.state.call_ledger`) or the Postgres one, created once. None = unavailable
    (callers then fail closed: no bank call is ever made without the ledger)."""
    led = getattr(request.app.state, "call_ledger", None)
    if led is not None:
        return led
    dsn = dsn_from_env()
    if not dsn:
        return None
    led = budget.PgLedger(dsn)
    try:
        await led.ensure_schema()
    except StoreError:
        return None
    request.app.state.call_ledger = led
    return led


def next_allowed(code: str, until: Optional[datetime], now: datetime) -> Optional[datetime]:
    """When a deferred account may be tried again, when that is knowable: the end of a block, or the next UTC day."""
    if code in ("blocked", "rate_limited", "min_interval"):
        return until
    if code in ("daily_budget", "already_synced_today"):
        return datetime.combine(budget.day_of(now) + timedelta(days=1), time(0, 0), tzinfo=timezone.utc)
    return None


def stamp(d: Optional[datetime]) -> str:
    return d.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC") if d else ""


def _day(d: Optional[date]) -> str:
    return d.isoformat() if d else "-"


@router.get("/native/status", operation_id="native_status", dependencies=[Depends(R._caller)], response_class=PlainTextResponse,
            summary="ERI Finance native mode: linked banks, consent ends, data freshness and today's bank call budget")
async def native_status(request: Request, who: Caller = Depends(R._caller)):
    linked = who.wealthfolio() is not None
    st = native.get_store(request)
    mode = native.mode_for(who.user, linked)
    lines = [f"Mode for {who.user}: {mode}. Native store: {'on' if st is not None else 'off'}.",
             "native = movements come from ERI's own store (bank links, statements); wrapper = from the external workflow "
             "and Wealthfolio, which ERI cannot trigger."]
    if st is None:
        lines.append("The native store is off on this server: linking a bank, importing a statement and syncing are not "
                     "available; the wrapper's read tools keep working.")
        return PlainTextResponse(fmt.clip("\n".join(lines)))
    try:
        on = {}
        from .writes import _configured, _default_id
        configured = set(_configured(request))
        dflt = _default_id(request)
        for pid in sorted(configured | set(providers.available())):
            on[pid] = pid in configured
        lines.append("Bank providers: " + (", ".join(
            f"{pid} ({'ready' if ok else 'not configured'}{', default' if pid == dflt else ''})" for pid, ok in on.items()) or "none")
            + ". A link chooses its provider; sync follows each connection's own.")
        conns = [c for c in await st.connections(who.user.lower()) if c.state != "pending"]
        accts = [a for a in await st.accounts(who.user.lower()) if a.active]
        waiting = sum(1 for c in await st.connections(who.user.lower()) if c.state == "pending")
        now = now_utc(request)
        today = R._A().oggi()
        ledger = await ledger_for(request)
        fresh = {f["wealthfolio_account_id"]: f for f in await st.freshness([a.id for a in accts])} if accts else {}
        health = {h.account_id: h for h in await st.health([a.id for a in accts])} if accts else {}
        if waiting:
            lines.append(f"{waiting} bank link request(s) waiting for the consent to be finished.")
        if conns:
            rows = []
            for c in conns:
                end = c.consent_expires_at
                left = f"{(end - now).days} days ({end.date().isoformat()})" if end and end > now else ("over" if end else "-")
                rows.append([c.institution_name or c.id, c.provider, c.state, left, _day(c.last_ok_at.date() if c.last_ok_at else None),
                             c.last_error[:80] if c.last_error else ""])
            lines += ["", "Bank connections:", fmt.table(["Bank", "Provider", "State", "Consent ends in", "Last ok", "Last error"], rows)]
        else:
            if mode == "wrapper":
                lines.append("Nothing is linked in ERI's own store: this person's bank movements come from the external workflow (wrapper). "
                             "Use conti_bancari for how fresh they are. Do not start a second bank consent for a bank that workflow "
                             "already reads (it can end its session on some banks): adopt that session instead.")
            else:
                lines.append("No bank connection is linked yet (an account can still be added by hand and fed with statements).")
        by_conn = {c.id: c for c in conns}
        if accts:
            rows = []
            for a in accts:
                f = fresh.get(a.id) or {}
                last = f.get("last")
                lag = f"{(today - last).days} d" if last else "-"
                if a.connection_id and a.connection_id in by_conn:
                    c = by_conn[a.connection_id]
                    src = "bank feed"
                    bud = await _budget_text(ledger, c.id, a.source_uid, now)
                else:
                    src = "statements / manual" if a.manual else "other"
                    bud = "-"
                rows.append([a.id, a.name, a.kind, src, int(f.get("n") or 0), _day(last), lag, bud])
            lines += ["", "Accounts (Id = what the import and sync tools take):", fmt.table(["Id", "Account", "Kind", "Source", "Movements", "Last movement", "Behind", "Bank calls today"], rows)]
            h = [x for x in health.values() if x.state != "ok"]
            if h:
                lines.append("Needs attention: " + "; ".join(f"{next((a.name for a in accts if a.id == x.account_id), x.account_id)} "
                                                              f"({x.state}{': ' + x.note[:80] if x.note else ''})" for x in h))
        if ledger is None and any(a.connection_id in by_conn for a in accts):
            lines.append("The bank call counter is unavailable, so the budget is unknown and no sync would make a bank call.")
    except StoreError:
        raise HTTPException(503, "the native store is not available")
    return PlainTextResponse(fmt.clip("\n".join(lines)))


async def _budget_text(ledger: Optional[budget.CallLedger], connection_id: str, uid: str, now: datetime) -> str:
    if ledger is None:
        return "unknown"
    try:
        pol = await ledger.policy(connection_id)
        b = await budget.budget_status(ledger, pol, connection_id, uid, now)
    except StoreError:
        return "unknown"
    s = f"{b['used_today']}/{b['allowed_today']}"
    if b["state"] != "ok":
        until = next_allowed(b["state"], datetime.fromisoformat(b["blocked_until"]) if b["blocked_until"] else None, now)
        s += f" - {explain(b['state'])}" + (f" (again after {stamp(until)})" if until else "")
    return s


@router.get("/native/institutions", operation_id="native_institutions", dependencies=[Depends(R._caller)],
            response_class=PlainTextResponse, summary="Banks a provider can link in a country (ids for the link tool)")
async def native_institutions(request: Request, country: str = Query(..., min_length=2, max_length=2, description="ISO country, e.g. FR"),
                              provider: str = Query("", max_length=40, description="empty = the server's default provider"),
                              q: str = Query("", max_length=60, description="part of the bank name"),
                              who: Caller = Depends(R._caller)):
    st = native.get_store(request)
    if st is None:
        return PlainTextResponse("The native store is off on this server: banks cannot be linked from ERI.")
    from .writes import COUNTRY_RX, _guard, _provider
    _guard(COUNTRY_RX, country, "country")
    p = _provider(request, provider or None)
    try:
        rows = await p.institutions(country.upper())
    except ProviderError as e:
        raise HTTPException(502, error_code(e))
    finally:
        await p.aclose()
    want = q.strip().lower()
    hit = [i for i in rows if not want or want in i.name.lower()]
    shown = hit[:MAX_BANKS]
    out = [f"{len(hit)} bank(s) via {p.id} in {country.upper()}" + (f" matching «{q.strip()[:60]}»" if want else "") + ":"]
    out.append(fmt.table(["Id", "Name", "Max consent days"], [[i.id, i.name, i.max_consent_days or "-"] for i in shown]))
    if len(hit) > len(shown):
        out.append(f"({len(hit) - len(shown)} more: narrow it with `q`.)")
    out.append("Pass the exact Id to the link tool; never invent one.")
    return PlainTextResponse(fmt.clip("\n".join(out)))
