# SPDX-License-Identifier: MPL-2.0
"""Native -> wrapper feed (SPEC §935): keeps the wrapper (Wealthfolio) mode alive when the host workflows are off.

Two outputs, both OFF by default and idempotent:

1. the bank-view rows of aliased wrapper accounts are served from the native store (`wiring.CompositeSource`): nothing is
   written anywhere, gated by `FINANCE_LEGACY_FEED`;
2. the Wealthfolio activities (this module): an UNATTENDED write, gated by `FINANCE_LEGACY_FEED` AND
   `FINANCE_LEGACY_FEED_WF_PUSH` AND a stored per-person opt-in (`grant`), with one audit row per push and a `--dry-run`.

Only movements ON OR AFTER the hard history boundary of the account are ever pushed; no boundary, no push.

Idempotency, in layers (a re-link changes the native account id and so every fingerprint: only the last two survive it):
  a. the ledger `finance.feed_push` (wrapper account, fingerprint);
  b. the fingerprint key carried in the activity's comment, `[eri-feed:<24 hex>]`, found again in Wealthfolio on every run;
  c. a collision check: an activity of the same account, day, type and amount WITHOUT our tag (the old workflow's, or one
     pushed before a re-link) is never duplicated, it is recorded as `collision`;
  d. Wealthfolio's own duplicate verdict (`duplicateOfId`) at import time.

Run: `python -m finance_agent.native.legacy_feed {run [--dry-run] [--person P] | grant --person P | revoke --person P | export --out F}`.
Run it from ONE scheduler entry: two concurrent runs are not locked against each other (the tag scan of the next run repairs it).
"""
from __future__ import annotations

import argparse
import asyncio
import os
import sys
import uuid
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from . import wfexport
from .feedstore import AliasSource, FeedStore, alias_source_from_env, feed_store_from_env
from .store import NativeStore, StoreError

BoundaryFn = Callable[[str], Optional[date]]
DEFAULT_MAX_PUSH = 200


def _on(name: str, env: Optional[Dict[str, str]] = None) -> bool:
    env = os.environ if env is None else env
    return (env.get(name) or "").strip().lower() in ("1", "true", "yes", "on")


def enabled(env: Optional[Dict[str, str]] = None) -> bool:
    """Master switch of the whole feed (the bank-view rows too)."""
    return _on("FINANCE_LEGACY_FEED", env)


def push_enabled(env: Optional[Dict[str, str]] = None) -> bool:
    """The unattended Wealthfolio write: needs the master switch AND its own flag."""
    return enabled(env) and _on("FINANCE_LEGACY_FEED_WF_PUSH", env)


def max_push(env: Optional[Dict[str, str]] = None) -> int:
    env = os.environ if env is None else env
    try:
        return max(1, int((env.get("FINANCE_LEGACY_FEED_MAX_PUSH") or "").strip() or DEFAULT_MAX_PUSH))
    except ValueError:
        return DEFAULT_MAX_PUSH


def default_boundary(native_account_id: str) -> Optional[date]:
    """The hard history boundary of an account, from the history import's `native/boundary.py` (`boundary_for(account_id)`).
    Fails closed: when that module or the date is missing the answer is None, and None means «push nothing, serve nothing»."""
    try:
        from . import boundary  # type: ignore[attr-defined]
        got = boundary.boundary_for(native_account_id)
    except (ImportError, AttributeError, TypeError, ValueError):
        return None
    return got if isinstance(got, date) else None


@dataclass
class Pending:
    wrapper_account: str
    day: date
    activity_type: str
    amount: float
    fingerprint: str


@dataclass
class FeedReport:
    run_id: str = ""
    dry_run: bool = False
    notes: List[str] = field(default_factory=list)          # why an account or the whole run did nothing
    pushed: int = 0
    tagged: int = 0                                         # already in Wealthfolio with our tag: bookkeeping repaired
    collisions: int = 0
    duplicates: int = 0
    failed: int = 0
    deferred: int = 0                                       # over the per-run cap, left for the next run
    would_push: List[Pending] = field(default_factory=list)  # dry run: counts, dates, amounts; never a description


def _day(v: Any) -> Optional[date]:
    try:
        return date.fromisoformat(str(v)[:10])
    except ValueError:
        return None


async def run(store: NativeStore, feed: FeedStore, aliases: AliasSource, wf: Any, today: date, *, dry_run: bool = False,
              boundary_for: BoundaryFn = default_boundary, person: Optional[str] = None, cap: int = DEFAULT_MAX_PUSH,
              env: Optional[Dict[str, str]] = None) -> FeedReport:
    rep = FeedReport(run_id=uuid.uuid4().hex[:12], dry_run=dry_run)
    if not push_enabled(env):
        rep.notes.append("feed off: set FINANCE_LEGACY_FEED and FINANCE_LEGACY_FEED_WF_PUSH to enable the Wealthfolio push")
        return rep
    amap = await aliases.aliases()
    if not amap:
        rep.notes.append("no account alias: nothing to push")
        return rep
    accounts = {a.id: a for a in await store.accounts()}
    budget = cap
    for wid, nid in sorted(amap.items()):
        acct = accounts.get(nid)
        if acct is None:
            rep.notes.append(f"{wid}: native account unknown")
            continue
        if person and acct.person != person:
            continue
        if not await feed.has_optin(acct.person):
            rep.notes.append(f"{wid}: no opt-in for the person")
            continue
        bound = boundary_for(nid)
        if bound is None:
            rep.notes.append(f"{wid}: no history boundary, nothing is pushed")
            continue
        done = await feed.pushed(wid)
        every = await store.transactions([nid], bound, today)
        live = {wfexport.key_of(r["transaction_id"]) for r in every}
        rows = [r for r in every if r["transaction_id"] not in done]
        if not rows:
            continue
        lo = min(r["date"] for r in rows) - timedelta(days=1)
        existing = await wf.activities(account=wid, dal=lo.isoformat(), al=today.isoformat(), limit=3000)
        tagged = {t for t in (wfexport.tag_of(a.get("comment")) for a in existing) if t}
        ours = {str(a.get("id")) for a in existing if wfexport.tag_of(a.get("comment"))}   # accounted for: ours, or matched below
        free: Dict[tuple, List[str]] = {}                           # activities no live native row accounts for: could be the same movement
        for a in existing:                                  # (the old workflow's, or ours from before a re-link: its key is dead)
            d = _day(a.get("date"))
            if d is not None and wfexport.tag_of(a.get("comment")) not in live:
                try:
                    free.setdefault((d, str(a.get("activityType") or "").upper(),
                                     round(abs(float(a.get("amount") or 0)), 2)), []).append(str(a.get("id")))
                except ValueError:
                    pass
        for r in rows:
            fp, key = r["transaction_id"], wfexport.key_of(r["transaction_id"])
            act = wfexport.activity_for(r, wid)
            if key in tagged:
                await _settle(rep, feed, acct.person, wid, fp, "", "tagged", r["date"], dry_run)
                continue
            ck = (r["date"], act["activityType"], act["amount"])
            if free.get(ck):
                ours.add(free[ck].pop())                    # accounted for: not a verdict against the NEXT identical movement
                await _settle(rep, feed, acct.person, wid, fp, "", "collision", r["date"], dry_run)
                continue
            if budget <= 0:
                rep.deferred += 1
                continue
            if dry_run:
                budget -= 1
                rep.would_push.append(Pending(wid, r["date"], act["activityType"], act["amount"], fp))
                continue
            budget -= 1
            try:
                checked = (await wf.check_import(act) or [{}])[0]
                if checked.get("errors") or checked.get("isValid") is False:
                    raise ValueError("refused by the pre-check")
                if checked.get("duplicateOfId") and str(checked["duplicateOfId"]) not in ours:
                    # a "duplicate" of one of OUR activities is a second identical movement of the same day (two coffees):
                    # a real one, it goes in. A duplicate of anything else is Wealthfolio's verdict and is respected.
                    await _settle(rep, feed, acct.person, wid, fp, str(checked["duplicateOfId"]), "duplicate", r["date"], dry_run)
                    continue
                res = await wf.do_import(act)
                done_rows = res.get("persistedRows") or []
                if int((res.get("summary") or {}).get("imported") or 0) < 1 or not done_rows:
                    raise ValueError("not imported (Wealthfolio reported it as a duplicate)"
                                     if int((res.get("summary") or {}).get("duplicates") or 0) else "not imported")
                ours.add(str(done_rows[0].get("activityId") or ""))
            except Exception as e:  # noqa: BLE001 - one bad row or a Wealthfolio outage must not touch the others' bookkeeping
                rep.failed += 1
                await feed.audit(rep.run_id, acct.person, "fail", wid, fp, "", f"{type(e).__name__}")
                if not isinstance(e, ValueError):
                    break                                   # Wealthfolio itself is failing: stop this account, retry next run
                continue
            await _settle(rep, feed, acct.person, wid, fp, str(done_rows[0].get("activityId") or ""), "pushed", r["date"], dry_run)
    return rep


async def _settle(rep: FeedReport, feed: FeedStore, person: str, wid: str, fp: str, activity_id: str, outcome: str,
                  day: date, dry_run: bool) -> None:
    """Count the outcome; unless it is a dry run, record it in the ledger and the audit trail (one audit row per movement)."""
    if outcome == "pushed":
        rep.pushed += 1
    elif outcome == "tagged":
        rep.tagged += 1
    elif outcome == "collision":
        rep.collisions += 1
    else:
        rep.duplicates += 1
    if dry_run:
        return
    await feed.record(wid, fp, activity_id, outcome, day)
    await feed.audit(rep.run_id, person, "push" if outcome == "pushed" else "skip", wid, fp, activity_id, outcome)


async def export(store: NativeStore, aliases: AliasSource, today: date, boundary_for: BoundaryFn = default_boundary) -> str:
    """The aliased accounts' native rows from the boundary on, in the operator's `raw_transactions` shape with the imported flag
    cleared: the rollback tool (hand it back to the old workflow) and a way to inspect what the feed serves."""
    out: List[Dict[str, Any]] = []
    known = {a.id for a in await store.accounts()}
    for wid, nid in sorted((await aliases.aliases()).items()):
        bound = boundary_for(nid)
        if bound is None or nid not in known:
            continue
        out += wfexport.operator_rows(await store.transactions([nid], bound, today), wid)
    return wfexport.to_csv(out)


class WealthfolioOff(StoreError):
    """The wrapper source is switched off (`FINANCE_WEALTHFOLIO_ENABLED=0`). A StoreError, so every CLI that already prints a
    StoreError and exits 2 says "source off" in one line, with no connection attempted."""

    def __init__(self, what: str = ""):
        from ..wfswitch import SOURCE_OFF
        super().__init__((what + ": " if what else "") + SOURCE_OFF)


def wf_from_env(env: Optional[Dict[str, str]] = None) -> Any:
    """The unattended Wealthfolio client: URL in `FINANCE_FEED_WF_URL` (else WEALTHFOLIO_URL), the instance password in the
    file `FINANCE_FEED_WF_PASSWORD_FILE`. Reads go over REST with that password; with the native MCP token bound to the SAME
    instance (FINANCE_WF_MCP_TOKEN_FILE) the import goes through `prepare/commit_activity_import`, as everywhere else."""
    from .. import wfmcp, wfswitch
    from ..wealthfolio import Wealthfolio
    env = os.environ if env is None else env
    if not wfswitch.enabled(env):                # FINANCE_WEALTHFOLIO_ENABLED=0: refuse before any file read or network
        raise WealthfolioOff("the Wealthfolio client")
    base = (env.get("FINANCE_FEED_WF_URL") or env.get("WEALTHFOLIO_URL") or "").strip()
    path = (env.get("FINANCE_FEED_WF_PASSWORD_FILE") or "").strip()
    if not base or not path:
        raise StoreError("FINANCE_FEED_WF_URL and FINANCE_FEED_WF_PASSWORD_FILE are needed for the Wealthfolio push")
    try:
        password = Path(path).read_text(encoding="utf-8").strip()
    except OSError:
        raise StoreError("FINANCE_FEED_WF_PASSWORD_FILE is not readable") from None
    url = wfmcp.native_url(base)
    return Wealthfolio(base, password, mcp=wfmcp.WfMcp(url, wfmcp.token_from_env()) if url else None)


def _print(rep: FeedReport) -> None:
    print(f"run={rep.run_id} dry_run={rep.dry_run} pushed={rep.pushed} tagged={rep.tagged} collisions={rep.collisions} "
          f"duplicates={rep.duplicates} failed={rep.failed} deferred={rep.deferred} would_push={len(rep.would_push)}")
    for n in rep.notes:
        print("note:", n)
    for p in rep.would_push:
        print(f"would push: {p.wrapper_account} {p.day.isoformat()} {p.activity_type} {p.amount:.2f} {p.fingerprint[:8]}")


async def _main(argv: List[str]) -> int:  # pragma: no cover - thin wrapper over run()
    from . import enabled as native_enabled
    ap = argparse.ArgumentParser(prog="legacy_feed")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--dry-run", action="store_true", help="list what would be pushed; write nothing")
    r.add_argument("--person")
    for name in ("grant", "revoke"):
        g = sub.add_parser(name)
        g.add_argument("--person", required=True)
        g.add_argument("--note", default="")
    e = sub.add_parser("export")
    e.add_argument("--out", required=True)
    args = ap.parse_args(argv)
    if not (native_enabled() and enabled()):
        print("FINANCE_NATIVE_ENABLED and FINANCE_LEGACY_FEED must both be on: nothing to do")
        return 0
    from .store import PgStore, dsn_from_env
    store, feed, aliases = PgStore(dsn_from_env()), feed_store_from_env(), alias_source_from_env()
    await feed.ensure_schema()
    if args.cmd in ("grant", "revoke"):
        on = args.cmd == "grant"
        await feed.set_optin(args.person, on, args.note)
        await feed.audit(uuid.uuid4().hex[:12], args.person, args.cmd, detail=args.note)
        print(f"{args.cmd}: {args.person}")
        return 0
    if args.cmd == "export":
        text = await export(store, aliases, date.today())
        fd = os.open(args.out, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        print(f"exported {max(0, text.count(chr(10)) - 1)} rows")
        return 0
    try:
        wf = wf_from_env()
    except WealthfolioOff as e:                  # a switched-off source is a state, not a failure: say so and stop
        print(e)
        return 0
    try:
        rep = await run(store, feed, aliases, wf, date.today(), dry_run=args.dry_run, person=args.person, cap=max_push())
    finally:
        await wf.aclose()
    _print(rep)
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(asyncio.run(_main(sys.argv[1:])))
