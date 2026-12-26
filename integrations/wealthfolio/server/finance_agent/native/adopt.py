# SPDX-License-Identifier: MPL-2.0
"""Session adoption (SPEC §932): register a bank session that already exists as an ERI connection WITHOUT a new consent.

Why: with Enable Banking some banks allow ONE authorisation per user, and a new one expires the old session. Linking again
«in parallel» with the workflow that is live today could kill it. When ERI uses the SAME application id and key, the session
is also ERI's: one `GET /sessions/{id}` returns its accounts (the same uids the workflow stores) and its end date.

* Never starts an authorisation (no `start_consent` anywhere here). If adoption is impossible the error carries a stable code
  (`providers.AdoptionError.code`): `different_application` (the session belongs to another application: a new consent is the
  only way and the OWNER decides), `session_not_found`, `session_not_authorized`, `adoption_unsupported`, `already_linked`,
  `rate_limited`, `unreachable`, `bad_response`, or `ConsentExpired` when the session is over.
* The adopted connection starts in SHADOW: an external consumer is assumed (policy `external_consumer`, ERI's allowance 0). The
  cutover runbook flips it. Counts and stable codes only in every message: no session id, URL, account number or hash.
* `ensure_new_consent_allowed` is the check the link flow must call before `start_consent`: a bank flagged «one session per
  user» is never sent to a new authorisation.

Not verified against the live service: the documented API is silent on use by another application (SPEC §932.5).
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import stat
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Callable, Dict, List, Optional, Tuple

from .budget import ACCOUNTLESS, KIND_IDENT, CallGate, CallLedger
from .model import Connection, Health, StoredAccount
from .providers import (DEFAULT_MAX_CALLS, AdoptionError, BankFeedProvider, BudgetExceeded, ConnectionPolicy, ConsentExpired)
from .service import account_id
from .store import NativeStore, StoreError


@dataclass
class AdoptResult:
    connection: Connection
    accounts: List[StoredAccount] = field(default_factory=list)
    created: bool = True             # False: the session was already an ERI connection (no bank call was made)
    policy: ConnectionPolicy = field(default_factory=ConnectionPolicy)


async def ensure_new_consent_allowed(ledger: CallLedger, provider_id: str, institution_id: str) -> None:
    """Raise `AdoptionError("new_consent_blocked")` for a bank flagged «one session per user». Call it before `start_consent`."""
    if await ledger.one_session(provider_id, institution_id):
        raise AdoptionError("new_consent_blocked", "this bank allows one session per user: a new authorisation would end the "
                            "live one. Adopt the existing session, or wait for its natural end.")


def shadow_policy(restricted: bool = False) -> ConnectionPolicy:
    """The policy a freshly adopted connection gets: an external consumer is assumed and keeps the whole allowance."""
    if restricted:
        return ConnectionPolicy.restricted(external_consumer=True)
    return ConnectionPolicy(external_consumer=True, external_reserved_per_day=DEFAULT_MAX_CALLS)


async def adopt_with_ledger(store: NativeStore, provider: BankFeedProvider, ledger: CallLedger, person: str, session_id: str,
                        policy: Optional[ConnectionPolicy] = None, one_session_per_user: bool = False,
                        clock: Optional[Callable[[], datetime]] = None) -> AdoptResult:
    sid, who = (session_id or "").strip(), (person or "").strip().lower()
    if not sid or not who:
        raise AdoptionError("session_not_found", "a person and a session id are needed")
    clock = clock or (lambda: datetime.now(timezone.utc))
    from .revoke import is_revoked
    if await is_revoked(ledger, sid):                  # ended from ERI on purpose (`revoke.py`): never taken back by accident
        raise AdoptionError("session_revoked", "this session was revoked from ERI and cannot be adopted again")
    for c in await store.connections():
        if c.id == sid:
            if c.person.lower() != who:
                raise AdoptionError("already_linked", "this session is already linked to somebody else")
            mine = [a for a in await store.accounts(who) if a.connection_id == sid]
            return AdoptResult(c, mine, False, await ledger.policy(sid))

    gate = CallGate(ledger, ConnectionPolicy(), sid, ACCOUNTLESS, clock)       # the GET is a counted call: max 3 per session and day
    try:
        if provider.paged_gate:
            provider.gate = gate
        else:
            await gate.before("session")
        conn, feed, hashes = await provider.adopt_session(sid, who)
    except BudgetExceeded as e:
        raise AdoptionError("rate_limited" if e.code == "blocked" else e.code,
                            "the adoption call was refused by the call guard: " + e.code) from e
    finally:
        provider.gate = None
    if not feed:
        raise AdoptionError("bad_response", "the session lists no account")

    conn.person = who
    pol = policy or shadow_policy()
    await store.save_connection(conn)
    accounts: List[StoredAccount] = []
    now = clock()
    for f in feed:
        a = StoredAccount(id=account_id(conn.id, f.uid), person=who, name=f.name, kind=f.kind, currency=f.currency,
                          tipo="personale", titolari=(who,), connection_id=conn.id, source_uid=f.uid, mask=f.mask,
                          institution=conn.institution_name)
        await store.save_account(a)
        await store.save_health(Health(a.id, None, now, conn.consent_expires_at, "ok", ""))
        if hashes.get(f.uid):
            await ledger.save_account_ref(conn.id, f.uid, KIND_IDENT, hashes[f.uid])
        accounts.append(a)
    await ledger.save_policy(conn.id, pol)
    if one_session_per_user:
        await ledger.set_one_session(conn.provider, conn.institution_id, True)
    return AdoptResult(conn, accounts, True, pol)


async def adopt_session(store: NativeStore, provider: BankFeedProvider, person: str, session_id: str,
                        institution_id: str = "") -> Tuple[Connection, List[StoredAccount]]:
    """The seam `service.adopt_session` (slice B, `POST connections/{id}/adopt`) calls. Persists the connection and its accounts
    and raises `ProviderError` (`AdoptionError`, `ConsentExpired`) for every refusal. The call guard is NOT optional: the ledger is
    the store's own (`store.ledger`, a test hook) or the Postgres one from the same DSN; with none, it fails closed (no bank call)."""
    ledger = getattr(store, "ledger", None)
    if ledger is None:
        from .budget import PgLedger
        from .store import dsn_from_env
        dsn = dsn_from_env()
        if not dsn:
            raise AdoptionError("ledger_unavailable", "the call ledger is not available: no bank call was made")
        ledger = PgLedger(dsn)
        try:
            await ledger.ensure_schema()
        except StoreError as e:
            raise AdoptionError("ledger_unavailable", "the call ledger is not available: no bank call was made") from e
    r = await adopt_with_ledger(store, provider, ledger, person, session_id)
    if institution_id and not r.connection.institution_id.strip(":"):
        r.connection.institution_id = institution_id
        await store.save_connection(r.connection)
    return r.connection, r.accounts


# ---------------------------------------------------------------------------------------------------------------------------
# Hand-over file: ONLY session ids and their end date (never an account number, name, URL or token).
# ---------------------------------------------------------------------------------------------------------------------------
@dataclass
class SessionRef:
    session_id: str
    expires_at: Optional[datetime] = None


def _dt(v) -> Optional[datetime]:
    try:
        d = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def _read_private(path: str) -> bytes:
    """Reads a hand-over file, refusing one that other users could read (it is a credential-like list)."""
    st = os.stat(path)
    if st.st_mode & (stat.S_IRWXG | stat.S_IRWXO):
        raise AdoptionError("file_not_private", "the hand-over file must be mode 0600 (owner only)")
    with open(path, "rb") as f:
        return f.read()


def parse_session_file(raw: bytes) -> List[SessionRef]:
    """`{"sessions": [{"session_id": ..., "consent_expires_at": ...}]}` (or the bare list). Any other field is ignored, so a
    full export of the other workflow can be fed as it is and nothing but those two fields is ever read."""
    try:
        d = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as e:
        raise AdoptionError("bad_file", "the hand-over file is not valid JSON") from e
    items = d.get("sessions") if isinstance(d, dict) else d
    if not isinstance(items, list):
        raise AdoptionError("bad_file", "the hand-over file has no list of sessions")
    out, seen = [], set()
    for it in items:
        sid = str(it.get("session_id") or "").strip() if isinstance(it, dict) else ""
        if sid and sid not in seen:
            seen.add(sid)
            out.append(SessionRef(sid, _dt(it.get("consent_expires_at") or it.get("valid_until"))))
    if not out:
        raise AdoptionError("bad_file", "the hand-over file lists no session")
    return out


def export_session_file(src: str, dst: str) -> int:
    """Copies ONLY session id + end date from the other workflow's `sessions.json` into a new 0600 file (`dst` must not exist).
    Meant for a tmpfs path (`/dev/shm`). Returns the number of sessions written."""
    with open(src, "rb") as f:
        refs = parse_session_file(f.read())
    body = json.dumps({"sessions": [{"session_id": r.session_id, "consent_expires_at": r.expires_at.isoformat() if r.expires_at else ""}
                                     for r in refs]}).encode()
    fd = os.open(dst, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(body)
    return len(refs)


def shred(path: str) -> None:
    """Best effort: overwrite with zeros, then unlink (tmpfs only: never leaves the RAM)."""
    try:
        n = os.path.getsize(path)
        with open(path, "r+b") as f:
            f.write(b"\0" * n)
            f.flush()
            os.fsync(f.fileno())
    finally:
        os.unlink(path)


async def adopt_many(store: NativeStore, provider: BankFeedProvider, ledger: CallLedger, person: str, refs: List[SessionRef],
                     policy: Optional[ConnectionPolicy] = None, one_session_per_user: bool = False, dry_run: bool = True,
                     clock: Optional[Callable[[], datetime]] = None) -> List[Dict[str, object]]:
    """One row per session: `{n, status, accounts}` with a stable status code, never an id. `dry_run` (the default) makes NO
    bank call and writes nothing: it reports what would happen (`would_adopt`, `expired`, `already_linked`)."""
    clock = clock or (lambda: datetime.now(timezone.utc))
    known = {c.id: c for c in await store.connections()}
    rows: List[Dict[str, object]] = []
    for n, r in enumerate(refs, 1):
        row: Dict[str, object] = {"n": n, "status": "", "accounts": 0}
        rows.append(row)
        if r.session_id in known:
            row["status"] = "already_linked" if known[r.session_id].person.lower() == person.strip().lower() else "linked_to_other"
            continue
        if r.expires_at is not None and r.expires_at <= clock():
            row["status"] = "expired"                      # known locally: no bank call is worth making
            continue
        if dry_run:
            row["status"] = "would_adopt"
            continue
        try:
            res = await adopt_with_ledger(store, provider, ledger, person, r.session_id, policy, one_session_per_user, clock)
            row["status"], row["accounts"] = "adopted", len(res.accounts)
        except ConsentExpired:
            row["status"] = "expired"
        except AdoptionError as e:
            row["status"] = e.code
            if e.code in ("rate_limited", "daily_budget", "ledger_unavailable"):
                break                                      # the guard says stop: do not try the others
    return rows


async def _main(argv: Optional[List[str]] = None) -> int:  # pragma: no cover - thin CLI over adopt_session
    ap = argparse.ArgumentParser(prog="python -m finance_agent.native.adopt",
                                 description="Adopt an existing Enable Banking session (no new consent). Prints codes only.")
    ap.add_argument("--person")
    ap.add_argument("--session-id", help="one session id (prefer --from-file: an id on the command line lands in shell history)")
    ap.add_argument("--from-file", help="hand-over file (session ids + end dates, mode 0600, on tmpfs); shredded after --apply")
    ap.add_argument("--export-from", help="the other workflow's sessions.json: writes ONLY ids and end dates to --to (0600), then stops")
    ap.add_argument("--to", help="with --export-from: new file path (under /dev/shm)")
    ap.add_argument("--apply", action="store_true", help="with --from-file: really adopt (the default is a dry run: no bank call, no write)")
    ap.add_argument("--keep-file", action="store_true", help="do not shred the hand-over file after --apply")
    ap.add_argument("--provider", default="enable_banking")
    ap.add_argument("--one-session-per-user", action="store_true", help="flag the bank: never start a new authorisation for it")
    ap.add_argument("--one-fetch-per-day", action="store_true", help="restricted policy: 1 call/account/day, booked transactions only")
    a = ap.parse_args(argv)
    if a.export_from:
        if not a.to:
            print("error: --to is needed")
            return 2
        try:
            print(f"exported: sessions={export_session_file(a.export_from, a.to)}")
        except (AdoptionError, OSError) as e:
            print(f"error: export failed: {getattr(e, 'code', type(e).__name__)}")
            return 2
        return 0
    if not a.person or bool(a.session_id) == bool(a.from_file):
        print("error: --person and exactly one of --session-id / --from-file are needed")
        return 2
    from . import enabled, providers
    from .budget import PgLedger
    from .store import PgStore, dsn_from_env
    if not enabled():
        print("FINANCE_NATIVE_ENABLED is off: nothing to do")
        return 0
    pol = shadow_policy(a.one_fetch_per_day)
    if a.from_file:
        try:
            refs = parse_session_file(_read_private(a.from_file))
        except (AdoptionError, OSError) as e:
            print(f"error: hand-over file: {getattr(e, 'code', type(e).__name__)}")
            return 2
        if not a.apply:                                  # dry run: fully offline for the bank, reads the local store only
            store = PgStore(dsn_from_env())
            await store.ensure_schema()
            rows = await adopt_many(store, None, None, a.person, refs, pol, a.one_session_per_user, dry_run=True)  # type: ignore[arg-type]
            for r in rows:
                print(f"session {r['n']}: {r['status']}")
            print(f"dry-run: sessions={len(rows)} bank_calls_planned={sum(1 for r in rows if r['status'] == 'would_adopt')} (nothing written)")
            return 0
    store, ledger = PgStore(dsn_from_env()), PgLedger(dsn_from_env())
    try:
        await store.ensure_schema()
        await ledger.ensure_schema()
        provider = providers.build(a.provider)
        try:
            if a.from_file:
                rows = await adopt_many(store, provider, ledger, a.person, refs, pol, a.one_session_per_user, dry_run=False)
                for r in rows:
                    print(f"session {r['n']}: {r['status']} accounts={r['accounts']}")
                if not a.keep_file and all(r["status"] in ("adopted", "already_linked", "expired") for r in rows):
                    shred(a.from_file)
                    print("hand-over file shredded")
                return 0 if all(r["status"] in ("adopted", "already_linked") for r in rows) else 2
            r = await adopt_with_ledger(store, provider, ledger, a.person, a.session_id, pol, a.one_session_per_user)
        finally:
            await provider.aclose()
    except AdoptionError as e:
        print(f"error: adoption failed: {e.code}")
        return 2
    except (providers.ProviderError, StoreError) as e:
        print(f"error: adoption failed: {type(e).__name__}")
        return 2
    print(f"adopted: accounts={len(r.accounts)} created={r.created} allowance_today={r.policy.allowance()}")
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(asyncio.run(_main()))
