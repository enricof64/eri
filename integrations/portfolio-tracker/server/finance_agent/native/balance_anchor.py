# SPDX-License-Identifier: MPL-2.0
"""The balance fallback: «balance computed from the ledger» for an account whose feed gives no balance (SPEC §904).

A bank that is allowed one call a day spends it on the movements, so `account.balance` stays empty. Instead of a silent zero the person
gives an ANCHOR, the balance at the end of a day (typed, or read from the tool they used before, with its source named), and the
view shows `anchor + the booked movements after that day`, with the anchor's date and source stated.

Precedence in the view (adapter): the feed's own balance, then the wrapper's value of an aliased account, then THIS, then an explicit
«no balance yet» warning. Never a zero that looks like a figure.

Refused (the account shows a warning instead of a number):
* no anchor, or an anchor in the future;
* a movement in another currency than the account's;
* a SUSPECTED DUPLICATE among the movements counted: a direct feed row whose twin the raw ledger already copied (same day, signed
  amount and normalised text, or only similar text). Counting it would double a figure; the person resolves it first (`history
  annul-feed-twins`), then the number appears.
"""
from __future__ import annotations

import abc
import argparse
import asyncio
import sys
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from .store import CONN_OPTIONS, StoreError, dsn_from_env

SCHEMA_FILE = Path(__file__).with_name("schema_anchor.sql")
SOURCES = ("typed", "wealthfolio")
SOURCE_WORDS = {"typed": "a typed balance", "wealthfolio": "the previous tool's balance"}


@dataclass(frozen=True)
class Anchor:
    account_id: str
    amount: float
    as_of: date
    source: str = "typed"
    note: str = ""


@dataclass
class Computed:
    account_id: str
    value: Optional[float]                  # None = refused (see `reason`)
    anchor: Anchor
    moves: int = 0                          # movements counted after the anchor
    last_move: Optional[date] = None
    reason: str = ""                        # why refused: no_anchor_in_range | other_currency | suspected_duplicate
    suspects: int = 0

    @property
    def ok(self) -> bool:
        return self.value is not None

    def label(self, name: str) -> str:
        words = SOURCE_WORDS.get(self.anchor.source, "a balance")
        return (f"{name}: balance computed from the ledger ({words} of {self.anchor.as_of.isoformat()} + {self.moves} "
                f"movement(s) after it)")


def _cents(v: Any) -> int:
    return int((Decimal(str(v)) * 100).to_integral_value())


def suspected_duplicates(rows: Sequence[Dict[str, Any]]) -> int:
    """How many direct feed rows of these movements look like a copy of a ledger (`raw:`) row: same day, signed amount and
    currency, normalised text equal or similar. Same predicate as `history annul-feed-twins` (so the two can never disagree)."""
    from . import twin_repair as TR
    rs = []
    for i, r in enumerate(rows):
        rs.append(TR.Row(i, r["date"], _cents(r["amount"]), str(r.get("currency") or "EUR").strip(), str(r.get("provider") or ""),
                         None, None, str(r.get("transaction_id") or ""), str(r.get("description") or "")))
    res = TR.plan_account("-", rs, {}, include_review_band=False)
    return res.strict + res.review_band


def compute(anchor: Anchor, rows: Sequence[Dict[str, Any]], account_currency: str, today: date) -> Computed:
    """Anchor (end of `anchor.as_of`) + the booked movements dated strictly after it, up to `today`."""
    if anchor.as_of > today:
        return Computed(anchor.account_id, None, anchor, reason="no_anchor_in_range")
    after = [r for r in rows if anchor.as_of < r["date"] <= today]
    if any(str(r.get("currency") or account_currency).strip() != account_currency.strip() for r in after):
        return Computed(anchor.account_id, None, anchor, reason="other_currency")
    sus = suspected_duplicates(after)
    if sus:
        return Computed(anchor.account_id, None, anchor, moves=len(after), reason="suspected_duplicate", suspects=sus)
    cents = _cents(anchor.amount) + sum(_cents(r["amount"]) for r in after)
    return Computed(anchor.account_id, cents / 100.0, anchor, moves=len(after), last_move=max((r["date"] for r in after), default=None))


REFUSALS = {
    "no_anchor_in_range": "the anchor is dated in the future",
    "other_currency": "a movement is in another currency",
    "suspected_duplicate": "a movement looks like a duplicate of one already in the ledger (resolve it first)",
}


# ── stores ─────────────────────────────────────────────────────────────────────────────────────────────────────────

class AnchorStore(abc.ABC):
    @abc.abstractmethod
    async def ensure_schema(self) -> None: ...
    @abc.abstractmethod
    async def anchors(self, account_ids: Sequence[str]) -> Dict[str, Anchor]: ...
    @abc.abstractmethod
    async def put(self, a: Anchor) -> None: ...
    @abc.abstractmethod
    async def clear(self, account_id: str) -> bool: ...


class MemoryAnchorStore(AnchorStore):
    def __init__(self) -> None:
        self.rows: Dict[str, Anchor] = {}

    async def ensure_schema(self) -> None:
        return None

    async def anchors(self, account_ids: Sequence[str]) -> Dict[str, Anchor]:
        return {k: v for k, v in self.rows.items() if k in set(account_ids)}

    async def put(self, a: Anchor) -> None:
        self.rows[a.account_id] = a

    async def clear(self, account_id: str) -> bool:
        return self.rows.pop(account_id, None) is not None


SQL_GET = "SELECT account_id, amount, as_of, source, note FROM finance.balance_anchor WHERE account_id = ANY(%(ids)s)"
SQL_PUT = ("INSERT INTO finance.balance_anchor (account_id, amount, as_of, source, note) VALUES (%(id)s, %(amount)s, %(as_of)s, %(source)s, %(note)s) "
           "ON CONFLICT (account_id) DO UPDATE SET amount = EXCLUDED.amount, as_of = EXCLUDED.as_of, source = EXCLUDED.source, "
           "note = EXCLUDED.note, created_at = now()")
SQL_DEL = "DELETE FROM finance.balance_anchor WHERE account_id = %(id)s"
SQL_AUDIT = "INSERT INTO finance.audit (actor, scope, action) VALUES (%(actor)s, 'finance.balance.anchor', %(action)s)"
STATEMENTS = (SQL_GET, SQL_PUT, SQL_DEL, SQL_AUDIT)


class PgAnchorStore(AnchorStore):
    def __init__(self, dsn: str):
        self.dsn = dsn
        self._ensured = False

    async def _conn(self):
        if not self.dsn:
            raise StoreError("FINANCE_NATIVE_PG_DSN is not set: the native store is not available")
        import psycopg
        from psycopg.rows import dict_row
        try:
            return await psycopg.AsyncConnection.connect(self.dsn, options=CONN_OPTIONS, connect_timeout=8, row_factory=dict_row)
        except Exception as e:  # noqa: BLE001 - never echo the DSN
            raise StoreError(f"the native store is not reachable ({type(e).__name__})") from None

    async def _run(self, steps: List[tuple], fetch: bool = False):
        conn = await self._conn()
        try:
            out = []
            async with conn.cursor() as cur:
                for sql, params in steps:
                    if sql not in STATEMENTS:
                        raise StoreError("statement not allowed")
                    await cur.execute(sql, params)
                    if fetch:
                        out = list(await cur.fetchall())
                    last = cur.rowcount
            await conn.commit()
            return out if fetch else last
        except StoreError:
            await conn.rollback()
            raise
        except Exception as e:  # noqa: BLE001
            await conn.rollback()
            raise StoreError(f"anchor store query failed ({type(e).__name__})") from None
        finally:
            await conn.close()

    async def ensure_schema(self) -> None:
        conn = await self._conn()
        try:
            async with conn.cursor() as cur:
                await cur.execute(SCHEMA_FILE.read_text(encoding="utf-8"))
            await conn.commit()
        except Exception as e:  # noqa: BLE001
            await conn.rollback()
            raise StoreError(f"could not create the anchor schema ({type(e).__name__})") from None
        finally:
            await conn.close()

    async def anchors(self, account_ids: Sequence[str]) -> Dict[str, Anchor]:
        if not account_ids:
            return {}
        if not self._ensured:
            self._ensured = True
            try:
                await self.ensure_schema()
            except StoreError:
                pass
        try:
            rows = await self._run([(SQL_GET, {"ids": list(account_ids)})], fetch=True)
        except StoreError as e:
            if "UndefinedTable" in str(e):
                return {}                                   # the table is not there and this role cannot create it: no anchors
            raise
        return {r["account_id"]: Anchor(r["account_id"], float(r["amount"]), r["as_of"], r["source"], r["note"]) for r in rows}

    async def put(self, a: Anchor) -> None:
        await self._run([(SQL_PUT, {"id": a.account_id, "amount": a.amount, "as_of": a.as_of, "source": a.source, "note": a.note})])

    async def clear(self, account_id: str) -> bool:
        return bool(await self._run([(SQL_DEL, {"id": account_id})]))

    async def audit(self, actor: str, action: str) -> None:
        await self._run([(SQL_AUDIT, {"actor": actor[:80], "action": action[:300]})])


def anchor_source_from_env() -> Optional[AnchorStore]:
    dsn = dsn_from_env()
    return PgAnchorStore(dsn) if dsn else None


# ── command line ───────────────────────────────────────────────────────────────────────────────────────────────────

async def set_anchor(store: AnchorStore, person_accounts: Sequence[str], account_id: str, amount: float, as_of: date, source: str,
                     note: str, today: date) -> Anchor:
    if account_id not in set(person_accounts):
        raise StoreError("not one of this person's accounts")
    if source not in SOURCES:
        raise StoreError("source: " + " | ".join(SOURCES))
    if as_of > today:
        raise StoreError("the anchor date cannot be in the future")
    a = Anchor(account_id, round(float(amount), 2), as_of, source, note[:200])
    await store.put(a)
    return a


async def _main(argv: Optional[Sequence[str]] = None) -> int:  # pragma: no cover - thin wrapper over the functions above
    ap = argparse.ArgumentParser(prog="python -m finance_agent.native.balance_anchor")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("set", "list", "clear"):
        s = sub.add_parser(name)
        s.add_argument("--person", required=True)
        if name != "list":
            s.add_argument("--account", required=True)
        if name == "set":
            s.add_argument("--amount", required=True, type=float, help="the balance at the END of --as-of")
            s.add_argument("--as-of", required=True, help="YYYY-MM-DD")
            s.add_argument("--source", default="typed", choices=SOURCES)
            s.add_argument("--note", default="")
    ns = ap.parse_args(argv)
    from .store import PgStore
    st = PgStore(dsn_from_env())
    await st.ensure_schema()
    mine = [a.id for a in await st.accounts(ns.person)]
    store = PgAnchorStore(dsn_from_env())
    try:
        await store.ensure_schema()
        if ns.cmd == "list":
            for k, v in sorted((await store.anchors(mine)).items()):
                print(f"account={k} as_of={v.as_of.isoformat()} source={v.source}")
            return 0
        if ns.account not in mine:
            print("refused: not one of this person's accounts")
            return 2
        if ns.cmd == "clear":
            print(f"cleared={int(await store.clear(ns.account))}")
            await store.audit(ns.person, f"clear account={ns.account}")
            return 0
        a = await set_anchor(store, mine, ns.account, ns.amount, datetime.strptime(ns.as_of, "%Y-%m-%d").date(), ns.source, ns.note,
                             date.today())
        await store.audit(ns.person, f"set account={a.account_id} as_of={a.as_of.isoformat()} source={a.source}")
        print(f"anchor set: account={a.account_id} as_of={a.as_of.isoformat()} source={a.source}")
        return 0
    except (StoreError, ValueError) as e:
        print(f"refused: {e}")
        return 2


if __name__ == "__main__":  # pragma: no cover
    sys.exit(asyncio.run(_main()))
