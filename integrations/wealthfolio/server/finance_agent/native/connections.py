# SPDX-License-Identifier: MPL-2.0
"""Operator CLI for bank connections: `revoke` ends a bank session from ERI (opt-in, dry run by default).

    python -m finance_agent.native.connections revoke --person P --connection ID [--allow-revoke] [--ignore-external-consumer] [--apply]

* Without `--apply` nothing is sent and nothing is written: it prints what would happen.
* `--allow-revoke` is the explicit opt-in for THIS connection; `--apply` without it is refused (a dry run does not need it).
* A connection whose session an external consumer shares (`external_consumer`) is refused: the session ends for the other workflow
  too. `--ignore-external-consumer` is the operator's explicit override (the cutover runbook explains when).
* The provider must support revocation; the call goes through the call ledger (see `revoke.py`). Output carries counts and codes
  only, never the session id or the application's key.
"""
from __future__ import annotations

import argparse
import asyncio
import getpass
import sys
from datetime import datetime
from typing import Callable, List, Optional

from .budget import BudgetedProvider, CallLedger
from .providers import BankFeedProvider, BudgetExceeded, RevokeError
from .revoke import RevokeRefused, revoke_connection, short_ref
from .store import NativeStore, StoreError


async def run_cli(argv: List[str], store: NativeStore, ledger: CallLedger, make_provider: Callable[[str], BankFeedProvider],
                  actor: str = "", clock: Optional[Callable[[], datetime]] = None, out: Callable[[str], None] = print) -> int:
    ap = argparse.ArgumentParser(prog="python -m finance_agent.native.connections", description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("revoke", help="end a bank session at the provider and forget it (opt-in)")
    r.add_argument("--person", required=True)
    r.add_argument("--connection", required=True, help="the connection id, as `policy list` prints it")
    r.add_argument("--allow-revoke", action="store_true", help="the explicit opt-in for this connection")
    r.add_argument("--ignore-external-consumer", action="store_true", help="operator override: revoke although another workflow shares the session")
    r.add_argument("--apply", action="store_true", help="really revoke (the default is a dry run)")
    a = ap.parse_args(argv)
    who = actor or "cli:" + getpass.getuser()
    provider = None
    try:
        if a.apply:
            # the provider of THIS connection, behind the call guard
            conn = next((c for c in await store.connections() if c.id == a.connection and c.person.strip().lower() == a.person.strip().lower()), None)
            if conn is not None and a.allow_revoke:
                provider = BudgetedProvider(make_provider(conn.provider), ledger, await ledger.policy(conn.id), conn.id, clock)
        res = await revoke_connection(store, provider, ledger, a.person, a.connection, allow_revoke=a.allow_revoke, apply=a.apply,  # type: ignore[arg-type]
                                      actor=who, ignore_external_consumer=a.ignore_external_consumer, clock=clock)
    except RevokeRefused as e:
        out(f"error: {e.code}: {e}")
        return 2
    except (RevokeError, BudgetExceeded) as e:
        out(f"error: revoke failed: {getattr(e, 'code', 'provider_error')} (nothing was changed here; run it again later)")
        return 2
    except StoreError as e:
        out(f"error: store: {e}")
        return 2
    finally:
        if provider is not None:
            await provider.aclose()
    p = res.plan
    out(f"connection {p.ref}: institution={p.institution or '-'} accounts={p.accounts} external_consumer={p.external_consumer}")
    if not res.applied:
        out("dry-run: no bank call, nothing written (add --apply). Effect: the session ends at the bank for every consumer of it, "
            "ERI keeps the accounts and movements as statement-fed accounts, and the session cannot be adopted again.")
        return 0
    out(f"revoked: bank={'revoked' if res.revoked_at_bank else 'already_gone'} accounts_detached={res.accounts_detached} tombstone=written audit=written")
    return 0


async def _main(argv: Optional[List[str]] = None) -> int:  # pragma: no cover - thin wiring over run_cli
    from . import enabled, providers
    from .budget import PgLedger
    from .store import PgStore, dsn_from_env
    if not enabled():
        print("FINANCE_NATIVE_ENABLED is off: nothing to do")
        return 0
    dsn = dsn_from_env()
    if not dsn:
        print("error: the native store is not configured")
        return 2
    store, ledger = PgStore(dsn), PgLedger(dsn)
    await store.ensure_schema()
    await ledger.ensure_schema()
    return await run_cli(list(sys.argv[1:] if argv is None else argv), store, ledger, providers.build)


if __name__ == "__main__":  # pragma: no cover
    sys.exit(asyncio.run(_main()))
