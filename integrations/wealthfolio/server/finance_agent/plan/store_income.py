# SPDX-License-Identifier: MPL-2.0
"""The income model's records (docs/dev/eri-finance-cashflow.md 25.1, 25.2; CF16): memory twin and Postgres over `finance.income_source`, `income_version`, `income_component`
and `income_share`. Every call takes the PERSON: a person reads the sources they own and the ones shared with them, writes only the ones they own (a write on another person's
source is «unknown», like a source that does not exist). Rows hold ids, kinds, basis points and cents only: no employer name beyond the person's own label, no document text.
Nothing here moves money or touches a transaction. A version is never edited: a change is a new version."""
from __future__ import annotations

import abc
from datetime import date
from typing import Dict, List, Mapping, Optional

from . import registry
from .cashflow_income import Component, Source, Version, check_shares
from .pg import PgBase, stmt


class IncomeStore(abc.ABC):
    @abc.abstractmethod
    async def ensure_schema(self) -> None: ...

    @abc.abstractmethod
    async def sources(self, person: str) -> List[Source]:
        """Owned or shared with `person`, ascending by id."""

    @abc.abstractmethod
    async def create(self, person: str, label: str, kind: str = "employer", account_id: str = "", tax_kind: str = "") -> int: ...

    @abc.abstractmethod
    async def add_version(self, person: str, source_id: int, v: Version) -> bool:
        """False when the source is not the person's, or a version with this start date exists (history is never edited)."""

    @abc.abstractmethod
    async def set_shares(self, person: str, source_id: int, shares: Mapping[str, int]) -> bool:
        """Replaces the shares of an OWN source; False when it is not the person's or the shares are not valid (`check_shares`)."""

    @abc.abstractmethod
    async def close(self, person: str, source_id: int) -> bool: ...


class MemoryIncome(IncomeStore):
    def __init__(self) -> None:
        self.n = 0
        self.s: Dict[int, Source] = {}

    async def ensure_schema(self) -> None:
        return None

    async def sources(self, person):
        return [s for _, s in sorted(self.s.items()) if s.owner == person or person in dict(s.shares)]

    async def create(self, person, label, kind="employer", account_id="", tax_kind=""):
        self.n += 1
        self.s[self.n] = Source(self.n, person, label, kind, account_id, tax_kind)
        return self.n

    async def add_version(self, person, source_id, v):
        s = self.s.get(source_id)
        if s is None or s.owner != person or any(x.valid_from == v.valid_from for x in s.versions):
            return False
        vs = tuple(sorted(s.versions + (v,), key=lambda x: x.valid_from))
        self.s[source_id] = Source(s.id, s.owner, s.label, s.kind, s.account_id, s.tax_kind, s.state, vs, s.shares)
        return True

    async def set_shares(self, person, source_id, shares):
        s = self.s.get(source_id)
        if s is None or s.owner != person or check_shares(person, shares):
            return False
        self.s[source_id] = Source(s.id, s.owner, s.label, s.kind, s.account_id, s.tax_kind, s.state, s.versions, tuple(sorted(shares.items())))
        return True

    async def close(self, person, source_id):
        s = self.s.get(source_id)
        if s is None or s.owner != person:
            return False
        self.s[source_id] = Source(s.id, s.owner, s.label, s.kind, s.account_id, s.tax_kind, "closed", s.versions, s.shares)
        return True


SQL_SOURCES = stmt("SELECT s.id, s.person, s.label, s.kind, s.account_id, s.tax_kind, s.state FROM finance.income_source s WHERE s.person = %(person)s "
                   "OR EXISTS (SELECT 1 FROM finance.income_share h WHERE h.source_id = s.id AND h.person = %(person)s) ORDER BY s.id")
SQL_VERSIONS = stmt("SELECT v.id, v.source_id, v.valid_from, v.currency, v.pay_frequency, v.anchor_date, v.gross_cents, v.net_cents, v.deductions_cents, v.withheld_cents "
                    "FROM finance.income_version v JOIN finance.income_source s ON s.id = v.source_id WHERE s.person = %(person)s OR EXISTS "
                    "(SELECT 1 FROM finance.income_share h WHERE h.source_id = s.id AND h.person = %(person)s) ORDER BY v.source_id, v.valid_from")
SQL_COMPONENTS = stmt("SELECT c.version_id, c.kind, c.nature, c.month, c.cents, c.low_cents, c.high_cents, c.p_bp FROM finance.income_component c "
                      "JOIN finance.income_version v ON v.id = c.version_id JOIN finance.income_source s ON s.id = v.source_id WHERE s.person = %(person)s OR EXISTS "
                      "(SELECT 1 FROM finance.income_share h WHERE h.source_id = s.id AND h.person = %(person)s) ORDER BY c.version_id, c.id")
SQL_SHARES = stmt("SELECT h.source_id, h.person, h.share_bp FROM finance.income_share h JOIN finance.income_source s ON s.id = h.source_id WHERE s.person = %(person)s OR EXISTS "
                  "(SELECT 1 FROM finance.income_share m WHERE m.source_id = s.id AND m.person = %(person)s) ORDER BY h.source_id, h.person")
SQL_NEW = stmt("INSERT INTO finance.income_source (person, label, kind, account_id, tax_kind) VALUES (%(person)s, %(label)s, %(kind)s, %(account)s, %(tax_kind)s) RETURNING id")
SQL_VERSION_PUT = stmt("INSERT INTO finance.income_version (source_id, valid_from, currency, pay_frequency, anchor_date, gross_cents, net_cents, deductions_cents, withheld_cents) "
                       "SELECT s.id, %(valid_from)s, %(currency)s, %(freq)s, %(anchor)s, %(gross)s, %(net)s, %(ded)s, %(withheld)s FROM finance.income_source s "
                       "WHERE s.person = %(person)s AND s.id = %(id)s ON CONFLICT (source_id, valid_from) DO NOTHING RETURNING id")
SQL_COMPONENT_PUT = stmt("INSERT INTO finance.income_component (version_id, kind, nature, month, cents, low_cents, high_cents, p_bp) SELECT v.id, %(kind)s, %(nature)s, %(month)s, "
                         "%(cents)s, %(low)s, %(high)s, %(p)s FROM finance.income_version v JOIN finance.income_source s ON s.id = v.source_id "
                         "WHERE s.person = %(person)s AND s.id = %(id)s AND v.valid_from = %(valid_from)s")
SQL_SHARES_DEL = stmt("DELETE FROM finance.income_share h USING finance.income_source s WHERE s.id = h.source_id AND s.person = %(person)s AND s.id = %(id)s")
SQL_SHARE_PUT = stmt("INSERT INTO finance.income_share (source_id, person, share_bp) SELECT s.id, %(who)s, %(bp)s FROM finance.income_source s WHERE s.person = %(person)s AND s.id = %(id)s")
SQL_CLOSE = stmt("UPDATE finance.income_source SET state = 'closed' WHERE person = %(person)s AND id = %(id)s RETURNING id")


class PgIncome(PgBase, IncomeStore):
    schema_files = ("schema_plan_cf16.sql",)

    async def sources(self, person):
        q = {"person": person}
        comps: Dict[int, List[Component]] = {}
        for c in await self._run([(SQL_COMPONENTS, q)], fetch=True):
            comps.setdefault(int(c["version_id"]), []).append(Component(c["kind"], c["nature"], int(c["cents"]), int(c["low_cents"]), int(c["high_cents"]), int(c["month"]), int(c["p_bp"])))
        vers: Dict[int, List[Version]] = {}
        for v in await self._run([(SQL_VERSIONS, q)], fetch=True):
            vers.setdefault(int(v["source_id"]), []).append(Version(v["valid_from"], v["currency"], v["pay_frequency"], v["anchor_date"], int(v["gross_cents"]), int(v["net_cents"]),
                                                                    int(v["deductions_cents"]), int(v["withheld_cents"]), tuple(comps.get(int(v["id"]), ())), int(v["id"])))
        shares: Dict[int, List] = {}
        for h in await self._run([(SQL_SHARES, q)], fetch=True):
            shares.setdefault(int(h["source_id"]), []).append((h["person"], int(h["share_bp"])))
        return [Source(int(r["id"]), r["person"], r["label"], r["kind"], r["account_id"], r["tax_kind"], r["state"], tuple(vers.get(int(r["id"]), ())), tuple(shares.get(int(r["id"]), ())))
                for r in await self._run([(SQL_SOURCES, q)], fetch=True)]

    async def create(self, person, label, kind="employer", account_id="", tax_kind=""):
        return int((await self._run([(SQL_NEW, {"person": person, "label": label, "kind": kind, "account": account_id, "tax_kind": tax_kind})], fetch=True))[0]["id"])

    async def add_version(self, person, source_id, v):
        mine = next((s for s in await self.sources(person) if s.id == source_id and s.owner == person), None)
        if mine is None or any(x.valid_from == v.valid_from for x in mine.versions):
            return False
        q = {"person": person, "id": source_id, "valid_from": v.valid_from}
        steps = [(SQL_VERSION_PUT, {**q, "currency": v.currency, "freq": v.pay_frequency, "anchor": v.anchor_date, "gross": v.gross_cents, "net": v.net_cents,
                                     "ded": v.deductions_cents, "withheld": v.withheld_cents})]
        steps += [(SQL_COMPONENT_PUT, {**q, "kind": c.kind, "nature": c.nature, "month": c.month, "cents": c.cents, "low": c.low_cents, "high": c.high_cents, "p": c.p_bp}) for c in v.components]
        await self._run(steps)                                   # one transaction: the version and its components, or neither
        return True

    async def set_shares(self, person, source_id, shares):
        if check_shares(person, shares) or not any(s.id == source_id and s.owner == person for s in await self.sources(person)):
            return False
        steps = [(SQL_SHARES_DEL, {"person": person, "id": source_id})] + [(SQL_SHARE_PUT, {"person": person, "id": source_id, "who": w, "bp": b}) for w, b in sorted(shares.items())]
        await self._run(steps)
        return True

    async def close(self, person, source_id):
        return bool(await self._run([(SQL_CLOSE, {"person": person, "id": source_id})], fetch=True))


registry.register_store("income", PgIncome)
