# SPDX-License-Identifier: MPL-2.0
"""Host entry points of the plan layer (SPEC 943.5, 943.13), meant for the same cron that runs the bank sync.

    python -m finance_agent.plan.run match  [--person P] [--dry-run]    re-run the transfer matcher after a sync or an import
    python -m finance_agent.plan.run report [--person P]                the operator's real-data scoring: COUNTS AND SCORES ONLY
    python -m finance_agent.plan.run link   [--person P] [--dry-run] [--horizon-days N]   link own-account transfers after a sync (`sync_link`); also the backfill

`match` does what the screens' on-demand queue does and, for people who turned auto-linking on, stores the auto-links, marks links whose
transaction changed as stale and learns rules. It makes no bank call and no model call. `--dry-run` writes nothing. `report` prints
numbers (pairs by score band, queue size, auto-links, stale, rules): never a merchant, descriptor, account or amount; the owner reads it
and adjusts the thresholds before any flag is turned on."""
from __future__ import annotations

import argparse
import asyncio
import sys
from collections import Counter
from datetime import timedelta
from types import SimpleNamespace
from typing import List, Optional

from ..identity import Caller
from . import flags, loaders, registry, runtime, transfer_service as S, transfers as T
from .settings import PgSettings
from ..native.store import StoreError, dsn_from_env


async def _persons(only: str) -> List[str]:
    st = PgSettings(dsn_from_env())
    await st.ensure_schema()
    people = await st.enabled_persons()
    return [p for p in people if not only or p == only]


async def _one(person: str, dry: bool, request) -> dict:
    from ..view import routes as R
    A = R._A()
    t = A.oggi()
    rows, _stats, _c = await A._load_txs(request, Caller(user=person), t - timedelta(days=T.Params().horizon_days + 30), t)
    store = await loaders.link_store(request)
    accts = await loaders.accounts_of(request, person)
    setting = await runtime.person_setting(request, person)
    res = await S.match(person, rows, accts, store, setting, t, S.params_from_env(), apply=not dry)
    bands = Counter("0.90+" if s >= 0.9 else "0.75-0.90" if s >= 0.75 else "0.60-0.75" for s in res.scores)
    return {"pairs": res.pairs, "bands": dict(sorted(bands.items())), "queue": len(res.queue), "auto_linked": len(res.auto_applied),
            "stale": res.stale, "rules_created": res.rules_created, "unallocated_card_settlements": len(res.unallocated)}


async def _link_one(person: str, dry: bool, request, horizon: int) -> dict:
    from ..view import routes as R
    from . import sync_link
    A = R._A()
    t = A.oggi()
    rows, _stats, _c = await A._load_txs(request, Caller(user=person), t - timedelta(days=horizon + 20), t, overlay=False)     # +20: a competitor of a leg at the old edge is seen
    links = await loaders.link_store(request)
    accts = await loaders.accounts_of(request, person)
    roles = await runtime.store(request, "roles", registry.FACTORIES["roles"])
    rep = await sync_link.link_person(person, rows, accts, links, t, settings_store=PgSettings(dsn_from_env()), roles_store=roles, apply=not dry)
    return {k: v for k, v in vars(rep).items() if isinstance(v, int)}


async def link_all(only: str = "", dry: bool = False, horizon: int = 60) -> int:
    """Link every plan-enabled person's own-account transfers. Counts only. Never raises for one person: a failure is a printed line and a non-zero
    result, so the caller (the bank sync) is never failed by it."""
    from . import sync_link
    if not sync_link.enabled() or not flags.feature("TRANSFERS"):
        print("transfer linking: off (FINANCE_SYNC_LINK_TRANSFERS or FINANCE_PLAN_TRANSFERS): nothing to do")
        return 0
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace()))
    bad = 0
    try:
        people = await _persons(only)
        for i, p in enumerate(people, 1):
            try:
                r = await _link_one(p, dry, request, horizon)
                print(f"transfer links person#{i}: " + " ".join(f"{k}={v}" for k, v in r.items()))
            except Exception as e:  # noqa: BLE001 - one person never stops the others, and the bank sync is already done
                bad += 1
                print(f"transfer links person#{i}: error_{type(e).__name__}")
    except StoreError as e:
        print(f"transfer links: error: {e}")
        return 1
    return 1 if bad else 0


async def _main(argv: Optional[List[str]] = None) -> int:  # pragma: no cover - thin wrapper over `match`
    ap = argparse.ArgumentParser(prog="python -m finance_agent.plan.run")
    ap.add_argument("action", choices=["match", "report", "link"])
    ap.add_argument("--person", default="")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--horizon-days", type=int, default=60, help="link: how far back to read (60 after a sync; 400 for a backfill)")
    a = ap.parse_args(argv)
    if a.action == "link":
        return await link_all(a.person, a.dry_run, max(1, min(a.horizon_days, 800)))
    if not flags.feature("TRANSFERS"):
        print("FINANCE_PLAN_ENABLED / FINANCE_PLAN_TRANSFERS is off: nothing to do")
        return 0
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace()))
    try:
        people = await _persons(a.person)
        for p in people:
            r = await _one(p, a.dry_run or a.action == "report", request)
            label = f"person#{people.index(p) + 1}" if a.action == "report" else p
            print(f"{label}: " + " ".join(f"{k}={v}" for k, v in r.items()))
        if not people:
            print("no person has the plan turned on")
    except StoreError as e:
        print(f"error: {e}")
        return 1
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(asyncio.run(_main()))
