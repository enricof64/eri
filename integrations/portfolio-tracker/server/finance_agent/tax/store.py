# SPDX-License-Identifier: MPL-2.0
"""The person's tax data: a memory twin (tests) and Postgres over `finance.tax_*` (schema_plan_tax.sql). Every call takes the PERSON and filters on it: a second
person never reads, confirms or changes another's rows. Rows hold generic fields, cents, dates and opaque references, never a name or a document's text."""
from __future__ import annotations

import abc
import hashlib
import json
from datetime import date
from typing import Any, Dict, List, Optional

from ..plan import registry
from ..plan.pg import PgBase, stmt
from .model import FLAT_KEY, Income, Item, Override, Payment, Profile


def _d(v: Any) -> Optional[date]:
    return date.fromisoformat(v) if v else None


class TaxStore(abc.ABC):
    @abc.abstractmethod
    async def ensure_schema(self) -> None: ...
    @abc.abstractmethod
    async def profile(self, person: str) -> Optional[Profile]: ...
    @abc.abstractmethod
    async def set_profile(self, p: Profile) -> None: ...
    @abc.abstractmethod
    async def incomes(self, person: str, year: int) -> List[Income]: ...
    @abc.abstractmethod
    async def put_income(self, person: str, i: Income) -> None: ...
    @abc.abstractmethod
    async def drop_income(self, person: str, id_: str) -> int: ...
    @abc.abstractmethod
    async def payments(self, person: str, year: int) -> List[Payment]: ...
    @abc.abstractmethod
    async def put_payment(self, person: str, p: Payment) -> None: ...
    @abc.abstractmethod
    async def drop_payment(self, person: str, id_: str) -> int: ...
    @abc.abstractmethod
    async def items(self, person: str, year: Optional[int] = None) -> List[Item]: ...
    @abc.abstractmethod
    async def put_item(self, person: str, i: Item) -> None: ...
    @abc.abstractmethod
    async def drop_item(self, person: str, id_: str) -> int: ...
    @abc.abstractmethod
    async def overrides(self, person: str, country: str, year: int) -> List[Override]: ...
    @abc.abstractmethod
    async def put_override(self, person: str, o: Override) -> None: ...
    @abc.abstractmethod
    async def drop_overrides(self, person: str, country: str, year: int, rule_id: Optional[str] = None, field: Optional[str] = None) -> int: ...

    async def item(self, person: str, id_: str) -> Optional[Item]:
        return next((i for i in await self.items(person) if i.id == id_), None)

    async def rev(self, person: str, kind: str, key: str) -> str:
        """A short digest of the one thing an op touches: what `prepare` hands to `execute` to notice a change in between."""
        if kind == "item":
            it = await self.item(person, key)
            parts: Any = None if it is None else [it.state, it.base_cents, it.kind, it.evidence_ref, it.confirmed_by]
        elif kind == "profile":
            p = await self.profile(person)
            parts = None if p is None else [p.country, p.filing_mode, p.situation, p.members, p.region, p.municipality, p.zone, p.partner]
        else:
            parts = key
        return hashlib.sha1(json.dumps(parts, default=str).encode()).hexdigest()[:16]


class MemoryTax(TaxStore):
    def __init__(self) -> None:
        self.prof: Dict[str, Profile] = {}
        self.inc: Dict[str, Dict[str, Income]] = {}
        self.pay: Dict[str, Dict[str, Payment]] = {}
        self.it: Dict[str, Dict[str, Item]] = {}
        self.ov: Dict[str, Dict[tuple, Override]] = {}

    async def ensure_schema(self) -> None:
        return None

    async def profile(self, person):
        return self.prof.get(person)

    async def set_profile(self, p):
        self.prof[p.person] = p

    async def incomes(self, person, year):
        return sorted((i for i in self.inc.get(person, {}).values() if i.tax_year == year), key=lambda i: i.id)

    async def put_income(self, person, i):
        self.inc.setdefault(person, {})[i.id] = i

    async def drop_income(self, person, id_):
        return 1 if self.inc.get(person, {}).pop(id_, None) else 0

    async def payments(self, person, year):
        return sorted((p for p in self.pay.get(person, {}).values() if p.tax_year == year), key=lambda p: (p.paid_on, p.id))

    async def put_payment(self, person, p):
        self.pay.setdefault(person, {})[p.id] = p

    async def drop_payment(self, person, id_):
        return 1 if self.pay.get(person, {}).pop(id_, None) else 0

    async def items(self, person, year=None):
        return sorted((i for i in self.it.get(person, {}).values() if year is None or i.tax_year == year), key=lambda i: (i.tax_year, i.paid_on, i.id))

    async def put_item(self, person, i):
        self.it.setdefault(person, {})[i.id] = i

    async def drop_item(self, person, id_):
        return 1 if self.it.get(person, {}).pop(id_, None) else 0

    async def overrides(self, person, country, year):
        return sorted((o for o in self.ov.get(person, {}).values() if (o.country, o.tax_year) == (country, year)), key=lambda o: (o.rule_id, o.field))

    async def put_override(self, person, o):
        self.ov.setdefault(person, {})[(o.country, o.tax_year, o.rule_id, o.field)] = o

    async def drop_overrides(self, person, country, year, rule_id=None, field=None):
        mine = self.ov.get(person, {})
        gone = [k for k in mine if k[:2] == (country, year) and (rule_id is None or k[2] == rule_id) and (field is None or k[3] == field)]
        for k in gone:
            del mine[k]
        return len(gone)


SQL_PROFILE = stmt("SELECT person, country, filing_mode, situation, members, region, municipality, zone, partner FROM finance.tax_profile WHERE person = %(person)s")
SQL_PROFILE_PUT = stmt("INSERT INTO finance.tax_profile (person, country, filing_mode, situation, members, region, municipality, zone, partner) "
                       "VALUES (%(person)s, %(country)s, %(filing_mode)s, %(situation)s, %(members)s, %(region)s, %(municipality)s, %(zone)s, %(partner)s) "
                       "ON CONFLICT (person) DO UPDATE SET country = EXCLUDED.country, filing_mode = EXCLUDED.filing_mode, situation = EXCLUDED.situation, "
                       "members = EXCLUDED.members, region = EXCLUDED.region, municipality = EXCLUDED.municipality, zone = EXCLUDED.zone, partner = EXCLUDED.partner, updated_at = now()")
SQL_INCOMES = stmt("SELECT id, tax_year, kind, gross_cents, gross_low_cents, gross_high_cents, costs_cents, withheld_cents, regime FROM finance.tax_income "
                   "WHERE person = %(person)s AND tax_year = %(year)s ORDER BY id")
SQL_INCOME_PUT = stmt("INSERT INTO finance.tax_income (person, id, tax_year, kind, gross_cents, gross_low_cents, gross_high_cents, costs_cents, withheld_cents, regime) "
                      "VALUES (%(person)s, %(id)s, %(tax_year)s, %(kind)s, %(gross_cents)s, %(gross_low_cents)s, %(gross_high_cents)s, %(costs_cents)s, %(withheld_cents)s, %(regime)s) "
                      "ON CONFLICT (person, id) DO UPDATE SET tax_year = EXCLUDED.tax_year, kind = EXCLUDED.kind, gross_cents = EXCLUDED.gross_cents, "
                      "gross_low_cents = EXCLUDED.gross_low_cents, gross_high_cents = EXCLUDED.gross_high_cents, costs_cents = EXCLUDED.costs_cents, "
                      "withheld_cents = EXCLUDED.withheld_cents, regime = EXCLUDED.regime, updated_at = now()")
SQL_INCOME_DROP = stmt("DELETE FROM finance.tax_income WHERE person = %(person)s AND id = %(id)s RETURNING id")
SQL_PAYMENTS = stmt("SELECT id, tax_year, paid_on::text AS paid_on, kind, cents FROM finance.tax_payment WHERE person = %(person)s AND tax_year = %(year)s ORDER BY paid_on, id")
SQL_PAYMENT_PUT = stmt("INSERT INTO finance.tax_payment (person, id, tax_year, paid_on, kind, cents) VALUES (%(person)s, %(id)s, %(tax_year)s, %(paid_on)s::date, %(kind)s, %(cents)s) "
                       "ON CONFLICT (person, id) DO UPDATE SET tax_year = EXCLUDED.tax_year, paid_on = EXCLUDED.paid_on, kind = EXCLUDED.kind, cents = EXCLUDED.cents")
SQL_PAYMENT_DROP = stmt("DELETE FROM finance.tax_payment WHERE person = %(person)s AND id = %(id)s RETURNING id")
_ITEM_COLS = ("id, tax_year, kind, base_cents, paid_on::text AS paid_on, state, proposed_by, rule_ref, pack_version, pack_as_of, evidence_ref, source_ref, "
              "confirmed_by, confirmed_on::text AS confirmed_on")
SQL_ITEMS = stmt(f"SELECT {_ITEM_COLS} FROM finance.tax_declared_item WHERE person = %(person)s ORDER BY tax_year, paid_on, id")
SQL_ITEMS_YEAR = stmt(f"SELECT {_ITEM_COLS} FROM finance.tax_declared_item WHERE person = %(person)s AND tax_year = %(year)s ORDER BY tax_year, paid_on, id")
SQL_ITEM_PUT = stmt("INSERT INTO finance.tax_declared_item (person, id, tax_year, kind, base_cents, paid_on, state, proposed_by, rule_ref, pack_version, pack_as_of, "
                    "evidence_ref, source_ref, confirmed_by, confirmed_on) VALUES (%(person)s, %(id)s, %(tax_year)s, %(kind)s, %(base_cents)s, %(paid_on)s::date, %(state)s, "
                    "%(proposed_by)s, %(rule_ref)s, %(pack_version)s, %(pack_as_of)s, %(evidence_ref)s, %(source_ref)s, %(confirmed_by)s, %(confirmed_on)s::date) "
                    "ON CONFLICT (person, id) DO UPDATE SET state = EXCLUDED.state, evidence_ref = EXCLUDED.evidence_ref, confirmed_by = EXCLUDED.confirmed_by, "
                    "confirmed_on = EXCLUDED.confirmed_on, updated_at = now()")
SQL_ITEM_DROP = stmt("DELETE FROM finance.tax_declared_item WHERE person = %(person)s AND id = %(id)s RETURNING id")
SQL_OVERRIDES = stmt("SELECT country, tax_year, rule_id, field, value, text_value FROM finance.tax_override WHERE person = %(person)s AND country = %(country)s "
                     "AND tax_year = %(year)s ORDER BY rule_id, field")
SQL_OVERRIDE_PUT = stmt("INSERT INTO finance.tax_override (person, country, tax_year, rule_id, field, value, text_value) "
                        "VALUES (%(person)s, %(country)s, %(year)s, %(rule)s, %(field)s, %(value)s, %(text)s) "
                        "ON CONFLICT (person, country, tax_year, rule_id, field) DO UPDATE SET value = EXCLUDED.value, text_value = EXCLUDED.text_value, updated_at = now()")
SQL_OVERRIDE_DROP = stmt("DELETE FROM finance.tax_override WHERE person = %(person)s AND country = %(country)s AND tax_year = %(year)s "
                         "AND (%(rule)s::text IS NULL OR rule_id = %(rule)s) AND (%(field)s::text IS NULL OR field = %(field)s) RETURNING rule_id")


class PgTax(PgBase, TaxStore):
    schema_files = ("schema_plan_tax.sql",)

    async def profile(self, person):
        rows = await self._run([(SQL_PROFILE, {"person": person})], fetch=True)
        return Profile(**rows[0]) if rows else None

    async def set_profile(self, p):
        await self._run([(SQL_PROFILE_PUT, {"person": p.person, "country": p.country, "filing_mode": p.filing_mode, "situation": p.situation, "members": p.members,
                                           "region": p.region, "municipality": p.municipality, "zone": p.zone, "partner": p.partner})])

    async def incomes(self, person, year):
        return [Income(**r) for r in await self._run([(SQL_INCOMES, {"person": person, "year": year})], fetch=True)]

    async def put_income(self, person, i):
        await self._run([(SQL_INCOME_PUT, {"person": person, **i.__dict__})])

    async def drop_income(self, person, id_):
        return len(await self._run([(SQL_INCOME_DROP, {"person": person, "id": id_})], fetch=True))

    async def payments(self, person, year):
        return [Payment(r["id"], r["tax_year"], date.fromisoformat(r["paid_on"]), r["kind"], r["cents"])
                for r in await self._run([(SQL_PAYMENTS, {"person": person, "year": year})], fetch=True)]

    async def put_payment(self, person, p):
        await self._run([(SQL_PAYMENT_PUT, {"person": person, "id": p.id, "tax_year": p.tax_year, "paid_on": p.paid_on.isoformat(), "kind": p.kind, "cents": p.cents})])

    async def drop_payment(self, person, id_):
        return len(await self._run([(SQL_PAYMENT_DROP, {"person": person, "id": id_})], fetch=True))

    async def items(self, person, year=None):
        rows = await self._run([(SQL_ITEMS, {"person": person}) if year is None else (SQL_ITEMS_YEAR, {"person": person, "year": year})], fetch=True)
        return [Item(r["id"], r["tax_year"], r["kind"], r["base_cents"], date.fromisoformat(r["paid_on"]), r["state"], r["proposed_by"], r["rule_ref"], r["pack_version"],
                     r["pack_as_of"], r["evidence_ref"], r["source_ref"], r["confirmed_by"], _d(r["confirmed_on"])) for r in rows]

    async def put_item(self, person, i):
        await self._run([(SQL_ITEM_PUT, {"person": person, "id": i.id, "tax_year": i.tax_year, "kind": i.kind, "base_cents": i.base_cents, "paid_on": i.paid_on.isoformat(),
                                        "state": i.state, "proposed_by": i.proposed_by, "rule_ref": i.rule_ref, "pack_version": i.pack_version, "pack_as_of": i.pack_as_of,
                                        "evidence_ref": i.evidence_ref, "source_ref": i.source_ref, "confirmed_by": i.confirmed_by,
                                        "confirmed_on": i.confirmed_on.isoformat() if i.confirmed_on else None})])

    async def drop_item(self, person, id_):
        return len(await self._run([(SQL_ITEM_DROP, {"person": person, "id": id_})], fetch=True))

    async def overrides(self, person, country, year):
        rows = await self._run([(SQL_OVERRIDES, {"person": person, "country": country, "year": year})], fetch=True)
        return [Override(r["country"], r["tax_year"], r["rule_id"], r["field"], r["value"], r["text_value"]) for r in rows]

    async def put_override(self, person, o):
        await self._run([(SQL_OVERRIDE_PUT, {"person": person, "country": o.country, "year": o.tax_year, "rule": o.rule_id, "field": o.field, "value": o.value, "text": o.text})])

    async def drop_overrides(self, person, country, year, rule_id=None, field=None):
        return len(await self._run([(SQL_OVERRIDE_DROP, {"person": person, "country": country, "year": year, "rule": rule_id, "field": field})], fetch=True))


registry.register_store("tax", PgTax)
