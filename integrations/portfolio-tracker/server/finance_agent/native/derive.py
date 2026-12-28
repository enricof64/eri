# SPDX-License-Identifier: MPL-2.0
"""ERI Finance, derived layer (SPEC §925 C8-a): `finance.transaction` as a COPY derived from the raw ledger.

The raw ledger keeps every transaction untouched and for ever. The native store is where the person (or the finance agent)
may change things: categories, rules, links, splits, corrections. This module copies from the first to the second and
never the other way: it READS the ledger (neutral columns only, never a payload) and WRITES `finance.transaction` only.

Contract
* A native transaction carries `raw_id` (unique) and `normaliser_version`. Deriving twice is the same as deriving once.
* Only records with at least one BOOKED sighting are derived; a pending-only record is ignored (totals never count it).
* Rows that are already in `finance.transaction` WITHOUT a `raw_id` (the dual write of the sync job, a history import, an old
  statement import) are ATTACHED, not duplicated: one record is paired with one row, as a multiset over
  (account, day, signed cents, folded description). Their category, notes and links are untouched, and attaching is
  all that happens to them. Rows that match nothing are reported as `legacy_only` and never deleted.
* A raw record is only derived into an account when the mapping `account_ref` -> native account is unambiguous. If one
  `account_ref` points at two active native accounts (typical after a bank re-link: new session, new account uids) the
  records of that ref are NOT derived and the ref is reported, so a renewal never silently duplicates history.
* The ledger is only read: this module has no statement that writes a `finance.raw_*` table.
* `preview` changes nothing; `apply` changes `finance.transaction` in one transaction per account, under a per-person lock.
* A rewrite of already derived rows when the normaliser changes is NOT done here (the version is stored so a later dry-run
  diff can be built); this phase only adds and attaches.

Off by default: `FINANCE_DERIVE_ENABLED` (needs `FINANCE_RAW_ENABLED` and `FINANCE_NATIVE_ENABLED`).
CLI: `python -m finance_agent.native.derive {preview|status|apply} [--person P] [--account ID]`.
"""
from __future__ import annotations

from .. import pgslots

import abc
import asyncio
import os
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from . import dedup
from .model import FeedTransaction
from .rawledger import BookedRecord, RawSink
from .store import CONN_OPTIONS, MemoryStore, NativeStore, StoreError, raw_row

NORMALISER_VERSION = 1
SCHEMA_DERIVE_FILE = Path(__file__).with_name("schema_derive.sql")
ROLLBACK_DERIVE_FILE = Path(__file__).with_name("schema_derive_rollback.sql")
_TRUE = ("1", "true", "yes", "on")


def derive_enabled(env: Optional[Mapping[str, str]] = None) -> bool:
    env = os.environ if env is None else env
    return all((env.get(k) or "").strip().lower() in _TRUE
               for k in ("FINANCE_DERIVE_ENABLED", "FINANCE_RAW_ENABLED", "FINANCE_NATIVE_ENABLED"))


def fold(text: str) -> str:
    return " ".join((text or "").upper().split())


def fingerprint_of(raw_id: int) -> str:
    """The native fingerprint of a derived row. Its own namespace: it can never collide with the 32-hex fingerprints of the
    legacy paths, and re-deriving a record always gives the same one."""
    return f"raw:{raw_id}"


# ── what a native store must offer the deriver ───────────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class NativeRow:
    key: str                         # opaque handle of the row (the fingerprint)
    day: date
    cents: int
    text: str                        # folded description
    raw_id: Optional[int]


@dataclass(frozen=True)
class Insert:
    raw_id: int
    day: date
    amount: float
    currency: str
    counterparty: str
    description: str
    source: str
    source_uid: str


class DeriveStore(abc.ABC):
    """The writes of the derived layer. Everything it writes is in `finance.transaction`."""

    @abc.abstractmethod
    async def ensure_schema(self) -> None: ...
    @abc.abstractmethod
    async def rows(self, account_id: str) -> List[NativeRow]: ...
    @abc.abstractmethod
    async def apply(self, person: str, account_id: str, attach: Sequence[Tuple[str, int]], insert: Sequence[Insert]) -> Tuple[int, int]:
        """Attaches (row key, raw_id) and inserts, atomically; returns (attached, inserted). Never touches `category`."""


def _cents(amount: Any) -> int:
    from decimal import Decimal
    return int((Decimal(str(amount)) * 100).to_integral_value())


class MemoryDeriveStore(DeriveStore):
    """The reference of the contract, on a `MemoryStore` (tests)."""

    def __init__(self, store: MemoryStore):
        self.store = store

    async def ensure_schema(self) -> None:
        return None

    async def rows(self, account_id: str) -> List[NativeRow]:
        out = []
        for fp, r in self.store._tx.get(account_id, {}).items():
            out.append(NativeRow(fp, r["date"], _cents(r["amount"]), fold(r["description"]), r.get("raw_id")))
        return sorted(out, key=lambda x: (x.day, x.key))

    async def apply(self, person, account_id, attach, insert):
        book = self.store._tx.setdefault(account_id, {})
        linked = {r.get("raw_id") for r in book.values() if r.get("raw_id") is not None}
        a = i = 0
        for key, rid in attach:
            row = book.get(key)
            if row is not None and row.get("raw_id") is None and rid not in linked:
                row["raw_id"], row["normaliser_version"] = rid, NORMALISER_VERSION
                linked.add(rid)
                a += 1
        for x in insert:
            fp = fingerprint_of(x.raw_id)
            if fp in book or x.raw_id in linked:
                continue
            t = FeedTransaction(account_uid=x.source_uid, booked_at=x.day, amount=x.amount, currency=x.currency,
                                counterparty=x.counterparty, description=x.description, fingerprint=fp)
            row = raw_row(account_id, x.source, t)
            row["raw_id"], row["normaliser_version"] = x.raw_id, NORMALISER_VERSION
            book[fp] = row
            linked.add(x.raw_id)
            i += 1
        return a, i


SQL_ROWS = ("SELECT fingerprint AS key, booked_at AS day, amount, coalesce(nullif(description, ''), counterparty) AS text, raw_id "
            "FROM finance.transaction WHERE account_id = %(account_id)s ORDER BY booked_at, fingerprint")
SQL_LOCK = "SELECT pg_advisory_xact_lock(hashtextextended(%(k)s, 925))"
SQL_ATTACH = ("UPDATE finance.transaction SET raw_id = %(raw_id)s, normaliser_version = %(v)s WHERE account_id = %(account_id)s "
              "AND fingerprint = %(key)s AND raw_id IS NULL AND NOT EXISTS (SELECT 1 FROM finance.transaction x WHERE x.raw_id = %(raw_id)s)")
SQL_INSERT = ("INSERT INTO finance.transaction (account_id, booked_at, amount, currency, counterparty, description, kind, source, "
              "source_uid, fingerprint, raw_id, normaliser_version) VALUES (%(account_id)s, %(booked_at)s, %(amount)s, %(currency)s, "
              "%(counterparty)s, %(description)s, '', %(source)s, %(source_uid)s, %(fingerprint)s, %(raw_id)s, %(v)s) "
              "ON CONFLICT DO NOTHING")
SQL_STATUS = ("SELECT count(*) FILTER (WHERE raw_id IS NOT NULL) AS derived, count(*) FILTER (WHERE raw_id IS NULL) AS legacy "
              "FROM finance.transaction WHERE account_id = %(account_id)s")
STATEMENTS = (SQL_ROWS, SQL_LOCK, SQL_ATTACH, SQL_INSERT, SQL_STATUS)


class PgDeriveStore(DeriveStore):
    """Postgres through psycopg 3. The only writes are SQL_ATTACH (sets `raw_id` on a row that has none) and SQL_INSERT."""

    def __init__(self, dsn: str):
        self.dsn = dsn

    async def _connect(self):
        if not self.dsn:
            raise StoreError("FINANCE_NATIVE_PG_DSN is not set: the native store is not available")
        try:
            import psycopg
            from psycopg.rows import dict_row
        except ImportError as e:  # pragma: no cover
            raise StoreError("psycopg is missing") from e
        try:
            return await pgslots.connect(self.dsn, options=CONN_OPTIONS, connect_timeout=8, row_factory=dict_row)
        except Exception as e:  # noqa: BLE001 - never echo the DSN
            raise StoreError(f"the native store is not reachable ({type(e).__name__})") from None

    async def ensure_schema(self) -> None:
        conn = await self._connect()
        try:
            async with conn.cursor() as cur:
                await cur.execute(SCHEMA_DERIVE_FILE.read_text(encoding="utf-8"))
            await conn.commit()
        except Exception as e:  # noqa: BLE001
            await conn.rollback()
            raise StoreError(f"could not create the derived-layer schema ({type(e).__name__})") from None
        finally:
            await conn.close()

    async def rows(self, account_id: str) -> List[NativeRow]:
        conn = await self._connect()
        try:
            async with conn.cursor() as cur:
                await cur.execute(SQL_ROWS, {"account_id": account_id})
                rs = list(await cur.fetchall())
        except Exception as e:  # noqa: BLE001
            raise StoreError(f"derived-layer read failed ({type(e).__name__})") from None
        finally:
            await conn.close()
        return [NativeRow(r["key"], r["day"], _cents(r["amount"]), fold(r["text"]), r["raw_id"]) for r in rs]

    async def apply(self, person, account_id, attach, insert):
        conn = await self._connect()
        a = i = 0
        try:
            async with conn.cursor() as cur:
                await cur.execute(SQL_LOCK, {"k": f"finance.derive:{person}"})
                for key, rid in attach:
                    await cur.execute(SQL_ATTACH, {"raw_id": rid, "v": NORMALISER_VERSION, "account_id": account_id, "key": key})
                    a += cur.rowcount if cur.rowcount and cur.rowcount > 0 else 0
                for x in insert:
                    await cur.execute(SQL_INSERT, {"account_id": account_id, "booked_at": x.day, "amount": round(x.amount, 2),
                                                   "currency": x.currency, "counterparty": x.counterparty, "description": x.description,
                                                   "source": x.source, "source_uid": x.source_uid, "fingerprint": fingerprint_of(x.raw_id),
                                                   "raw_id": x.raw_id, "v": NORMALISER_VERSION})
                    i += cur.rowcount if cur.rowcount and cur.rowcount > 0 else 0
            await conn.commit()
        except Exception as e:  # noqa: BLE001
            await conn.rollback()
            raise StoreError(f"derived-layer write failed ({type(e).__name__})") from None
        finally:
            await conn.close()
        return a, i


# ── the derivation ───────────────────────────────────────────────────────────────────────────────────────────────────

@dataclass
class AccountResult:
    account_id: str
    raw_booked: int = 0              # booked records the ledger holds for this account
    already: int = 0                 # already linked to a native row
    attach: int = 0                  # would attach / attached to an existing row without raw_id (exact tier + shifted tier)
    shifted: int = 0                 # of `attach`: matched by amount alone, one candidate each side, within the pending window
    insert: int = 0                  # would insert / inserted as new native rows
    legacy_only: int = 0             # native rows with no raw record (kept, never deleted)
    needs_review: int = 0            # records that would be INSERTED although a legacy-only row has their amount within the window
    refused: bool = False            # `apply` wrote nothing for this account because of `needs_review`


@dataclass
class DeriveReport:
    applied: bool = False
    accounts: List[AccountResult] = field(default_factory=list)
    ambiguous_refs: int = 0          # account_refs that point at 2+ active native accounts: NOT derived
    unmapped_refs: int = 0           # ledger account_refs no native account claims
    skipped_accounts: int = 0        # native accounts with no ledger ref at all

    def totals(self) -> Dict[str, int]:
        return {k: sum(getattr(a, k) for a in self.accounts) for k in ("raw_booked", "already", "attach", "shifted", "insert", "legacy_only", "needs_review")}


async def candidate_refs(sink: RawSink, store: NativeStore, person: str, accounts) -> Dict[str, List[str]]:
    """account id -> the ledger refs that may belong to it: the ref a feed already used for its provider uid, the ref the person
    confirmed in `account_ref_map`, the salted hash of ERI's own account id (what a statement import uses)."""
    conns = {c.id: c for c in await store.connections(person)}
    out: Dict[str, List[str]] = {}
    for a in accounts:
        refs: List[str] = []
        if a.source_uid:
            r = await sink.known_account_ref(person, a.source_uid, a.connection_id or None)
            if r:
                refs.append(r)
            c = conns.get(a.connection_id)
            if c is not None:
                m = await sink.mapped_ref(person, c.provider, a.source_uid)
                if m:
                    refs.append(m)
        refs.append(await sink.account_ref(person, f"eri-account:{a.id}", create=False))
        out[a.id] = list(dict.fromkeys(refs))
    return out


def _plan_account(account_id: str, records: Sequence[BookedRecord], rows: Sequence[NativeRow]):
    """Tier 1: same day, amount and folded text (a multiset). Tier 2 (a record keeps the FIRST sighting's day and text, the native row
    the booked one, so a pending-then-booked movement or a migrated row differs in both): the same amount within the pending window,
    exactly ONE candidate on each side, one-to-one, text never compared, amount never fuzzy. What is left near a legacy-only row is
    `needs_review`: not guessed, and `apply` refuses the account until a person looks."""
    res = AccountResult(account_id, raw_booked=len(records))
    linked = {r.raw_id for r in rows if r.raw_id is not None}
    free: Dict[Tuple[date, int, str], List[NativeRow]] = defaultdict(list)
    for r in rows:
        if r.raw_id is None:
            free[(r.day, r.cents, r.text)].append(r)
    attach: List[Tuple[str, int]] = []
    left_records: List[BookedRecord] = []
    for rec in sorted(records, key=lambda x: (x.booked_at, x.raw_id)):
        if rec.raw_id in linked:
            res.already += 1
            continue
        pool = free.get((rec.booked_at, rec.cents, fold(rec.description)))
        if pool:
            attach.append((pool.pop(0).key, rec.raw_id))
        else:
            left_records.append(rec)
    left_rows = sorted((r for pool in free.values() for r in pool), key=lambda r: (r.day, r.key))
    window = timedelta(days=dedup.PENDING_WINDOW_DAYS)

    def near(rec: BookedRecord, row: NativeRow) -> bool:
        return row.cents == rec.cents and abs((row.day - rec.booked_at).days) <= window.days
    taken_rows: set = set()
    taken_recs: set = set()
    for rec in left_records:
        cands = [r for r in left_rows if near(rec, r)]
        if len(cands) != 1:
            continue
        back = [x for x in left_records if near(x, cands[0])]
        if len(back) == 1:
            attach.append((cands[0].key, rec.raw_id))
            taken_rows.add(cands[0].key)
            taken_recs.add(rec.raw_id)
            res.shifted += 1
    insert = [r for r in left_records if r.raw_id not in taken_recs]
    left_rows = [r for r in left_rows if r.key not in taken_rows]
    res.attach, res.insert, res.legacy_only = len(attach), len(insert), len(left_rows)
    res.needs_review = sum(1 for rec in insert if any(near(rec, r) for r in left_rows))
    return res, attach, insert


async def derive_person(store: NativeStore, dstore: DeriveStore, sink: RawSink, person: str, *, apply: bool = False,
                        account_ids: Optional[Sequence[str]] = None, allow_needs_review: bool = False) -> DeriveReport:
    """Copies the person's booked ledger records into `finance.transaction` (`apply`), or only says what it would do.
    Fails closed: an account with `needs_review` records is not written unless `allow_needs_review` (the operator looked)."""
    rep = DeriveReport(applied=apply)
    # ambiguity is judged over ALL the person's active accounts: `account_ids` only narrows what is derived, never what is known
    everyone = [a for a in await store.accounts(person) if a.person == person and a.active]
    refs_of = await candidate_refs(sink, store, person, everyone)
    accounts = [a for a in everyone if not account_ids or a.id in account_ids]
    owner: Dict[str, List[str]] = defaultdict(list)
    for a in everyone:
        for r in refs_of[a.id]:
            owner[r].append(a.id)
    ambiguous = {r for r, ids in owner.items() if len(set(ids)) > 1}
    rep.ambiguous_refs = len(ambiguous)
    async with sink.store.session(person) as s:
        every = set(await s.account_refs())
        usable = [r for r in owner if r not in ambiguous]
        records = await s.booked_records(usable) if usable else []
    rep.unmapped_refs = len(every - set(owner))
    by_acc: Dict[str, List[BookedRecord]] = defaultdict(list)
    for rec in records:
        by_acc[owner[rec.account_ref][0]].append(rec)
    for a in accounts:
        mine = by_acc.get(a.id, [])
        if not mine and not any(r in every for r in refs_of[a.id]):
            rep.skipped_accounts += 1
            continue
        res, attach, insert = _plan_account(a.id, mine, await dstore.rows(a.id))
        if apply and res.needs_review and not allow_needs_review:
            res.refused = True
        elif apply and (attach or insert):
            ins = [Insert(r.raw_id, r.booked_at, r.cents / 100.0, r.currency, r.counterparty, r.description,
                          r.provider or "raw", r.provider_account_uid) for r in insert]
            await dstore.apply(person, a.id, attach, ins)
        rep.accounts.append(res)
    return rep


async def make_deriver(store: NativeStore, sink: RawSink, dsn: str):
    """The `deriver` the sync job takes (derive mode): `async (person, account_id) -> (attached, inserted)`. A ledger account that
    maps to two active native accounts raises, so the sync report names it and the rows stay safe in the ledger."""
    dstore = PgDeriveStore(dsn)
    await dstore.ensure_schema()
    return derive_callable(store, dstore, sink)


async def deriver_for(store: NativeStore, raw, dsn: str, env: Optional[Mapping[str, str]] = None):
    """The deriver every sync entry point (CLI, daily job, in-app sync) must pass to `sync_all`: None when derive mode is off or
    there is no ledger feed; a StoreError when derive mode is on and the derive store cannot start (the caller then refuses to write
    bank rows directly, see `sync_all`)."""
    if raw is None or not derive_enabled(env):
        return None
    return await make_deriver(store, raw.sink, dsn)


def derive_callable(store: NativeStore, dstore: DeriveStore, sink: RawSink):
    async def deriver(person: str, account_id: str) -> Tuple[int, int]:
        rep = await derive_person(store, dstore, sink, person, apply=True, account_ids=[account_id])
        if rep.ambiguous_refs:
            raise StoreError("derive: ambiguous_account_ref")
        if any(a.refused for a in rep.accounts):
            raise StoreError("derive: needs_review")
        t = rep.totals()
        return t["attach"], t["insert"]
    return deriver


# ── CLI ──────────────────────────────────────────────────────────────────────────────────────────────────────────────

def render(rep: DeriveReport) -> str:
    """Counts and opaque ids only: no amount, description or account number."""
    t = rep.totals()
    lines = [f"{'applied' if rep.applied else 'preview (nothing written)'}: raw_booked={t['raw_booked']} already={t['already']} "
             f"attach={t['attach']} (shifted={t['shifted']}) insert={t['insert']} legacy_only={t['legacy_only']} needs_review={t['needs_review']}",
             f"ambiguous_refs={rep.ambiguous_refs} unmapped_refs={rep.unmapped_refs} accounts_without_ledger={rep.skipped_accounts}"]
    for a in rep.accounts:
        lines.append(f"  {a.account_id}: raw={a.raw_booked} already={a.already} attach={a.attach} insert={a.insert} "
                     f"legacy_only={a.legacy_only} needs_review={a.needs_review}{' REFUSED' if a.refused else ''}")
    if any(a.refused for a in rep.accounts):
        lines.append("WARNING: an account has records near a legacy-only row of the same amount: NOT written (look, then --allow-needs-review).")
    if rep.ambiguous_refs:
        lines.append("WARNING: a ledger account maps to two active native accounts (a re-link?): its records were NOT derived.")
    return "\n".join(lines)


async def _main(argv: Optional[List[str]] = None) -> int:  # pragma: no cover - thin wrapper
    import argparse
    from . import enabled
    from . import rawcrypto
    from .rawledger import PgRawStore
    from .store import PgStore, dsn_from_env
    ap = argparse.ArgumentParser(prog="python -m finance_agent.native.derive")
    ap.add_argument("action", choices=["preview", "status", "apply"])
    ap.add_argument("--person", action="append", default=[], help="only this person (repeatable); default: everybody with a native account")
    ap.add_argument("--account", action="append", default=[], help="only this native account id (repeatable)")
    ap.add_argument("--allow-needs-review", action="store_true", help="write accounts that have records near a legacy-only row (you looked at preview)")
    args = ap.parse_args(argv)
    if not enabled() or not rawcrypto.raw_enabled():
        print("FINANCE_NATIVE_ENABLED / FINANCE_RAW_ENABLED are off: nothing to do")
        return 0
    if not derive_enabled():
        print("FINANCE_DERIVE_ENABLED is off: nothing to do")
        return 0
    dsn = dsn_from_env()
    store = PgStore(dsn)
    dstore = PgDeriveStore(dsn)
    try:
        await store.ensure_schema()
        rs = PgRawStore(dsn)
        await rs.ensure_schema()
        await dstore.ensure_schema()
        sink = RawSink(rs)
        people = args.person or sorted({a.person for a in await store.accounts()})
        for p in people:
            rep = await derive_person(store, dstore, sink, p, apply=args.action == "apply", account_ids=args.account or None,
                                     allow_needs_review=args.allow_needs_review)
            from .syncjob import ref as opaque
            print(f"person {opaque(p)}\n{render(rep)}")
    except (StoreError, rawcrypto.RawLedgerUnavailable) as e:
        print(f"error: {getattr(e, 'code', '')} {type(e).__name__}: nothing was changed beyond what is reported above")
        return 1
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(asyncio.run(_main()))
