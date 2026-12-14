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
from .providers import BankFeedProvider, ConsentExpired, ProviderError
from .rawcrypto import RawLedgerUnavailable
from .store import NativeStore, StoreError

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
    expired: List[str] = field(default_factory=list)
    errors: List[str] = field(default_factory=list)


def _raw_error(e: Exception) -> str:
    """One report line for a failing raw ledger: a stable code, never a row, a payload, a key or a path."""
    if isinstance(e, RawLedgerUnavailable):
        return f"raw ledger: {e.code}"
    return "raw ledger: store_unavailable" if isinstance(e, StoreError) else f"raw ledger: error_{type(e).__name__}"


def _now() -> datetime:
    return datetime.now(timezone.utc)


async def sync_connection(store: NativeStore, provider: BankFeedProvider, conn: Connection, accounts: List[StoredAccount],
                          today: date, rep: SyncReport, now: Optional[datetime] = None, raw=None) -> None:
    """`raw` is a `rawsync.RawFeed` or None. None (always, with FINANCE_RAW_ENABLED off) is the path of SPEC §904, untouched."""
    now = now or _now()
    rep.connections += 1
    mine = [a for a in accounts if a.connection_id == conn.id and a.active]
    if conn.consent_expires_at is not None and conn.consent_expires_at <= now:
        conn.state, conn.last_error = "expired", "the consent is over: link the bank again"
        await store.save_connection(conn)
        for a in mine:
            await store.save_health(Health(a.id, None, None, conn.consent_expires_at, "expired", conn.last_error))
        rep.expired.append(conn.institution_name or conn.id)
        return
    try:
        for a in mine:
            fresh = await store.freshness([a.id])
            last = max((f["last"] for f in fresh if f.get("last")), default=None)
            since = (last - timedelta(days=OVERLAP_DAYS)) if last else (today - timedelta(days=FIRST_DAYS))
            items = ref = None
            number = ""
            if raw is not None and raw.capable(provider):
                try:
                    ref, number = await raw.account(conn.person, a, provider, conn)
                    raw_since = await raw.since(conn.person, ref, provider, today)
                    since = min(since, raw_since)
                    # ONE download serves both: PSD2 limits unattended calls per account and day
                    items = await provider.raw_transactions(conn, a.source_uid, since, today)
                except ProviderError:
                    raise                                              # the bank's own failure is handled exactly as before
                except Exception as e:  # noqa: BLE001 - the ledger must never stop the legacy sync; the message never carries a row
                    items = None
                    rep.errors.append(_raw_error(e))
            if items is not None:
                rows = [i.tx for i in items if i.status == "booked"]
            else:
                rows = await provider.transactions(conn, a.source_uid, since, today)
            new, dup = await store.add_transactions(a.id, provider.id, with_fingerprints(a.id, rows))
            if items is not None:
                try:
                    res = await raw.append(conn.person, a, provider, conn, ref, number, items, since, today)
                    rep.raw_inserted += res.stats["records_created"]
                    rep.raw_present += res.counts["present"]
                    rep.raw_doubtful += res.counts["doubtful"]
                except Exception as e:  # noqa: BLE001
                    rep.errors.append(_raw_error(e))
            rep.accounts += 1
            rep.inserted += new
            rep.skipped += dup
            for b in await provider.balances(conn, a.source_uid):
                await store.set_balance(a.id, b.amount, b.as_of or today, manual=False)
                break
            fresh = await store.freshness([a.id])
            last = max((f["last"] for f in fresh if f.get("last")), default=None)
            await store.save_health(Health(a.id, last, now, conn.consent_expires_at, "ok", ""))
        conn.state, conn.last_ok_at, conn.last_error = "ok", now, ""
    except ConsentExpired:
        conn.state, conn.last_error = "expired", "the consent is over: link the bank again"
        for a in mine:
            await store.save_health(Health(a.id, None, None, conn.consent_expires_at, "expired", conn.last_error))
        rep.expired.append(conn.institution_name or conn.id)
    except ProviderError as e:
        conn.state, conn.last_error = "error", str(e)[:200]
        for a in mine:
            await store.save_health(Health(a.id, None, conn.last_ok_at, conn.consent_expires_at, "error", conn.last_error))
        rep.errors.append(f"{conn.institution_name or conn.id}: {conn.last_error}")
    await store.save_connection(conn)


async def sync_all(store: NativeStore, provider_for: Callable[[str], BankFeedProvider], today: date,
                   person: Optional[str] = None, now: Optional[datetime] = None, raw=None) -> SyncReport:
    rep = SyncReport()
    accounts = await store.accounts()
    for conn in await store.connections(person):
        if conn.state == "pending":
            continue
        try:
            provider = provider_for(conn.provider)
        except ProviderError as e:
            rep.errors.append(f"{conn.provider}: {e}")
            continue
        try:
            await sync_connection(store, provider, conn, accounts, today, rep, now, raw)
        finally:
            await provider.aclose()
    return rep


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
        elif h.state == "error":
            cards.append(AttentionCard(kind="frozen_account", severity="warn", title=label,
                                       detail=h.note or "the last sync failed", account_id=a.id, since=h.last_data_at))
    return cards


async def _main() -> int:  # pragma: no cover - thin wrapper over sync_all
    from . import enabled
    from . import providers, rawcrypto
    from .store import PgStore, dsn_from_env
    if not enabled():
        print("FINANCE_NATIVE_ENABLED is off: nothing to do")
        return 0
    store = PgStore(dsn_from_env())
    await store.ensure_schema()
    raw = None
    if rawcrypto.raw_enabled():
        from .rawledger import PgRawStore, RawSink
        from .rawsync import RawFeed
        try:
            rs = PgRawStore(dsn_from_env())
            await rs.ensure_schema()
            raw = RawFeed(RawSink(rs))
        except StoreError as e:
            print(f"error: raw ledger: {e}")                 # the bank sync below still runs, as before
    rep = await sync_all(store, providers.build, date.today(), raw=raw)
    print(f"connections={rep.connections} accounts={rep.accounts} inserted={rep.inserted} skipped={rep.skipped} "
          f"expired={len(rep.expired)} errors={len(rep.errors)}")
    if raw is not None:
        print(f"raw ledger: new={rep.raw_inserted} present={rep.raw_present} doubtful={rep.raw_doubtful}")
    for e in rep.errors:
        print("error:", e)
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(asyncio.run(_main()))
