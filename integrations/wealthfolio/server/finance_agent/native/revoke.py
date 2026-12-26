# SPDX-License-Identifier: MPL-2.0
"""Revoking a bank session from ERI (opt-in, operator only): the provider ends the session, ERI forgets it and cannot take it back.

What it does, in this order (each step is safe to repeat; a run that stopped half way is finished by running it again):

1. refuses a connection that is not the person's (it looks like an unknown one), one whose session an external consumer shares
   (`ConnectionPolicy.external_consumer`: ending the session ends THEIR access too) unless the operator says
   `ignore_external_consumer`; applying also needs the explicit `allow_revoke` (a dry run does not);
2. a DRY RUN (the default) stops here and says what would happen: no bank call, no write;
3. one `DELETE` of the session at the provider, through the call ledger: it is counted, capped on its own bucket
   (`budget.REVOKE_CALLS_PER_DAY`) and is not starved by the data allowance, a 429 block or the endpoint list. A session the provider
   no longer knows counts as revoked;
4. a TOMBSTONE in the ledger, keyed by a digest of the session id (the id itself is not kept there), so the same session can never
   be adopted again by accident (`adopt.adopt_with_ledger` refuses it with `session_revoked`);
5. the stored session reference goes: the accounts are detached from the connection (they and their movements stay, as accounts
   fed by statement files, exactly as `connections/remove` does) and the connection row is deleted;
6. one `finance.audit` row: who, which person, a short reference of the connection, the number of accounts.

Messages carry counts, codes and the short reference only: never the session id, the application's key, an account number or a name.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import date, datetime, timezone
from typing import Callable, Optional

from .budget import ACCOUNTLESS, KIND_TOMBSTONE, CallLedger, day_of
from .providers import BankFeedProvider, BudgetExceeded, RevokeError
from .store import NativeStore, StoreError


class RevokeRefused(Exception):
    """A refusal before any bank call, with a stable code: `not_allowed`, `connection_not_found`, `external_consumer`,
    `already_revoked`."""

    def __init__(self, code: str, message: str = ""):
        super().__init__(message or code)
        self.code = code


def session_digest(session_id: str) -> str:
    return hashlib.sha256(("eri-revoked-session|" + (session_id or "").strip()).encode()).hexdigest()


def short_ref(session_id: str) -> str:
    """12 hex characters naming a connection in messages and the audit trail, without the session id."""
    return session_digest(session_id)[:12]


def _tomb_key(session_id: str) -> str:
    return "tomb:" + session_digest(session_id)


async def is_revoked(ledger: CallLedger, session_id: str) -> bool:
    return bool(await ledger.account_ref(_tomb_key(session_id), ACCOUNTLESS, KIND_TOMBSTONE))


async def write_tombstone(ledger: CallLedger, session_id: str, day: date) -> None:
    await ledger.save_account_ref(_tomb_key(session_id), ACCOUNTLESS, KIND_TOMBSTONE, day.isoformat())


@dataclass
class RevokePlan:
    ref: str
    institution: str
    accounts: int
    external_consumer: bool


@dataclass
class RevokeResult:
    plan: RevokePlan
    applied: bool = False
    revoked_at_bank: Optional[bool] = None       # True revoked now, False the provider no longer knew it, None not attempted
    accounts_detached: int = 0


async def plan_revoke(store: NativeStore, ledger: CallLedger, person: str, connection_id: str, *,
                      ignore_external_consumer: bool = False):
    """The connection and what revoking it would do, or `RevokeRefused`. Reads only."""
    who = (person or "").strip().lower()
    conn = next((c for c in await store.connections() if c.id == connection_id and c.person.strip().lower() == who), None)
    if conn is None:
        raise RevokeRefused("connection_not_found", "no such connection for this person")
    policy = await ledger.policy(conn.id)
    if policy.external_consumer and not ignore_external_consumer:
        raise RevokeRefused("external_consumer", "another workflow shares this session: revoking ends its access too. "
                            "Switch it off first, or an operator may pass --ignore-external-consumer")
    mine = [a for a in await store.accounts(who) if a.connection_id == conn.id]
    return conn, RevokePlan(short_ref(conn.id), conn.institution_name or "", len(mine), policy.external_consumer)


async def revoke_connection(store: NativeStore, provider: BankFeedProvider, ledger: CallLedger, person: str, connection_id: str, *,
                            allow_revoke: bool, apply: bool, actor: str, ignore_external_consumer: bool = False,
                            clock: Optional[Callable[[], datetime]] = None) -> RevokeResult:
    """`provider` must be the call-guarded one (`budget.BudgetedProvider`): the DELETE goes through the ledger. A dry run (`apply`
    false) needs no provider and makes no call. Raises `RevokeRefused`, `RevokeError`, `BudgetExceeded` or `StoreError`."""
    conn, plan = await plan_revoke(store, ledger, person, connection_id, ignore_external_consumer=ignore_external_consumer)
    res = RevokeResult(plan)
    if not apply:
        return res
    if not allow_revoke:
        raise RevokeRefused("not_allowed", "revoking is opt-in: pass --allow-revoke for this connection")
    clock = clock or (lambda: datetime.now(timezone.utc))
    who = conn.person.strip().lower()
    try:
        res.revoked_at_bank = await provider.revoke_session(conn.id)
    except (RevokeError, BudgetExceeded):
        await ledger.audit(actor, f"person:{who}", f"connection.revoke_failed connection={plan.ref} accounts={plan.accounts}")
        raise
    await write_tombstone(ledger, conn.id, day_of(clock()))
    for a in [a for a in await store.accounts(who) if a.connection_id == conn.id]:
        a.connection_id = ""                           # explicit: a store without the foreign key must not keep a dangling link
        await store.save_account(a)
        res.accounts_detached += 1
    await store.delete_connection(conn.id)
    await ledger.audit(actor, f"person:{who}", f"connection.revoke connection={plan.ref} accounts={res.accounts_detached} "
                       f"bank={'revoked' if res.revoked_at_bank else 'already_gone'} external_consumer_ignored={int(plan.external_consumer)}")
    res.applied = True
    return res


__all__ = ["RevokeRefused", "RevokePlan", "RevokeResult", "plan_revoke", "revoke_connection", "is_revoked", "write_tombstone",
           "short_ref", "session_digest", "StoreError"]
