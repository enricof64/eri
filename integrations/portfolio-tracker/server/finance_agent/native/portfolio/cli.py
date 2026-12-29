# SPDX-License-Identifier: MPL-2.0
"""Operator command line of the native portfolio (SPEC 942, slice P3). Read the operator note for the context.

    python -m finance_agent.native.portfolio.cli sync --person NAME [--dry-run] [--max-requests N]
    python -m finance_agent.native.portfolio.cli import preview --person NAME --account ID --file F [--mapping M.json]
    python -m finance_agent.native.portfolio.cli import commit  --person NAME --account ID --file F --plan-id X [--mapping M.json]
    python -m finance_agent.native.portfolio.cli recompute --person NAME [--account ID] [--full]
    python -m finance_agent.native.portfolio.cli instrument add|waiting|choose|map --person NAME ...
    python -m finance_agent.native.portfolio.cli instrument scale --person NAME --instrument ID --value percent|raw|NUMBER
    python -m finance_agent.native.portfolio.cli instrument venue --person NAME --instrument ID --mic MIC [--apply]   (re-key the listing, its prices and coverage; dry run by default; undo = run it again with the old MIC)
    python -m finance_agent.native.portfolio.cli instrument classify --person NAME [--apply] [--redo-auto]   (rule proposals; dry run by default)
    python -m finance_agent.native.portfolio.cli instrument set-class --person NAME --instrument ID [--kind K] [--asset-class C]   (the person's choice)
    python -m finance_agent.native.portfolio.cli activity correct --person NAME --activity-id ID [--day D] [--quantity Q] [--unit-price P] [--fee F] [--dry-run]
    python -m finance_agent.native.portfolio.cli activity void|restore --person NAME --activity-id ID
    python -m finance_agent.native.portfolio.cli quotes preview|commit --person NAME --file F.csv [--kind manual|derived] [--factor X]

Exit codes: 0 done, 1 done with something to look at (bad lines, rows waiting for an instrument, deferred requests), 2 refusal
(the flag is off, no database, no ledger, a file that is not the previewed one). `--dry-run` and `preview` write nothing and
call nothing. Output is counts and opaque ids only: never an instrument, an amount or a description. Everything is off
unless FINANCE_PORTFOLIO_ENABLED (which needs FINANCE_NATIVE_ENABLED).
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from datetime import date
from typing import Any, Callable, Optional, Sequence

from ...market.budget import LedgerUnavailable
from ..store import StoreError, dsn_from_env
from . import importer_roles as ir
from .pricesync import PriceSync, build_pricing_registry
from .recompute import recompute_account, recompute_person
from .store import PgMarketLedger, PgPortfolioStore, PortfolioError, PortfolioStore, portfolio_enabled
from .types import ActivityType

EXIT_OK, EXIT_LOOK, EXIT_REFUSED = 0, 1, 2


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="finance_agent.native.portfolio.cli", description="Native portfolio operations (off by default).")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("sync", help="backfill and update prices and FX through the provider registry")
    s.add_argument("--person", required=True)
    s.add_argument("--dry-run", action="store_true", help="print the planned requests, make none")
    s.add_argument("--max-requests", type=int, default=None)
    s.add_argument("--today", default="")
    i = sub.add_parser("import", help="statement or CSV import with preview then commit")
    i.add_argument("mode", choices=("preview", "commit"))
    i.add_argument("--person", required=True)
    i.add_argument("--account", required=True)
    i.add_argument("--file", required=True)
    i.add_argument("--mapping", default="")
    i.add_argument("--plan-id", default="")
    i.add_argument("--accept-doubtful", default="", help="comma separated fingerprints of doubtful rows to import anyway")
    n = sub.add_parser("instrument", help="create an instrument, list what waits for a decision, choose a listing, map an identifier")
    n.add_argument("action", choices=("add", "waiting", "choose", "map", "scale", "classify", "set-class", "venue"))
    n.add_argument("--person", required=True)
    n.add_argument("--currency", default="")
    n.add_argument("--ticker", default="")
    n.add_argument("--isin", default="")
    n.add_argument("--mic", default="")
    n.add_argument("--name", default="")
    n.add_argument("--kind", default="", help="add: the kind (else proposed from the name); set-class: the person's choice")
    n.add_argument("--asset-class", default="", help="set-class: equity | bond | cash | commodity | crypto | real_estate | mixed | other")
    n.add_argument("--apply", action="store_true", help="classify, venue: store the change (default is a dry run); a manual choice is never touched")
    n.add_argument("--redo-auto", action="store_true", help="classify: also re-propose what a rule classified before")
    n.add_argument("--manual", action="store_true", help="priced by hand: no provider is ever asked")
    n.add_argument("--scheme", default="", help="choose/map: isin | ticker | figi | wealthfolio | provider:<id>")
    n.add_argument("--value", default="", help="choose/map: the identifier; scale: percent | raw | a positive number")
    n.add_argument("--pick", type=int, default=-1, help="choose: the number of the candidate shown by `waiting`")
    n.add_argument("--instrument", default="", help="map, scale: the instrument id")
    c = sub.add_parser("activity", help="operator correction of one activity: correct (a new row that supersedes the old one), void, restore")
    c.add_argument("action", choices=("correct", "void", "restore"))
    c.add_argument("--person", required=True)
    c.add_argument("--activity-id", required=True)
    c.add_argument("--day", default="", help="correct: the new date (YYYY-MM-DD)")
    c.add_argument("--quantity", default="", help="correct: the new quantity")
    c.add_argument("--unit-price", default="", help="correct: the new unit price")
    c.add_argument("--fee", default="", help="correct: the new fee")
    c.add_argument("--dry-run", action="store_true", help="correct: validate and print what would change, write nothing")
    q = sub.add_parser("quotes", help="one-time CSV quote import (date,isin_or_symbol,price,currency): preview, then commit")
    q.add_argument("mode", choices=("preview", "commit"))
    q.add_argument("--person", required=True)
    q.add_argument("--file", required=True)
    q.add_argument("--kind", choices=("manual", "derived"), default="manual")
    q.add_argument("--factor", default="1", help="multiply every price (0.01 turns a percent file into fractions of nominal)")
    r = sub.add_parser("recompute", help="rebuild lots, positions and snapshots")
    r.add_argument("--person", required=True)
    r.add_argument("--account", default="")
    r.add_argument("--full", action="store_true")
    r.add_argument("--today", default="")
    return p


def _today(s: str) -> Optional[date]:
    return date.fromisoformat(s) if s else None


async def run(argv: Sequence[str], *, store: Optional[PortfolioStore] = None, registry: Any = None,
              out: Callable[[str], None] = print, env: Optional[dict] = None) -> int:
    a = _parser().parse_args(list(argv))
    if not portfolio_enabled(env):
        out("refused: the native portfolio is off (FINANCE_PORTFOLIO_ENABLED needs FINANCE_NATIVE_ENABLED)")
        return EXIT_REFUSED
    dsn = dsn_from_env(env)
    if store is None:
        if not dsn:
            out("refused: no native database configured (FINANCE_NATIVE_PG_DSN)")
            return EXIT_REFUSED
        store = PgPortfolioStore(dsn)
    try:
        await store.ensure_schema()                                  # idempotent: the portfolio tables exist before anything uses them
        if a.cmd == "instrument":
            return await _instrument(store, a, out)
        if a.cmd == "activity":
            return await _activity(store, a, out)
        if a.cmd == "sync":
            if registry is None:
                if a.dry_run:
                    from ...market.budget import MemoryMarketLedger
                    registry = build_pricing_registry(MemoryMarketLedger())      # never calls: dry run only plans
                else:
                    if not dsn:
                        out("refused: the market ledger needs the native database")
                        return EXIT_REFUSED
                    registry = build_pricing_registry(PgMarketLedger(dsn), await store.market_settings())
            rep = await PriceSync(store, registry).run(a.person, _today(a.today), dry_run=a.dry_run, max_requests=a.max_requests)
            if a.dry_run:
                for pl in rep.planned:
                    out(f"plan {pl.kind} {pl.start}..{pl.end} providers={','.join(pl.providers) or '-'}")
                out(f"dry run: {len(rep.planned)} request(s) planned, none made")
                return EXIT_OK
            if rep.aborted:
                out(f"refused: {rep.aborted}: no request was made")
                return EXIT_REFUSED
            out(f"sync: ok={rep.count('ok')} no_data={rep.count('no_data')} deferred={rep.count('deferred')} "
                f"stale={rep.count('stale')} failed={rep.count('failed')} unsupported={rep.count('unsupported')} "
                f"skipped={rep.count('skipped')} requests={rep.requests}")
            return EXIT_OK if not (rep.count("deferred") or rep.count("failed") or rep.count("stale")) else EXIT_LOOK
        if a.cmd == "quotes":
            from decimal import Decimal, InvalidOperation
            from . import quotes as qt
            try:
                factor = Decimal(a.factor)
            except InvalidOperation:
                out("refused: the factor is not a number")
                return EXIT_REFUSED
            with open(a.file, "rb") as fh:
                data = fh.read(qt.MAX_BYTES + 1)
            plan = await qt.plan_quotes(store, a.person, data, kind=a.kind, factor=factor)
            summ = plan.summary()
            if a.mode == "commit":
                summ["written"] = await qt.commit_quotes(store, a.person, plan)
            out(json.dumps(summ, sort_keys=True))
            if plan.bad_lines or plan.unknown_lines:
                out("look at line(s): " + ",".join(str(x) for x in sorted(plan.bad_lines + plan.unknown_lines)[:50]))
            return EXIT_LOOK if (plan.bad_lines or plan.unknown_lines) else EXIT_OK
        if a.cmd == "import":
            with open(a.file, "rb") as fh:
                data = fh.read()
            mapping = ir.RoleMapping.from_dict(json.loads(open(a.mapping, encoding="utf-8").read())) if a.mapping else None
            plan = await ir.plan_import(store, a.person, a.account, data, mapping)
            out(json.dumps(plan.summary(), sort_keys=True))
            if a.mode == "preview":
                return EXIT_LOOK if (plan.errors or plan.blocked or plan.doubtful) else EXIT_OK
            if not a.plan_id:
                out("refused: commit needs the plan id printed by the preview (--plan-id)")
                return EXIT_REFUSED
            res = await ir.commit_import(store, a.person, plan, expect_plan_id=a.plan_id,
                                         accept_doubtful=[x for x in a.accept_doubtful.split(",") if x])
            out(json.dumps({"inserted": res.inserted, "already_present": res.already_present, "doubtful_skipped": res.doubtful_skipped,
                            "instruments_created": res.instruments_created}, sort_keys=True))
            return EXIT_LOOK if (plan.errors or plan.blocked or res.doubtful_skipped) else EXIT_OK
        reps = ([await recompute_account(store, a.person, a.account, _today(a.today), full=a.full)] if a.account
                else await recompute_person(store, a.person, _today(a.today), full=a.full))
        for r in reps:
            out(json.dumps({"days": r.days, "lots": r.lots, "disposals": r.disposals, "positions": r.positions,
                            "issues": r.issues, "instruments_without_price": r.no_price, "suspect_prices": r.suspect}, sort_keys=True))
        return EXIT_OK if all(r.clean for r in reps) else EXIT_LOOK
    except (StoreError, ir.RoleError, LedgerUnavailable, OSError, ValueError) as e:
        out(f"refused: {type(e).__name__}: {e}" if not isinstance(e, OSError) else "refused: cannot read a file")
        return EXIT_REFUSED


async def _activity(store: PortfolioStore, a: argparse.Namespace, out: Callable[[str], None]) -> int:
    """The same operations as the person's screen, for an operator without a session. Nothing is deleted: a correction is a new
    row that supersedes the old one, a void is a flag; undo a correction by voiding the NEW id (the old row is live again)."""
    from decimal import Decimal, InvalidOperation
    from . import entry as en
    try:
        if a.action == "void":
            out(json.dumps(await en.void_activity(store, a.person, a.activity_id), sort_keys=True))
            return EXIT_OK
        if a.action == "restore":
            out(json.dumps(await en.restore_activity(store, a.person, a.activity_id), sort_keys=True))
            return EXIT_OK
        old = await store.activity(a.person, a.activity_id)
        if old is None:
            out("refused: unknown activity")
            return EXIT_REFUSED
        ch: dict = {}
        if a.day:
            ch["day"] = date.fromisoformat(a.day)
        for flag, key in (("quantity", "quantity"), ("unit_price", "unit_price"), ("fee", "fee")):
            v = getattr(a, flag)
            if v:
                try:
                    ch[key] = Decimal(v)
                except InvalidOperation:
                    out(f"refused: {flag} is not a number")
                    return EXIT_REFUSED
        if not ch:
            out("refused: nothing to change")
            return EXIT_REFUSED
        if old.type in (ActivityType.BUY, ActivityType.SELL) and ("quantity" in ch or "unit_price" in ch):
            ch.setdefault("amount", Decimal(0))              # a stored total would be stale
        base = dict(account_id=old.account_id, day=old.day, type=old.type, instrument=old.instrument, quantity=old.quantity,
                    unit_price=old.unit_price, amount=old.amount, fee=old.fee, tax=old.tax, currency=old.currency, fx_rate=old.fx_rate,
                    subtype=old.subtype, split_ratio=old.split_ratio, note=old.note, flow=old.flow, pair_id=old.pair_id, rank=0)
        args = en.SupersedeArgs(**{**base, **ch, "replaces": old.id})
        en.require_enabled()
        en.validate(args)
        if a.dry_run:
            out(json.dumps({"dry_run": True, "replaces": old.id, "changes": sorted(ch)}, sort_keys=True))
            return EXIT_OK
        r = await en.supersede_activity(store, a.person, args, created_by="operator")
        out(json.dumps(r, sort_keys=True))
        return EXIT_OK
    except (en.PortfolioError, ValueError) as e:
        out(f"refused: {type(e).__name__}: {str(e)[:160]}")
        return EXIT_REFUSED


async def _instrument(store: PortfolioStore, a: argparse.Namespace, out: Callable[[str], None]) -> int:
    from . import instruments as ins
    if a.action == "add":
        i = await ins.create_instrument(store, a.person, currency=a.currency, name=a.name, isin=a.isin, ticker=a.ticker,
                                        exchange_mic=a.mic, kind="manual" if a.manual else a.kind, quote_mode="manual" if a.manual else "provider")
        out(json.dumps({"instrument": i.id, "listing": i.listing}))
        return EXIT_OK
    if a.action == "waiting":
        rows = await store.unresolved(a.person)
        for n, r in enumerate(rows):
            out(json.dumps({"n": n, "scheme": r["scheme"], "candidates": len(r["candidates"]),
                            "choices": [f"{c.get('symbol', '')} {c.get('exchange', '')}".strip() for c in r["candidates"]]}))
        out(f"{len(rows)} identifier(s) waiting")
        return EXIT_LOOK if rows else EXIT_OK
    if a.action == "choose":
        rows = [r for r in await store.unresolved(a.person) if r["scheme"] == a.scheme and r["value"] == a.value.upper()]
        if not rows or not 0 <= a.pick < len(rows[0]["candidates"]):
            out("refused: nothing waiting under that identifier, or no such candidate (see `instrument waiting`)")
            return EXIT_REFUSED
        c = ins.Candidate(**rows[0]["candidates"][a.pick])
        i = await ins.confirm(store, a.person, a.scheme, a.value, c, currency=a.currency)
        out(json.dumps({"instrument": i.id, "listing": i.listing}))
        return EXIT_OK
    if a.action == "classify":
        rows = await ins.reclassify(store, a.person, apply=a.apply, redo_auto=a.redo_auto)
        for r in rows:
            out(json.dumps({"instrument": r.instrument, "from": [r.old_kind, r.old_class], "to": [r.kind, r.asset_class], "rule": r.rule}))
        out(f"{len(rows)} instrument(s) examined, {sum(r.changes for r in rows)} would change" if not a.apply
            else f"{len(rows)} instrument(s) classified")
        return EXIT_OK
    if a.action == "set-class":
        i = await ins.set_class(store, a.person, a.instrument, kind=a.kind, asset_class=a.asset_class)
        out(json.dumps({"instrument": i.id, "kind": i.kind, "asset_class": i.asset_class, "class_source": i.class_source}))
        return EXIT_OK
    if a.action == "venue":
        try:
            p = await ins.set_venue(store, a.person, a.instrument, a.mic, apply=a.apply)
        except PortfolioError as e:
            out(f"refused: {str(e)[:160]}")
            return EXIT_REFUSED
        out(json.dumps({"instrument": p.instrument, "from": p.old_mic, "to": p.new_mic, "listing_from": p.old_listing,
                        "listing_to": p.new_listing, "prices": p.prices, "coverage": p.coverage,
                        "applied": bool(a.apply and p.changes), "moved": p.moved}, sort_keys=True))
        return EXIT_OK
    if a.action == "scale":
        i = await ins.set_quote_scale(store, a.person, a.instrument, ins.parse_scale(a.value))
        out(json.dumps({"instrument": i.id, "quote_scale": str(i.quote_scale)}))
        return EXIT_OK
    await ins.map_identifier(store, a.person, a.instrument, a.scheme, a.value, a.mic)
    out(json.dumps({"instrument": a.instrument}))
    return EXIT_OK


def main(argv: Optional[Sequence[str]] = None) -> int:
    return asyncio.run(run(list(sys.argv[1:] if argv is None else argv)))


if __name__ == "__main__":
    raise SystemExit(main())
