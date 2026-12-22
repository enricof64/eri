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


@dataclass(frozen=True)
class SecLink:
    id: int
    person: str
    activity_id: str                 # the BUY as the person knows it (first row of its correction chain)
    broker_account: str
    out_tx: str
    out_account: str
    out_day: Optional[date]
    amount_cents: int
    gross_cents: int
    fee_before_cents: int
    fee_after_cents: int
    transfer_link_id: Optional[int]
    state: str
    decided_by: str = "person"
    created_at: str = ""
    decided_at: str = ""

    @property
    def live(self) -> bool:
        return self.state == "confirmed"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class SecurityStore(abc.ABC):
    @abc.abstractmethod
    async def ensure_schema(self) -> None: ...

    @abc.abstractmethod
    async def links(self, person: str, states: Optional[Sequence[str]] = None) -> List[SecLink]: ...

    @abc.abstractmethod
    async def save(self, person: str, l: SecLink) -> SecLink:
        """Insert, or update the row of the same (activity, out_tx) pair (a remembered rejection or undo can become live again).
        A second LIVE link on the same BUY or the same outflow raises `StoreError` (the partial unique indexes)."""

    @abc.abstractmethod
    async def set_flags(self, person: str, account_id: str, is_card: Optional[bool], liquidity_role: Optional[str]) -> bool:
        """Edit the card flag and/or the liquidity role of ONE of the person's accounts; False when it is not theirs."""

    @abc.abstractmethod
    async def account_flags(self, person: str) -> Dict[str, Tuple[bool, str]]: ...

    async def rev(self, person: str, activity_id: str = "", out_tx: str = "", link_ids: Sequence[int] = ()) -> str:
        """A revision scoped to WHAT AN OP TOUCHES: the state of the links that involve this BUY, this outflow or these ids."""
        ids = set(link_ids)
        rows = [[l.id, l.state] for l in await self.links(person) if l.id in ids or (activity_id and l.activity_id == activity_id)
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

    async def save(self, person: str, l: SecLink) -> SecLink:
        rows = self._rows.setdefault(person, {})
        same = next((x for x in rows.values() if x.activity_id == l.activity_id and x.out_tx == l.out_tx), None)
        if l.state == "confirmed":
            for x in rows.values():
                if x.live and (same is None or x.id != same.id) and (x.activity_id == l.activity_id or x.out_tx == l.out_tx):
                    raise StoreError("a purchase and an outflow are in at most one live link")
        now = _now()
        if same is None:
            self._n += 1
        new = replace(l, id=same.id if same else self._n, person=person, created_at=same.created_at if same else now, decided_at=now)
        rows[new.id] = new
        return new

    async def set_flags(self, person: str, account_id: str, is_card: Optional[bool], liquidity_role: Optional[str]) -> bool:
        if person in self.owned and account_id not in self.owned[person]:
            return False
        cur = self.flags.setdefault(person, {}).get(account_id, (False, ""))
        self.flags[person][account_id] = (cur[0] if is_card is None else bool(is_card), cur[1] if liquidity_role is None else liquidity_role)
        return True

    async def account_flags(self, person: str) -> Dict[str, Tuple[bool, str]]:
        return dict(self.flags.get(person, {}))


_COLS = ("id, person, activity_id, broker_account, out_tx, out_account, out_day, amount_cents, gross_cents, fee_before_cents, "
         "fee_after_cents, transfer_link_id, state, decided_by, created_at::text AS created_at, decided_at::text AS decided_at")
SQL_LIST = stmt(f"SELECT {_COLS} FROM finance.security_link WHERE person = %(person)s ORDER BY id")
SQL_LIST_BY = stmt(f"SELECT {_COLS} FROM finance.security_link WHERE person = %(person)s AND state = ANY(%(states)s) ORDER BY id")
SQL_UPSERT = stmt(
    "INSERT INTO finance.security_link (person, activity_id, broker_account, out_tx, out_account, out_day, amount_cents, gross_cents, "
    "fee_before_cents, fee_after_cents, transfer_link_id, state, decided_by) VALUES (%(person)s, %(activity_id)s, %(broker_account)s, "
    "%(out_tx)s, %(out_account)s, %(out_day)s, %(amount_cents)s, %(gross_cents)s, %(fee_before_cents)s, %(fee_after_cents)s, "
    "%(transfer_link_id)s, %(state)s, %(decided_by)s) ON CONFLICT (person, activity_id, out_tx) DO UPDATE SET "
    "broker_account = EXCLUDED.broker_account, out_account = EXCLUDED.out_account, out_day = EXCLUDED.out_day, "
    "amount_cents = EXCLUDED.amount_cents, gross_cents = EXCLUDED.gross_cents, fee_before_cents = EXCLUDED.fee_before_cents, "
    "fee_after_cents = EXCLUDED.fee_after_cents, transfer_link_id = EXCLUDED.transfer_link_id, state = EXCLUDED.state, "
    f"decided_by = EXCLUDED.decided_by, decided_at = now() RETURNING {_COLS}")
SQL_FLAGS = stmt("SELECT id, is_card, liquidity_role FROM finance.account WHERE person = %(person)s")
SQL_SET_FLAGS = stmt("UPDATE finance.account SET is_card = COALESCE(%(is_card)s::boolean, is_card), "
                     "liquidity_role = CASE WHEN %(set_role)s::boolean THEN %(role)s::text ELSE liquidity_role END "
                     "WHERE person = %(person)s AND id = %(id)s RETURNING id")


def _row(r: Dict[str, Any]) -> SecLink:
    return SecLink(int(r["id"]), r["person"], r["activity_id"], r["broker_account"], r["out_tx"], r["out_account"], r["out_day"],
                   int(r["amount_cents"]), int(r["gross_cents"]), int(r["fee_before_cents"]), int(r["fee_after_cents"]),
                   r["transfer_link_id"], r["state"], r["decided_by"], r["created_at"], r["decided_at"])


class PgSecurity(PgBase, SecurityStore):
    schema_files = ("schema_plan_b1.sql", "schema_books_a.sql")      # b1 adds the account flags this store edits

    async def links(self, person: str, states: Optional[Sequence[str]] = None) -> List[SecLink]:
        if states is None:
            rows = await self._run([(SQL_LIST, {"person": person})], fetch=True)
        else:
            rows = await self._run([(SQL_LIST_BY, {"person": person, "states": list(states)})], fetch=True)
        return [_row(r) for r in rows]

    async def save(self, person: str, l: SecLink) -> SecLink:
        d = {"person": person, "activity_id": l.activity_id, "broker_account": l.broker_account, "out_tx": l.out_tx,
             "out_account": l.out_account, "out_day": l.out_day, "amount_cents": l.amount_cents, "gross_cents": l.gross_cents,
             "fee_before_cents": l.fee_before_cents, "fee_after_cents": l.fee_after_cents, "transfer_link_id": l.transfer_link_id,
             "state": l.state, "decided_by": l.decided_by}
        try:
            rows = await self._run([(SQL_UPSERT, d)], fetch=True)
        except StoreError:
            raise StoreError("a purchase and an outflow are in at most one live link") from None
        return _row(rows[0])

    async def set_flags(self, person: str, account_id: str, is_card: Optional[bool], liquidity_role: Optional[str]) -> bool:
        rows = await self._run([(SQL_SET_FLAGS, {"person": person, "id": account_id, "is_card": is_card,
                                                 "set_role": liquidity_role is not None, "role": liquidity_role or None})], fetch=True)
        return bool(rows)

    async def account_flags(self, person: str) -> Dict[str, Tuple[bool, str]]:
        return {r["id"]: (bool(r["is_card"]), r["liquidity_role"] or "") for r in await self._run([(SQL_FLAGS, {"person": person})], fetch=True)}


registry.register_store("security", PgSecurity)
