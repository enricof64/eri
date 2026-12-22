# SPDX-License-Identifier: MPL-2.0
"""Host entry points of the plan layer (SPEC 943.5, 943.13), meant for the same cron that runs the bank sync.

    python -m finance_agent.plan.run match  [--person P] [--dry-run]    re-run the transfer matcher after a sync or an import
    python -m finance_agent.plan.run report [--person P]                the operator's real-data scoring: COUNTS AND SCORES ONLY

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
from . import flags, loaders, transfer_service as S, transfers as T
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
    setting = await __import__("finance_agent.plan.runtime", fromlist=["x"]).person_setting(request, person)
    res = await S.match(person, rows, accts, store, setting, t, S.params_from_env(), apply=not dry)
    bands = Counter("0.90+" if s >= 0.9 else "0.75-0.90" if s >= 0.75 else "0.60-0.75" for s in res.scores)
    return {"pairs": res.pairs, "bands": dict(sorted(bands.items())), "queue": len(res.queue), "auto_linked": len(res.auto_applied),
            "stale": res.stale, "rules_created": res.rules_created, "unallocated_card_settlements": len(res.unallocated)}


async def _main(argv: Optional[List[str]] = None) -> int:  # pragma: no cover - thin wrapper over `match`
    ap = argparse.ArgumentParser(prog="python -m finance_agent.plan.run")
    ap.add_argument("action", choices=["match", "report"])
    ap.add_argument("--person", default="")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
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
