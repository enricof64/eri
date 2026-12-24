#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""demo-seed-finance: the invented household's accounts and 18 months of movements, into ERI Finance's NATIVE store.

Runs INSIDE the finance-agent container, next to scripts/demo_world.py (one stream, like demo-seed.py):

    { cat scripts/demo_world.py scripts/demo-seed-finance.py; } | docker compose exec -T finance-agent python - seed [--anchor YYYY-MM-DD]
    { cat scripts/demo_world.py scripts/demo-seed-finance.py; } | docker compose exec -T finance-agent python - status

Needs the native mode (`FINANCE_NATIVE_ENABLED=1`, `FINANCE_NATIVE_PG_DSN_FILE`) and the household in the scopes file.
It uses the same library calls as the statement import of the app (`add_manual_account`, `import_statement`), so every
movement carries the usual fingerprint: running it twice, or after a nightly reset, stores nothing twice. Accounts are
looked up by name before they are created. Only accounts of `demo-*` people are ever created or read.

What it does NOT do (no write path exists in this codebase, said plainly): declare reserves, recurring items or a forecast.
The recurring items are in the statements as repeated movements and the engine derives them from there; `reserves` and
`forecast` of demo_world.py are the figures the review notes quote, not rows.
"""
import asyncio
import datetime
import sys


def _say(msg):
    print("    " + msg)


async def _run(cmd, anchor, reviewer):
    from finance_agent.native import service
    from finance_agent.native.store import PgStore, dsn_from_env
    dsn = dsn_from_env()
    if not dsn:
        _say("STOP: the native finance store is not configured (FINANCE_NATIVE_PG_DSN_FILE).")
        return 2
    store = PgStore(dsn)
    await store.ensure_schema()
    world = build_world(anchor, with_reviewer=reviewer)["finance"]            # noqa: F821 - put in front by the caller
    made = rows = 0
    for acc in world["accounts"]:
        if not acc["person"].startswith("demo-"):
            raise SystemExit("refusing a person that is not a demo account")
        mine = {a.name: a for a in await store.accounts(acc["person"])}
        if cmd == "status":
            _say(f"{acc['name']}: {'present' if acc['name'] in mine else 'missing'}")
            continue
        if acc["name"] in mine:
            a = mine[acc["name"]]
        else:
            a = await service.add_manual_account(store, acc["person"], acc["name"], acc["kind"], "EUR", acc["tipo"],
                                                 acc["titolari"], acc["balance"], anchor)
            made += 1
        res = await service.import_statement(store, acc["person"], a.id, world["csv"][acc["key"]], "csv", dayfirst=False, today=anchor)
        rows += res["inserted"]
        if res["errors"]:
            _say(f"{acc['name']}: {len(res['errors'])} rows refused by the parser, first: {res['errors'][0]}")
    if cmd == "seed":
        _say(f"finance: {made} new accounts, {rows} new movements (18 months, a payslip-like income each month)")
    return 0


def main(argv):
    cmd = argv[0] if argv else "status"
    if cmd not in ("seed", "status"):
        _say("usage: seed | status  [--anchor YYYY-MM-DD] [--reviewer]   (reset: wipe the finance schema of the demo stack, see docs/operate/demo-server.md)")
        return 2
    anchor = datetime.date.today()
    if "--anchor" in argv:
        anchor = datetime.date.fromisoformat(argv[argv.index("--anchor") + 1])
    return asyncio.run(_run(cmd, anchor, "--reviewer" in argv))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
