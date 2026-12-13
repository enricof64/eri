# SPDX-License-Identifier: AGPL-3.0-only
"""Linking a bank and importing a statement (SPEC §904): the operations behind the future screens.

Plain functions over a `NativeStore` and a `BankFeedProvider`; the HTTP endpoints (which need the approval
card of the apps, and today brain-assist forwards GET only) come with the screens. Every function takes the
PERSON explicitly and refuses accounts that are not theirs.
"""
from __future__ import annotations

import hashlib
import secrets
from datetime import date
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

from . import importer
from .model import Connection, ConsentStart, Health, StoredAccount
from .providers import BankFeedProvider, ProviderError
from .store import NativeStore, StoreError, utcnow

PENDING = "pending:"


def account_id(connection_id: str, uid: str) -> str:
    return "acc-" + hashlib.sha1(f"{connection_id}|{uid}".encode()).hexdigest()[:12]


async def start_link(store: NativeStore, provider: BankFeedProvider, person: str, institution_id: str, country: str,
                     redirect_url: str, valid_days: int = 90) -> ConsentStart:
    state = secrets.token_urlsafe(24)
    start = await provider.start_consent(institution_id, country, redirect_url, state, valid_days)
    await store.save_connection(Connection(id=PENDING + state, provider=provider.id, institution_id=institution_id,
                                           institution_name=institution_id.partition(":")[2] or institution_id,
                                           person=person, consent_expires_at=start.valid_until, state="pending"))
    return start


async def complete_link(store: NativeStore, provider: BankFeedProvider, person: str, state: str,
                        code: str) -> Tuple[Connection, List[StoredAccount]]:
    pend = next((c for c in await store.connections(person) if c.id == PENDING + state), None)
    if pend is None:
        raise ProviderError("this link request is unknown, expired or not yours")
    conn, feed = await provider.complete_consent(code, person)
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


async def import_statement(store: NativeStore, person: str, acct: str, data: Union[bytes, str], fmt: str = "",
                           mapping: Optional[Dict[str, Any]] = None, dayfirst: bool = True,
                           today: Optional[date] = None) -> Dict[str, Any]:
    mine = {a.id: a for a in await store.accounts(person)}
    a = mine.get(acct)
    if a is None:
        raise StoreError("unknown account")
    res = importer.parse(data, a.id, fmt, importer.CsvMapping.from_dict(mapping) if mapping else None, dayfirst)
    new, dup = await store.add_transactions(a.id, "import:" + res.format, res.rows)
    if res.balance is not None:
        await store.set_balance(a.id, res.balance.amount, res.balance.as_of or today, manual=True)
    fresh = await store.freshness([a.id])
    last = max((f["last"] for f in fresh if f.get("last")), default=None)
    await store.save_health(Health(a.id, last, utcnow(), None, "ok", "statement import"))
    return {"format": res.format, "rows": len(res.rows), "inserted": new, "already_there": dup, "errors": res.errors[:20],
            "balance_updated": res.balance is not None}
