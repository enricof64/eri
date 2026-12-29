# SPDX-License-Identifier: MPL-2.0
"""Bring the categories you already gave in the wrapper to ERI's learner, as labelled examples (counts only, off by default).

What it does: reads the category assignments of a COPY of the wrapper's database (opened read-only; never the live file), keeps only the
ones **a person chose by hand** (assignments made by the wrapper's own rules are machine output and are never examples), matches each to
a native movement of the same account, day and signed amount, and records one *correction* (merchant key + category, no amount, no
description) per match. The learner (`books/learn.py`) then starts with the history you already did. Nothing else changes: no category is
put on a movement, no rule is created, nothing is written to the wrapper.

Matching: the cash history was imported from the host workflow, not from the wrapper, so there is no shared id. A label is matched on
(native account via the history alias, day, signed amount); identical movements on one day are paired one to one, in order. A label
that finds no movement is counted and skipped. The pairing is therefore as good as that rule: preview first.

Not examples, on purpose: the wrapper's «internal transfer» category (ERI represents a transfer as a link between two movements, not a
category), and labels without a merchant key. Categories keep the wrapper's names; ERI treats an unknown name as a root of the tree.

Safe to repeat: a second commit adds nothing (the stored corrections already cover each pair). `commit --expect-new N` refuses unless the
preview's number is N. Output is counts and a plan hash, never a name, merchant, amount or id.

Off unless `FINANCE_WF_CATEGORY_IMPORT=1` (and the native store is on). `python -m finance_agent.native.wf_categories preview|commit --person P --wf-db FILE`.
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import os
import sqlite3
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from .. import cashflow

TAXONOMIES = ("spending_categories", "income_sources")
OUTFLOW = ("WITHDRAWAL", "TRANSFER_OUT")
INTERNAL_KEYS = ("internal_transfer",)
SQL_LABELS = (
    "SELECT a.account_id, a.activity_type, a.activity_date, a.amount, c.name, c.key, x.source "
    "FROM activity_taxonomy_assignments x "
    "JOIN activities a ON a.id = x.activity_id "
    "JOIN taxonomy_categories c ON c.id = x.category_id "
    "WHERE x.taxonomy_id IN (?, ?) AND a.activity_type IN ('DEPOSIT', 'WITHDRAWAL', 'TRANSFER_IN', 'TRANSFER_OUT')")


class WfCategoryError(Exception):
    """A refusal with a message that is safe to print."""


def enabled(env: Optional[Mapping[str, str]] = None) -> bool:
    e = os.environ if env is None else env
    on = ("1", "true", "yes", "on")
    return (e.get("FINANCE_WF_CATEGORY_IMPORT") or "").strip().lower() in on and \
        (e.get("FINANCE_NATIVE_ENABLED") or "").strip().lower() in on


@dataclass(frozen=True)
class Label:
    account: str            # the wrapper's account id
    day: date
    cents: int              # signed: outflows are negative
    category: str
    origin: str             # "manual" | "rule" | other: only "manual" becomes an example


def read_labels(path: str) -> List[Label]:
    """The assignments of a COPY of the wrapper's database, opened read-only."""
    if not path or not os.path.isfile(path):
        raise WfCategoryError("the wrapper database copy was not found")
    try:
        con = sqlite3.connect("file:" + path + "?mode=ro", uri=True)
        try:
            rows = con.execute(SQL_LABELS, TAXONOMIES).fetchall()
        finally:
            con.close()
    except sqlite3.Error:
        raise WfCategoryError("the wrapper database copy could not be read") from None
    out: List[Label] = []
    for acc, typ, when, amount, name, key, src in rows:
        cents = int((abs(Decimal(str(amount or 0))) * 100).to_integral_value())
        out.append(Label(str(acc), date.fromisoformat(str(when)[:10]), -cents if typ in OUTFLOW else cents,
                         str(name), "internal" if key in INTERNAL_KEYS else str(src or "")))
    return out


def merchant_key(description: str) -> str:
    if not cashflow.fold(description or ""):
        return ""                      # `cashflow.merchant` answers a placeholder for an empty text: that is no merchant
    return cashflow.mkey(cashflow.merchant(description))


@dataclass
class Plan:
    labels: int = 0
    skipped: Counter = None  # type: ignore[assignment]
    matched: int = 0
    examples: Optional[List[Tuple[str, str, date]]] = None      # (key, category, day) to record
    new: int = 0
    present: int = 0

    def as_dict(self) -> Dict[str, Any]:
        return {"labels": self.labels, "skipped": dict(sorted(self.skipped.items())), "matched": self.matched, "new": self.new,
                "present": self.present, "plan_sha": self.sha}

    @property
    def sha(self) -> str:
        body = "|".join(f"{k}|{c}|{d}" for k, c, d in sorted(self.examples or []))
        return hashlib.sha256(body.encode()).hexdigest()[:16]


def build_plan(labels: Sequence[Label], native: Sequence[Mapping[str, Any]], aliases: Mapping[str, str],
               existing: Sequence[Tuple[str, str]]) -> Plan:
    """`native`: rows with `wealthfolio_account_id`, `date`, `amount`, `description` (the shape of `store.transactions`);
    `existing`: the (merchant key, category) pairs already stored as corrections."""
    p = Plan(labels=len(labels), skipped=Counter(), examples=[])
    pool: Dict[Tuple[str, date, int], List[Mapping[str, Any]]] = defaultdict(list)
    for r in native:
        pool[(r["wealthfolio_account_id"], r["date"], int(round(float(r["amount"]) * 100)))].append(r)
    for lb in sorted(labels, key=lambda x: (x.day, x.account, x.cents, x.category)):
        if lb.origin == "internal":
            p.skipped["internal_transfer_category"] += 1
            continue
        if lb.origin != "manual":
            p.skipped["machine_assigned"] += 1
            continue
        acct = aliases.get(lb.account)
        if not acct:
            p.skipped["account_without_alias"] += 1
            continue
        slot = pool.get((acct, lb.day, lb.cents))
        if not slot:
            p.skipped["no_matching_movement"] += 1
            continue
        row = slot.pop(0)
        key = merchant_key(str(row.get("description") or ""))
        if not key:
            p.skipped["no_merchant_key"] += 1
            continue
        p.matched += 1
        p.examples.append((key, lb.category, lb.day))
    have = Counter(existing)
    for pair, n in Counter((k, c) for k, c, _ in p.examples).items():
        p.present += min(n, have[pair])
    p.new = p.matched - p.present
    return p


async def _plan(source_labels: Sequence[Label], store: Any, rules: Any, aliases: Any, person: str) -> Plan:
    amap = await aliases.aliases(person)
    accts = sorted(set(amap.values()))
    native = await store.transactions(accts, date(1990, 1, 1), date(2100, 1, 1)) if accts else []
    corr = [(c.key, c.category) for c in await rules.corrections(person)]
    return build_plan(source_labels, native, amap, corr)


async def commit(plan: Plan, rules: Any, person: str, expect_new: Optional[int], now: Optional[datetime] = None) -> int:
    if expect_new is None or expect_new != plan.new:
        raise WfCategoryError("refused: the number of new examples is not the one you previewed (--expect-new)")
    have = Counter((c.key, c.category) for c in await rules.corrections(person))
    added = 0
    for key, cat, day in sorted(plan.examples or [], key=lambda x: (x[2], x[0], x[1])):
        if have[(key, cat)] > 0:
            have[(key, cat)] -= 1
            continue
        await rules.add_correction(person, key, cat, datetime(day.year, day.month, day.day, tzinfo=timezone.utc))
        added += 1
    return added


def _parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="finance_agent.native.wf_categories", description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("preview", "commit"):
        s = sub.add_parser(name)
        s.add_argument("--person", required=True)
        s.add_argument("--wf-db", required=True, help="a COPY of the wrapper database file (opened read-only)")
        if name == "commit":
            s.add_argument("--expect-new", type=int, required=True)
    return ap


async def run(argv: Sequence[str], *, store: Any = None, rules: Any = None, aliases: Any = None,
              env: Optional[Mapping[str, str]] = None, out: Callable[[str], None] = print) -> int:
    ns = _parser().parse_args(list(argv))
    if not enabled(env):
        out("refused: the category import is off (FINANCE_WF_CATEGORY_IMPORT, with the native store on)")
        return 2
    try:
        if store is None:
            from .store import PgStore, dsn_from_env
            from ..plan.store_rules import PgRuleStore
            from . import history as H
            dsn = dsn_from_env(dict(env) if env is not None else None)
            if not dsn:
                out("refused: no native database configured (FINANCE_NATIVE_PG_DSN)")
                return 2
            store = PgStore(dsn)
            rules = PgRuleStore(dsn)
            aliases = H.PgAliasStore(store)
        await rules.ensure_schema()
        await aliases.ensure_schema()
        plan = await _plan(read_labels(ns.wf_db), store, rules, aliases, ns.person)
        if ns.cmd == "preview":
            d = plan.as_dict()
            out(f"labels={d['labels']} matched={d['matched']} new={d['new']} present={d['present']} "
                f"skipped={d['skipped']} plan_sha={d['plan_sha']}")
            return 0
        added = await commit(plan, rules, ns.person, ns.expect_new)
        out(f"added={added} plan_sha={plan.sha}")
        return 0
    except (WfCategoryError, OSError) as e:
        out(str(e) if isinstance(e, WfCategoryError) else "refused: cannot read a file")
        return 2


def main(argv: Optional[Sequence[str]] = None) -> int:  # pragma: no cover - thin wrapper
    return asyncio.run(run(list(sys.argv[1:] if argv is None else argv)))


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
