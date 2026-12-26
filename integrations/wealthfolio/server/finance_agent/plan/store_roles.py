# SPDX-License-Identifier: MPL-2.0
"""Account roles and the confirmed income schedule (docs/dev/eri-finance-cashflow.md 3.9, 4): memory twin and Postgres over
`finance.account_role` (CF0) and `finance.income_schedule` (CF1). Both are OVERLAYS: nothing here touches a transaction or
`finance.account`, and the stored `liquidity_role` is never written. Every call takes the PERSON and filters on it, so another person's
role is invisible and a write on it is «unknown». Rows hold ids and rule names only: no description, merchant text or amount."""
from __future__ import annotations

import abc
import json
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from . import registry
from .cashflow_period import ROLES
from .pg import PgBase, stmt

RULE_KINDS = ("day_of_month", "last_business_day", "nth_weekday", "every_n_weeks", "shifted", "irregular")


@dataclass(frozen=True)
class RoleRow:
    account_id: str
    role: str
    origin: str = "person"               # detected | person
    confidence_bp: Optional[int] = None
    activity_id: Optional[int] = None    # a side-activity tag bound to an activity (24.5a); None: the plain tag


@dataclass(frozen=True)
class Schedule:
    stream_id: str
    account_id: str
    rule_kind: str
    anchor: Dict[str, Any] = field(default_factory=dict)
    jitter_days: int = 0
    confidence_bp: Optional[int] = None
    is_primary: bool = False
    origin: str = "person"


class RoleStore(abc.ABC):
    @abc.abstractmethod
    async def ensure_schema(self) -> None: ...

    @abc.abstractmethod
    async def roles(self, person: str) -> List[RoleRow]: ...

    @abc.abstractmethod
    async def set_role(self, person: str, row: RoleRow) -> None:
        """Adds ONE tag to the account (CF1b, 24.5: an account may carry several roles); the same (account, role) again updates it."""

    @abc.abstractmethod
    async def replace_roles(self, person: str, account_id: str, rows: List[RoleRow]) -> None:
        """The account's tags become exactly `rows` (their `account_id` must be this one), in one step; an empty list removes them all."""

    @abc.abstractmethod
    async def clear_role(self, person: str, account_id: str, role: Optional[str] = None) -> bool:
        """Removes one tag, or every tag of the account when `role` is None. True when something was removed."""

    @abc.abstractmethod
    async def schedules(self, person: str) -> List[Schedule]: ...

    @abc.abstractmethod
    async def set_schedule(self, person: str, s: Schedule) -> None:
        """Upsert by stream id; a new primary demotes the old one (at most one per person)."""

    @abc.abstractmethod
    async def clear_schedule(self, person: str, stream_id: str) -> bool: ...


class MemoryRoles(RoleStore):
    def __init__(self) -> None:
        self.r: Dict[str, Dict[Tuple[str, str], RoleRow]] = {}
        self.s: Dict[str, Dict[str, Schedule]] = {}

    async def ensure_schema(self) -> None:
        return None

    async def roles(self, person):
        return sorted(self.r.get(person, {}).values(), key=lambda x: (x.account_id, x.role))

    async def set_role(self, person, row):
        self.r.setdefault(person, {})[(row.account_id, row.role)] = row

    async def replace_roles(self, person, account_id, rows):
        mine = self.r.setdefault(person, {})
        for k in [k for k in mine if k[0] == account_id]:
            del mine[k]
        for row in rows:
            mine[(account_id, row.role)] = row

    async def clear_role(self, person, account_id, role=None):
        mine = self.r.get(person, {})
        gone = [k for k in mine if k[0] == account_id and (role is None or k[1] == role)]
        for k in gone:
            del mine[k]
        return bool(gone)

    async def schedules(self, person):
        return sorted(self.s.get(person, {}).values(), key=lambda x: x.stream_id)

    async def set_schedule(self, person, s):
        mine = self.s.setdefault(person, {})
        if s.is_primary:
            for k, v in list(mine.items()):
                if v.is_primary and k != s.stream_id:
                    mine[k] = Schedule(v.stream_id, v.account_id, v.rule_kind, v.anchor, v.jitter_days, v.confidence_bp, False, v.origin)
        mine[s.stream_id] = s

    async def clear_schedule(self, person, stream_id):
        return self.s.get(person, {}).pop(stream_id, None) is not None


SQL_ROLES = stmt("SELECT account_id, role, origin, (confidence * 10000)::int AS confidence_bp, activity_id FROM finance.account_role "
                 "WHERE person = %(person)s ORDER BY account_id, role")
SQL_SET_ROLE = stmt("INSERT INTO finance.account_role (person, account_id, role, origin, confidence, activity_id) VALUES (%(person)s, %(account_id)s, %(role)s, "
                    "%(origin)s, %(confidence)s, %(activity_id)s) ON CONFLICT (person, account_id, role) DO UPDATE SET origin = EXCLUDED.origin, "
                    "confidence = EXCLUDED.confidence, activity_id = EXCLUDED.activity_id, updated_at = now()")
SQL_CLEAR_ROLE = stmt("DELETE FROM finance.account_role WHERE person = %(person)s AND account_id = %(account_id)s AND role = %(role)s RETURNING account_id")
SQL_CLEAR_ROLES = stmt("DELETE FROM finance.account_role WHERE person = %(person)s AND account_id = %(account_id)s RETURNING account_id")
SQL_KEEP_ROLES = stmt("DELETE FROM finance.account_role WHERE person = %(person)s AND account_id = %(account_id)s AND NOT (role = ANY(%(keep)s)) RETURNING account_id")
SQL_SCHEDULES = stmt("SELECT stream_id, account_id, rule_kind, anchor, jitter_days, confidence_bp, is_primary, origin FROM finance.income_schedule "
                     "WHERE person = %(person)s ORDER BY stream_id")
SQL_DEMOTE = stmt("UPDATE finance.income_schedule SET is_primary = false WHERE person = %(person)s AND is_primary AND stream_id <> %(stream_id)s")
SQL_SET_SCHEDULE = stmt("INSERT INTO finance.income_schedule (person, stream_id, account_id, rule_kind, anchor, jitter_days, confidence_bp, "
                        "is_primary, origin) VALUES (%(person)s, %(stream_id)s, %(account_id)s, %(rule_kind)s, %(anchor)s::jsonb, %(jitter_days)s, "
                        "%(confidence_bp)s, %(is_primary)s, %(origin)s) ON CONFLICT (person, stream_id) DO UPDATE SET account_id = EXCLUDED.account_id, "
                        "rule_kind = EXCLUDED.rule_kind, anchor = EXCLUDED.anchor, jitter_days = EXCLUDED.jitter_days, "
                        "confidence_bp = EXCLUDED.confidence_bp, is_primary = EXCLUDED.is_primary, origin = EXCLUDED.origin")
SQL_CLEAR_SCHEDULE = stmt("DELETE FROM finance.income_schedule WHERE person = %(person)s AND stream_id = %(stream_id)s RETURNING stream_id")


class PgRoles(PgBase, RoleStore):
    schema_files = ("schema_plan_b1.sql", "schema_plan_cf0.sql", "schema_plan_cf1.sql", "schema_plan_cf1b.sql")

    async def roles(self, person):
        rows = await self._run([(SQL_ROLES, {"person": person})], fetch=True)
        return [RoleRow(r["account_id"], r["role"], r["origin"], r["confidence_bp"], r.get("activity_id")) for r in rows]

    @staticmethod
    def _set(person: str, row: RoleRow):
        return (SQL_SET_ROLE, {"person": person, "account_id": row.account_id, "role": row.role, "origin": row.origin, "activity_id": row.activity_id,
                               "confidence": None if row.confidence_bp is None else row.confidence_bp / 10000})

    async def set_role(self, person, row):
        await self._run([self._set(person, row)])

    async def replace_roles(self, person, account_id, rows):
        steps = [(SQL_KEEP_ROLES, {"person": person, "account_id": account_id, "keep": [r.role for r in rows]})]
        await self._run(steps + [self._set(person, r) for r in rows])

    async def clear_role(self, person, account_id, role=None):
        if role is None:
            return bool(await self._run([(SQL_CLEAR_ROLES, {"person": person, "account_id": account_id})], fetch=True))
        return bool(await self._run([(SQL_CLEAR_ROLE, {"person": person, "account_id": account_id, "role": role})], fetch=True))

    async def schedules(self, person):
        rows = await self._run([(SQL_SCHEDULES, {"person": person})], fetch=True)
        return [Schedule(r["stream_id"], r["account_id"], r["rule_kind"], r["anchor"] if isinstance(r["anchor"], dict) else json.loads(r["anchor"] or "{}"),
                         int(r["jitter_days"]), r["confidence_bp"], bool(r["is_primary"]), r["origin"]) for r in rows]

    async def set_schedule(self, person, s):
        steps = [(SQL_DEMOTE, {"person": person, "stream_id": s.stream_id})] if s.is_primary else []
        steps.append((SQL_SET_SCHEDULE, {"person": person, "stream_id": s.stream_id, "account_id": s.account_id, "rule_kind": s.rule_kind,
                                         "anchor": json.dumps(s.anchor, sort_keys=True), "jitter_days": s.jitter_days, "confidence_bp": s.confidence_bp,
                                         "is_primary": s.is_primary, "origin": s.origin}))
        await self._run(steps)

    async def clear_schedule(self, person, stream_id):
        return bool(await self._run([(SQL_CLEAR_SCHEDULE, {"person": person, "stream_id": stream_id})], fetch=True))


registry.register_store("roles", PgRoles)
