# SPDX-License-Identifier: MPL-2.0
"""`history annul-feed-twins`: take out of `finance.transaction` the rows a direct feed write put next to the SAME movement the raw
ledger already copied there (`raw:<id>` fingerprint). Before the twin key used the ledger's own description normaliser, a bank that
words a line a little differently from the history import slipped past the check and the movement was counted twice.

This is a repair of the NORMALISED layer only: the raw ledger is never touched (it already holds one record with two sightings).

A candidate is a row with a provider `source` (not `legacy:`, `migration:`, `import:`), no `raw_id` and no `raw:` fingerprint. It is annulled when:
* a twin exists on the SAME account, the same booked day, the SAME SIGNED amount and currency, whose `raw:` fingerprint says the ledger
  put it there, and whose description normalises (`dedup.norm_desc`) to the same text. One to one over a multiset;
* it has no category and no reference from another table (`history_purge.REFERENCE_QUERIES`).
A twin whose text is only SIMILAR (the ledger's «ask» band) is counted as `review_band` and left alone, unless `--include-review-band`
(a person looked at the pair).

Reversible: every annulled row is first copied whole (`to_jsonb`) into `finance.transaction_annulled` under a batch id, then removed;
`--restore BATCH` puts the rows back. `--dry-run` is the default and writes nothing; `--apply` needs `--dump-confirmed PATH` and
runs in ONE transaction under an advisory lock with one audit row. Output is counts only. A re-run annuls 0.
"""
from __future__ import annotations

import secrets
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from . import dedup
from .history_purge import PurgeError, REFERENCE_QUERIES, SQL_AUDIT, SQL_LOCK, SQL_TABLE_EXISTS, _table_of, check_dump
from .store import DERIVED_PREFIX, StoreError

AUDIT_SCOPE = "finance.history.annul-feed-twins"
NOT_FEED = ("legacy:", "migration:", "import:")

SCHEMA = """
CREATE TABLE IF NOT EXISTS finance.transaction_annulled (
  id           bigserial PRIMARY KEY,
  batch        text NOT NULL,
  account_id   text NOT NULL,
  tx_id        bigint NOT NULL,
  row          jsonb NOT NULL,
  reason       text NOT NULL,
  annulled_at  timestamptz NOT NULL DEFAULT now(),
  restored_at  timestamptz
);
CREATE INDEX IF NOT EXISTS transaction_annulled_batch_idx ON finance.transaction_annulled (batch);
"""
SQL_ROWS = ("SELECT id, booked_at, amount, currency, source, raw_id, category, fingerprint, "
            "coalesce(nullif(description, ''), counterparty) AS text FROM finance.transaction WHERE account_id = %(account_id)s "
            "ORDER BY booked_at, id")
SQL_SAVE = ("INSERT INTO finance.transaction_annulled (batch, account_id, tx_id, row, reason) "
            "SELECT %(batch)s, account_id, id, to_jsonb(t), %(reason)s FROM finance.transaction t "
            "WHERE t.id = ANY(%(ids)s) AND t.account_id = %(account_id)s AND t.raw_id IS NULL AND t.category IS NULL")
SQL_DELETE = ("DELETE FROM finance.transaction WHERE id = ANY(%(ids)s) AND account_id = %(account_id)s AND raw_id IS NULL "
              "AND category IS NULL")
SQL_BATCH = "SELECT tx_id, account_id FROM finance.transaction_annulled WHERE batch = %(batch)s AND restored_at IS NULL ORDER BY id"
SQL_RESTORE = ("INSERT INTO finance.transaction SELECT (jsonb_populate_record(NULL::finance.transaction, a.row)).* "
               "FROM finance.transaction_annulled a WHERE a.batch = %(batch)s AND a.restored_at IS NULL "
               "ON CONFLICT DO NOTHING")
SQL_MARK = "UPDATE finance.transaction_annulled SET restored_at = now() WHERE batch = %(batch)s AND restored_at IS NULL"
STATEMENTS = (SCHEMA, SQL_ROWS, SQL_SAVE, SQL_DELETE, SQL_BATCH, SQL_RESTORE, SQL_MARK)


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
    text: str

    @property
    def refs(self) -> Tuple[str, str]:
        return (self.fingerprint[:12], self.fingerprint)


@dataclass
class AccountRepair:
    account_id: str
    candidates: int = 0
    strict: int = 0                 # same normalised text as a ledger copy: provable
    review_band: int = 0            # similar text only: a person decides
    annulled: int = 0
    value_cents: int = 0            # absolute value of the strict twins, for the report
    skipped: Dict[str, int] = field(default_factory=dict)
    ids: List[int] = field(default_factory=list, repr=False)

    def skip(self, reason: str) -> None:
        self.skipped[reason] = self.skipped.get(reason, 0) + 1

    def line(self) -> str:
        sk = " ".join(f"skipped_{k}={v}" for k, v in sorted(self.skipped.items())) or "skipped=0"
        return (f"account={self.account_id} candidates={self.candidates} strict={self.strict} review_band={self.review_band} "
                f"{sk} annulled={self.annulled}")


def is_candidate(r: Row) -> bool:
    return r.raw_id is None and not r.fingerprint.startswith(DERIVED_PREFIX) and not r.source.startswith(NOT_FEED)


def plan_account(account_id: str, rows: Sequence[Row], referenced: Dict[str, List[str]], include_review_band: bool = False) -> AccountRepair:
    """Pure: which rows of one account are twins of a ledger copy."""
    res = AccountRepair(account_id)
    groups: Dict[Tuple[date, int, str], List[Row]] = defaultdict(list)
    for r in rows:
        groups[(r.day, r.cents, r.currency)].append(r)
    for key in sorted(groups):
        members = sorted(groups[key], key=lambda r: r.id)
        cands = [r for r in members if is_candidate(r)]
        twins = [(t, dedup.norm_desc(t.text)) for t in members if t.fingerprint.startswith(DERIVED_PREFIX)]
        if not cands:
            continue
        free = list(twins)
        verdict: Dict[int, str] = {}
        for c in cands:                                   # strict tier first, so a similar line never takes an exact one's twin
            n = dedup.norm_desc(c.text)
            hit = next((t for t in free if t[1] == n), None)
            if hit:
                free.remove(hit)
                verdict[c.id] = "strict"
        for c in cands:
            if c.id in verdict:
                continue
            n = dedup.norm_desc(c.text)
            scored = sorted(((dedup.similarity(n, t[1]), t) for t in free), key=lambda x: -x[0])
            if scored and scored[0][0] >= dedup.ASK_SCORE:
                free.remove(scored[0][1])
                verdict[c.id] = "review"
        for c in cands:
            res.candidates += 1
            v = verdict.get(c.id)
            if v is None:
                res.skip("no_twin")
                continue
            if v == "strict":
                res.strict += 1
                res.value_cents += abs(c.cents)
            else:
                res.review_band += 1
                if not include_review_band:
                    continue
            if c.category is not None:
                res.skip("category")
                continue
            if any(ref in referenced for ref in c.refs):
                res.skip("referenced")
                continue
            res.ids.append(c.id)
    return res


def check_scope(accounts: Sequence[str], person_accounts: Sequence[str]) -> None:
    if not accounts:
        raise PurgeError("name at least one native account (--account)")
    if [a for a in accounts if a not in set(person_accounts)]:
        raise PurgeError("an account is not one of this person's native accounts")


def _cents(v: Any) -> int:
    return int((Decimal(str(v)) * 100).to_integral_value())


class MemoryRepairStore:
    """For the tests: rows per account, the annulled copies and the audit trail are plain lists."""

    def __init__(self, rows: Dict[str, List[Row]], refs: Optional[Dict[str, List[str]]] = None) -> None:
        self.rows, self.refs = rows, refs or {}
        self.annulled: List[Tuple[str, str, Row]] = []     # (batch, account, row)
        self.audit: List[str] = []
        self.restored: Set[str] = set()

    async def run(self, person, accounts, include_review_band, apply, batch, note):
        out = []
        for a in accounts:
            res = plan_account(a, self.rows.get(a, []), self.refs, include_review_band)
            if apply and res.ids:
                gone = set(res.ids)
                self.annulled += [(batch, a, r) for r in self.rows[a] if r.id in gone]
                self.rows[a] = [r for r in self.rows[a] if r.id not in gone]
                res.annulled = len(gone)
            out.append(res)
        if apply and any(r.annulled for r in out):
            self.audit.append(f"{note} batch={batch} annulled={sum(r.annulled for r in out)}")
        return out

    async def restore(self, person, accounts, batch):
        n = 0
        for b, a, r in list(self.annulled):
            if b == batch and a in accounts and (b, r.id) not in self.restored:
                self.rows.setdefault(a, []).append(r)
                self.restored.add((b, r.id))
                n += 1
        if n:
            self.audit.append(f"restore batch={batch} restored={n}")
        return n


class PgRepairStore:
    """Rides on a `PgStore` connection (the owner role of the `finance` schema)."""

    def __init__(self, store: Any):
        self.store = store

    async def run(self, person, accounts, include_review_band, apply, batch, note):
        conn = await self.store._connect()
        out: List[AccountRepair] = []
        try:
            async with conn.cursor() as cur:
                await cur.execute(SQL_LOCK, {"k": f"finance.history.annul:{person}"})
                if apply:
                    await cur.execute(SCHEMA)
                live = []
                for name, sql in REFERENCE_QUERIES:
                    await cur.execute(SQL_TABLE_EXISTS, {"n": "finance." + _table_of(sql)})
                    if (await cur.fetchone())["ok"]:
                        live.append(sql)
                for a in accounts:
                    await cur.execute(SQL_ROWS, {"account_id": a})
                    rows = [Row(r["id"], r["booked_at"], _cents(r["amount"]), str(r["currency"]).strip(), r["source"], r["raw_id"],
                                r["category"], r["fingerprint"], r["text"] or "") for r in await cur.fetchall()]
                    ids = sorted({x for r in rows if is_candidate(r) for x in r.refs})
                    referenced: Dict[str, List[str]] = defaultdict(list)
                    for sql in live:
                        if ids:
                            await cur.execute(sql, {"ids": ids})
                            for r in await cur.fetchall():
                                referenced[r["t"]].append("ref")
                    res = plan_account(a, rows, referenced, include_review_band)
                    if apply and res.ids:
                        await cur.execute(SQL_SAVE, {"batch": batch, "ids": res.ids, "account_id": a,
                                                     "reason": "feed twin of a ledger copy"})
                        if cur.rowcount != len(res.ids):
                            raise PurgeError("the rows changed under the repair: nothing was changed, run the dry run again")
                        await cur.execute(SQL_DELETE, {"ids": res.ids, "account_id": a})
                        if cur.rowcount != len(res.ids):
                            raise PurgeError("the rows changed under the repair: nothing was changed, run the dry run again")
                        res.annulled = cur.rowcount
                    out.append(res)
                if apply and any(r.annulled for r in out):
                    await cur.execute(SQL_AUDIT, {"actor": person[:80], "scope": AUDIT_SCOPE,
                                                  "action": f"{note} batch={batch} annulled={sum(r.annulled for r in out)}"[:300]})
            await conn.commit()
        except PurgeError:
            await conn.rollback()
            raise
        except Exception as e:  # noqa: BLE001
            await conn.rollback()
            raise StoreError(f"repair failed ({type(e).__name__})") from None
        finally:
            await conn.close()
        return out

    async def restore(self, person, accounts, batch):
        conn = await self.store._connect()
        try:
            async with conn.cursor() as cur:
                await cur.execute(SQL_LOCK, {"k": f"finance.history.annul:{person}"})
                await cur.execute(SQL_BATCH, {"batch": batch})
                mine = [r for r in await cur.fetchall() if r["account_id"] in set(accounts)]
                if not mine:
                    return 0
                await cur.execute(SQL_RESTORE, {"batch": batch})
                n = cur.rowcount
                await cur.execute(SQL_MARK, {"batch": batch})
                await cur.execute(SQL_AUDIT, {"actor": person[:80], "scope": AUDIT_SCOPE, "action": f"restore batch={batch} restored={n}"})
            await conn.commit()
            return n
        except Exception as e:  # noqa: BLE001
            await conn.rollback()
            raise StoreError(f"restore failed ({type(e).__name__})") from None
        finally:
            await conn.close()


async def annul_feed_twins(store, person: str, accounts: Sequence[str], person_accounts: Sequence[str], *, apply: bool = False,
                           include_review_band: bool = False, dump_confirmed: Optional[str] = None) -> Tuple[str, List[AccountRepair]]:
    check_scope(accounts, person_accounts)
    dump_name = check_dump(dump_confirmed) if apply else ""
    batch = "twins-" + secrets.token_hex(4)
    note = f"accounts={','.join(accounts)} review_band={'yes' if include_review_band else 'no'} dump={dump_name}"
    return batch, await store.run(person, list(accounts), include_review_band, apply, batch, note)


async def restore_batch(store, person: str, accounts: Sequence[str], person_accounts: Sequence[str], batch: str) -> int:
    check_scope(accounts, person_accounts)
    if not batch.startswith("twins-") or not batch[6:].isalnum():
        raise PurgeError("not a batch id of this command")
    return await store.restore(person, list(accounts), batch)
