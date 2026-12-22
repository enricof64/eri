# SPDX-License-Identifier: MPL-2.0
"""Envelope store (SPEC 943.4, B2): memory twin and Postgres over `finance.envelope` / `finance.envelope_period`. Every call takes the
PERSON and filters on it: somebody else's limit is invisible (and a write on it is «unknown»)."""
from __future__ import annotations

import abc
import copy
from dataclasses import replace
from decimal import Decimal
from typing import Dict, List, Optional

from ..native.store import StoreError
from . import registry
from .envelopes import EnvDef
from .pg import PgBase, stmt


class EnvelopeStore(abc.ABC):
    @abc.abstractmethod
    async def ensure_schema(self) -> None: ...

    @abc.abstractmethod
    async def list(self, person: str, include_archived: bool = False) -> List[EnvDef]: ...

    @abc.abstractmethod
    async def save(self, person: str, e: EnvDef) -> EnvDef:
        """Insert (id '' or unknown-new) or update. Returns the stored row (with its id). Another person's id raises StoreError."""

    @abc.abstractmethod
    async def overrides(self, person: str) -> Dict[str, Dict[str, int]]:
        """{envelope id: {month: target cents}} set by the person."""

    @abc.abstractmethod
    async def set_override(self, person: str, env_id: str, month: str, cents: Optional[int]) -> None:
        """A month-specific target (None removes it)."""

    @abc.abstractmethod
    async def put_cache(self, person: str, env_id: str, month: str, carried_in: int, spent: int) -> None:
        """The recomputable cache of a closed month; never authoritative."""


class MemoryEnvelopeStore(EnvelopeStore):
    def __init__(self) -> None:
        self.rows: Dict[str, Dict[str, EnvDef]] = {}
        self.ov: Dict[str, Dict[str, Dict[str, int]]] = {}
        self.cache: Dict[tuple, tuple] = {}
        self._n = 0

    async def ensure_schema(self) -> None:
        return None

    async def list(self, person, include_archived=False):
        return sorted((e for e in self.rows.get(person, {}).values() if include_archived or not e.archived), key=lambda e: (e.position, e.name))

    async def save(self, person, e):
        mine = self.rows.setdefault(person, {})
        if not e.id:
            self._n += 1
            e = replace(e, id=str(self._n))
        elif e.id not in mine:
            raise StoreError("unknown limit")
        mine[e.id] = e
        return e

    async def overrides(self, person):
        return copy.deepcopy(self.ov.get(person, {}))

    async def set_override(self, person, env_id, month, cents):
        if env_id not in self.rows.get(person, {}):
            raise StoreError("unknown limit")
        d = self.ov.setdefault(person, {}).setdefault(env_id, {})
        if cents is None:
            d.pop(month, None)
        else:
            d[month] = int(cents)

    async def put_cache(self, person, env_id, month, carried_in, spent):
        if env_id in self.rows.get(person, {}):
            self.cache[(person, env_id, month)] = (carried_in, spent)


def _eur(cents: Optional[int]) -> Optional[Decimal]:
    return None if cents is None else Decimal(cents) / 100


def _c(v) -> Optional[int]:
    return None if v is None else int((Decimal(str(v)) * 100).to_integral_value())


SQL_LIST = stmt("SELECT id::text AS id, name, category_ids, target_amount, kind, rollover, cap_amount, protect, position, archived "
                "FROM finance.envelope WHERE person = %(p)s AND (archived = false OR %(arch)s) ORDER BY position, name")
SQL_INSERT = stmt("INSERT INTO finance.envelope (scope, person, name, category_ids, period, target_amount, kind, rollover, cap_amount, protect, "
                  "position, archived) VALUES (%(scope)s, %(p)s, %(name)s, %(cats)s, 'month', %(target)s, %(kind)s, %(roll)s, %(cap)s, "
                  "%(protect)s, %(pos)s, %(archived)s) RETURNING id::text AS id")
SQL_UPDATE = stmt("UPDATE finance.envelope SET name = %(name)s, category_ids = %(cats)s, target_amount = %(target)s, kind = %(kind)s, "
                  "rollover = %(roll)s, cap_amount = %(cap)s, protect = %(protect)s, position = %(pos)s, archived = %(archived)s "
                  "WHERE id = %(id)s::bigint AND person = %(p)s RETURNING id::text AS id")
SQL_OV = stmt("SELECT envelope_id::text AS id, month, target FROM finance.envelope_period ep JOIN finance.envelope e ON e.id = ep.envelope_id "
              "WHERE e.person = %(p)s AND ep.override")
SQL_OV_PUT = stmt("INSERT INTO finance.envelope_period (envelope_id, month, target, override) SELECT e.id, %(m)s, %(t)s, true FROM finance.envelope e "
                  "WHERE e.id = %(id)s::bigint AND e.person = %(p)s ON CONFLICT (envelope_id, month) DO UPDATE SET target = EXCLUDED.target, "
                  "override = true RETURNING envelope_id::text AS id")
SQL_OV_DEL = stmt("DELETE FROM finance.envelope_period ep USING finance.envelope e WHERE ep.envelope_id = e.id AND e.id = %(id)s::bigint "
                  "AND e.person = %(p)s AND ep.month = %(m)s AND ep.override")
SQL_CACHE = stmt("INSERT INTO finance.envelope_period (envelope_id, month, carried_in, spent) SELECT e.id, %(m)s, %(ci)s, %(sp)s FROM finance.envelope e "
                 "WHERE e.id = %(id)s::bigint AND e.person = %(p)s ON CONFLICT (envelope_id, month) DO UPDATE SET carried_in = EXCLUDED.carried_in, "
                 "spent = EXCLUDED.spent")


class PgEnvelopeStore(PgBase, EnvelopeStore):
    schema_files = ("schema_plan_b1.sql", "schema_plan_b2.sql")

    async def list(self, person, include_archived=False):
        rows = await self._run([(SQL_LIST, {"p": person, "arch": include_archived})], fetch=True)
        return [EnvDef(r["id"], r["name"], tuple(r["category_ids"] or ()), _c(r["target_amount"]) or 0, r["kind"], r["rollover"],
                       _c(r["cap_amount"]), bool(r["protect"]), int(r["position"]), bool(r["archived"])) for r in rows]

    async def save(self, person, e):
        d = {"p": person, "scope": f"person:{person}", "name": e.name, "cats": list(e.category_ids), "target": _eur(e.target_cents),
             "kind": e.kind, "roll": e.rollover, "cap": _eur(e.cap_cents), "protect": e.protect, "pos": e.position, "archived": e.archived}
        if e.id:
            rows = await self._run([(SQL_UPDATE, {**d, "id": e.id})], fetch=True)
            if not rows:
                raise StoreError("unknown limit")
            return e
        rows = await self._run([(SQL_INSERT, d)], fetch=True)
        return EnvDef(rows[0]["id"], e.name, e.category_ids, e.target_cents, e.kind, e.rollover, e.cap_cents, e.protect, e.position, e.archived)

    async def overrides(self, person):
        out: Dict[str, Dict[str, int]] = {}
        for r in await self._run([(SQL_OV, {"p": person})], fetch=True):
            out.setdefault(r["id"], {})[r["month"]] = _c(r["target"]) or 0
        return out

    async def set_override(self, person, env_id, month, cents):
        if cents is None:
            await self._run([(SQL_OV_DEL, {"p": person, "id": env_id, "m": month})])
        elif not await self._run([(SQL_OV_PUT, {"p": person, "id": env_id, "m": month, "t": _eur(cents)})], fetch=True):
            raise StoreError("unknown limit")

    async def put_cache(self, person, env_id, month, carried_in, spent):
        await self._run([(SQL_CACHE, {"p": person, "id": env_id, "m": month, "ci": _eur(carried_in), "sp": _eur(spent)})])


registry.register_store("env", PgEnvelopeStore)
