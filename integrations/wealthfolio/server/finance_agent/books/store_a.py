# SPDX-License-Identifier: MPL-2.0
"""Slice A store: the security link (a BUY paid by a bank outflow) and the account flags (card, liquidity role). Memory and Postgres twins.
EVERY method takes the person and filters on it: one person never sees another's rows (a test)."""
from __future__ import annotations

import abc
import hashlib
import json
from dataclasses import dataclass, replace
from datetime import date, datetime, timezone
from typing import Any, Dict, List, Optional, Sequence, Tuple

from ..native.store import StoreError
from ..plan.pg import PgBase, stmt
from . import registry

STATES = ("confirmed", "rejected", "undone")


class OverAllocated(StoreError):
    """An allocation would make an outflow or a purchase carry more than it can: refused, nothing written."""


@dataclass(frozen=True)
class SecLink:
    """One ALLOCATION: `amount_cents` of the outflow `out_tx` given to the purchase `activity_id` (in the outflow's currency)."""
    id: int
    person: str
    activity_id: str                 # the BUY as the person knows it (first row of its correction chain)
    broker_account: str
    out_tx: str
    out_account: str
    out_day: Optional[date]
    amount_cents: int                # the part of the outflow given to this purchase
    outflow_cents: int               # |outflow| when allocated
    currency: str
    lot_activity_id: str
    state: str
    decided_by: str = "person"
    created_at: str = ""
    decided_at: str = ""

    @property
    def live(self) -> bool:
        return self.state == "confirmed"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def check_caps(live: Sequence["SecLink"], l: "SecLink", outflow_cents: int, purchase_cap_cents: int) -> None:
    """The two invariants, shared by both stores: the live allocations of one outflow sum to at most the outflow, those of one purchase to at
    most its cost plus the tolerance. `live` excludes the row being (re)written."""
    on_out = sum(x.amount_cents for x in live if x.out_tx == l.out_tx)
    on_act = sum(x.amount_cents for x in live if x.activity_id == l.activity_id)
    if on_out + l.amount_cents > outflow_cents:
        raise OverAllocated("that outflow has less left than this allocation: the allocations of an outflow never exceed its amount")
    if on_act + l.amount_cents > purchase_cap_cents:
        raise OverAllocated("this purchase is already funded: its allocations never exceed its cost plus the usual fees")


class SecurityStore(abc.ABC):
    @abc.abstractmethod
    async def ensure_schema(self) -> None: ...

    @abc.abstractmethod
    async def links(self, person: str, states: Optional[Sequence[str]] = None) -> List[SecLink]: ...

    @abc.abstractmethod
    async def allocate(self, person: str, l: SecLink, outflow_cents: int, purchase_cap_cents: int) -> SecLink:
        """Insert (or revive the row of the same purchase/outflow pair as) a CONFIRMED allocation, checking both caps in the same transaction
        under advisory locks on the outflow and on the purchase: two concurrent allocations cannot both pass. Raises `OverAllocated`."""

    @abc.abstractmethod
    async def save(self, person: str, l: SecLink) -> SecLink:
        """Insert or update the row of the same purchase/outflow pair with a NON-live state (rejected, undone) or a state change."""

    @abc.abstractmethod
    async def set_flags(self, person: str, account_id: str, is_card: Optional[bool], liquidity_role: Optional[str]) -> bool:
        """Edit the card flag and/or the liquidity role of ONE of the person's accounts; False when it is not theirs."""

    @abc.abstractmethod
    async def account_flags(self, person: str) -> Dict[str, Tuple[bool, str]]: ...

    async def rev(self, person: str, activity_id: str = "", out_tx: str = "", link_ids: Sequence[int] = ()) -> str:
        """A revision scoped to WHAT AN OP TOUCHES: the allocations of this purchase, of this outflow, or these ids (amounts included)."""
        ids = set(link_ids)
        rows = [[l.id, l.state, l.amount_cents] for l in await self.links(person) if l.id in ids or (activity_id and l.activity_id == activity_id)
                or (out_tx and l.out_tx == out_tx)]
        return hashlib.sha256(json.dumps([rows, activity_id, out_tx, sorted(ids)]).encode()).hexdigest()[:16]


class MemorySecurity(SecurityStore):
    def __init__(self) -> None:
        self._rows: Dict[str, Dict[int, SecLink]] = {}
        self.flags: Dict[str, Dict[str, Tuple[bool, str]]] = {}
        self.owned: Dict[str, set] = {}                      # tests: the account ids each person owns (None = everything is theirs)
        self._n = 0

    async def ensure_schema(self) -> None:
        return None

    async def links(self, person: str, states: Optional[Sequence[str]] = None) -> List[SecLink]:
        return [l for _, l in sorted(self._rows.get(person, {}).items()) if states is None or l.state in states]

    def _put(self, person: str, l: SecLink) -> SecLink:
        rows = self._rows.setdefault(person, {})
        same = next((x for x in rows.values() if x.activity_id == l.activity_id and x.out_tx == l.out_tx), None)
        now = _now()
        if same is None:
            self._n += 1
        new = replace(l, id=same.id if same else self._n, person=person, created_at=same.created_at if same else now, decided_at=now)
        rows[new.id] = new
        return new

    async def allocate(self, person, l, outflow_cents, purchase_cap_cents) -> SecLink:
        rows = self._rows.get(person, {}).values()
        live = [x for x in rows if x.live and not (x.activity_id == l.activity_id and x.out_tx == l.out_tx)]
        check_caps(live, l, outflow_cents, purchase_cap_cents)
        return self._put(person, replace(l, state="confirmed"))

    async def save(self, person: str, l: SecLink) -> SecLink:
        if l.state == "confirmed":
            raise StoreError("a live allocation goes through allocate()")
        return self._put(person, l)

    async def set_flags(self, person: str, account_id: str, is_card: Optional[bool], liquidity_role: Optional[str]) -> bool:
        if person in self.owned and account_id not in self.owned[person]:
            return False
        cur = self.flags.setdefault(person, {}).get(account_id, (False, ""))
        self.flags[person][account_id] = (cur[0] if is_card is None else bool(is_card), cur[1] if liquidity_role is None else liquidity_role)
        return True

    async def account_flags(self, person: str) -> Dict[str, Tuple[bool, str]]:
        return dict(self.flags.get(person, {}))


_COLS = ("id, person, activity_id, broker_account, out_tx, out_account, out_day, amount_cents, outflow_cents, currency, lot_activity_id, "
         "state, decided_by, created_at::text AS created_at, decided_at::text AS decided_at")
SQL_LIST = stmt(f"SELECT {_COLS} FROM finance.security_allocation WHERE person = %(person)s ORDER BY id")
SQL_LIST_BY = stmt(f"SELECT {_COLS} FROM finance.security_allocation WHERE person = %(person)s AND state = ANY(%(states)s) ORDER BY id")
SQL_LOCK = stmt("SELECT pg_advisory_xact_lock(hashtextextended(%(key)s, 0))")
SQL_LIVE = stmt(f"SELECT {_COLS} FROM finance.security_allocation WHERE person = %(person)s AND state = 'confirmed' "
                "AND (out_tx = %(out_tx)s OR activity_id = %(activity_id)s) AND NOT (activity_id = %(activity_id)s AND out_tx = %(out_tx)s)")
SQL_UPSERT = stmt(
    "INSERT INTO finance.security_allocation (person, activity_id, lot_activity_id, broker_account, out_tx, out_account, out_day, currency, "
    "amount_cents, outflow_cents, state, decided_by) VALUES (%(person)s, %(activity_id)s, %(lot_activity_id)s, %(broker_account)s, %(out_tx)s, "
    "%(out_account)s, %(out_day)s, %(currency)s, %(amount_cents)s, %(outflow_cents)s, %(state)s, %(decided_by)s) "
    "ON CONFLICT (person, activity_id, out_tx) DO UPDATE SET lot_activity_id = EXCLUDED.lot_activity_id, broker_account = EXCLUDED.broker_account, "
    "out_account = EXCLUDED.out_account, out_day = EXCLUDED.out_day, currency = EXCLUDED.currency, amount_cents = EXCLUDED.amount_cents, "
    f"outflow_cents = EXCLUDED.outflow_cents, state = EXCLUDED.state, decided_by = EXCLUDED.decided_by, decided_at = now() RETURNING {_COLS}")
SQL_FLAGS = stmt("SELECT id, is_card, liquidity_role FROM finance.account WHERE person = %(person)s")
SQL_SET_FLAGS = stmt("UPDATE finance.account SET is_card = COALESCE(%(is_card)s::boolean, is_card), "
                     "liquidity_role = CASE WHEN %(set_role)s::boolean THEN %(role)s::text ELSE liquidity_role END "
                     "WHERE person = %(person)s AND id = %(id)s RETURNING id")


def _row(r: Dict[str, Any]) -> SecLink:
    return SecLink(int(r["id"]), r["person"], r["activity_id"], r["broker_account"], r["out_tx"], r["out_account"], r["out_day"],
                   int(r["amount_cents"]), int(r["outflow_cents"]), str(r["currency"]).strip(), r["lot_activity_id"], r["state"], r["decided_by"],
                   r["created_at"], r["decided_at"])


def _params(person: str, l: SecLink, state: str) -> Dict[str, Any]:
    return {"person": person, "activity_id": l.activity_id, "lot_activity_id": l.lot_activity_id, "broker_account": l.broker_account,
            "out_tx": l.out_tx, "out_account": l.out_account, "out_day": l.out_day, "currency": l.currency or "EUR",
            "amount_cents": l.amount_cents, "outflow_cents": l.outflow_cents, "state": state, "decided_by": "person"}


class PgSecurity(PgBase, SecurityStore):
    schema_files = ("schema_plan_b1.sql", "schema_books_a.sql")      # b1 adds the account flags this store edits

    async def links(self, person: str, states: Optional[Sequence[str]] = None) -> List[SecLink]:
        if states is None:
            rows = await self._run([(SQL_LIST, {"person": person})], fetch=True)
        else:
            rows = await self._run([(SQL_LIST_BY, {"person": person, "states": list(states)})], fetch=True)
        return [_row(r) for r in rows]

    async def allocate(self, person, l, outflow_cents, purchase_cap_cents) -> SecLink:
        """One transaction: lock the outflow and the purchase (always in the same order), read the live allocations of both, check, write."""
        conn = await self._connect(True)
        try:
            async with conn.cursor() as cur:
                for key in sorted((f"alloc-out|{person}|{l.out_tx}", f"alloc-act|{person}|{l.activity_id}")):
                    await cur.execute(SQL_LOCK, {"key": key})
                await cur.execute(SQL_LIVE, {"person": person, "out_tx": l.out_tx, "activity_id": l.activity_id})
                check_caps([_row(r) for r in await cur.fetchall()], l, outflow_cents, purchase_cap_cents)
                await cur.execute(SQL_UPSERT, _params(person, l, "confirmed"))
                out = _row(await cur.fetchone())
            await conn.commit()
            return out
        except StoreError:
            await conn.rollback()
            raise
        except Exception as e:  # noqa: BLE001
            await conn.rollback()
            raise StoreError(f"security store query failed ({type(e).__name__})") from None
        finally:
            await conn.close()

    async def save(self, person: str, l: SecLink) -> SecLink:
        if l.state == "confirmed":
            raise StoreError("a live allocation goes through allocate()")
        rows = await self._run([(SQL_UPSERT, _params(person, l, l.state))], fetch=True)
        return _row(rows[0])

    async def set_flags(self, person: str, account_id: str, is_card: Optional[bool], liquidity_role: Optional[str]) -> bool:
        rows = await self._run([(SQL_SET_FLAGS, {"person": person, "id": account_id, "is_card": is_card,
                                                 "set_role": liquidity_role is not None, "role": liquidity_role or None})], fetch=True)
        return bool(rows)

    async def account_flags(self, person: str) -> Dict[str, Tuple[bool, str]]:
        return {r["id"]: (bool(r["is_card"]), r["liquidity_role"] or "") for r in await self._run([(SQL_FLAGS, {"person": person})], fetch=True)}


registry.register_store("security", PgSecurity)
