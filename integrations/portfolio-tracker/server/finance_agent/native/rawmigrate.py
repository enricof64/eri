# SPDX-License-Identifier: MPL-2.0
"""ERI Finance raw ledger (SPEC §925.3, phase R5): the migration of the host workflow's bank feed (`raw_transactions`) into the
ENCRYPTED native raw ledger, and the parity check that must pass before the source of a person is switched.

* **Read-only source.** The table is read through the same read-only role and vetted statements as `rawdb` (plus three of its own,
  listed in `STATEMENTS`); nothing is ever written back.
* **Idempotent, in batches, resumable.** The unit of work is one *window* = one legacy account x one calendar month = ONE ledger
  transaction (`RawSink.append`). A window never splits a day, so the derived id of identical twins (their rank inside a batch)
  is the same on every run. A cursor file (written atomically AFTER each commit) lists the finished windows; losing it, or a kill
  between the commit and the cursor write, only means the window is planned again and found already present.
* **One legacy row = one sighting.** Each row becomes a sighting of provider `migration:<legacy provider>` (its transaction id
  is kept as the alias; an id that occurs twice in the table is replaced by a derived one, never merged). The original `raw_json`
  is encrypted as the payload. The fuzzy tier is OFF for a migration: the table is already one feed, two different payments of
  the same amount on neighbouring days must never be merged; only an identical (day, amount, text) joins records.
* **Parity.** `parity()` compares source and ledger per account and month: row count, sum of signed cents and an order-independent
  checksum of (day, signed cents, currency), then the monthly totals the wrapper's own cashflow pipeline shows. No description,
  amount of a single row, id or account number appears in a report: counts, sums per month and opaque labels only.

A window with a doubtful row, or that the ledger refuses, stops the run before the cursor moves: nothing is skipped silently.
"""
from __future__ import annotations

import argparse
import asyncio
import dataclasses
import hashlib
import json
import os
import sys
import tempfile
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from .. import cashflow
from . import dedup, rawcrypto
from .rawdb import (LegacyRow, MemoryLegacySource, PgLegacySource, SourceError, STATEMENTS as LEGACY_STATEMENTS, SQL_ACCOUNTS,
                    row_from_dict, windows)
from .rawledger import BatchSpec, MemoryRawStore, PgRawStore, RawInput, RawSink, register_read_statements

PREFIX = "migration:"
BATCH_PROVIDER = PREFIX + "legacy_feed"
ADAPTER = "legacy-feed-1"
MOD = 1 << 61
OUT = sorted(cashflow.OUT_KINDS)

SQL_MIG_ROWS = (
    "SELECT provider, coalesce(enable_banking_acct_id::text, '') AS src_uid, wealthfolio_account_id::text AS account, "
    "coalesce(transaction_id::text, '') AS transaction_id, date, amount, coalesce(currency::text, '') AS currency, "
    "coalesce(description, '') AS description, "
    "coalesce(raw_json->>'activity_type', raw_json->>'activityType', '') AS kind, "
    "coalesce(raw_json->>'entry_reference', '') AS entry_ref, (raw_json IS NOT NULL) AS has_raw, raw_json AS raw "
    "FROM raw_transactions "
    "WHERE wealthfolio_account_id::text = %(account)s AND date >= %(dal)s AND date < %(until)s "
    "ORDER BY date, provider, coalesce(transaction_id::text, ''), amount, coalesce(description, '')"
)
SQL_MIG_DUPS = (
    "SELECT wealthfolio_account_id::text AS account, provider, transaction_id::text AS transaction_id FROM raw_transactions "
    "WHERE transaction_id IS NOT NULL AND transaction_id::text <> '' GROUP BY 1, 2, 3 HAVING count(*) > 1"
)
SQL_MIG_AGG = (
    "SELECT account, to_char(date, 'YYYY-MM') AS month, count(*) AS n, sum(cents) AS cents, "
    "sum(('x' || substr(md5(to_char(date, 'YYYY-MM-DD') || '|' || cents::text || '|' || cur), 1, 15))::bit(60)::bigint::numeric) "
    "%% 2305843009213693952 AS ck FROM (SELECT wealthfolio_account_id::text AS account, date::date AS date, "
    "CASE WHEN upper(coalesce(raw_json->>'activity_type', raw_json->>'activityType', '')) = ANY(%(out)s) "
    "AND round(amount * 100) > 0 THEN -round(amount * 100)::bigint ELSE round(amount * 100)::bigint END AS cents, "
    "coalesce(nullif(upper(trim(currency::text)), ''), 'EUR') AS cur FROM raw_transactions WHERE amount <> 0) x "
    "GROUP BY 1, 2 ORDER BY 1, 2"
)
STATEMENTS = LEGACY_STATEMENTS + (SQL_MIG_ROWS, SQL_MIG_DUPS, SQL_MIG_AGG)

SQL_LEDGER_AGG = (
    "SELECT t.account_ref, to_char(t.booked_at, 'YYYY-MM') AS month, count(*) AS n, sum(round(t.amount * 100)::bigint) AS cents, "
    "sum(('x' || substr(md5(to_char(t.booked_at, 'YYYY-MM-DD') || '|' || round(t.amount * 100)::bigint::text || '|' || "
    "trim(t.currency)), 1, 15))::bit(60)::bigint::numeric) %% 2305843009213693952 AS ck "
    "FROM finance.raw_source s JOIN finance.raw_transaction t ON t.id = s.raw_id WHERE s.person = %(person)s "
    "AND s.provider LIKE 'migration:%%' AND s.status = 'booked' GROUP BY 1, 2 ORDER BY 1, 2"
)
SQL_LEDGER_ROWS = (
    "SELECT t.account_ref, t.booked_at, t.amount, t.currency, t.description, s.provider, s.provider_account_uid, "
    "coalesce(s.source_meta->>'legacy_kind', '') AS kind "
    "FROM finance.raw_source s JOIN finance.raw_transaction t ON t.id = s.raw_id WHERE s.person = %(person)s "
    "AND s.provider LIKE 'migration:%%' AND s.status = 'booked' ORDER BY t.booked_at, s.id"
)


register_read_statements(SQL_LEDGER_AGG, SQL_LEDGER_ROWS)


class MigrationError(Exception):
    """A refusal with a stable code; never a row, an amount, a path of a secret or a DSN."""
    def __init__(self, code: str, message: str = ""):
        super().__init__(message or code)
        self.code = code


# -- the row as the migration sees it ------------------------------------------------------------------------------------

@dataclass(frozen=True)
class MigRow:
    row: LegacyRow
    payload: Any = None                         # the original `raw_json`, None when the table has none

    @property
    def currency(self) -> str:
        return (self.row.currency or "EUR").strip().upper() or "EUR"


def month_key(d: date) -> str:
    return f"{d.year:04d}-{d.month:02d}"


def month_bounds(key: str) -> Tuple[date, date]:
    y, m = int(key[:4]), int(key[5:7])
    return date(y, m, 1), (date(y + 1, 1, 1) if m == 12 else date(y, m + 1, 1))


def hash_part(day: date, cents: int, currency: str) -> int:
    return int(hashlib.md5(f"{day.isoformat()}|{cents}|{currency}".encode()).hexdigest()[:15], 16) & ((1 << 60) - 1)


@dataclass
class Bucket:
    n: int = 0
    cents: int = 0
    ck: int = 0

    def add(self, day: date, cents: int, currency: str) -> None:
        self.n += 1
        self.cents += cents
        self.ck = (self.ck + hash_part(day, cents, currency)) % MOD

    def key(self) -> Tuple[int, int, int]:
        return (self.n, self.cents, self.ck)


# -- sources -------------------------------------------------------------------------------------------------------------

class MemoryMigrationSource(MemoryLegacySource):
    """Rows in memory (tests, rehearsals). `payloads` maps a row index in the constructor list to its raw_json."""

    def __init__(self, rows: Sequence[LegacyRow], payloads: Optional[Dict[int, Any]] = None):
        super().__init__(rows)
        self._payload = {id(r): payloads[i] for i, r in enumerate(rows) if payloads and i in payloads}

    async def mig_rows(self, account: str, dal: date, until: date) -> List[MigRow]:
        return [MigRow(r, self._payload.get(id(r))) for r in await self.rows([account], dal, until)]

    async def duplicate_ids(self) -> set:
        c = Counter((r.account, r.provider, r.transaction_id) for r in self._rows if r.transaction_id)
        return {k for k, n in c.items() if n > 1}

    async def aggregates(self) -> Dict[Tuple[str, str], Tuple[int, int, int]]:
        out: Dict[Tuple[str, str], Bucket] = defaultdict(Bucket)
        for r in self._rows:
            c = r.signed_cents
            if c is not None:
                out[(r.account, month_key(r.day))].add(r.day, c, (r.currency or "EUR").strip().upper() or "EUR")
        return {k: b.key() for k, b in out.items()}

    async def all_rows(self) -> List[LegacyRow]:
        return list(self._rows)


class PgMigrationSource(PgLegacySource):
    """The workflow's table through the read-only role of `rawdb`; the three statements of this module are the only additions."""
    allowed = STATEMENTS

    async def mig_rows(self, account: str, dal: date, until: date) -> List[MigRow]:
        out = []
        for d in await self._run(SQL_MIG_ROWS, {"account": str(account), "dal": dal, "until": until}):
            out.append(MigRow(row_from_dict(d), d.get("raw")))
        return out

    async def duplicate_ids(self) -> set:
        return {(r["account"], r["provider"], r["transaction_id"]) for r in await self._run(SQL_MIG_DUPS, {})}

    async def aggregates(self) -> Dict[Tuple[str, str], Tuple[int, int, int]]:
        return {(r["account"], r["month"]): (int(r["n"]), int(r["cents"]), int(r["ck"] or 0))
                for r in await self._run(SQL_MIG_AGG, {"out": OUT})}

    async def all_rows(self) -> List[LegacyRow]:
        accs = [r["account"] for r in await self.accounts()]
        lo = min((r["first"] for r in await self.accounts()), default=None)
        hi = max((r["last"] for r in await self.accounts()), default=None)
        return [] if lo is None else await self.rows(sorted(set(accs)), lo, date(hi.year + 1, 1, 1))


# -- the operator's account file -----------------------------------------------------------------------------------------

@dataclass(frozen=True)
class AccountSpec:
    legacy_id: str
    key: str = ""                  # stable label the ledger account is derived from (default: `legacy-account:<id>`)
    number_file: str = ""          # optional: a file holding the account's FULL number (0600): the same ref any provider gives

@dataclass(frozen=True)
class Plan:
    person: str
    accounts: Tuple[AccountSpec, ...]

    def sha(self) -> str:
        return hashlib.sha256(json.dumps([self.person, [(a.legacy_id, a.key, bool(a.number_file)) for a in self.accounts]]).encode()).hexdigest()[:16]


def load_plan(path: str) -> Plan:
    """`{"person": "...", "accounts": {"<legacy account id>": {"key": "...", "number_file": "/path"}}}` (both keys optional)."""
    try:
        doc = json.loads(Path(path).read_text(encoding="utf-8"))
        person = str(doc["person"]).strip()
        accs = tuple(AccountSpec(str(k), str((v or {}).get("key") or ""), str((v or {}).get("number_file") or ""))
                     for k, v in sorted(doc["accounts"].items()))
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        raise MigrationError("bad_plan_file", "the plan file must be JSON: {\"person\": ..., \"accounts\": {id: {...}}}") from None
    if not person or not accs:
        raise MigrationError("bad_plan_file", "the plan file needs a person and at least one account")
    return Plan(person, accs)


def _number(spec: AccountSpec) -> str:
    if not spec.number_file:
        return ""
    p = Path(spec.number_file)
    try:
        if p.stat().st_mode & 0o077:
            raise MigrationError("number_file_not_private", "an account number file must not be readable by group or others")
        return p.read_text(encoding="utf-8").strip()
    except OSError:
        raise MigrationError("number_file_unreadable") from None


async def refs_for(sink: RawSink, plan: Plan, *, create: bool = True) -> Dict[str, str]:
    """legacy account id -> ledger `account_ref` (a salted hash: of the full number when a file gives it, else of the label)."""
    return {a.legacy_id: await sink.account_ref(plan.person, _number(a) or a.key or f"legacy-account:{a.legacy_id}", create=create)
            for a in plan.accounts}


# -- the cursor ----------------------------------------------------------------------------------------------------------

class Cursor:
    """The finished windows, in a small JSON file replaced atomically after every commit. It holds window labels, never data."""

    def __init__(self, path: Optional[str], plan_sha: str):
        self.path, self.plan_sha, self.done = path, plan_sha, set()
        if path and Path(path).exists():
            try:
                doc = json.loads(Path(path).read_text(encoding="utf-8"))
                if doc["plan"] != plan_sha:
                    raise MigrationError("cursor_for_another_plan", "this cursor belongs to another account plan: use a new file")
                self.done = set(doc["done"])
            except MigrationError:
                raise
            except (OSError, ValueError, KeyError, TypeError):
                raise MigrationError("cursor_unreadable", "the cursor file is damaged: delete it to plan every window again (safe)") from None

    def has(self, w: str) -> bool:
        return w in self.done

    def mark(self, w: str) -> None:
        self.done.add(w)
        if not self.path:
            return
        d = Path(self.path).resolve().parent
        fd, tmp = tempfile.mkstemp(dir=str(d), prefix=".cursor-")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump({"plan": self.plan_sha, "done": sorted(self.done)}, fh)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, self.path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise


# -- the run -------------------------------------------------------------------------------------------------------------

SQL_FOREIGN = ("SELECT count(*) AS n FROM finance.raw_source WHERE person = %(person)s AND account_ref = %(ref)s "
               "AND provider NOT LIKE 'migration:%%'")


register_read_statements(SQL_FOREIGN)


async def has_native_data(sink: RawSink, person: str, ref: str) -> bool:
    """True when the ledger account already holds a sighting that is not a migration one (a native feed or a statement wrote to it):
    migrating (again) into it could not be matched by content with certainty, so it needs an explicit decision."""
    st = sink.store
    if isinstance(st, MemoryRawStore):
        return any(s["person"] == person and s["account_ref"] == ref and not s["provider"].startswith(PREFIX) for s in st.sources)
    async with st.session(person) as s:
        return int((await s.run(SQL_FOREIGN, {"person": person, "ref": ref}))[0]["n"]) > 0


@dataclass
class RunReport:
    windows_total: int = 0
    windows_done: int = 0
    windows_skipped: int = 0                     # already in the cursor
    rows: int = 0
    new: int = 0
    present: int = 0
    non_cash: int = 0                            # zero-amount rows (securities trades): not cash flow, not migrated (as the wrapper)
    id_collisions: int = 0                       # rows whose legacy id occurs twice: migrated with a derived id
    map_conflicts: int = 0                       # a legacy account id that points at two ledger accounts: left as it was
    accounts: Dict[str, str] = field(default_factory=dict)   # legacy account id -> opaque label of its ledger account
    halted: str = ""                             # "" or the code that stopped the run
    dry_run: bool = True

    def as_dict(self) -> Dict[str, Any]:
        return dataclasses.asdict(self)


def bank_text(m: MigRow) -> Tuple[str, str]:
    """(description, counterparty) the way the bank-feed adapter reads the row's ORIGINAL object, else the table's own column.
    The table's `description` is the workflow's wording; the native adapter will list the same movement with the bank's remittance
    text, and the ledger tells two sources apart by that text. Reading the stored object through the adapter's own parser makes the
    migrated record and the later native download say the same thing, so the overlap week merges instead of duplicating.
    Anything that does not parse falls back to the column (then the merge relies on the fuzzy tier and the person's answers)."""
    raw, r = m.payload, m.row
    if isinstance(raw, dict) and r.provider == "enable_banking" and "transaction_amount" in raw:
        try:
            from .enable_banking import EnableBankingProvider
            t = EnableBankingProvider._tx(r.src_uid, raw, accept=("BOOK", "PDNG"), default="BOOK")
        except Exception:  # noqa: BLE001 - an object the parser cannot read is simply not used
            t = None
        if t is not None and (t.description or t.counterparty):
            return t.description or t.counterparty, t.counterparty
    return r.description, ""


def to_input(m: MigRow, ref: str, dup: set, description: Optional[str] = None) -> Optional[RawInput]:
    r = m.row
    cents = r.signed_cents
    if cents is None:
        return None
    txn = r.transaction_id
    collided = bool(txn) and (r.account, r.provider, txn) in dup
    row = dedup.Row(account_ref=ref, booked_at=r.day, amount=Decimal(cents) / 100, currency=m.currency,
                    description=bank_text(m)[0] if description is None else description, provider=PREFIX + (r.provider or "unknown").lower(),
                    txn_id="" if collided or not txn else txn, status="booked", id_stability=dedup.NONE)
    meta = {"legacy_account": r.account, "legacy_kind": r.kind, "legacy_id_collision": collided, "legacy_has_raw_json": r.has_raw}
    return RawInput(row=row, payload=m.payload, counterparty=bank_text(m)[1], provider_account_uid=r.src_uid, source_meta=meta, adapter_version=ADAPTER)


def source_groups(mig: Sequence[MigRow]) -> List[List[Tuple[MigRow, str]]]:
    """The window's rows split by legacy source (`provider:src_uid`), richest first (the wrapper's own rule in `cashflow.dedupe`: most
    rows, then the live bank feed, then the longest text), each row with the description its fingerprint uses. A row of a later source
    that shares day, signed amount and currency with an unused row of an earlier one is the SAME movement seen twice (what the
    wrapper's view already treats as one): it borrows that row's description, so the ledger joins them as two sightings of one record
    instead of keeping two records. Deterministic and local to the window (a day is never split across windows)."""
    by: Dict[str, List[MigRow]] = defaultdict(list)
    for m in mig:
        by[f"{m.row.provider}:{m.row.src_uid}"].append(m)
    order = sorted(by, key=lambda k: (-len(by[k]), by[k][0].row.provider != "enable_banking", -max(len(x.row.description) for x in by[k]), k))
    pool: Dict[Tuple[date, int, str], List[str]] = defaultdict(list)
    out: List[List[Tuple[MigRow, str]]] = []
    for k in order:
        rows = sorted((m for m in by[k] if m.row.signed_cents is not None),
                      key=lambda m: (m.row.day, m.row.signed_cents, m.row.transaction_id, m.row.description))
        used: Dict[Tuple[date, int, str], int] = defaultdict(int)
        grp: List[Tuple[MigRow, str]] = []
        for m in rows:
            key = (m.row.day, m.row.signed_cents, m.currency)
            earlier = pool.get(key, [])
            i = used[key]
            desc = earlier[i] if i < len(earlier) else bank_text(m)[0]
            used[key] += 1
            grp.append((m, desc))
        for m, desc in grp:                              # only now: rows of the SAME source never borrow from each other (twins)
            pool[(m.row.day, m.row.signed_cents, m.currency)].append(desc)
        out.append(grp)
    return out


async def month_windows(source, account: str) -> List[str]:
    """Calendar months holding at least one row of the account, oldest first."""
    spans = [x for x in await source.accounts() if x["account"] == account]
    if not spans:
        return []
    lo, hi = min(x["first"] for x in spans), max(x["last"] for x in spans)
    out, cur = [], date(lo.year, lo.month, 1)
    while cur <= hi:
        out.append(month_key(cur))
        cur = month_bounds(month_key(cur))[1]
    return out


async def run(sink: RawSink, source, plan: Plan, *, cursor: Optional[Cursor] = None, dry_run: bool = True, actor: str = "",
              limit: Optional[int] = None, after_window: Optional[Callable[[str], None]] = None,
              allow_native_data: bool = False) -> RunReport:
    """Migrates every window not yet in the cursor. `dry_run` plans each window read-only (no key, no batch, no cursor).
    `limit` stops after that many windows (a staged run); `after_window` is called after each committed window (tests, progress)."""
    rep = RunReport(dry_run=dry_run)
    cursor = cursor or Cursor(None, plan.sha())
    refs = await refs_for(sink, plan, create=not dry_run)
    rep.accounts = {k: label(v) for k, v in refs.items()}
    if not allow_native_data:
        for k, v in refs.items():
            if await has_native_data(sink, plan.person, v):
                raise MigrationError("account_has_native_data", f"the ledger account of {k} already holds rows written by a feed or a "
                                     "statement: migrating into it could duplicate them (use --allow-native-data only after reading the runbook)")
    dup = await source.duplicate_ids()
    done_now = 0
    for acc in plan.accounts:
        ref = refs[acc.legacy_id]
        for month in await month_windows(source, acc.legacy_id):
            w = f"{acc.legacy_id}|{month}"
            rep.windows_total += 1
            if cursor.has(w) and not dry_run:
                rep.windows_skipped += 1
                continue
            if limit is not None and done_now >= limit:
                continue
            dal, until = month_bounds(month)
            mig = await source.mig_rows(acc.legacy_id, dal, until)
            groups = source_groups(mig)
            rep.non_cash += len(mig) - sum(len(g) for g in groups)
            rows_in_window = 0
            counts = {"new": 0, "present": 0, "doubtful": 0}
            for grp in groups:
                inputs = [i for i in (to_input(m, ref, dup, d) for m, d in grp) if i is not None]
                rep.id_collisions += sum(1 for i in inputs if i.source_meta["legacy_id_collision"])
                rows_in_window += len(inputs)
                if not inputs:
                    continue
                if dry_run:
                    c = (await sink.preview(plan.person, inputs, fuzzy_days=-1, feed_coverage=False)).counts
                else:
                    c = (await sink.append(plan.person, BatchSpec(BATCH_PROVIDER, "migration", None, dal, until), inputs,
                                           fuzzy_days=-1)).counts
                for k in counts:
                    counts[k] += c[k]
            rep.rows += rows_in_window
            if not rows_in_window:
                if not dry_run:
                    cursor.mark(w)
                continue
            if not dry_run:                      # the workflow's own account ids become aliases of the ledger account (idempotent)
                for prov, uid in sorted({(m.row.provider, m.row.src_uid) for m in mig if m.row.src_uid}):
                    if await sink.map_account(plan.person, prov, uid, ref, actor or plan.person) == "conflict":
                        rep.map_conflicts += 1
            rep.new += counts["new"]
            rep.present += counts["present"]
            if counts["doubtful"]:
                rep.halted = "doubtful_row"
                return rep
            rep.windows_done += 1
            done_now += 1
            if not dry_run:
                cursor.mark(w)
                if after_window:
                    after_window(w)
    if not dry_run and not rep.halted:
        async with sink.store.session(plan.person) as s:
            await s.audit(actor or plan.person, "finance.raw.migration", f"migrate windows={rep.windows_done} new={rep.new} present={rep.present}")
    return rep


# -- parity --------------------------------------------------------------------------------------------------------------

async def ledger_aggregates(sink: RawSink, person: str) -> Dict[Tuple[str, str], Tuple[int, int, int]]:
    """(account_ref, month) -> (migration sightings, sum of the records' signed cents, checksum), read from the ledger."""
    st = sink.store
    if isinstance(st, MemoryRawStore):
        out: Dict[Tuple[str, str], Bucket] = defaultdict(Bucket)
        for s in st.sources:
            if s["person"] == person and s["provider"].startswith(PREFIX) and s["status"] == "booked":
                r = st.records[s["raw_id"]]
                out[(r["account_ref"], month_key(r["booked_at"]))].add(r["booked_at"], r["cents"], r["currency"].strip())
        return {k: b.key() for k, b in out.items()}
    async with st.session(person) as s:
        return {(r["account_ref"], r["month"]): (int(r["n"]), int(r["cents"]), int(r["ck"] or 0))
                for r in await s.run(SQL_LEDGER_AGG, {"person": person})}


async def ledger_rows(sink: RawSink, person: str) -> List[Dict[str, Any]]:
    st = sink.store
    if isinstance(st, MemoryRawStore):
        return [{"account_ref": st.records[s["raw_id"]]["account_ref"], "booked_at": st.records[s["raw_id"]]["booked_at"],
                 "amount": Decimal(st.records[s["raw_id"]]["cents"]) / 100, "currency": st.records[s["raw_id"]]["currency"],
                 "description": st.records[s["raw_id"]]["description"], "provider": s["provider"], "provider_account_uid": s["uid"],
                 "kind": str((s.get("meta") or {}).get("legacy_kind") or "")}
                for s in st.sources if s["person"] == person and s["provider"].startswith(PREFIX) and s["status"] == "booked"]
    async with st.session(person) as s:
        return list(await s.run(SQL_LEDGER_ROWS, {"person": person}))


def wrapper_months(rows: List[Dict[str, Any]], rules: Sequence[Any]) -> Dict[str, Dict[str, float]]:
    """The wrapper's own pipeline (`cashflow.normalize`: signs, currency, the cross-source dedupe, transfer pairing) over rows shaped like
    the workflow table, then its monthly totals. Descriptions are blanked on BOTH sides: the ledger keeps the bank's own wording
    (`bank_text`) and the table the workflow's, so the income / spending / row-count figures are compared, not the category split.
    Both sides carry the activity kind (the ledger keeps the source row's kind as `legacy_kind` in its source meta), so a transfer is a
    transfer on both."""
    txs, _stats = cashflow.normalize(rows, {}, rules)
    by: Dict[str, list] = defaultdict(list)
    for t in txs:
        by[t.mese].append(t)
    return {m: {k: round(v, 2) for k, v in cashflow.totals(ts).items()} | {"n": len(ts)} for m, ts in sorted(by.items())}


@dataclass
class ParityReport:
    accounts: List[Dict[str, Any]]
    totals_months: int
    totals_differences: List[Dict[str, Any]]
    unmapped_ledger_buckets: int
    source_rows: int = 0
    ledger_sightings: int = 0

    @property
    def passed(self) -> bool:
        return (not self.totals_differences and not self.unmapped_ledger_buckets and
                all(a["status"] == "match" for a in self.accounts))

    def as_dict(self) -> Dict[str, Any]:
        bad = [a for a in self.accounts if a["status"] != "match"]
        return {"passed": self.passed, "source_rows": self.source_rows, "ledger_sightings": self.ledger_sightings,
                "buckets": len(self.accounts), "buckets_not_matching": len(bad), "not_matching": bad,
                "wrapper_months_compared": self.totals_months, "wrapper_totals_differences": self.totals_differences,
                "ledger_buckets_outside_the_plan": self.unmapped_ledger_buckets}


def label(x: str) -> str:
    return hashlib.sha256(x.encode()).hexdigest()[:8]


async def parity(sink: RawSink, source, plan: Plan, *, rules: Sequence[Any] = ()) -> ParityReport:
    """Source versus ledger, per account and month, then the wrapper's monthly totals. Read-only on both sides."""
    refs = await refs_for(sink, plan, create=False)
    by_ref = {v: k for k, v in refs.items()}
    src = {k: v for k, v in (await source.aggregates()).items() if k[0] in refs}
    led_all = await ledger_aggregates(sink, plan.person)
    led = {(by_ref[a], m): v for (a, m), v in led_all.items() if a in by_ref}
    outside = sum(1 for (a, _m) in led_all if a not in by_ref)
    buckets = []
    for k in sorted(set(src) | set(led)):
        s, l = src.get(k), led.get(k)
        status = "match" if s == l else ("missing_in_ledger" if l is None else ("extra_in_ledger" if s is None else
                 "count" if s[0] != l[0] else "sum" if s[1] != l[1] else "checksum")) if (s or l) else "match"
        buckets.append({"account": label(k[0]), "month": k[1], "source": {"n": s[0], "cents": s[1]} if s else None,
                        "ledger": {"n": l[0], "cents": l[1]} if l else None, "status": status})
    # what the wrapper's views show: the same pipeline over the source rows and over the ledger's sightings
    src_rows = [r for r in await source.all_rows() if r.account in refs]
    s_rows = [{"wealthfolio_account_id": r.account, "date": r.day, "amount": r.cents / 100, "kind": r.kind, "currency": r.currency,
               "provider": r.provider, "src_uid": r.src_uid, "description": ""} for r in src_rows]
    l_rows = [{"wealthfolio_account_id": by_ref[r["account_ref"]], "date": r["booked_at"], "amount": float(r["amount"]), "kind": str(r.get("kind") or ""),
               "currency": str(r["currency"]).strip(), "provider": str(r["provider"])[len(PREFIX):], "src_uid": r["provider_account_uid"],
               "description": ""} for r in await ledger_rows(sink, plan.person) if r["account_ref"] in by_ref]
    a, b = wrapper_months(s_rows, rules), wrapper_months(l_rows, rules)
    diffs = [{"month": m, "source": a.get(m), "ledger": b.get(m)} for m in sorted(set(a) | set(b)) if a.get(m) != b.get(m)]
    return ParityReport(buckets, len(set(a) | set(b)), diffs, outside, sum(v[0] for v in src.values()), sum(v[0] for v in led.values()))


# -- command line ---------------------------------------------------------------------------------------------------------

def _args(argv: Optional[Sequence[str]]) -> argparse.Namespace:
    ap = argparse.ArgumentParser(prog="python -m finance_agent.native.rawmigrate", description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check", help="verify the read-only role and the columns of the source table, and the ledger key")
    sub.add_parser("accounts", help="list the source accounts (id, provider, row count, date range)")
    for name, h in (("plan", "dry run: what each window would add, writes nothing"), ("run", "migrate (resumable, idempotent)"),
                    ("parity", "source versus ledger per account and month, plus the wrapper's monthly totals"),
                    ("status", "windows finished according to the cursor")):
        s = sub.add_parser(name, help=h)
        s.add_argument("--plan-file", required=True, help="JSON: {\"person\": ..., \"accounts\": {\"<legacy id>\": {\"key\"?, \"number_file\"?}}}")
        s.add_argument("--cursor", help="cursor file (created, replaced atomically after every window)")
        s.add_argument("--json", action="store_true")
        if name == "run":
            s.add_argument("--limit", type=int, help="stop after this many windows (a staged run)")
        if name in ("plan", "run"):
            s.add_argument("--allow-native-data", action="store_true", help="migrate into an account a feed already wrote to (read the runbook first)")
    return ap.parse_args(argv)


def _render(d: Dict[str, Any], as_json: bool) -> str:
    return json.dumps(d, indent=2, default=str) if as_json else "\n".join(f"{k}={v}" for k, v in d.items() if not isinstance(v, (list, dict)))


async def _amain(ns: argparse.Namespace) -> int:  # pragma: no cover - thin wrapper, every part is tested separately
    from . import enabled, rawdb
    from .rawcrypto import RawLedgerUnavailable, raw_enabled
    from .store import StoreError, dsn_from_env as native_dsn
    if not (enabled() and raw_enabled()):
        print("FINANCE_NATIVE_ENABLED and FINANCE_RAW_ENABLED must be on: nothing to do")
        return 2
    legacy_dsn, ndsn = rawdb.dsn_from_env(), native_dsn()
    if rawdb.same_database(legacy_dsn, ndsn):
        print("refused: the source DSN and the native store DSN are the same database/role; the source must be a read-only role")
        return 2
    source = PgMigrationSource(legacy_dsn)
    try:
        if ns.cmd == "check":
            await source.check()
            rawcrypto.load_master()
            print("ok: read-only role, required columns, ledger key readable")
            return 0
        if ns.cmd == "accounts":
            for r in await source.accounts():
                print(f"{r['account']}\t{r['provider']}\t{r['n']}\t{r['first']}\t{r['last']}")
            return 0
        plan = load_plan(ns.plan_file)
        store = PgRawStore(ndsn)
        sink = RawSink(store)
        if ns.cmd == "status":
            cur = Cursor(ns.cursor, plan.sha())
            print(f"windows finished: {len(cur.done)}")
            return 0
        if ns.cmd == "parity":
            par = await parity(sink, source, plan, rules=cashflow.load_rules(dict(os.environ)))
            print(_render(par.as_dict(), ns.json))
            return 0 if par.passed else 1
        if ns.cmd == "run":
            await store.ensure_schema()
        rep = await run(sink, source, plan, cursor=Cursor(ns.cursor, plan.sha()), dry_run=(ns.cmd == "plan"),
                        limit=getattr(ns, "limit", None), allow_native_data=getattr(ns, "allow_native_data", False))
        print(_render(rep.as_dict(), ns.json))
        return 0 if not rep.halted else 1
    except (MigrationError, SourceError, StoreError, RawLedgerUnavailable, OSError, ValueError) as e:
        print(f"refused: {getattr(e, 'code', type(e).__name__)}: {e if isinstance(e, (MigrationError, SourceError)) else ''}".rstrip(": "))
        return 2


def main(argv: Optional[Sequence[str]] = None) -> int:  # pragma: no cover
    return asyncio.run(_amain(_args(argv)))


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
