# SPDX-License-Identifier: MPL-2.0
"""Sync now, for the agent (SPEC §936): `POST /app/view/v1/native/sync/check` and `POST /app/view/v1/native/sync`.

Both go through the SAME entry as the daily job, `native.sync.sync_all`, with the call ledger of SPEC §932: a run is refused or
trimmed by the guard exactly as the cron would, a second run the same day is a no-op, a bank that answered 429 stays blocked, and
no request ever carries a PSU header. Neither route can reach a provider directly.

* `check` is a dry run: it makes NO bank call and says what a run would do (planned calls per account, or why an account is
  deferred and when it may run again). brain-assist asks it BEFORE putting a card in front of the person, so a sync that the
  guard would refuse never costs an approval.
* the plain route runs the sync for the caller's own connections (the card's executor calls it after the approval).

Acts only for the caller (identity from the signed header), only on the caller's own accounts; with `account` the whole bank
connection of that account is synced (a provider session covers all its accounts), and the answer says so. A manual account has
no bank feed: its answer is a clear 422. Hidden from the OpenAPI document and gated like §919 by the view flag.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from ..identity import Caller
from ..native import budget, rawcrypto, wiring as native
from ..native.providers import ProviderError
from ..native.store import StoreError
from ..native.sync import SyncReport, sync_all
from . import routes as R
from .status_routes import explain, ledger_for, next_allowed, now_utc, stamp

router = APIRouter(prefix="/app/view/v1/native", include_in_schema=False)
log = logging.getLogger("finance-agent.view.sync")


class _Sync(BaseModel):
    model_config = ConfigDict(extra="forbid")
    account: str = Field(default="", max_length=100)       # an account id of the caller's; empty = every bank connection of theirs


async def _caller(request: Request) -> Caller:
    return R._A().identity.identify(request)


async def _run(request: Request, who: Caller, account: str, dry_run: bool) -> Dict[str, Any]:
    from .writes import _provider, _store
    st = _store(request)
    person = who.user.lower()
    conns = [c for c in await st.connections(person) if c.state != "pending"]
    accts = await st.accounts(person)
    cid: Optional[str] = None
    scope = "every bank connection of yours"
    if account:
        a = next((x for x in accts if x.id == account), None)
        if a is None:
            raise HTTPException(404, "unknown account")                # somebody else's account is just as unknown
        if not a.connection_id or not any(c.id == a.connection_id for c in conns):
            raise HTTPException(422, "this account has no bank feed: its movements come from statement files (import one)")
        cid = a.connection_id
        bank = next(c.institution_name for c in conns if c.id == cid)
        scope = f"the whole «{bank or 'bank'}» connection (a bank session covers all its accounts)"
    if cid is None and not conns:
        if native.mode_for(who.user, who.wealthfolio() is not None) == "wrapper":
            raise HTTPException(404, "the native mode is not used for you: your bank data comes from the external workflow (wrapper), "
                                     "which ERI cannot trigger")
        raise HTTPException(422, "no bank is linked: there is no feed to sync")
    ledger = await ledger_for(request)
    if ledger is None:
        # fail closed: with no call counter no bank call is made, said plainly
        return {"dry_run": dry_run, "scope": scope, "connections": len(conns), "calls": 0, "planned_calls": 0, "inserted": 0, "skipped": 0,
                "deferred": [{"where": "all", "code": "ledger_unavailable", "message": explain("ledger_unavailable"), "next_allowed": None}],
                "errors": [], "expired": []}
    now = now_utc(request)

    def provider_for(pid: str):
        try:
            return _provider(request, pid)
        except HTTPException:
            raise ProviderError(f"the bank provider {pid!r} is not configured on this server") from None

    raw = getattr(request.app.state, "raw_feed", None)
    raw_on = rawcrypto.raw_enabled() or raw is not None
    if raw is None and raw_on and not dry_run:
        try:                                            # same construction as the daily job, so the day's run is not a gap for the ledger
            from ..native.rawledger import PgRawStore, RawSink
            from ..native.rawsync import RawFeed
            from ..native.store import dsn_from_env
            rs = PgRawStore(dsn_from_env())
            await rs.ensure_schema()
            raw = RawFeed(RawSink(rs))
        except StoreError:
            raw = None
    deriver = None
    if not dry_run:
        try:                                            # derive mode: same deriver as the CLI and the daily job (None when the mode is off)
            from ..native import derive
            from ..native.store import dsn_from_env
            deriver = await derive.deriver_for(st, raw, dsn_from_env())
        except StoreError:
            deriver = None                              # sync_all then refuses to write bank rows directly
    rep = await sync_all(st, provider_for, R._A().oggi(), person=person, now=now, raw=raw if not dry_run else None, ledger=ledger,
                         dry_run=dry_run, connection_id=cid, raw_planned=raw_on, deriver=deriver)
    return await _answer(rep, ledger, st, person, now, dry_run, scope)


async def _answer(rep: SyncReport, ledger: budget.CallLedger, st, person: str, now: datetime, dry_run: bool, scope: str) -> Dict[str, Any]:
    by_label = {(c.institution_name or c.id): c for c in await st.connections(person)}
    deferred: List[Dict[str, Any]] = []
    for line in rep.deferred:
        where, _, code = line.rpartition(": ")
        conn = by_label.get(where.split(" / ")[0])
        until = None
        if conn is not None and code in ("blocked", "rate_limited", "min_interval"):
            try:
                until = await ledger.blocked_until(conn.id, now)
                if until is None and code == "min_interval":
                    last = await ledger.last_call_at(conn.id)
                    pol = await ledger.policy(conn.id)
                    until = last and last + timedelta(minutes=pol.min_interval_minutes)
            except StoreError:
                until = None
        nxt = next_allowed(code, until, now)
        deferred.append({"where": where, "code": code, "message": explain(code), "next_allowed": stamp(nxt) or None})
    return {"dry_run": dry_run, "scope": scope, "connections": rep.connections, "accounts": rep.accounts,
            "planned_calls": sum(len(p["calls"]) for p in rep.planned), "planned": [
                {"account": p["account"], "calls": len(p["calls"]), "used_today": p["used_today"], "allowed_today": p["allowed_today"]}
                for p in rep.planned],
            "calls": rep.calls, "inserted": rep.inserted, "skipped": rep.skipped, "deferred": deferred,
            "expired": list(rep.expired), "errors": [e[:160] for e in rep.errors]}


@router.post("/sync/check", dependencies=[Depends(R._on)])
async def sync_check(body: _Sync, request: Request, who: Caller = Depends(_caller)):
    """What a sync would do right now. Makes no bank call and writes nothing."""
    return await _run(request, who, body.account, True)


@router.post("/sync", dependencies=[Depends(R._on)])
async def sync_now(body: _Sync, request: Request, who: Caller = Depends(_caller)):
    """Runs the sync for the caller's bank connections under the call guard. Called after the person approved the card."""
    return await _run(request, who, body.account, False)
