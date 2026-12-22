# SPDX-License-Identifier: MPL-2.0
"""The shared-ownership store: two implementations of one interface (memory for the tests, Postgres for the service).

A person reaches an item only if they are a PARTY of it (the owner, or the holder of a row). `mutate` is the single write path: it loads the bundle
of ONE item (Postgres: under a row lock), runs a function of `machine.py` on a copy, and persists the copy only when it succeeded, so a refused
change leaves nothing half done and two concurrent changes cannot both pass the 100% check. WHAT a party may read of the bundle is decided in
`project.py`, not here. Errors are stable codes; the DSN and any value never appear in one."""
from __future__ import annotations

import abc
import copy
import hashlib
import json
from datetime import date
from fractions import Fraction
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from ..native.store import StoreError
from ..plan.pg import PgBase, stmt
from . import calc, machine
from .model import NOT_FOUND, Audit, Bundle, Flow, Item, Rule, Share, ShareError, Value, ValueProposal

SCHEMA_FILE = "schema_shares.sql"
ROLLBACK_FILE = "schema_shares_rollback.sql"


def _party(b: Bundle, person: str) -> bool:
    return machine.is_party(b, person)


class ShareStore(abc.ABC):
    @abc.abstractmethod
    async def ensure_schema(self) -> None: ...
    @abc.abstractmethod
    async def bundles(self, person: str) -> List[Bundle]:
        """Every item the person is a party of (owner or holder of any row, declined and ended ones included: `project` decides what shows)."""
    @abc.abstractmethod
    async def bundle(self, person: str, item_id: str) -> Optional[Bundle]: ...
    @abc.abstractmethod
    async def create(self, person: str, b: Bundle) -> Bundle:
        """Insert a new item built by `machine.create_item`. Idempotent on the id for the same owner; anybody else's id is `not_found`."""
    @abc.abstractmethod
    async def mutate(self, person: str, item_id: str, fn: Callable[[Bundle], Any]) -> Any:
        """Run `fn(bundle)` atomically on an item the person is a party of. A `ShareError` leaves the stored item untouched."""
    @abc.abstractmethod
    async def ref_taken(self, person: str, ref_kind: str, ref_id: str, except_share: str = "") -> bool:
        """Does another live share of this person already point at this line of their own books?"""
    @abc.abstractmethod
    async def person_left(self, person: str, today: date) -> int:
        """Run `machine.person_left` on every item the person is a party of. Returns how many items changed. Called by the operator's removal job."""

    async def rev(self, person: str, item_id: str) -> str:
        b = await self.bundle(person, item_id)
        if b is None:
            return "none"
        body = [b.item.status, [[s.id, s.state, str(s.percent), str(s.units), str(s.valid_from), str(s.valid_to), s.visibility, s.local_ref_id] for s in b.shares],
                [[str(v.on_date), v.cents] for v in b.values], [[p.id, p.state] for p in b.proposals], [r.id for r in b.rules], [f.id for f in b.flows]]
        return hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()[:16]


class MemoryShares(ShareStore):
    def __init__(self) -> None:
        self._b: Dict[str, Bundle] = {}

    async def ensure_schema(self) -> None:
        return None

    async def bundles(self, person):
        return [copy.deepcopy(b) for _, b in sorted(self._b.items()) if _party(b, person)]

    async def bundle(self, person, item_id):
        b = self._b.get(item_id)
        return copy.deepcopy(b) if b is not None and _party(b, person) else None

    async def create(self, person, b):
        cur = self._b.get(b.item.id)
        if cur is not None:
            if cur.item.owner != person:
                raise ShareError(NOT_FOUND)
            return copy.deepcopy(cur)
        if b.item.owner != person:
            raise ShareError(NOT_FOUND)
        self._b[b.item.id] = copy.deepcopy(b)
        return copy.deepcopy(b)

    async def mutate(self, person, item_id, fn):
        b = self._b.get(item_id)
        if b is None or not _party(b, person):
            raise ShareError(NOT_FOUND)
        work = copy.deepcopy(b)
        out = fn(work)
        self._b[item_id] = work
        return out

    async def ref_taken(self, person, ref_kind, ref_id, except_share=""):
        return any(s.person == person and s.id != except_share and s.local_ref_kind == ref_kind and s.local_ref_id == ref_id and s.state == "accepted"
                   and s.valid_to is None for b in self._b.values() for s in b.shares)

    async def person_left(self, person, today):
        n = 0
        for b in self._b.values():
            if _party(b, person) and machine.person_left(b, person, today):
                n += 1
        return n


# ── Postgres ────────────────────────────────────────────────────────────────

_IT = "id, owner, kind, label, currency::text AS currency, units_total::text AS units_total, status, freeze_reason, frozen_by, created_at"
SQL_PARTY = stmt("SELECT id FROM finance.shared_item WHERE owner = %(p)s UNION SELECT item_id FROM finance.shared_share WHERE person = %(p)s ORDER BY 1")
SQL_ITEMS = stmt("SELECT " + _IT + " FROM finance.shared_item WHERE id = ANY(%(ids)s) ORDER BY id")
SQL_ITEM_LOCK = stmt("SELECT " + _IT + " FROM finance.shared_item WHERE id = %(id)s FOR UPDATE")
SQL_SHARES = stmt("SELECT id, item_id, holder_kind, person, label, percent::text AS percent, units::text AS units, valid_from, valid_to, state, visibility, supersedes, "
                  "proposed_by, decided_on, local_ref_kind, local_ref_id FROM finance.shared_share WHERE item_id = ANY(%(ids)s) ORDER BY valid_from, id")
SQL_VALUES = stmt("SELECT item_id, on_date, (amount * 100)::bigint AS cents, created_by FROM finance.shared_item_value WHERE item_id = ANY(%(ids)s) ORDER BY on_date")
SQL_PROPS = stmt("SELECT id, item_id, on_date, (amount * 100)::bigint AS cents, proposed_by, state, decided_on FROM finance.shared_value_proposal WHERE item_id = ANY(%(ids)s) ORDER BY on_date, id")
SQL_PROP_UPS = stmt("INSERT INTO finance.shared_value_proposal (id, item_id, on_date, amount, proposed_by, state, decided_on) VALUES (%(id)s, %(item_id)s, %(on_date)s, %(amount)s, "
                    "%(proposed_by)s, %(state)s, %(decided_on)s) ON CONFLICT (id) DO UPDATE SET state = EXCLUDED.state, decided_on = EXCLUDED.decided_on")
SQL_RULES = stmt("SELECT id, item_id, valid_from, parts::text AS parts, created_by FROM finance.shared_rule WHERE item_id = ANY(%(ids)s) ORDER BY valid_from")
SQL_FLOWS = stmt("SELECT id, item_id, on_date, kind, cents, parts::text AS parts, created_by FROM finance.shared_flow WHERE item_id = ANY(%(ids)s) ORDER BY on_date, id")
SQL_AUDIT = stmt("SELECT item_id, share_id, actor, action, at::date AS on FROM finance.shared_audit WHERE item_id = ANY(%(ids)s) ORDER BY id")
SQL_ITEM_INS = stmt("INSERT INTO finance.shared_item (id, owner, kind, label, currency, units_total, status, freeze_reason, frozen_by, created_at) "
                    "VALUES (%(id)s, %(owner)s, %(kind)s, %(label)s, %(currency)s, %(units_total)s, %(status)s, %(freeze_reason)s, %(frozen_by)s, %(created_at)s) "
                    "ON CONFLICT (id) DO UPDATE SET status = EXCLUDED.status, freeze_reason = EXCLUDED.freeze_reason, frozen_by = EXCLUDED.frozen_by "
                    "WHERE finance.shared_item.owner = EXCLUDED.owner")
SQL_SHARE_UPS = stmt("INSERT INTO finance.shared_share (id, item_id, holder_kind, person, label, percent, units, valid_from, valid_to, state, visibility, supersedes, "
                     "proposed_by, decided_on, local_ref_kind, local_ref_id) VALUES (%(id)s, %(item_id)s, %(holder_kind)s, %(person)s, %(label)s, %(percent)s, %(units)s, "
                     "%(valid_from)s, %(valid_to)s, %(state)s, %(visibility)s, %(supersedes)s, %(proposed_by)s, %(decided_on)s, %(local_ref_kind)s, %(local_ref_id)s) "
                     "ON CONFLICT (id) DO UPDATE SET person = EXCLUDED.person, valid_to = EXCLUDED.valid_to, state = EXCLUDED.state, visibility = EXCLUDED.visibility, "
                     "decided_on = EXCLUDED.decided_on, local_ref_kind = EXCLUDED.local_ref_kind, local_ref_id = EXCLUDED.local_ref_id")
SQL_VALUE_INS = stmt("INSERT INTO finance.shared_item_value (item_id, on_date, amount, created_by) VALUES (%(item_id)s, %(on_date)s, %(amount)s, %(created_by)s) "
                     "ON CONFLICT (item_id, on_date) DO NOTHING")
SQL_RULE_INS = stmt("INSERT INTO finance.shared_rule (id, item_id, valid_from, parts, created_by) VALUES (%(id)s, %(item_id)s, %(valid_from)s, %(parts)s::jsonb, %(created_by)s) "
                    "ON CONFLICT (id) DO NOTHING")
SQL_FLOW_INS = stmt("INSERT INTO finance.shared_flow (id, item_id, on_date, kind, cents, parts, created_by) VALUES (%(id)s, %(item_id)s, %(on_date)s, %(kind)s, %(cents)s, "
                    "%(parts)s::jsonb, %(created_by)s) ON CONFLICT (id) DO NOTHING")
SQL_AUDIT_INS = stmt("INSERT INTO finance.shared_audit (item_id, share_id, actor, action) VALUES (%(item_id)s, %(share_id)s, %(actor)s, %(action)s)")
SQL_REF = stmt("SELECT 1 FROM finance.shared_share WHERE person = %(p)s AND local_ref_kind = %(k)s AND local_ref_id = %(i)s AND state = 'accepted' AND valid_to IS NULL "
               "AND id <> %(except)s LIMIT 1")


def _frac(t: Optional[str]) -> Optional[Fraction]:
    return None if t is None else Fraction(t)


def _bundles(items, shares, values, rules, flows, audit, props=()) -> List[Bundle]:
    out: Dict[str, Bundle] = {}
    for r in items:
        out[r["id"]] = Bundle(Item(r["id"], r["owner"], r["kind"], r["label"], r["currency"], r["created_at"], _frac(r["units_total"]), r["status"],
                                   r["freeze_reason"], r["frozen_by"]))
    for r in shares:
        out[r["item_id"]].shares.append(Share(r["id"], r["item_id"], r["holder_kind"], r["state"], r["valid_from"], r["proposed_by"], r["person"], r["label"],
                                              _frac(r["percent"]), _frac(r["units"]), r["valid_to"], r["visibility"], r["supersedes"] or "", r["decided_on"],
                                              r["local_ref_kind"], r["local_ref_id"]))
    for r in values:
        out[r["item_id"]].values.append(Value(r["item_id"], r["on_date"], int(r["cents"]), r["created_by"]))
    for r in props:
        out[r["item_id"]].proposals.append(ValueProposal(r["id"], r["item_id"], r["on_date"], int(r["cents"]), r["proposed_by"], r["state"], r["decided_on"]))
    for r in rules:
        out[r["item_id"]].rules.append(Rule(r["id"], r["item_id"], r["valid_from"], {k: Fraction(v) for k, v in json.loads(r["parts"]).items()}, r["created_by"]))
    for r in flows:
        out[r["item_id"]].flows.append(Flow(r["id"], r["item_id"], r["on_date"], r["kind"], int(r["cents"]), {k: int(v) for k, v in json.loads(r["parts"]).items()}, r["created_by"]))
    for r in audit:
        out[r["item_id"]].audit.append(Audit(r["item_id"], r["actor"], r["action"], r["share_id"], r["on"]))
    return [out[k] for k in sorted(out)]


class PgShares(PgBase, ShareStore):
    schema_files = (SCHEMA_FILE,)

    def __init__(self, dsn: str):
        PgBase.__init__(self, dsn)

    async def _fetch(self, cur, sql: str, params: Dict[str, Any]) -> List[Dict[str, Any]]:
        await cur.execute(sql, params)
        return list(await cur.fetchall())

    async def _load(self, cur, ids: List[str]) -> List[Bundle]:
        if not ids:
            return []
        p = {"ids": ids}
        return _bundles(await self._fetch(cur, SQL_ITEMS, p), await self._fetch(cur, SQL_SHARES, p), await self._fetch(cur, SQL_VALUES, p),
                        await self._fetch(cur, SQL_RULES, p), await self._fetch(cur, SQL_FLOWS, p), await self._fetch(cur, SQL_AUDIT, p), await self._fetch(cur, SQL_PROPS, p))

    async def _write(self, cur, b: Bundle, audit_from: int) -> None:
        it = b.item
        await cur.execute(SQL_ITEM_INS, {"id": it.id, "owner": it.owner, "kind": it.kind, "label": it.label, "currency": it.currency,
                                         "units_total": calc.fraction_text(it.units_total) if it.units_total is not None else None, "status": it.status,
                                         "freeze_reason": it.freeze_reason, "frozen_by": it.frozen_by, "created_at": it.created_at})
        for s in b.shares:
            await cur.execute(SQL_SHARE_UPS, {"id": s.id, "item_id": s.item_id, "holder_kind": s.holder_kind, "person": s.person, "label": s.label,
                                              "percent": calc.fraction_text(s.percent) if s.percent is not None else None,
                                              "units": calc.fraction_text(s.units) if s.units is not None else None, "valid_from": s.valid_from,
                                              "valid_to": s.valid_to, "state": s.state, "visibility": s.visibility, "supersedes": s.supersedes or None,
                                              "proposed_by": s.proposed_by, "decided_on": s.decided_on, "local_ref_kind": s.local_ref_kind,
                                              "local_ref_id": s.local_ref_id})
        for v in b.values:
            await cur.execute(SQL_VALUE_INS, {"item_id": v.item_id, "on_date": v.on_date, "amount": "%d.%02d" % divmod(v.cents, 100), "created_by": v.created_by})
        for pr in b.proposals:
            await cur.execute(SQL_PROP_UPS, {"id": pr.id, "item_id": pr.item_id, "on_date": pr.on_date, "amount": "%d.%02d" % divmod(pr.cents, 100),
                                             "proposed_by": pr.proposed_by, "state": pr.state, "decided_on": pr.decided_on})
        for r in b.rules:
            await cur.execute(SQL_RULE_INS, {"id": r.id, "item_id": r.item_id, "valid_from": r.valid_from, "created_by": r.created_by,
                                             "parts": json.dumps({k: calc.fraction_text(v) for k, v in r.parts.items()})})
        for f in b.flows:
            await cur.execute(SQL_FLOW_INS, {"id": f.id, "item_id": f.item_id, "on_date": f.on_date, "kind": f.kind, "cents": f.cents, "created_by": f.created_by,
                                             "parts": json.dumps(f.parts)})
        for a in b.audit[audit_from:]:
            await cur.execute(SQL_AUDIT_INS, {"item_id": a.item_id, "share_id": a.share_id, "actor": a.actor, "action": a.action})

    async def bundles(self, person):
        conn = await self._connect(True)
        try:
            async with conn.cursor() as cur:
                ids = [r["id"] for r in await self._fetch(cur, SQL_PARTY, {"p": person})]
                return await self._load(cur, ids)
        except StoreError:
            raise
        except Exception as e:  # noqa: BLE001 - never echo the DSN
            raise StoreError(f"shares query failed ({type(e).__name__})") from None
        finally:
            await conn.close()

    async def bundle(self, person, item_id):
        return next((b for b in await self.bundles(person) if b.item.id == item_id), None)

    async def _txn(self, person: str, item_id: str, body):
        conn = await self._connect(True)
        try:
            async with conn.cursor() as cur:
                locked = await self._fetch(cur, SQL_ITEM_LOCK, {"id": item_id})
                got = (await self._load(cur, [item_id]))[0] if locked else None
                out = await body(cur, got)
            await conn.commit()
            return out
        except (ShareError, StoreError):
            await conn.rollback()
            raise
        except Exception as e:  # noqa: BLE001
            await conn.rollback()
            raise StoreError(f"shares write failed ({type(e).__name__})") from None
        finally:
            await conn.close()

    async def create(self, person, b):
        async def body(cur, got):
            if got is not None:
                if got.item.owner != person:
                    raise ShareError(NOT_FOUND)
                return got
            if b.item.owner != person:
                raise ShareError(NOT_FOUND)
            await self._write(cur, b, 0)
            return b
        return await self._txn(person, b.item.id, body)

    async def mutate(self, person, item_id, fn):
        async def body(cur, got):
            if got is None or not _party(got, person):
                raise ShareError(NOT_FOUND)
            n = len(got.audit)
            out = fn(got)
            await self._write(cur, got, n)
            return out
        return await self._txn(person, item_id, body)

    async def ref_taken(self, person, ref_kind, ref_id, except_share=""):
        conn = await self._connect(True)
        try:
            async with conn.cursor() as cur:
                return bool(await self._fetch(cur, SQL_REF, {"p": person, "k": ref_kind, "i": ref_id, "except": except_share}))
        except Exception as e:  # noqa: BLE001
            raise StoreError(f"shares query failed ({type(e).__name__})") from None
        finally:
            await conn.close()

    async def person_left(self, person, today):
        n = 0
        for b in await self.bundles(person):
            if await self.mutate(person, b.item.id, lambda x: machine.person_left(x, person, today)):
                n += 1
        return n
