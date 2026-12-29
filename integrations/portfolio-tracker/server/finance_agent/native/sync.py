# SPDX-License-Identifier: MPL-2.0
"""The bank-feed sync job (SPEC §904): idempotent, per connection, never throws on one bad bank.

Run it from the host's scheduler: `python -m finance_agent.native.sync` (one pass, exit code 0 even when a bank
failed: the failure is recorded in the freshness ledger, where the Today screen's «action needed» strip reads it).

Idempotent because every movement has a stable fingerprint and the store ignores the ones it has: the window
re-reads the last days on purpose (banks book late), and running the job twice changes nothing.
"""
from __future__ import annotations

import asyncio
import os
import sys
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from typing import Callable, Dict, List, Optional

from .model import Connection, Health, StoredAccount, with_fingerprints
from . import budget
from .providers import (BankFeedProvider, BudgetExceeded, ConnectionPolicy, ConsentExpired, ProviderError, RateLimited, error_code)
from .rawcrypto import RawLedgerUnavailable
from .store import NativeStore, StoreError, drop_derived_twins

OVERLAP_DAYS = 7
FIRST_DAYS = 90
SOON_DAYS = 14


@dataclass
class SyncReport:
    connections: int = 0
    accounts: int = 0
    inserted: int = 0
    skipped: int = 0
    raw_inserted: int = 0         # raw ledger (only with FINANCE_RAW_ENABLED): new records, already present, doubtful
    raw_present: int = 0
    raw_doubtful: int = 0
    derived_inserted: int = 0     # derive mode (FINANCE_DERIVE_ENABLED): rows copied from the ledger into finance.transaction
    derived_attached: int = 0     # ... and existing rows linked to their raw record
    needs_review: int = 0         # accounts whose bank rows wait for a person (derive refused, or the ledger is unsure about rows)
    direct_in_derive: int = 0     # rows written directly while derive mode is on (no ledger path for that account today)
    expired: List[str] = field(default_factory=list)
    errors: List[str] = field(default_factory=list)
    calls: int = 0                                  # bank requests made (SPEC §932: the guard's own count)
    deferred: List[str] = field(default_factory=list)       # accounts left for later by the guard: «<bank> / <account>: <code>»
    planned: List[Dict[str, object]] = field(default_factory=list)   # --dry-run: the calls that WOULD be made


def _raw_error(e: Exception) -> str:
    """One report line for a failing raw ledger: a stable code, never a row, a payload, a key or a path."""
    if isinstance(e, RawLedgerUnavailable):
        return f"raw ledger: {e.code}"
    return "raw ledger: store_unavailable" if isinstance(e, StoreError) else f"raw ledger: error_{type(e).__name__}"


def _now() -> datetime:
    return datetime.now(timezone.utc)


async def sync_connection(store: NativeStore, provider: BankFeedProvider, conn: Connection, accounts: List[StoredAccount],
                          today: date, rep: SyncReport, now: Optional[datetime] = None, raw=None, ledger=None,
                          policy: Optional[ConnectionPolicy] = None, dry_run: bool = False,
                          raw_planned: bool = False, deriver=None) -> None:
    """`raw` is a `rawsync.RawFeed` or None. None (always, with FINANCE_RAW_ENABLED off) is the path of SPEC §904, untouched.

    `ledger` (a `budget.CallLedger`) puts the run under the call guard of SPEC §932: the policy decides which calls an
    account may make today, `provider` must then be a `BudgetedProvider`, and `dry_run` plans without calling anything.
    `ledger=None` is the unguarded path of the existing tests; the host job (`_main`) always passes a ledger.

    `deriver` (derive mode, SPEC §925 C8-a, `FINANCE_DERIVE_ENABLED`) is `async (person, account_id) -> (attached, inserted)`: the
    bank's rows go to the RAW LEDGER first and `finance.transaction` is then COPIED from the ledger; the sync no longer writes
    it directly. If the ledger refuses (no key, store down) the rows are written the old way so a day's download is never lost
    (the next derive attaches them to their raw record, it does not duplicate them). None = the dual write of §925 R3, unchanged."""
    now = now or _now()
    rep.connections += 1
    label = conn.institution_name or conn.id
    mine = [a for a in accounts if a.connection_id == conn.id and a.active]
    if conn.consent_expires_at is not None and conn.consent_expires_at <= now:
        if dry_run:
            rep.deferred.append(f"{label}: consent_expired")
            return
        conn.state, conn.last_error = "expired", "the consent is over: link the bank again"
        await store.save_connection(conn)
        for a in mine:
            await store.save_health(Health(a.id, None, None, conn.consent_expires_at, "expired", conn.last_error))
        rep.expired.append(label)
        return
    guarded = ledger is not None
    policy = policy or ConnectionPolicy()
    synced = deferred = 0
    try:
        for a in mine:
            plan: List[str] = []
            raw_on = False
            have_ref = ""
            if guarded:
                v = await budget.assess(ledger, policy, conn.id, a.source_uid, now)
                if not v.ok:
                    rep.deferred.append(f"{label} / {a.name}: {v.code}")
                    deferred += 1
                    if v.code == "blocked":
                        break                                          # a 429 blocks the whole connection
                    continue
                have_ref = await ledger.account_ref(conn.id, a.source_uid, budget.KIND_RAW_REF)
                if not have_ref and raw is not None and not dry_run:
                    # an adopted session never made the `details` call: the ref the person CONFIRMED (migration, runbook step 7) is the
                    # same ref, so a one-call-a-day bank can feed the ledger without any extra call
                    try:
                        have_ref = await raw.sink.mapped_ref(conn.person, provider.id, a.source_uid) or ""
                    except Exception:  # noqa: BLE001 - the ledger must never stop the legacy sync
                        have_ref = ""
                    if have_ref:
                        await ledger.save_account_ref(conn.id, a.source_uid, budget.KIND_RAW_REF, have_ref)
                wants_raw = raw_planned if dry_run else (raw is not None and raw.capable(provider))
                pages = 1
                if getattr(provider, "supports_resume", False):
                    cur = await budget.load_cursor(ledger, conn.id, a.source_uid)
                    if cur is not None:                              # resuming: more pages are known to be left, so everything the allowance has goes to them
                        pages = budget.MAX_PLANNED_PAGES
                    elif policy.page_days and not (await store.freshness([a.id])):     # the first fetch of this account: a long window, several pages
                        pages = budget.estimate_pages(today - timedelta(days=policy.first_days), today, policy.page_days)
                plan, raw_on = budget.plan_calls(policy, wants_raw, bool(have_ref), remaining=v.allowed - v.used, pages=pages)
                if not plan:
                    rep.deferred.append(f"{label} / {a.name}: endpoint_not_allowed")
                    deferred += 1
                    continue
                if dry_run:
                    rep.planned.append({"connection": label, "account": a.name, "calls": plan, "raw_ledger": raw_on,
                                        "used_today": v.used, "allowed_today": v.allowed})
                    continue
            try:
                fresh = await store.freshness([a.id])
                last = max((f["last"] for f in fresh if f.get("last")), default=None)
                since = (last - timedelta(days=OVERLAP_DAYS)) if last else (today - timedelta(days=policy.first_days))
                items = ref = None
                number = ""
                if (raw is not None and raw.capable(provider)) and (not guarded or raw_on):
                    try:
                        if have_ref and hasattr(raw, "_refs"):
                            raw._refs[(conn.id, a.source_uid)] = (have_ref, "")       # no `details` call: the ref is persisted
                        ref, number = await raw.account(conn.person, a, provider, conn)
                        if guarded and not have_ref:
                            await ledger.save_account_ref(conn.id, a.source_uid, budget.KIND_RAW_REF, ref)
                        raw_since = await raw.since(conn.person, ref, provider, today)
                        since = min(since, raw_since)
                        if policy.boundary_date:
                            since = max(since, policy.boundary_date)
                        # ONE download serves both: PSD2 limits unattended calls per account and day
                        items = await provider.raw_transactions(conn, a.source_uid, since, today)
                    except ProviderError:
                        raise                                          # the bank's own failure is handled exactly as before
                    except Exception as e:  # noqa: BLE001 - the ledger must never stop the legacy sync; the message never carries a row
                        items = None
                        rep.errors.append(_raw_error(e))
                if policy.boundary_date:
                    since = max(since, policy.boundary_date)           # the history import owns what is older (SPEC §932)
                since = min(since, today)
                if items is not None:
                    rows = [i.tx for i in items if i.status == "booked"]
                else:
                    rows = await provider.transactions(conn, a.source_uid, since, today)
                new = dup = 0
                raw_ok = False
                review = False
                if items is not None and deriver is not None:
                    try:
                        res = await raw.append(conn.person, a, provider, conn, ref, number, items, since, today)
                        rep.raw_inserted += res.stats["records_created"]
                        rep.raw_present += res.counts["present"]
                        rep.raw_doubtful += res.counts["doubtful"]
                        raw_ok = True
                        if res.counts["doubtful"]:
                            # a row the ledger is unsure about is NOT copied into finance.transaction: never silent, a person is asked
                            review = True
                            rep.errors.append(f"{label} / {a.name}: needs_review: doubtful_rows={res.counts['doubtful']}")
                        attached, new = await deriver(conn.person, a.id)
                        rep.derived_attached += attached
                        rep.derived_inserted += new
                    except Exception as e:  # noqa: BLE001 - a ledger or derive failure never loses the download
                        if raw_ok and isinstance(e, StoreError) and str(e) == "derive: needs_review":
                            review = True
                            rep.errors.append(f"{label} / {a.name}: derive: needs_review")
                        else:
                            rep.errors.append(_raw_error(e) if not raw_ok else str(e) if isinstance(e, StoreError) and str(e).startswith("derive:") else f"derive: error_{type(e).__name__}")
                        if not raw_ok:
                            fp_rows = with_fingerprints(a.id, rows)
                            held: list = []
                            kept = await drop_derived_twins(store, a.id, fp_rows, held)
                            new, dup = await store.add_transactions(a.id, provider.id, kept)
                            dup += len(fp_rows) - len(kept) - len(held)
                            if held:
                                review = True
                                rep.errors.append(f"{label} / {a.name}: needs_review: held_rows={len(held)}")
                else:
                    if deriver is not None:
                        rep.direct_in_derive += len(rows)      # derive mode, but this account has no ledger path today: recorded, attached later
                    fp_rows = with_fingerprints(a.id, rows)
                    held = []
                    kept = await drop_derived_twins(store, a.id, fp_rows, held)      # the ledger's `raw:<id>` copy is the row; a doubtful twin is held
                    new, dup = await store.add_transactions(a.id, provider.id, kept)
                    dup += len(fp_rows) - len(kept) - len(held)
                    if held:
                        review = True
                        rep.errors.append(f"{label} / {a.name}: needs_review: held_rows={len(held)}")
                if items is not None and deriver is None:
                    try:
                        res = await raw.append(conn.person, a, provider, conn, ref, number, items, since, today)
                        rep.raw_inserted += res.stats["records_created"]
                        rep.raw_present += res.counts["present"]
                        rep.raw_doubtful += res.counts["doubtful"]
                    except Exception as e:  # noqa: BLE001
                        rep.errors.append(_raw_error(e))
                if guarded and getattr(provider, "partial", False):
                    # the calls ran out after some pages: what arrived is stored, the continuation key is kept, and tomorrow's run resumes there. Not a
                    # complete run: no freshness mark, no run count, no balance call.
                    rep.inserted += new
                    rep.skipped += dup
                    rep.deferred.append(f"{label} / {a.name}: partial_first_sync")
                    deferred += 1
                    if provider.partial_code in ("blocked", "ledger_unavailable", "rate_limited"):
                        break                                          # the whole connection is stopped, not only this account
                    continue
                rep.accounts += 1
                rep.inserted += new
                rep.skipped += dup
                if not guarded or "balances" in plan:
                    for b in await provider.balances(conn, a.source_uid):
                        await store.set_balance(a.id, b.amount, b.as_of or today, manual=False)
                        break
                fresh = await store.freshness([a.id])
                last = max((f["last"] for f in fresh if f.get("last")), default=None)
                if review:
                    rep.needs_review += 1
                await store.save_health(Health(a.id, last, now, conn.consent_expires_at, "needs_review" if review else "ok",
                                               "needs_review" if review else ""))
                if guarded:
                    await ledger.add_run(conn.id, a.source_uid, budget.day_of(now))
                synced += 1
            except BudgetExceeded as e:                                # refused BEFORE the call: not a bank failure
                rep.deferred.append(f"{label} / {a.name}: {e.code}")
                deferred += 1
                if e.code in ("blocked", "ledger_unavailable"):
                    break
            except RateLimited:
                if not guarded:
                    raise
                rep.deferred.append(f"{label} / {a.name}: rate_limited")
                deferred += 1
                break                                                  # the guard persisted the block: the next run makes no call
        if dry_run:
            return
        if synced or not deferred:
            conn.state, conn.last_ok_at, conn.last_error = "ok", now, ""
    except ConsentExpired:
        conn.state, conn.last_error = "expired", "the consent is over: link the bank again"
        for a in mine:
            await store.save_health(Health(a.id, None, None, conn.consent_expires_at, "expired", conn.last_error))
        rep.expired.append(label)
    except ProviderError as e:
        conn.state, conn.last_error = "error", error_code(e)             # a code, never the provider's own text
        for a in mine:
            await store.save_health(Health(a.id, None, conn.last_ok_at, conn.consent_expires_at, "error", conn.last_error))
        rep.errors.append(f"{label}: {conn.last_error}")
    if not dry_run:
        await store.save_connection(conn)


def _derive_mode_on() -> bool:
    from . import derive
    return derive.derive_enabled()


async def sync_all(store: NativeStore, provider_for: Callable[[str], BankFeedProvider], today: date,
                   person: Optional[str] = None, now: Optional[datetime] = None, raw=None, ledger=None,
                   dry_run: bool = False, connection_id: Optional[str] = None, raw_planned: bool = False,
                   deriver=None) -> SyncReport:
    rep = SyncReport()
    accounts = await store.accounts()
    clock_now = now or _now()
    for conn in await store.connections(person):
        if conn.state == "pending" or (connection_id and conn.id != connection_id):
            continue
        try:
            provider = provider_for(conn.provider)
        except ProviderError as e:
            rep.errors.append(f"{conn.provider}: {e}")           # a registry message of ours (names an env var at most), not a bank answer
            continue
        if deriver is None and not dry_run and _derive_mode_on():
            # derive mode: every booked row must go through the ledger. A direct write would carry a 32-hex fingerprint that never
            # meets the `raw:<id>` copy, so it would duplicate the row for good. Refuse before any bank call is made.
            rep.errors.append(f"{conn.institution_name or conn.id}: derive_required: derive mode is on but no deriver was given, nothing written")
            continue
        policy = None
        used = provider
        try:
            if ledger is not None:
                try:
                    policy = await ledger.policy(conn.id)
                except StoreError:                                     # fail closed: no ledger, no bank call
                    rep.errors.append(f"{conn.institution_name or conn.id}: call ledger unavailable, no bank call made")
                    continue
                if not dry_run:
                    used = budget.BudgetedProvider(provider, ledger, policy, conn.id, clock=lambda: clock_now)
            await sync_connection(store, used, conn, accounts, today, rep, now, raw, ledger, policy, dry_run, raw_planned, deriver)
            if isinstance(used, budget.BudgetedProvider):
                rep.calls += used.made_total
        finally:
            await provider.aclose()
    return rep


def _words(note: str) -> str:
    """The attention card's detail from a stored note: a code becomes plain words; an old free-text note is not echoed."""
    n = (note or "").strip()
    if not n:
        return "the last sync failed"
    if n.startswith("provider_error"):
        return "the bank did not answer properly" + (f" (code {n.partition(':')[2].replace(':', ', ')})" if ":" in n else "")
    if n == "provider_unconfigured":
        return "this bank provider is not set up on this server"
    if n == "rate_limited":
        return "the bank asked ERI to slow down"
    return "the last sync failed"


async def health_cards(store: NativeStore, person: str, today: date, now: Optional[datetime] = None):
    """«Action needed» cards from the freshness ledger: consent over or about to end, feed in error.
    (A frozen account is the existing card of `bank.attention`, from the same movements.)"""
    from ..view.contract import AttentionCard
    now = now or datetime.combine(today, time(12, 0), tzinfo=timezone.utc)      # the service's own «today» (FINANCE_TODAY in tests)
    accs = await store.accounts(person)
    names = {a.id: a for a in accs}
    cards = []
    seen = set()
    for h in await store.health(list(names)):
        a = names[h.account_id]
        label = a.institution or a.name
        key = (label, h.state, h.consent_expires_at)
        if key in seen:
            continue
        seen.add(key)
        if h.state == "expired" or (h.consent_expires_at is not None and h.consent_expires_at <= now):
            cards.append(AttentionCard(kind="consent_expiring", severity="alert", title=label,
                                       detail="the consent is over: link the bank again", account_id=a.id))
        elif h.consent_expires_at is not None and (h.consent_expires_at - now) <= timedelta(days=SOON_DAYS):
            days = max(0, -(-int((h.consent_expires_at - now).total_seconds()) // 86400))      # whole days, rounded up
            cards.append(AttentionCard(kind="consent_expiring", severity="warn" if days > 3 else "alert", title=label,
                                       detail=f"the consent ends in {days} days ({h.consent_expires_at.date().isoformat()})",
                                       account_id=a.id))
        elif h.state == "needs_review":
            cards.append(AttentionCard(kind="anomaly", severity="warn", title=label,
                                       detail="some bank movements wait for your review and are not in this account yet",
                                       account_id=a.id, since=h.last_data_at))
        elif h.state == "error":
            cards.append(AttentionCard(kind="frozen_account", severity="warn", title=label,
                                       detail=_words(h.note), account_id=a.id, since=h.last_data_at))
    return cards


async def _main(argv: Optional[List[str]] = None) -> int:  # pragma: no cover - thin wrapper over sync_all
    import argparse
    from . import enabled
    from . import providers, rawcrypto
    from .store import PgStore, dsn_from_env
    ap = argparse.ArgumentParser(prog="python -m finance_agent.native.sync")
    ap.add_argument("--dry-run", action="store_true", help="print the calls that would be made and make none")
    ap.add_argument("--connection", default="", help="only this connection id")
    ap.add_argument("--person", default="", help="only this person")
    args = ap.parse_args(argv)
    if not enabled():
        print("FINANCE_NATIVE_ENABLED is off: nothing to do")
        return 0
    store = PgStore(dsn_from_env())
    await store.ensure_schema()
    ledger = budget.PgLedger(dsn_from_env())
    try:
        await ledger.ensure_schema()                 # the guard is NOT optional on the host path: no ledger, no bank call
    except StoreError as e:
        print(f"error: call ledger: {e}: no bank call was made")
        return 1
    raw = None
    if rawcrypto.raw_enabled() and not args.dry_run:
        from .rawledger import PgRawStore, RawSink
        from .rawsync import RawFeed
        try:
            rs = PgRawStore(dsn_from_env())
            await rs.ensure_schema()
            raw = RawFeed(RawSink(rs))
        except StoreError as e:
            print(f"error: raw ledger: {e}: no bank call was made")     # a pass without the ledger would leave a gap in it
            return 1
    from . import derive
    deriver = None
    try:
        deriver = await derive.deriver_for(store, raw, dsn_from_env())   # SPEC §925 C8-a: the native store is copied from the ledger
    except StoreError as e:
        print(f"error: derive: {e}: no bank row is written this run")     # sync_all refuses direct writes while derive mode is on
    rep = await sync_all(store, providers.build, date.today(), person=args.person or None, raw=raw, ledger=ledger,
                         dry_run=args.dry_run, connection_id=args.connection or None, raw_planned=rawcrypto.raw_enabled(),
                         deriver=deriver)
    if args.dry_run:
        print("dry run: no bank call is made")
        for p in rep.planned:
            print(f"plan: {p['connection']} / {p['account']}: {len(p['calls'])} call(s) {','.join(p['calls'])} "
                  f"(used {p['used_today']} of {p['allowed_today']} today, raw ledger {'on' if p['raw_ledger'] else 'off'})")
        print(f"planned_calls={sum(len(p['calls']) for p in rep.planned)} deferred={len(rep.deferred)}")
        for d in rep.deferred:
            print("deferred:", d)
        return 0
    print(f"connections={rep.connections} accounts={rep.accounts} inserted={rep.inserted} skipped={rep.skipped} "
          f"expired={len(rep.expired)} errors={len(rep.errors)} calls={rep.calls} deferred={len(rep.deferred)}")
    if raw is not None:
        print(f"raw ledger: new={rep.raw_inserted} present={rep.raw_present} doubtful={rep.raw_doubtful}")
        if deriver is not None:
            print(f"derived: inserted={rep.derived_inserted} attached={rep.derived_attached}")
    for d in rep.deferred:
        print("deferred:", d)
    if rep.needs_review or rep.direct_in_derive:
        print(f"needs_review={rep.needs_review} direct_in_derive={rep.direct_in_derive}")
    for e in rep.errors:
        print("error:", e)
    if rep.accounts:
        try:
            from ..plan import run as plan_run
            await asyncio.wait_for(plan_run.link_all(args.person or ""), timeout=300)    # own-account transfers (`plan.sync_link`); never fails the sync
        except Exception as e:  # noqa: BLE001
            print(f"transfer links: error_{type(e).__name__}")
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(asyncio.run(_main()))
