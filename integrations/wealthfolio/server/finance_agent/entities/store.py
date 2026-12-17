# SPDX-License-Identifier: MPL-2.0
"""The entities store (SPEC 926.2), two implementations of one interface (memory for the tests, Postgres for the service).

EVERY method takes the CALLER. An entity (its register, members, holdings, equity) is readable only by its ACCEPTED members: a non-member and
a missing entity are the same `finance.entity_not_found` (never a 403). A pending invitation shows its holder the name and the role and
nothing else. A stake (and its loans) is read through the 922 owner rows: only the owners of the asset. Errors are stable codes with no
name, label, percentage or amount in them."""
from __future__ import annotations

import abc
import hashlib
import json
from dataclasses import replace
from datetime import date, datetime, timezone
from typing import Any, Dict, List, Optional, Sequence, Tuple

from ..assets.store import MemoryAssets
from ..native.store import StoreError
from ..plan.pg import PgBase, stmt
from . import calc
from .model import EntityRec, FlowRec, Holding, LoanRec, Member, Shareholder, StakeRec

SCHEMA_FILES = ("schema_assets.sql", "schema_entities.sql")
NOT_FOUND = "finance.entity_not_found"
REGISTER_INVALID = "finance.entity_register_invalid"
FORBIDDEN = "finance.entity_forbidden"
STAKE_INVALID = "finance.stake_invalid"


class EntityStore(abc.ABC):
    @abc.abstractmethod
    async def ensure_schema(self) -> None: ...
    @abc.abstractmethod
    async def entities(self, person: str) -> List[Tuple[EntityRec, Member]]:
        """Every entity the caller has a member row in (an invitation not yet accepted included: `member.accepted` says so)."""
    @abc.abstractmethod
    async def create_entity(self, person: str, rec: EntityRec) -> EntityRec:
        """Inserts the entity and the caller as its accepted owner. Idempotent on the id."""
    @abc.abstractmethod
    async def update_entity(self, person: str, rec: EntityRec) -> bool:
        """Owner only: name, status, equity and its date."""
    @abc.abstractmethod
    async def delete_entity(self, person: str, entity_id: str) -> bool:
        """Owner only. The register, members and holdings go with it; a stake keeps its own data and loses the link."""
    @abc.abstractmethod
    async def members(self, person: str, entity_id: str) -> List[Member]:
        """Accepted members only see the member list."""
    @abc.abstractmethod
    async def invite(self, person: str, entity_id: str, invitee: str) -> bool: ...
    @abc.abstractmethod
    async def accept(self, person: str, entity_id: str) -> bool: ...
    @abc.abstractmethod
    async def remove_member(self, person: str, entity_id: str, who: str) -> bool:
        """The owner removes a member or an invitation; anybody removes themselves; the last owner cannot leave."""
    @abc.abstractmethod
    async def register(self, person: str, entity_id: str) -> List[Shareholder]: ...
    @abc.abstractmethod
    async def set_shareholder(self, person: str, row: Shareholder) -> Shareholder:
        """Insert or update one register row. A member writes only their own `eri_member` row, the owner also the external and treasury ones;
        the sum of the register stays at or under 100 (checked inside the write, never read-then-write)."""
    @abc.abstractmethod
    async def delete_shareholder(self, person: str, entity_id: str, shareholder_id: str) -> bool: ...
    @abc.abstractmethod
    async def stakes(self, person: str) -> Dict[str, StakeRec]:
        """The stakes of the assets the caller OWNS, by asset id."""
    @abc.abstractmethod
    async def put_stake(self, person: str, rec: StakeRec) -> None: ...
    @abc.abstractmethod
    async def loans(self, person: str, asset_id: Optional[str] = None) -> List[LoanRec]: ...
    @abc.abstractmethod
    async def put_loan(self, person: str, rec: LoanRec) -> LoanRec: ...
    @abc.abstractmethod
    async def delete_loan(self, person: str, loan_id: str) -> bool: ...
    @abc.abstractmethod
    async def flows(self, person: str, asset_id: Optional[str] = None) -> List[FlowRec]:
        """The flows of the caller's own stakes (a snapshot taken when the movement was linked)."""
    @abc.abstractmethod
    async def put_flow(self, person: str, f: FlowRec) -> None: ...
    @abc.abstractmethod
    async def delete_flow(self, person: str, asset_id: str, tx_id: str) -> bool: ...
    @abc.abstractmethod
    async def holdings(self, person: str, entity_id: str) -> List[Holding]: ...
    @abc.abstractmethod
    async def hold(self, person: str, h: Holding) -> bool:
        """The caller (an accepted member) says that the entity holds one of THEIR assets or accounts. An item is held by one entity at most."""
    @abc.abstractmethod
    async def unhold(self, person: str, kind: str, ref_id: str) -> bool: ...
    @abc.abstractmethod
    async def held(self, person: str, kind: str) -> set:
        """The ids of the caller's own assets / accounts that an entity holds: counted through the stake, never in the personal totals."""

    async def entity(self, person: str, entity_id: str) -> Optional[Tuple[EntityRec, Member]]:
        return next(((e, m) for e, m in await self.entities(person) if e.id == entity_id and m.accepted), None)

    async def rev(self, person: str, entity_id: str) -> str:
        got = await self.entity(person, entity_id)
        if got is None:
            return "none"
        e = got[0]
        body = [e.name, e.status, e.kind, e.equity, e.equity_as_of, [[m.person, m.role, m.accepted] for m in await self.members(person, entity_id)],
                [[s.id, s.kind, s.person, s.label, s.percent, s.units, s.as_of] for s in await self.register(person, entity_id)],
                [[h.kind, h.ref_id] for h in await self.holdings(person, entity_id)]]
        return hashlib.sha256(json.dumps(body, sort_keys=True, default=str).encode()).hexdigest()[:16]

    async def stake_rev(self, person: str, asset_id: str) -> str:
        st = (await self.stakes(person)).get(asset_id)
        body = [st.__dict__ if st else None, [l.__dict__ for l in await self.loans(person, asset_id)]]
        return hashlib.sha256(json.dumps(body, sort_keys=True, default=str).encode()).hexdigest()[:16]


def _allowed_row(role: Optional[str], person: str, row: Shareholder) -> bool:
    """Who may write a register row (SPEC 926.3): a member their own, the owner the external and treasury ones too."""
    if row.kind == "eri_member":
        return row.person == person
    return role == "owner"


class MemoryEntities(EntityStore):
    def __init__(self, assets: Optional[MemoryAssets] = None) -> None:
        self._assets = assets
        self._e: Dict[str, EntityRec] = {}
        self._m: Dict[Tuple[str, str], Member] = {}
        self._s: Dict[str, Shareholder] = {}
        self._st: Dict[str, StakeRec] = {}
        self._l: Dict[str, LoanRec] = {}
        self._h: Dict[Tuple[str, str], Holding] = {}
        self._f: Dict[Tuple[str, str], FlowRec] = {}

    def _member(self, person: str, entity_id: str) -> Optional[Member]:
        m = self._m.get((entity_id, person))
        return m if m is not None and m.accepted else None

    def _owns(self, person: str, asset_id: str) -> bool:
        a = self._assets._a.get(asset_id) if self._assets is not None else None
        return bool(a and any(o.person == person for o in a.owners))

    async def ensure_schema(self) -> None:
        return None

    async def entities(self, person):
        return [(replace(self._e[e]), replace(m)) for (e, p), m in sorted(self._m.items()) if p == person and e in self._e]

    async def create_entity(self, person, rec):
        if rec.id not in self._e:
            self._e[rec.id] = replace(rec)
            self._m[(rec.id, person)] = Member(rec.id, person, "owner", True, person)
        elif self._member(person, rec.id) is None:
            raise StoreError(NOT_FOUND)
        return replace(self._e[rec.id])

    async def update_entity(self, person, rec):
        m = self._member(person, rec.id)
        if m is None or m.role != "owner":
            return False
        self._e[rec.id] = replace(rec, created_by=self._e[rec.id].created_by)
        return True

    async def delete_entity(self, person, entity_id):
        m = self._member(person, entity_id)
        if m is None or m.role != "owner":
            return False
        self._e.pop(entity_id, None)
        self._m = {k: v for k, v in self._m.items() if k[0] != entity_id}
        self._s = {k: v for k, v in self._s.items() if v.entity_id != entity_id}
        self._h = {k: v for k, v in self._h.items() if v.entity_id != entity_id}
        for st in self._st.values():
            if st.entity_id == entity_id:
                st.entity_id, st.shareholder_id = None, None
        return True

    async def members(self, person, entity_id):
        if self._member(person, entity_id) is None:
            return []
        return [replace(m) for (e, _), m in sorted(self._m.items()) if e == entity_id]

    async def invite(self, person, entity_id, invitee):
        m = self._member(person, entity_id)
        if m is None or m.role != "owner":
            raise StoreError(NOT_FOUND)
        self._m.setdefault((entity_id, invitee), Member(entity_id, invitee, "member", False, person))
        return True

    async def accept(self, person, entity_id):
        m = self._m.get((entity_id, person))
        if m is None or m.accepted:
            return False
        m.accepted = True
        return True

    async def remove_member(self, person, entity_id, who):
        me = self._m.get((entity_id, person))
        target = self._m.get((entity_id, who))
        if me is None or target is None or (who != person and not (me.accepted and me.role == "owner")):
            return False
        if target.role == "owner" and sum(1 for (e, _), m in self._m.items() if e == entity_id and m.role == "owner" and m.accepted) < 2:
            raise StoreError(FORBIDDEN)
        del self._m[(entity_id, who)]
        self._s = {k: v for k, v in self._s.items() if not (v.entity_id == entity_id and v.person == who)}
        self._h = {k: v for k, v in self._h.items() if not (v.entity_id == entity_id and v.person == who)}
        return True

    async def register(self, person, entity_id):
        if self._member(person, entity_id) is None:
            return []
        return [replace(s) for s in sorted(self._s.values(), key=lambda x: x.id) if s.entity_id == entity_id]

    async def set_shareholder(self, person, row):
        m = self._member(person, row.entity_id)
        if m is None:
            raise StoreError(NOT_FOUND)
        if not _allowed_row(m.role, person, row):
            raise StoreError(FORBIDDEN)
        cur = self._s.get(row.id)
        if cur is not None and (cur.entity_id != row.entity_id or cur.kind != row.kind or cur.person != row.person):
            raise StoreError(FORBIDDEN)
        if row.kind == "eri_member":
            clash = next((s for s in self._s.values() if s.entity_id == row.entity_id and s.person == row.person and s.id != row.id), None)
            if clash is not None:
                raise StoreError(REGISTER_INVALID)
        others = [s.percent for s in self._s.values() if s.entity_id == row.entity_id and s.id != row.id]
        if not calc.register_ok(others + [row.percent]):
            raise StoreError(REGISTER_INVALID)
        self._s[row.id] = replace(row)
        return replace(row)

    async def delete_shareholder(self, person, entity_id, shareholder_id):
        m = self._member(person, entity_id)
        cur = self._s.get(shareholder_id)
        if m is None or cur is None or cur.entity_id != entity_id or not _allowed_row(m.role, person, cur):
            return False
        del self._s[shareholder_id]
        for st in self._st.values():
            if st.shareholder_id == shareholder_id:
                st.shareholder_id = None
        return True

    async def stakes(self, person):
        return {a: replace(s) for a, s in self._st.items() if self._owns(person, a)}

    async def put_stake(self, person, rec):
        if not self._owns(person, rec.asset_id):
            raise StoreError("not your asset")
        if rec.entity_id is not None:
            if self._member(person, rec.entity_id) is None:
                raise StoreError(NOT_FOUND)
            if rec.shareholder_id is not None and (self._s.get(rec.shareholder_id) is None or self._s[rec.shareholder_id].entity_id != rec.entity_id):
                raise StoreError(STAKE_INVALID)
        self._st[rec.asset_id] = replace(rec)

    async def loans(self, person, asset_id=None):
        return [replace(l) for l in sorted(self._l.values(), key=lambda x: x.id) if self._owns(person, l.asset_id) and (asset_id is None or l.asset_id == asset_id)]

    async def put_loan(self, person, rec):
        if not self._owns(person, rec.asset_id) or rec.asset_id not in self._st:
            raise StoreError("not your asset")
        cur = self._l.get(rec.id)
        if cur is not None and cur.asset_id != rec.asset_id:
            raise StoreError("not your asset")
        self._l[rec.id] = replace(rec)
        return replace(rec)

    async def delete_loan(self, person, loan_id):
        cur = self._l.get(loan_id)
        if cur is None or not self._owns(person, cur.asset_id):
            return False
        del self._l[loan_id]
        return True

    async def flows(self, person, asset_id=None):
        return [replace(f) for f in sorted(self._f.values(), key=lambda x: (x.asset_id, x.day, x.tx_id)) if self._owns(person, f.asset_id) and (asset_id is None or f.asset_id == asset_id)]

    async def put_flow(self, person, f):
        if not self._owns(person, f.asset_id) or f.asset_id not in self._st:
            raise StoreError("not your asset")
        self._f[(f.asset_id, f.tx_id)] = replace(f)

    async def delete_flow(self, person, asset_id, tx_id):
        if not self._owns(person, asset_id):
            return False
        return self._f.pop((asset_id, tx_id), None) is not None

    async def holdings(self, person, entity_id):
        if self._member(person, entity_id) is None:
            return []
        return [replace(h) for h in sorted(self._h.values(), key=lambda x: (x.kind, x.ref_id)) if h.entity_id == entity_id]

    async def hold(self, person, h):
        if self._member(person, h.entity_id) is None:
            raise StoreError(NOT_FOUND)
        cur = self._h.get((h.kind, h.ref_id))
        if cur is not None and cur.entity_id != h.entity_id:
            raise StoreError(STAKE_INVALID)
        self._h[(h.kind, h.ref_id)] = Holding(h.entity_id, h.kind, h.ref_id, person)
        return True

    async def unhold(self, person, kind, ref_id):
        cur = self._h.get((kind, ref_id))
        if cur is None or cur.person != person:
            return False
        del self._h[(kind, ref_id)]
        return True

    async def held(self, person, kind):
        return {h.ref_id for h in self._h.values() if h.person == person and h.kind == kind}


# ── Postgres ────────────────────────────────────────────────────────────────

ACC = "EXISTS (SELECT 1 FROM finance.entity_member m WHERE m.entity_id = %(e)s AND m.person = %(person)s AND m.accepted)"
OWNER = "EXISTS (SELECT 1 FROM finance.entity_member m WHERE m.entity_id = %(e)s AND m.person = %(person)s AND m.accepted AND m.role = 'owner')"
OWN_ASSET = "%(asset)s IN (SELECT asset_id FROM finance.asset_owner WHERE person = %(person)s)"

SQL_E = stmt("SELECT e.id, e.name, e.kind, e.currency::text AS currency, e.status, e.equity::float8 AS equity, e.equity_as_of, e.created_by, m.role, m.accepted, m.invited_by "
             "FROM finance.entity e JOIN finance.entity_member m ON m.entity_id = e.id WHERE m.person = %(person)s ORDER BY e.id")
SQL_E_INS = stmt("INSERT INTO finance.entity (id, name, kind, currency, status, equity, equity_as_of, created_by) VALUES (%(id)s, %(name)s, %(kind)s, %(currency)s, "
                 "%(status)s, %(equity)s, %(asof)s, %(person)s) ON CONFLICT (id) DO NOTHING")
SQL_E_OWN = stmt("INSERT INTO finance.entity_member (entity_id, person, role, accepted, invited_by, accepted_at) SELECT e.id, %(person)s, 'owner', true, %(person)s, now() "
                 "FROM finance.entity e WHERE e.id = %(id)s AND e.created_by = %(person)s ON CONFLICT DO NOTHING")
SQL_E_UPD = stmt("UPDATE finance.entity SET name = %(name)s, status = %(status)s, equity = %(equity)s, equity_as_of = %(asof)s WHERE id = %(e)s AND " + OWNER + " RETURNING id")
SQL_E_DEL = stmt("DELETE FROM finance.entity WHERE id = %(e)s AND " + OWNER + " RETURNING id")
SQL_M = stmt("SELECT entity_id, person, role, accepted, invited_by FROM finance.entity_member WHERE entity_id = %(e)s AND " + ACC + " ORDER BY person")
SQL_M_INV = stmt("INSERT INTO finance.entity_member (entity_id, person, role, accepted, invited_by) SELECT %(e)s::text, %(who)s::text, 'member', false, %(person)s::text "
                 "WHERE " + OWNER + " ON CONFLICT DO NOTHING RETURNING person")
SQL_M_ACC = stmt("UPDATE finance.entity_member SET accepted = true, accepted_at = now() WHERE entity_id = %(e)s AND person = %(person)s AND NOT accepted RETURNING person")
SQL_M_OWNERS = stmt("SELECT count(*)::int AS n FROM finance.entity_member WHERE entity_id = %(e)s AND role = 'owner' AND accepted")
SQL_M_ROLE = stmt("SELECT role FROM finance.entity_member WHERE entity_id = %(e)s AND person = %(who)s")
SQL_M_DEL = stmt("DELETE FROM finance.entity_member WHERE entity_id = %(e)s AND person = %(who)s AND (%(who)s = %(person)s OR " + OWNER + ") RETURNING person")
SQL_M_SH = stmt("DELETE FROM finance.shareholder WHERE entity_id = %(e)s AND person = %(who)s")
SQL_M_HO = stmt("DELETE FROM finance.entity_holding WHERE entity_id = %(e)s AND person = %(who)s")
SQL_LOCK = stmt("SELECT id FROM finance.entity WHERE id = %(e)s FOR UPDATE")
SQL_SH = stmt("SELECT id, entity_id, kind, person, label, percent::float8 AS percent, units::float8 AS units, unit_nominal::float8 AS unit_nominal, as_of, note "
              "FROM finance.shareholder WHERE entity_id = %(e)s AND " + ACC + " ORDER BY id")
# the permission and the sum of the register are INSIDE the statement, after the entity row is locked (the previous step): a read in Python and a write would race
_SH_GUARD = ("(" + ACC + " AND ((%(kind)s = 'eri_member' AND %(row_person)s = %(person)s) OR (%(kind)s <> 'eri_member' AND " + OWNER + ")) AND "
             "COALESCE((SELECT sum(percent) FROM finance.shareholder WHERE entity_id = %(e)s AND id <> %(id)s), 0) + %(percent)s <= 100)")
SQL_SH_UPS = stmt("WITH upd AS (UPDATE finance.shareholder SET label = %(label)s, percent = %(percent)s, units = %(units)s, unit_nominal = %(nominal)s, as_of = %(asof)s, note = %(note)s "
                  "WHERE id = %(id)s AND entity_id = %(e)s AND kind = %(kind)s AND person IS NOT DISTINCT FROM %(row_person)s AND " + _SH_GUARD + " RETURNING id), "
                  "ins AS (INSERT INTO finance.shareholder (id, entity_id, kind, person, label, percent, units, unit_nominal, as_of, note) "
                  "SELECT %(id)s::text, %(e)s::text, %(kind)s::text, %(row_person)s::text, %(label)s::text, %(percent)s::numeric, %(units)s::numeric, %(nominal)s::numeric, %(asof)s::date, %(note)s::text "
                  "WHERE NOT EXISTS (SELECT 1 FROM finance.shareholder WHERE id = %(id)s) AND " + _SH_GUARD + " RETURNING id) "
                  "SELECT id FROM upd UNION ALL SELECT id FROM ins")
SQL_SH_DEL = stmt("DELETE FROM finance.shareholder WHERE id = %(id)s AND entity_id = %(e)s AND " + ACC + " AND ((kind = 'eri_member' AND person = %(person)s) OR (kind <> 'eri_member' AND " + OWNER + ")) RETURNING id")
SQL_ST = stmt("SELECT s.asset_id, COALESCE(s.entity_id, '') AS entity_id, s.entity_name, s.stake_percent::float8 AS stake_percent, COALESCE(s.shareholder_id, '') AS shareholder_id, "
              "s.units::float8 AS units, s.cost_basis::float8 AS cost_basis, s.valuation_method FROM finance.stake s "
              "WHERE s.asset_id IN (SELECT asset_id FROM finance.asset_owner WHERE person = %(person)s) ORDER BY s.asset_id")
SQL_ST_PUT = stmt("INSERT INTO finance.stake (asset_id, entity_id, entity_name, stake_percent, shareholder_id, units, cost_basis, valuation_method) "
                  "SELECT %(asset)s::text, NULLIF(%(e)s::text, ''), %(name)s::text, %(pct)s::numeric, NULLIF(%(sh)s::text, ''), %(units)s::numeric, %(basis)s::numeric, %(method)s::text "
                  "WHERE " + OWN_ASSET + " AND (%(e)s = '' OR " + ACC + ") AND (%(sh)s = '' OR EXISTS (SELECT 1 FROM finance.shareholder WHERE id = %(sh)s AND entity_id = %(e)s)) "
                  "ON CONFLICT (asset_id) DO UPDATE SET entity_id = EXCLUDED.entity_id, entity_name = EXCLUDED.entity_name, stake_percent = EXCLUDED.stake_percent, "
                  "shareholder_id = EXCLUDED.shareholder_id, units = EXCLUDED.units, cost_basis = EXCLUDED.cost_basis, valuation_method = EXCLUDED.valuation_method RETURNING asset_id")
SQL_LN = stmt("SELECT l.id, l.asset_id, COALESCE(l.entity_id, '') AS entity_id, l.principal_initial::float8 AS pi, l.principal_residual::float8 AS pr, l.residual_as_of, "
              "l.rate_annual::float8 AS rate, l.maturity_date, l.subordinated FROM finance.shareholder_loan l "
              "WHERE l.asset_id IN (SELECT asset_id FROM finance.asset_owner WHERE person = %(person)s) AND (%(asset)s = '' OR l.asset_id = %(asset)s) ORDER BY l.id")
SQL_LN_PUT = stmt("INSERT INTO finance.shareholder_loan (id, asset_id, entity_id, principal_initial, principal_residual, residual_as_of, rate_annual, maturity_date, subordinated) "
                  "SELECT %(id)s::text, %(asset)s::text, NULLIF(%(e)s::text, ''), %(pi)s::numeric, %(pr)s::numeric, %(asof)s::date, %(rate)s::numeric, %(maturity)s::date, %(sub)s::boolean "
                  "WHERE " + OWN_ASSET + " AND EXISTS (SELECT 1 FROM finance.stake WHERE asset_id = %(asset)s) "
                  "ON CONFLICT (id) DO UPDATE SET principal_initial = EXCLUDED.principal_initial, principal_residual = EXCLUDED.principal_residual, residual_as_of = EXCLUDED.residual_as_of, "
                  "rate_annual = EXCLUDED.rate_annual, maturity_date = EXCLUDED.maturity_date, subordinated = EXCLUDED.subordinated "
                  "WHERE finance.shareholder_loan.asset_id = EXCLUDED.asset_id RETURNING id")
SQL_LN_DEL = stmt("DELETE FROM finance.shareholder_loan WHERE id = %(id)s AND asset_id IN (SELECT asset_id FROM finance.asset_owner WHERE person = %(person)s) RETURNING id")
SQL_FL = stmt("SELECT asset_id, tx_id, kind, day, amount::float8 AS amount FROM finance.stake_flow WHERE asset_id IN (SELECT asset_id FROM finance.asset_owner WHERE person = %(person)s) "
              "AND (%(asset)s = '' OR asset_id = %(asset)s) ORDER BY asset_id, day, tx_id")
SQL_FL_PUT = stmt("INSERT INTO finance.stake_flow (asset_id, tx_id, kind, day, amount) SELECT %(asset)s::text, %(tx)s::text, %(kind)s::text, %(day)s::date, %(amount)s::numeric "
                  "WHERE " + OWN_ASSET + " AND EXISTS (SELECT 1 FROM finance.stake WHERE asset_id = %(asset)s) "
                  "ON CONFLICT (asset_id, tx_id) DO UPDATE SET kind = EXCLUDED.kind, day = EXCLUDED.day, amount = EXCLUDED.amount RETURNING tx_id")
SQL_FL_DEL = stmt("DELETE FROM finance.stake_flow WHERE asset_id = %(asset)s AND tx_id = %(tx)s AND " + OWN_ASSET + " RETURNING tx_id")
SQL_HO = stmt("SELECT entity_id, kind, ref_id, person FROM finance.entity_holding WHERE entity_id = %(e)s AND " + ACC + " ORDER BY kind, ref_id")
SQL_HO_PUT = stmt("INSERT INTO finance.entity_holding (entity_id, kind, ref_id, person) SELECT %(e)s::text, %(kind)s::text, %(ref)s::text, %(person)s::text WHERE " + ACC + " "
                  "ON CONFLICT (kind, ref_id) DO UPDATE SET entity_id = EXCLUDED.entity_id WHERE finance.entity_holding.entity_id = EXCLUDED.entity_id RETURNING ref_id")
SQL_HO_DEL = stmt("DELETE FROM finance.entity_holding WHERE kind = %(kind)s AND ref_id = %(ref)s AND person = %(person)s RETURNING ref_id")
SQL_HO_OWN = stmt("SELECT ref_id FROM finance.entity_holding WHERE person = %(person)s AND kind = %(kind)s")


class PgEntities(PgBase, EntityStore):
    schema_files = SCHEMA_FILES

    async def entities(self, person):
        return [(EntityRec(r["id"], r["name"], r["kind"], r["currency"].strip(), r["created_by"], r["status"], r["equity"], r["equity_as_of"]),
                 Member(r["id"], person, r["role"], r["accepted"], r["invited_by"])) for r in await self._run([(SQL_E, {"person": person})], fetch=True)]

    async def create_entity(self, person, rec):
        await self._run([(SQL_E_INS, {"id": rec.id, "name": rec.name, "kind": rec.kind, "currency": rec.currency, "status": rec.status, "equity": rec.equity,
                                      "asof": rec.equity_as_of, "person": person}),
                         (SQL_E_OWN, {"id": rec.id, "person": person})])
        got = await self.entity(person, rec.id)
        if got is None:
            raise StoreError(NOT_FOUND)
        return got[0]

    async def update_entity(self, person, rec):
        return bool(await self._run([(SQL_E_UPD, {"e": rec.id, "person": person, "name": rec.name, "status": rec.status, "equity": rec.equity,
                                                  "asof": rec.equity_as_of})], fetch=True))

    async def delete_entity(self, person, entity_id):
        return bool(await self._run([(SQL_E_DEL, {"e": entity_id, "person": person})], fetch=True))

    async def members(self, person, entity_id):
        return [Member(r["entity_id"], r["person"], r["role"], r["accepted"], r["invited_by"])
                for r in await self._run([(SQL_M, {"e": entity_id, "person": person})], fetch=True)]

    async def invite(self, person, entity_id, invitee):
        if not await self._run([(SQL_M_INV, {"e": entity_id, "person": person, "who": invitee})], fetch=True):
            if not any(m.person == invitee for m in await self.members(person, entity_id)):
                raise StoreError(NOT_FOUND)
        return True

    async def accept(self, person, entity_id):
        return bool(await self._run([(SQL_M_ACC, {"e": entity_id, "person": person})], fetch=True))

    async def remove_member(self, person, entity_id, who):
        rows = await self._run([(SQL_M_ROLE, {"e": entity_id, "who": who})], fetch=True)
        if rows and rows[0]["role"] == "owner" and (await self._run([(SQL_M_OWNERS, {"e": entity_id})], fetch=True))[0]["n"] < 2:
            raise StoreError(FORBIDDEN)
        ok = await self._run([(SQL_M_DEL, {"e": entity_id, "who": who, "person": person})], fetch=True)
        if ok:
            await self._run([(SQL_M_SH, {"e": entity_id, "who": who}), (SQL_M_HO, {"e": entity_id, "who": who})])
        return bool(ok)

    async def register(self, person, entity_id):
        return [Shareholder(r["id"], r["entity_id"], r["kind"], r["percent"], r["as_of"], r["person"], r["label"], r["units"], r["unit_nominal"], r["note"])
                for r in await self._run([(SQL_SH, {"e": entity_id, "person": person})], fetch=True)]

    async def set_shareholder(self, person, row):
        d = {"e": row.entity_id, "person": person, "id": row.id, "kind": row.kind, "row_person": row.person, "label": row.label, "percent": row.percent,
             "units": row.units, "nominal": row.unit_nominal, "asof": row.as_of, "note": row.note}
        rows = await self._run([(SQL_LOCK, {"e": row.entity_id}), (SQL_SH_UPS, d)], fetch=True)
        if not rows:                                   # the guarded statement wrote nothing: say why without echoing a value
            got = await self.entity(person, row.entity_id)
            if got is None:
                raise StoreError(NOT_FOUND)
            if not _allowed_row(got[1].role, person, row):
                raise StoreError(FORBIDDEN)
            raise StoreError(REGISTER_INVALID)
        return row

    async def delete_shareholder(self, person, entity_id, shareholder_id):
        return bool(await self._run([(SQL_SH_DEL, {"e": entity_id, "person": person, "id": shareholder_id})], fetch=True))

    async def stakes(self, person):
        return {r["asset_id"]: StakeRec(r["asset_id"], r["entity_name"], r["entity_id"] or None, r["stake_percent"], r["shareholder_id"] or None, r["units"],
                                        r["cost_basis"], r["valuation_method"]) for r in await self._run([(SQL_ST, {"person": person})], fetch=True)}

    async def put_stake(self, person, rec):
        if not await self._run([(SQL_ST_PUT, {"person": person, "asset": rec.asset_id, "e": rec.entity_id or "", "name": rec.entity_name, "pct": rec.stake_percent,
                                              "sh": rec.shareholder_id or "", "units": rec.units, "basis": rec.cost_basis, "method": rec.valuation_method})], fetch=True):
            raise StoreError(STAKE_INVALID)

    async def loans(self, person, asset_id=None):
        return [LoanRec(r["id"], r["asset_id"], r["pi"], r["pr"], r["residual_as_of"], r["entity_id"] or None, r["rate"], r["maturity_date"], r["subordinated"])
                for r in await self._run([(SQL_LN, {"person": person, "asset": asset_id or ""})], fetch=True)]

    async def put_loan(self, person, rec):
        if not await self._run([(SQL_LN_PUT, {"person": person, "id": rec.id, "asset": rec.asset_id, "e": rec.entity_id or "", "pi": rec.principal_initial,
                                              "pr": rec.principal_residual, "asof": rec.residual_as_of, "rate": rec.rate_annual, "maturity": rec.maturity_date,
                                              "sub": rec.subordinated})], fetch=True):
            raise StoreError("not your asset")
        return rec

    async def delete_loan(self, person, loan_id):
        return bool(await self._run([(SQL_LN_DEL, {"person": person, "id": loan_id})], fetch=True))

    async def flows(self, person, asset_id=None):
        return [FlowRec(r["asset_id"], r["tx_id"], r["kind"], r["day"], r["amount"]) for r in await self._run([(SQL_FL, {"person": person, "asset": asset_id or ""})], fetch=True)]

    async def put_flow(self, person, f):
        if not await self._run([(SQL_FL_PUT, {"person": person, "asset": f.asset_id, "tx": f.tx_id, "kind": f.kind, "day": f.day, "amount": f.amount})], fetch=True):
            raise StoreError("not your asset")

    async def delete_flow(self, person, asset_id, tx_id):
        return bool(await self._run([(SQL_FL_DEL, {"person": person, "asset": asset_id, "tx": tx_id})], fetch=True))

    async def holdings(self, person, entity_id):
        return [Holding(r["entity_id"], r["kind"], r["ref_id"], r["person"]) for r in await self._run([(SQL_HO, {"e": entity_id, "person": person})], fetch=True)]

    async def hold(self, person, h):
        if not await self._run([(SQL_HO_PUT, {"e": h.entity_id, "kind": h.kind, "ref": h.ref_id, "person": person})], fetch=True):
            if await self.entity(person, h.entity_id) is None:
                raise StoreError(NOT_FOUND)
            raise StoreError(STAKE_INVALID)
        return True

    async def unhold(self, person, kind, ref_id):
        return bool(await self._run([(SQL_HO_DEL, {"kind": kind, "ref": ref_id, "person": person})], fetch=True))

    async def held(self, person, kind):
        return {r["ref_id"] for r in await self._run([(SQL_HO_OWN, {"person": person, "kind": kind})], fetch=True)}
