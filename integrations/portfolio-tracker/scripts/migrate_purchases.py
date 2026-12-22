#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Migrate the securities purchases ERI Finance recorded the OLD way (SPEC §877).

Old way: the bank outflow stayed a WITHDRAWAL (the Spending view counts it as spending) and the securities arrived as a TRANSFER_IN whose
comment says «… (id xxxxxxxx)». New way (Wealthfolio's own internal-transfer model): per purchase

  1. POST /utilities/database/backup
  2. POST /activities/import       a BUY replacing the securities TRANSFER_IN: same account, date, symbol, quantity and unit price,
                                   fee = bank outflow - quantity x unit price (accrued interest + rounding), so cost basis = outflow
  3. DELETE /activities/<TRANSFER_IN id>   (the instrument and its price-source binding stay: the BUY reuses the asset)
  4. POST /activities/convert-to-transfer {activityId: <outflow>, counterpartAccountId: <investment account>}
                                   the outflow becomes TRANSFER_OUT, Wealthfolio creates the cash TRANSFER_IN leg, both share a sourceGroupId

DRY RUN BY DEFAULT: it prints every step, writes nothing (it only reads and asks Wealthfolio to validate the BUY). `--apply` writes, one
purchase at a time, only the ids you list with `--ids`.

  WEALTHFOLIO_URL=http://wealthfolio:8088 WEALTHFOLIO_PASSWORD_FILE=~/.wf-pass \\
  python3 integrations/portfolio-tracker/scripts/migrate_purchases.py                    # list the legacy purchases + dry run of each
  python3 integrations/portfolio-tracker/scripts/migrate_purchases.py --ids 1a2b3c4d,5e6f7a8b --apply

Needs the finance-agent dependencies (fastapi, httpx, pydantic): run it where finance-agent runs (e.g. in its container).
Undo of one purchase's conversion: the `riclassifica_trasferimento` tool with verso=WITHDRAWAL (the BUY must be put back by hand), or
restore the backup file the run prints.
"""
import argparse
import asyncio
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "server"))


def secret(name: str) -> str:
    path = os.environ.get(name + "_FILE", "").strip()
    if path:
        return Path(path).expanduser().read_text(encoding="utf-8").strip()
    return os.environ.get(name, "").strip()


async def totals(w) -> str:
    cur = await w.current()
    names = {a["id"]: a.get("name") for a in await w.accounts()}
    rows = [f"  {names.get(x.get('accountId'), x.get('accountId'))}: cash {x.get('cashBalanceBase')}, invested {x.get('investmentMarketValueBase')}"
            for x in cur.get("accounts") or []]
    s = cur.get("summary") or {}
    return "\n".join(rows) + f"\n  TOTAL {s.get('totalValueBase')}"


async def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--ids", default="", help="comma-separated outflow ids (8+ chars) to migrate; empty = discover and list")
    ap.add_argument("--apply", action="store_true", help="really write (needs --ids)")
    ap.add_argument("--no-auth", action="store_true", help="a throwaway instance started with WF_AUTH_REQUIRED=false (no /auth/login)")
    ap.add_argument("--since", default="2020-01-01", help="how far back to look for legacy purchases")
    args = ap.parse_args()
    from finance_agent import app as A, purchases
    from finance_agent.wealthfolio import Wealthfolio
    url, pw = os.environ.get("WEALTHFOLIO_URL", "").strip(), secret("WEALTHFOLIO_PASSWORD")
    if not url:
        sys.exit("WEALTHFOLIO_URL missing")
    if args.no_auth:
        async def _no_login(self):
            return None
        Wealthfolio._ensure = _no_login
    w = Wealthfolio(url, pw)
    text = lambda r: r.body.decode()  # noqa: E731
    try:
        legacy = []
        for t in await w.activities("", ["TRANSFER_IN"], args.since, "", limit=3000):
            if purchases.is_cash(t):
                continue
            for r in purchases.refs(str(t.get("comment") or "")):
                out = await w.find_activity(r)
                if out and purchases.is_plain_outflow(out):
                    legacy.append((out, t))
        ids = [x.strip() for x in args.ids.split(",") if x.strip()]
        print(f"{len(legacy)} legacy purchase(s): a securities TRANSFER_IN whose comment points at a bank outflow still counted as spending\n")
        for out, t in legacy:
            print(f"- outflow {str(out['id'])[:8]} {purchases.day(out)} {out.get('accountName')} {out.get('amount')}  <-  "
                  f"{t.get('activityType')} {str(t['id'])[:8]} {purchases.day(t)} {t.get('assetSymbol')} q.ta {t.get('quantity')} "
                  f"in {t.get('accountName')}")
        if args.apply and not ids:
            sys.exit("--apply needs --ids: list the outflow ids you want migrated")
        todo = ids or [str(o["id"])[:8] for o, _ in legacy]
        print("\nBEFORE\n" + await totals(w))
        for i in todo:
            print(f"\n=== {i} " + ("APPLY" if args.apply else "dry run"))
            print(text(await A.riclassifica_trasferimento(A.RiclassificaIn(id=i, conferma=None if args.apply else False), w=w)))
        if args.apply:
            await asyncio.sleep(5)           # Wealthfolio recalculates valuations in the background
            print("\nAFTER\n" + await totals(w))
            print("\nStill counted as spending:\n" + text(await A.cerca_trasferimenti_mancanti(dal=args.since, al="", limite=40, w=w)))
        else:
            print("\nNothing was written. Re-run with --ids <list> --apply once the plan above is right.")
    finally:
        await w.aclose()
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
