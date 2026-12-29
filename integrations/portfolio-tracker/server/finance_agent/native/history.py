# SPDX-License-Identifier: MPL-2.0
"""History import from the host workflow's `raw_transactions` table into the native store, and the parity report
(SPEC §934). `python -m finance_agent.native.history {accounts|alias|check|preview|commit|parity|purge-duplicates}`.

Design (PLAN D3): history is imported strictly BEFORE a hard boundary date, the native feed runs from it; the two are never
merged. Rows go straight into `finance.transaction` with `source = 'legacy:<provider>'` and a fingerprint derived from the
workflow's own transaction id, so a second run adds nothing (the store's `UNIQUE (account_id, fingerprint)`). A later phase
may add ledger sightings; this slice does not touch the raw ledger.

`preview` writes nothing and prints counts only; `commit` recomputes the plan and applies exactly the `new` rows, refusing when
the counts differ from the ones the operator passes back (`--expect-new`, `--expect-doubtful`). Nothing here prints a
description, a counterparty or a transaction id.
"""
from __future__ import annotations

import abc
import argparse
import asyncio
import hashlib
import json
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from . import parity as P
from . import boundary as B
from .boundary import Boundary, BoundaryError
from .model import FeedTransaction, StoredAccount, fingerprint
from .rawdb import LegacyRow, SourceError
from .store import NativeStore, StoreError

SYSTEM = "wealthfolio"       # the workflow's `wealthfolio_account_id` IS the wrapper account id (also read by the feed, slice D)
KINDS = {"DEPOSIT", "WITHDRAWAL", "TRANSFER_OUT", "FEE", "TAX"}       # never BUY/SELL (model.FeedTransaction.kind)
SQL_ALIAS_LIST = "SELECT ref, person, account_id FROM finance.account_alias WHERE system = %(system)s AND person = %(person)s"
SQL_ALIAS_SET = (
    "INSERT INTO finance.account_alias (system, ref, person, account_id) VALUES (%(system)s, %(ref)s, %(person)s, %(account_id)s) "
    "ON CONFLICT (system, ref) DO UPDATE SET account_id = EXCLUDED.account_id WHERE finance.account_alias.person = EXCLUDED.person"
)
SCHEMA_FILE = Path(__file__).with_name("schema_hist.sql")


class HistoryError(Exception):
    """A refusal with a message that is safe to print (no row content)."""


# ── account aliases ─────────────────────────────────────────────────────────

class AliasStore(abc.ABC):
    @abc.abstractmethod
    async def ensure_schema(self) -> None: ...

    @abc.abstractmethod
    async def aliases(self, person: str) -> Dict[str, str]:
        """legacy account id -> native account id, for this person."""

    @abc.abstractmethod
    async def set(self, person: str, ref: str, account_id: str) -> None: ...


class MemoryAliasStore(AliasStore):
    def __init__(self) -> None:
        self._m: Dict[Tuple[str, str], str] = {}

    async def ensure_schema(self) -> None:
        return None

    async def aliases(self, person: str) -> Dict[str, str]:
        return {r: a for (p, r), a in self._m.items() if p == person}

    async def set(self, person: str, ref: str, account_id: str) -> None:
        self._m[(person, ref)] = account_id


class PgAliasStore(AliasStore):
    """Rides on a `PgStore` connection (the OWNER role of the finance schema); only the two vetted statements."""

    def __init__(self, store: Any):
        self.store = store

    async def _exec(self, sql: str, params: Optional[Dict[str, Any]], fetch: bool) -> List[Dict[str, Any]]:
        conn = await self.store._connect()
        try:
            async with conn.cursor() as cur:
                if params is None:
                    await cur.execute(sql)
                else:
                    await cur.execute(sql, params)
                rows = list(await cur.fetchall()) if fetch else []
            await conn.commit()
            return rows
        except Exception as e:  # noqa: BLE001
            await conn.rollback()
            raise StoreError(f"alias store failed ({type(e).__name__})") from None
        finally:
            await conn.close()

    async def ensure_schema(self) -> None:
        await self._exec(SCHEMA_FILE.read_text(encoding="utf-8"), None, False)

    async def aliases(self, person: str) -> Dict[str, str]:
        rows = await self._exec(SQL_ALIAS_LIST, {"system": SYSTEM, "person": person}, True)
        return {r["ref"]: r["account_id"] for r in rows}

    async def set(self, person: str, ref: str, account_id: str) -> None:
        await self._exec(SQL_ALIAS_SET, {"system": SYSTEM, "ref": ref, "person": person, "account_id": account_id}, False)


# ── the plan ────────────────────────────────────────────────────────────────

def legacy_fingerprint(account_id: str, provider: str, transaction_id: str) -> str:
    return hashlib.sha256(f"legacy|{account_id}|{provider}|{transaction_id}".encode("utf-8")).hexdigest()[:32]


@dataclass
class AccountPlan:
    legacy_account: str
    account_id: str = ""
    rows: int = 0                       # legacy rows before the boundary
    present: int = 0                    # already in the store (a previous run)
    new: int = 0
    doubtful: int = 0                   # same (provider, id) twice in one account: not imported, never merged
    not_cash: int = 0                   # zero-amount rows (securities trades): not cash flow
    without_raw_json: int = 0
    without_id: int = 0                 # imported with a content fingerprint instead of the workflow's id
    first: str = ""
    last: str = ""
    cross_provider_twins: int = 0       # part of `doubtful`: the same movement from a second provider, left out
    cross_account_ids: int = 0          # same (provider, id) also on another requested account: reported, not merged
    blocked: List[str] = field(default_factory=list)
    new_rows: List[Tuple[str, str, FeedTransaction]] = field(default_factory=list, repr=False)

    def as_dict(self) -> Dict[str, Any]:
        d = {k: v for k, v in self.__dict__.items() if k != "new_rows"}
        d["range"] = [self.first, self.last]
        del d["first"], d["last"]
        return d


@dataclass
class Plan:
    boundary: str
    person: str
    accounts: List[AccountPlan]
    unmapped: List[str]

    @property
    def new(self) -> int:
        return sum(a.new for a in self.accounts)

    @property
    def doubtful(self) -> int:
        return sum(a.doubtful for a in self.accounts)

    @property
    def sha(self) -> str:
        h = hashlib.sha256(self.boundary.encode())
        for a in sorted(self.accounts, key=lambda x: x.legacy_account):
            h.update(f"|{a.legacy_account}>{a.account_id}".encode())
            for fp, _, _ in sorted(a.new_rows, key=lambda x: x[0]):
                h.update(fp.encode())
        return h.hexdigest()[:16]

    @property
    def refusals(self) -> List[str]:
        out = [f"legacy account {u} has no alias (history alias set)" for u in self.unmapped]
        out += [f"{a.legacy_account}: {b}" for a in self.accounts for b in a.blocked]
        return out

    def as_dict(self) -> Dict[str, Any]:
        return {"boundary": self.boundary, "person": self.person, "new": self.new, "doubtful": self.doubtful,
                "present": sum(a.present for a in self.accounts), "plan_sha": self.sha, "unmapped": self.unmapped,
                "refusals": self.refusals, "accounts": [a.as_dict() for a in self.accounts]}


def _feed(row: LegacyRow, cents: int, account: StoredAccount, fp: str) -> FeedTransaction:
    return FeedTransaction(account_uid=row.src_uid, booked_at=row.day, amount=cents / 100, currency=row.currency or account.currency,
                           description=row.description, kind=row.kind.upper() if row.kind.upper() in KINDS else "", fingerprint=fp)


def _hold_back_cross_provider_twins(ap: AccountPlan) -> None:
    """The same movement reported by two providers (same account, day, signed amount and currency) would be imported twice, and the
    raw ledger later collapses it into ONE record, leaving a `legacy_only` duplicate behind. Like the ledger dedupe (a multiset:
    one provider never lists a movement twice), only the provider with the most rows for that key is imported; the other
    providers' rows are reported as `doubtful` and left out. Rows of one provider are never touched."""
    groups: Dict[Tuple[date, float, str], List[Tuple[str, str, FeedTransaction]]] = defaultdict(list)
    for item in ap.new_rows:
        t = item[2]
        groups[(t.booked_at, round(t.amount, 2), t.currency)].append(item)
    drop: set = set()
    for items in groups.values():
        per: Dict[str, List[Tuple[str, str, FeedTransaction]]] = defaultdict(list)
        for item in items:
            per[item[1]].append(item)
        if len(per) < 2:
            continue
        keep = max(sorted(per), key=lambda p: len(per[p]))
        drop.update(item[0] for p, lst in per.items() if p != keep for item in lst)
    if drop:
        ap.new_rows = [i for i in ap.new_rows if i[0] not in drop]
        ap.new -= len(drop)
        ap.doubtful += len(drop)
        ap.cross_provider_twins += len(drop)


async def build_plan(source: Any, store: NativeStore, aliases: AliasStore, person: str, boundary: Boundary,
                     legacy_accounts: Sequence[str]) -> Plan:
    if not legacy_accounts:
        raise HistoryError("name at least one legacy account (--account); list them with `history accounts`")
    amap = await aliases.aliases(person)
    mine = {a.id: a for a in await store.accounts(person)}
    unmapped = [r for r in legacy_accounts if amap.get(r) not in mine]
    todo = [r for r in legacy_accounts if r not in unmapped]
    rows = await source.rows(todo, date(1900, 1, 1), boundary.day) if todo else []
    by_acct: Dict[str, List[LegacyRow]] = defaultdict(list)
    for r in rows:
        if boundary.is_history(r.day):              # belt and braces: the SQL already filters
            by_acct[r.account].append(r)
    ids_on: Dict[Tuple[str, str], set] = defaultdict(set)
    for r in rows:
        if r.transaction_id:
            ids_on[(r.provider, r.transaction_id)].add(r.account)
    plans = []
    for ref in todo:
        acct = mine[amap[ref]]
        ap = AccountPlan(legacy_account=ref, account_id=acct.id)
        existing = await store.transactions([acct.id], date(1900, 1, 1), date(2999, 12, 31))
        have = {e["transaction_id"] for e in existing}
        if any(not str(e.get("provider") or "").startswith("legacy:") and boundary.is_history(e["date"]) for e in existing):
            ap.blocked.append("the native store already holds feed rows before the boundary (they would be on both sides)")
        if any(str(e.get("provider") or "").startswith("legacy:") and boundary.is_native(e["date"]) for e in existing):
            ap.blocked.append("imported history exists on or after the boundary (an earlier run used a later boundary)")
        rec = B.boundary_for(acct.id)
        if rec is not None and rec != boundary.day:
            ap.blocked.append("a different boundary is already recorded for this account")
        seen_ids: set = set()
        ranks: Counter = Counter()
        lst = by_acct.get(ref, [])
        ap.rows = len(lst)
        if lst:
            ap.first, ap.last = min(r.day for r in lst).isoformat(), max(r.day for r in lst).isoformat()
        for r in lst:
            ap.without_raw_json += 0 if r.has_raw else 1
            cents = r.signed_cents
            if cents is None:
                ap.not_cash += 1
                continue
            if r.transaction_id:
                key = (r.provider, r.transaction_id)
                if len(ids_on[key]) > 1:
                    ap.cross_account_ids += 1
                if key in seen_ids:
                    ap.doubtful += 1
                    continue
                seen_ids.add(key)
                fp = legacy_fingerprint(acct.id, r.provider, r.transaction_id)
            else:
                ap.without_id += 1
                k = (r.day, cents, " ".join(r.description.upper().split()))
                fp = fingerprint(f"legacy:{acct.id}", r.day, cents / 100, r.description, ranks[k])
                ranks[k] += 1
            if fp in have:
                ap.present += 1
                continue
            ap.new += 1
            ap.new_rows.append((fp, r.provider or "unknown", _feed(r, cents, acct, fp)))
        _hold_back_cross_provider_twins(ap)
        plans.append(ap)
    return Plan(boundary.day.isoformat(), person, plans, unmapped)


async def commit(store: NativeStore, plan: Plan, expect_new: Optional[int], expect_doubtful: Optional[int]) -> Dict[str, Any]:
    if plan.refusals:
        raise HistoryError("refused: " + "; ".join(plan.refusals))
    if not B._path():
        raise HistoryError(f"{B.ENV_FILE} is not set: the boundary must be recorded for the native -> wrapper feed")
    if expect_new is None or expect_doubtful is None:
        raise HistoryError("commit needs --expect-new and --expect-doubtful, copied from a preview")
    if (expect_new, expect_doubtful) != (plan.new, plan.doubtful):
        raise HistoryError(f"the plan changed since the preview (now new={plan.new} doubtful={plan.doubtful}): run the preview again")
    added = dup = 0
    for ap in plan.accounts:
        by_source: Dict[str, List[FeedTransaction]] = defaultdict(list)
        for _, provider, t in ap.new_rows:
            by_source["legacy:" + provider].append(t)
        for source, rows in sorted(by_source.items()):
            n, d = await store.add_transactions(ap.account_id, source, rows)
            added, dup = added + n, dup + d
    if (added, dup) != (plan.new, 0):
        raise HistoryError(f"the store reports added={added} duplicates={dup} against a plan of new={plan.new}: check the dump before going on")
    recorded = 0
    for ap in plan.accounts:                       # recorded on every successful run, so a re-run keeps it
        B.set_boundary(ap.account_id, Boundary.parse(plan.boundary).day)
        recorded += 1
    return {"added": added, "plan_sha": plan.sha, "boundaries_recorded": recorded}


# ── parity ──────────────────────────────────────────────────────────────────

async def run_parity(source: Any, store: NativeStore, aliases: AliasStore, person: str, boundary: Boundary, dal: date, al: date,
                     legacy_accounts: Sequence[str], tolerance_days: int, signoff: Dict[str, str]) -> P.Report:
    amap = await aliases.aliases(person)
    refs = list(legacy_accounts) or sorted(amap)
    mine = {a.id for a in await store.accounts(person)}
    unmapped = [r for r in refs if amap.get(r) not in mine]
    todo = [r for r in refs if r not in unmapped]
    legacy: Dict[str, List[P.SideRow]] = {}
    native: Dict[str, List[P.SideRow]] = {}
    if todo:
        for r in await source.rows(todo, dal, al + timedelta(days=1)):
            c = r.signed_cents
            if c is not None:
                legacy.setdefault(amap[r.account], []).append(P.SideRow(r.day, c, r.transaction_id, r.entry_ref))
        for ref in todo:
            native[amap[ref]] = P.native_side(await store.transactions([amap[ref]], dal, al))
        for ref in todo:
            legacy.setdefault(amap[ref], [])
    return P.build_report(boundary, (dal, al), legacy, native, unmapped, tolerance_days, signoff)


# ── command line ────────────────────────────────────────────────────────────

def _args(argv: Optional[Sequence[str]]) -> argparse.Namespace:
    ap = argparse.ArgumentParser(prog="python -m finance_agent.native.history", description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("accounts", help="list the legacy accounts (id, provider, row count, date range)")
    sub.add_parser("check", help="verify the read-only role and the columns of the legacy table")
    a = sub.add_parser("alias", help="map a legacy account id to a native account")
    a.add_argument("action", choices=["set", "list"])
    a.add_argument("--person", required=True)
    a.add_argument("ref", nargs="?")
    a.add_argument("account_id", nargs="?")
    pd = sub.add_parser("purge-duplicates", help="delete imported rows that are provable duplicates of a ledger-linked row (dry run by default)")
    pd.add_argument("--person", required=True)
    pd.add_argument("--account", action="append", default=[], help="NATIVE account id (repeatable)")
    mode = pd.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="the default: count only")
    mode.add_argument("--apply", action="store_true", help="delete; needs --dump-confirmed")
    pd.add_argument("--include-same-source", action="store_true", help="also match twins of the SAME provider (may be genuine pairs)")
    pd.add_argument("--dump-confirmed", help="path of a fresh, existing dump (required with --apply)")
    at = sub.add_parser("annul-feed-twins", help="annul direct feed rows that are the same movement as a ledger copy (reversible, dry run by default)")
    at.add_argument("--person", required=True)
    at.add_argument("--account", action="append", default=[], help="NATIVE account id (repeatable)")
    atm = at.add_mutually_exclusive_group()
    atm.add_argument("--dry-run", action="store_true", help="the default: count only")
    atm.add_argument("--apply", action="store_true", help="annul; needs --dump-confirmed")
    at.add_argument("--include-review-band", action="store_true", help="also the pairs whose text is only similar (a person looked at them)")
    at.add_argument("--dump-confirmed", help="path of a fresh, existing dump (required with --apply)")
    rt = sub.add_parser("restore-feed-twins", help="put back the rows of one annul batch")
    rt.add_argument("--person", required=True)
    rt.add_argument("--account", action="append", default=[], help="NATIVE account id (repeatable)")
    rt.add_argument("--batch", required=True)
    for name in ("preview", "commit", "parity"):
        s = sub.add_parser(name)
        s.add_argument("--person", required=True)
        s.add_argument("--boundary", required=True, help="YYYY-MM-DD: history is strictly before it")
        s.add_argument("--account", action="append", default=[], help="legacy account id (repeatable)")
        s.add_argument("--json", action="store_true")
        if name == "commit":
            s.add_argument("--expect-new", type=int)
            s.add_argument("--expect-doubtful", type=int)
        if name == "parity":
            s.add_argument("--from", dest="dal", required=True)
            s.add_argument("--to", dest="al", help="default: today")
            s.add_argument("--tolerance-days", type=int, default=P.TOLERANCE_DAYS)
            s.add_argument("--signoff", help="JSON file {difference id: note}")
            s.add_argument("--full", action="store_true", help="every day, not only the days that differ (JSON)")
    return ap.parse_args(argv)


async def _amain(ns: argparse.Namespace) -> int:  # pragma: no cover - thin wrapper, parts tested separately
    from . import enabled
    from . import rawdb
    from .store import PgStore, dsn_from_env as native_dsn
    if not enabled():
        print("FINANCE_NATIVE_ENABLED is off: nothing to do")
        return 2
    if ns.cmd == "purge-duplicates":                  # native store only: no legacy database involved
        from . import history_purge as HP
        try:
            store = PgStore(native_dsn())
            await store.ensure_schema()
            mine = [a.id for a in await store.accounts(ns.person)]
            res = await HP.purge_duplicates(HP.PgPurgeStore(store), ns.person, ns.account, mine, apply=ns.apply,
                                            include_same_source=ns.include_same_source, dump_confirmed=ns.dump_confirmed)
        except (HP.PurgeError, StoreError) as e:
            print(f"refused: {e}")
            return 2
        for r in res:
            print(r.line())
        print(f"mode={'apply' if ns.apply else 'dry-run'} candidates={sum(r.candidates for r in res)} "
              f"matched={sum(r.matched for r in res)} deleted={sum(r.deleted for r in res)}")
        return 0
    if ns.cmd in ("annul-feed-twins", "restore-feed-twins"):
        from . import history_purge as HP
        from . import twin_repair as TR
        try:
            store = PgStore(native_dsn())
            await store.ensure_schema()
            mine = [a.id for a in await store.accounts(ns.person)]
            if ns.cmd == "restore-feed-twins":
                n = await TR.restore_batch(TR.PgRepairStore(store), ns.person, ns.account, mine, ns.batch)
                print(f"restored={n}")
                return 0
            batch, res = await TR.annul_feed_twins(TR.PgRepairStore(store), ns.person, ns.account, mine, apply=ns.apply,
                                                   include_review_band=ns.include_review_band, dump_confirmed=ns.dump_confirmed)
        except (HP.PurgeError, StoreError) as e:
            print(f"refused: {e}")
            return 2
        for r in res:
            print(r.line())
        print(f"mode={'apply' if ns.apply else 'dry-run'} candidates={sum(r.candidates for r in res)} strict={sum(r.strict for r in res)} "
              f"review_band={sum(r.review_band for r in res)} strict_value_cents={sum(r.value_cents for r in res)} "
              f"annulled={sum(r.annulled for r in res)}" + (f" batch={batch}" if ns.apply else ""))
        return 0
    legacy_dsn, ndsn = rawdb.dsn_from_env(), native_dsn()
    if rawdb.same_database(legacy_dsn, ndsn):
        print("refused: the legacy DSN and the native store DSN are the same database/role; the legacy one must be a read-only role")
        return 2
    source = rawdb.PgLegacySource(legacy_dsn)
    try:
        if ns.cmd == "check":
            await source.check()
            print("ok: the role is read-only and the table has the required columns")
            return 0
        if ns.cmd == "accounts":
            for r in await source.accounts():
                print(f"{r['account']}\t{r['provider']}\t{r['n']}\t{r['first']}\t{r['last']}")
            return 0
        store = PgStore(ndsn)
        await store.ensure_schema()
        aliases = PgAliasStore(store)
        await aliases.ensure_schema()
        if ns.cmd == "alias":
            if ns.action == "list":
                for r, a in sorted((await aliases.aliases(ns.person)).items()):
                    print(f"{r}\t{a}")
                return 0
            if not ns.ref or not ns.account_id:
                print("usage: alias set --person P LEGACY_ID NATIVE_ACCOUNT_ID")
                return 2
            if ns.account_id not in {a.id for a in await store.accounts(ns.person)}:
                print("refused: that native account does not exist for this person")
                return 2
            await aliases.set(ns.person, ns.ref, ns.account_id)
            print("ok")
            return 0
        boundary = Boundary.parse(ns.boundary, date.today())
        if ns.cmd == "parity":
            sign = json.loads(Path(ns.signoff).read_text(encoding="utf-8")) if ns.signoff else {}
            rep = await run_parity(source, store, aliases, ns.person, boundary, date.fromisoformat(ns.dal),
                                   date.fromisoformat(ns.al) if ns.al else date.today(), ns.account, ns.tolerance_days, sign)
            print(json.dumps(rep.as_dict(full=ns.full), indent=2) if ns.json else P.render_text(rep))
            return 0 if rep.passed else 1
        plan = await build_plan(source, store, aliases, ns.person, boundary, ns.account)
        if ns.cmd == "preview":
            print(json.dumps(plan.as_dict(), indent=2) if ns.json else
                  f"new={plan.new} doubtful={plan.doubtful} present={sum(a.present for a in plan.accounts)} plan_sha={plan.sha}"
                  + "".join(f"\nrefused: {r}" for r in plan.refusals))
            return 0 if not plan.refusals else 1
        res = await commit(store, plan, ns.expect_new, ns.expect_doubtful)
        print(f"added={res['added']} plan_sha={res['plan_sha']}")
        return 0
    except (HistoryError, SourceError, StoreError, BoundaryError, OSError, ValueError) as e:
        print(f"refused: {e}")
        return 2


def main(argv: Optional[Sequence[str]] = None) -> int:  # pragma: no cover
    return asyncio.run(_amain(_args(argv)))


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
