# SPDX-License-Identifier: MPL-2.0
"""`history purge-duplicates`: remove imported-history rows that are PROVABLY the same movement as a row already linked to the
raw ledger (the history import wrote both, the ledger dedupe collapsed them into one record).

A candidate is a native row with `source` `legacy:*` and `raw_id IS NULL` (the deriver reports it as `legacy_only`). It is deleted
only when ALL of these hold:
* a twin exists on the SAME account with the same booked day, the SAME SIGNED amount (an outflow of X is never the twin of an
  inflow of X) and the same currency, the twin is `legacy:*` too and carries a `raw_id`;
* the twin has a DIFFERENT `source` (a cross-provider pair), unless `--include-same-source` is passed (two identical movements of
  one provider can be genuine, so the default leaves them alone);
* matching is one to one over a multiset: each candidate consumes exactly one twin, a candidate left without one is untouched;
* the candidate has no category, no manual override, no link, split, allocation or other reference (see `REFERENCE_QUERIES`);
* no row of the same person's OTHER accounts carries the opposite signed amount on that day (a possible transfer between two own
  accounts): the match must be unambiguous.

`--dry-run` is the default and writes nothing. `--apply` needs `--dump-confirmed PATH` (an existing, non-empty, recent file) and runs
in ONE transaction under an advisory lock; the plan is rebuilt inside it. Output is counts only. A re-run deletes 0.
"""
from __future__ import annotations

import abc
import time
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from .store import StoreError

LEGACY_PREFIX = "legacy:"
DUMP_MAX_AGE_SECONDS = 48 * 3600
DUMP_MIN_BYTES = 1024
AUDIT_SCOPE = "finance.history.purge-duplicates"

# what blocks a deletion: any of these tables naming the candidate (by its 12-character movement id or its fingerprint).
# `rule_match` and open/stale category suggestions are NOT here on purpose: they are recomputed results, not a decision.
REFERENCE_QUERIES: Tuple[Tuple[str, str], ...] = (
    ("category_override", "SELECT tx_id AS t FROM finance.category_override WHERE tx_id = ANY(%(ids)s)"),
    ("category_decision", "SELECT tx_id AS t FROM finance.category_suggestion WHERE state IN ('accepted', 'rejected') AND tx_id = ANY(%(ids)s)"),
    ("transfer_link", "SELECT out_tx AS t FROM finance.transfer_link WHERE out_tx = ANY(%(ids)s) "
                      "UNION SELECT in_tx AS t FROM finance.transfer_link WHERE in_tx = ANY(%(ids)s)"),
    ("asset_link", "SELECT target_id AS t FROM finance.asset_link WHERE kind = 'transaction' AND target_id = ANY(%(ids)s)"),
    ("stake_flow", "SELECT tx_id AS t FROM finance.stake_flow WHERE tx_id = ANY(%(ids)s)"),
    ("security_allocation", "SELECT out_tx AS t FROM finance.security_allocation WHERE out_tx = ANY(%(ids)s)"),
    ("income_review", "SELECT tx_id AS t FROM finance.income_review WHERE tx_id = ANY(%(ids)s)"),
    ("expected_occurrence", "SELECT tx_id AS t FROM finance.expected_occurrence WHERE tx_id <> '' AND tx_id = ANY(%(ids)s)"),
    ("side_activity_assign", "SELECT tx_ref AS t FROM finance.side_activity_assign WHERE tx_ref = ANY(%(ids)s)"),
)
SQL_TABLE_EXISTS = "SELECT to_regclass(%(n)s) IS NOT NULL AS ok"
SQL_LOCK = "SELECT pg_advisory_xact_lock(hashtextextended(%(k)s, 934))"
SQL_ROWS = ("SELECT id, booked_at, amount, currency, source, raw_id, category, fingerprint FROM finance.transaction "
            "WHERE account_id = %(account_id)s AND left(source, 7) = 'legacy:' AND amount <> 0 ORDER BY booked_at, id")
SQL_OTHER = ("SELECT DISTINCT booked_at, amount, currency FROM finance.transaction WHERE account_id = ANY(%(others)s) "
             "AND booked_at BETWEEN %(lo)s AND %(hi)s")
SQL_DELETE = ("DELETE FROM finance.transaction WHERE id = ANY(%(ids)s) AND account_id = %(account_id)s AND raw_id IS NULL "
              "AND category IS NULL AND left(source, 7) = 'legacy:'")
SQL_AUDIT = "INSERT INTO finance.audit (actor, scope, action) VALUES (%(actor)s, %(scope)s, %(action)s)"
STATEMENTS = (SQL_TABLE_EXISTS, SQL_LOCK, SQL_ROWS, SQL_OTHER, SQL_DELETE, SQL_AUDIT) + tuple(q for _, q in REFERENCE_QUERIES)


class PurgeError(Exception):
    """A refusal with a message that is safe to print."""


@dataclass(frozen=True)
class Row:
    id: int
    day: date
    cents: int
    currency: str
    source: str
    raw_id: Optional[int]
    category: Optional[str]
    fingerprint: str

    @property
    def refs(self) -> Tuple[str, str]:
        return (self.fingerprint[:12], self.fingerprint)


@dataclass
class AccountPurge:
    account_id: str
    candidates: int = 0
    matched: int = 0
    deleted: int = 0
    skipped: Dict[str, int] = field(default_factory=dict)
    delete_ids: List[int] = field(default_factory=list, repr=False)

    def skip(self, reason: str) -> None:
        self.skipped[reason] = self.skipped.get(reason, 0) + 1

    def line(self) -> str:
        sk = " ".join(f"skipped_{k}={v}" for k, v in sorted(self.skipped.items())) or "skipped=0"
        return f"account={self.account_id} candidates={self.candidates} matched={self.matched} {sk} deleted={self.deleted}"


def plan_account(account_id: str, rows: Sequence[Row], other_keys: Set[Tuple[date, int, str]],
                 referenced: Dict[str, List[str]], include_same_source: bool = False) -> AccountPurge:
    """Pure: which candidate rows of one account are provable duplicates. `other_keys` = (day, signed cents, currency) of the
    person's other accounts; `referenced` maps a movement id (12 characters or fingerprint) to the names of the tables naming it."""
    res = AccountPurge(account_id)
    groups: Dict[Tuple[date, int, str], List[Row]] = defaultdict(list)
    for r in rows:
        groups[(r.day, r.cents, r.currency)].append(r)
    for key in sorted(groups):
        day, cents, currency = key
        members = sorted(groups[key], key=lambda r: r.id)
        cands = [r for r in members if r.raw_id is None]
        twins = [r for r in members if r.raw_id is not None]
        used: Set[int] = set()
        for c in cands:
            res.candidates += 1
            if c.category is not None:
                res.skip("category")
                continue
            if any(ref in referenced for ref in c.refs):
                res.skip("referenced")
                continue
            if (day, -cents, currency) in other_keys:
                res.skip("transfer_suspect")
                continue
            free = [t for t in twins if t.id not in used]
            pool = [t for t in free if t.source != c.source]
            if not pool and include_same_source:
                pool = free
            if not pool:
                if not twins:
                    res.skip("no_twin")
                elif all(t.source == c.source for t in twins) and not include_same_source:
                    res.skip("same_source")
                else:
                    res.skip("surplus")
                continue
            used.add(pool[0].id)
            res.matched += 1
            res.delete_ids.append(c.id)
    return res


def check_dump(path: Optional[str], now: Optional[float] = None) -> str:
    if not path:
        raise PurgeError("--apply needs --dump-confirmed PATH: the path of a fresh dump taken just before")
    p = Path(path)
    if not p.is_file():
        raise PurgeError("--dump-confirmed: no such file (is the backup folder mounted into this container?)")
    st = p.stat()
    if st.st_size < DUMP_MIN_BYTES:
        raise PurgeError("--dump-confirmed: the file is too small to be a dump")
    if (time.time() if now is None else now) - st.st_mtime > DUMP_MAX_AGE_SECONDS:
        raise PurgeError("--dump-confirmed: the dump is older than 48 hours: take a fresh one")
    return p.name


class PurgeStore(abc.ABC):
    @abc.abstractmethod
    async def run(self, person: str, accounts: Sequence[str], person_accounts: Sequence[str], include_same_source: bool,
                  apply: bool, audit_note: str) -> List[AccountPurge]:
        """One transaction: plan every account, delete when `apply`, one audit row when something was deleted."""


class MemoryPurgeStore(PurgeStore):
    """For the tests: `rows` = {account_id: [Row]}, `refs` = {movement id: [table names]}."""

    def __init__(self, rows: Dict[str, List[Row]], refs: Optional[Dict[str, List[str]]] = None,
                 other: Optional[Dict[str, List[Row]]] = None) -> None:
        self.rows = rows
        self.refs = refs or {}
        self.other = other if other is not None else rows       # every row of every account, for the transfer check
        self.audit: List[Tuple[str, str]] = []

    async def run(self, person, accounts, person_accounts, include_same_source, apply, audit_note):
        out: List[AccountPurge] = []
        for a in accounts:
            keys = {(r.day, r.cents, r.currency) for b in person_accounts if b != a for r in self.other.get(b, [])}
            legacy = [r for r in self.rows.get(a, []) if r.source.startswith(LEGACY_PREFIX) and r.cents != 0]
            res = plan_account(a, legacy, keys, self.refs, include_same_source)
            if apply and res.delete_ids:
                gone = set(res.delete_ids)
                self.rows[a] = [r for r in self.rows[a] if r.id not in gone]
                res.deleted = len(gone)
            out.append(res)
        if apply and any(r.deleted for r in out):
            self.audit.append((AUDIT_SCOPE, f"{audit_note} deleted={sum(r.deleted for r in out)}"))
        return out


def _cents(v: Any) -> int:
    return int((Decimal(str(v)) * 100).to_integral_value())


class PgPurgeStore(PurgeStore):
    """Rides on a `PgStore` connection (the owner role of the `finance` schema); only the statements in `STATEMENTS`."""

    def __init__(self, store: Any):
        self.store = store

    async def run(self, person, accounts, person_accounts, include_same_source, apply, audit_note):
        conn = await self.store._connect()
        out: List[AccountPurge] = []
        try:
            async with conn.cursor() as cur:
                await cur.execute(SQL_LOCK, {"k": f"finance.history.purge:{person}"})
                live: List[Tuple[str, str]] = []
                for name, sql in REFERENCE_QUERIES:
                    await cur.execute(SQL_TABLE_EXISTS, {"n": "finance." + _table_of(sql)})
                    if (await cur.fetchone())["ok"]:
                        live.append((name, sql))
                for a in accounts:
                    await cur.execute(SQL_ROWS, {"account_id": a})
                    rows = [Row(r["id"], r["booked_at"], _cents(r["amount"]), str(r["currency"]).strip(), r["source"], r["raw_id"],
                                r["category"], r["fingerprint"]) for r in await cur.fetchall()]
                    keys: Set[Tuple[date, int, str]] = set()
                    others = [b for b in person_accounts if b != a]
                    if rows and others:
                        await cur.execute(SQL_OTHER, {"others": others, "lo": min(r.day for r in rows), "hi": max(r.day for r in rows)})
                        keys = {(r["booked_at"], _cents(r["amount"]), str(r["currency"]).strip()) for r in await cur.fetchall()}
                    ids = sorted({x for r in rows if r.raw_id is None for x in r.refs})
                    referenced: Dict[str, List[str]] = defaultdict(list)
                    for name, sql in live:
                        if ids:
                            await cur.execute(sql, {"ids": ids})
                            for r in await cur.fetchall():
                                referenced[r["t"]].append(name)
                    res = plan_account(a, rows, keys, referenced, include_same_source)
                    if apply and res.delete_ids:
                        await cur.execute(SQL_DELETE, {"ids": res.delete_ids, "account_id": a})
                        if cur.rowcount != len(res.delete_ids):
                            raise PurgeError("the rows changed under the purge: nothing was deleted, run the dry run again")
                        res.deleted = cur.rowcount
                    out.append(res)
                if apply and any(r.deleted for r in out):
                    await cur.execute(SQL_AUDIT, {"actor": person[:80], "scope": AUDIT_SCOPE, "action": f"{audit_note} deleted={sum(r.deleted for r in out)}"[:300]})
            await conn.commit()
        except PurgeError:
            await conn.rollback()
            raise
        except Exception as e:  # noqa: BLE001
            await conn.rollback()
            raise StoreError(f"purge failed ({type(e).__name__})") from None
        finally:
            await conn.close()
        return out


def _table_of(sql: str) -> str:
    return sql.split("FROM finance.", 1)[1].split()[0]


async def purge_duplicates(store: PurgeStore, person: str, accounts: Sequence[str], person_accounts: Sequence[str], *,
                           apply: bool = False, include_same_source: bool = False, dump_confirmed: Optional[str] = None) -> List[AccountPurge]:
    if not accounts:
        raise PurgeError("name at least one native account (--account)")
    foreign = [a for a in accounts if a not in set(person_accounts)]
    if foreign:
        raise PurgeError("an account is not one of this person's native accounts")
    dump_name = check_dump(dump_confirmed) if apply else ""
    note = f"accounts={','.join(accounts)} same_source={'yes' if include_same_source else 'no'} dump={dump_name}"
    res = await store.run(person, list(accounts), list(person_accounts), include_same_source, apply, note)
    return res
