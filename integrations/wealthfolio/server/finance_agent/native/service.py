# SPDX-License-Identifier: MPL-2.0
"""Linking a bank and importing a statement (SPEC §904): the operations behind the future screens.

Plain functions over a `NativeStore` and a `BankFeedProvider`; the HTTP endpoints (which need the approval
card of the apps, and today brain-assist forwards GET only) come with the screens. Every function takes the
PERSON explicitly and refuses accounts that are not theirs.
"""
from __future__ import annotations

import hashlib
import secrets
import re
from datetime import date, timedelta
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

from . import importer
from .model import Connection, ConsentStart, Health, StoredAccount
from .budget import CallLedger
from .providers import AdoptionError, BankFeedProvider, ProviderError
from .store import NativeStore, StoreError, utcnow

PENDING = "pending:"


def account_id(connection_id: str, uid: str) -> str:
    return "acc-" + hashlib.sha1(f"{connection_id}|{uid}".encode()).hexdigest()[:12]


async def start_link(store: NativeStore, provider: BankFeedProvider, person: str, institution_id: str, country: str,
                     redirect_url: str, valid_days: int = 90, ledger: Optional[CallLedger] = None) -> ConsentStart:
    """Starts a bank consent. A bank flagged «one session per user» is refused BEFORE the provider is asked: a new authorisation
    would end the live one (the external feed). The check fails closed: with no call ledger, or a ledger that cannot answer,
    no consent is started (`AdoptionError("new_consent_blocked")` / `("ledger_unavailable")`)."""
    from .adopt import ensure_new_consent_allowed          # lazy: adopt imports this module
    if ledger is None:
        raise AdoptionError("ledger_unavailable", "the call guard is unavailable, so no new bank consent is started for now")
    try:
        await ensure_new_consent_allowed(ledger, provider.id, institution_id)
    except StoreError as e:
        raise AdoptionError("ledger_unavailable", "the call guard is unavailable, so no new bank consent is started for now") from e
    state = secrets.token_urlsafe(24)
    start = await provider.start_consent(institution_id, country, redirect_url, state, valid_days)
    await store.save_connection(Connection(id=PENDING + state, provider=provider.id, institution_id=institution_id,
                                           institution_name=institution_id.partition(":")[2] or institution_id,
                                           person=person, consent_expires_at=start.valid_until, state="pending"))
    return start


async def find_pending(store: NativeStore, person: str, state: str = "") -> Connection:
    """The link request this person started. The bank's callback may not echo `state` (Powens does not promise it), so with no
    state the person's ONLY waiting request is taken; with two or more waiting the callback is ambiguous and is refused."""
    waiting = [c for c in await store.connections(person) if c.id.startswith(PENDING) and c.state == "pending"]
    if state:
        hit = next((c for c in waiting if c.id == PENDING + state), None)
        if hit is None:
            raise ProviderError("this link request is unknown, expired or not yours")
        return hit
    if not waiting:
        raise ProviderError("this link request is unknown, expired or not yours")
    if len(waiting) > 1:
        raise ProviderError("several bank links are waiting and the bank did not send back which one: start again")
    return waiting[0]


async def complete_link(store: NativeStore, provider: BankFeedProvider, person: str, state: str = "",
                        code: str = "", connection_id: str = "") -> Tuple[Connection, List[StoredAccount]]:
    """Finishes the link with what the bank sent back. `provider` must be the one the request was started with.

    A provider that has its own `complete_callback(code, connection_id, state, person)` (Powens) gets everything the callback
    carried; the others only ever need `code`."""
    pend = await find_pending(store, person, state)
    if pend.provider != provider.id:
        raise ProviderError("this link request was started with another bank provider")
    cb = getattr(provider, "complete_callback", None)
    if cb is not None:
        conn, feed = await cb(code, connection_id, pend.id[len(PENDING):], person)
    elif code:
        conn, feed = await provider.complete_consent(code, person)
    else:
        raise ProviderError("the bank did not send back a code")
    conn.person = person
    await store.save_connection(conn)
    out = []
    for f in feed:
        a = StoredAccount(id=account_id(conn.id, f.uid), person=person, name=f.name, kind=f.kind, currency=f.currency,
                          tipo="personale", titolari=(person.lower(),), connection_id=conn.id, source_uid=f.uid,
                          mask=f.mask, institution=conn.institution_name)
        await store.save_account(a)
        await store.save_health(Health(a.id, None, utcnow(), conn.consent_expires_at, "ok", ""))
        out.append(a)
    await store.delete_connection(pend.id)
    return conn, out


class AdoptionUnavailable(ProviderError):
    """Session adoption (SPEC §932) is not part of this build."""


async def adopt_session(store: NativeStore, provider: BankFeedProvider, person: str, session_id: str,
                        institution_id: str = "", adopter=None) -> Tuple[Connection, List[StoredAccount]]:
    """Takes over a bank session that already exists (an authorisation given to the same application earlier) without asking
    the person for a new consent. The operation itself is `native.adopt.adopt_session(store, provider, person, session_id,
    institution_id) -> (Connection, [StoredAccount])` (SPEC §932); this is the single place that reaches it, so the HTTP route
    and the cards never import it. `adopter` lets a caller (a test, a deployment) bring its own."""
    if adopter is None:
        try:
            from . import adopt as _adopt
        except ImportError:
            raise AdoptionUnavailable("session adoption is not available in this build") from None
        adopter = getattr(_adopt, "adopt_session", None)
        if adopter is None:
            raise AdoptionUnavailable("session adoption is not available in this build")
    return await adopter(store, provider, person, session_id, institution_id)


async def add_manual_account(store: NativeStore, person: str, name: str, kind: str = "bank", currency: str = "EUR",
                             tipo: str = "personale", titolari: Sequence[str] = (), balance: Optional[float] = None,
                             as_of: Optional[date] = None) -> StoredAccount:
    """An account with no feed: its movements come from statement files, its balance is typed or read from the file."""
    uid = secrets.token_hex(6)
    a = StoredAccount(id="acc-" + uid, person=person, name=name[:60], kind=kind, currency=currency.upper()[:3],
                      tipo=tipo if tipo in ("personale", "cointestato") else "personale",
                      titolari=tuple(sorted({t.lower() for t in (list(titolari) or [person])})), manual=True,
                      balance=balance, balance_at=as_of)
    await store.save_account(a)
    return a


class AccountHasFeed(importer.ImportError_):
    """The account already has a bank feed: a statement would double its movements (the file's wording and dates differ from the feed's)."""
    code = "account_has_feed"


FEED_WINDOW_DAYS = 3                      # a statement row is the feed's own movement when the amount is the same and the date is this close
_WORD = re.compile(r"[A-Z0-9]{4,}")


def _words(*parts: str) -> set:
    from ..cashflow import fold
    return set(_WORD.findall(fold(" ".join(p for p in parts if p))))


def drop_feed_overlap(rows: Sequence[Any], existing: Sequence[Dict[str, Any]], window: int = FEED_WINDOW_DAYS) -> Tuple[List[Any], int]:
    """Statement rows that are NOT already in the feed. A row matches a feed movement of the same cent amount within `window` days when
    they share a word of 4+ characters (the counterparty or description) or one of them has no words at all. Each feed movement absorbs at most one
    statement row, so two real purchases of the same amount on two days both survive when the feed holds two."""
    pool = [(e["date"], round(float(e["amount"]), 2), _words(str(e.get("description") or ""))) for e in existing]
    used = [False] * len(pool)
    kept, dropped = [], 0
    for r in rows:
        mine = _words(r.counterparty, r.description)
        hit = None
        best = None
        for i, (d, amt, ws) in enumerate(pool):
            if used[i] or amt != round(r.amount, 2):
                continue
            gap = abs((d - r.booked_at).days)
            if gap > window or not (not ws or not mine or ws & mine):
                continue
            if best is None or gap < best:
                hit, best = i, gap
        if hit is None:
            kept.append(r)
        else:
            used[hit] = True
            dropped += 1
    return kept, dropped


async def import_statement(store: NativeStore, person: str, acct: str, data: Union[bytes, str], fmt: str = "",
                           mapping: Optional[Dict[str, Any]] = None, dayfirst: bool = True,
                           today: Optional[date] = None, allow_feed_overlap: bool = False) -> Dict[str, Any]:
    """Imports a statement file into one of the person's accounts. An account that already has a bank feed is refused (`AccountHasFeed`): the same
    movements would arrive twice. With `allow_feed_overlap` the rows already in the feed (same amount, a date within a few days, a shared word) are left out."""
    mine = {a.id: a for a in await store.accounts(person)}
    a = mine.get(acct)
    if a is None:
        raise StoreError("unknown account")
    if a.connection_id and not allow_feed_overlap:
        raise AccountHasFeed("this account already has a bank feed: a statement would count the same movements twice. Use a manual account for the file, "
                             "or confirm the import with the overlap check on.")
    res = importer.parse(data, a.id, fmt, importer.CsvMapping.from_dict(mapping) if mapping else None, dayfirst)
    skipped_feed = 0
    if a.connection_id and res.rows:
        lo, hi = min(r.booked_at for r in res.rows), max(r.booked_at for r in res.rows)
        near = await store.transactions([a.id], lo - timedelta(days=FEED_WINDOW_DAYS), hi + timedelta(days=FEED_WINDOW_DAYS))
        res.rows, skipped_feed = drop_feed_overlap(res.rows, near)
    new, dup = await store.add_transactions(a.id, "import:" + res.format, res.rows)
    if res.balance is not None and not a.connection_id:                    # a fed account keeps the balance its feed reads
        await store.set_balance(a.id, res.balance.amount, res.balance.as_of or today, manual=True)
    fresh = await store.freshness([a.id])
    last = max((f["last"] for f in fresh if f.get("last")), default=None)
    await store.save_health(Health(a.id, last, utcnow(), None, "ok", "statement import"))
    return {"format": res.format, "rows": len(res.rows) + skipped_feed, "inserted": new, "already_there": dup + skipped_feed, "errors": res.errors[:20],
            "balance_updated": res.balance is not None, "already_in_feed": skipped_feed}
