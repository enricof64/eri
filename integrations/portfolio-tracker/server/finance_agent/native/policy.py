# SPDX-License-Identifier: MPL-2.0
"""Operator CLI for the per-connection call policy (SPEC §932): see it, give ERI a share of the daily calls, or put it back.

    python -m finance_agent.native.policy list  --person P
    python -m finance_agent.native.policy set   --person P --connection ID --max-calls N --reserved M [--one-fetch|--no-one-fetch] [--apply]
    python -m finance_agent.native.policy reset --person P --connection ID [--apply]

* `list` prints, per connection of the person: its id (opaque), the institution label, the number of accounts, the state, the
  consent end date, the policy fields and the computed ERI allowance (calls per account and day) with today's use. It never
  prints an account number, a mask or an account name.
* `set` and `reset` are a DRY RUN unless `--apply` is given: they print the policy and the ERI allowance before and after.
  A connection of another person is refused exactly like an unknown one. The change is idempotent (same values: nothing is
  written) and every applied change leaves one `finance.audit` row: who, when (the row's timestamp), old -> new.
* The ERI allowance is `max_calls_per_day - external_reserved_per_day`, forced to 0 on a one-fetch bank while an external
  consumer is configured (`ConnectionPolicy.allowance`). Raising it takes calls away from the other workflow of the same
  session: that is the operator's call (cutover phase 4).
"""
from __future__ import annotations

import argparse
import asyncio
import getpass
import sys
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional

from .adopt import shadow_policy
from .budget import CallLedger, day_of
from .providers import ENDPOINTS, ConnectionPolicy
from .store import NativeStore, StoreError

MAX_CALLS_CEILING = 8          # no bank allows more per day than this in practice: a typo above it is refused


class PolicyError(Exception):
    """A refusal with a stable code and a message with numbers only."""

    def __init__(self, code: str, message: str = ""):
        super().__init__(message or code)
        self.code = code


@dataclass
class Change:
    connection_id: str
    old: ConnectionPolicy
    new: ConnectionPolicy
    applied: bool = False

    @property
    def unchanged(self) -> bool:
        return self.old.to_dict() == self.new.to_dict()


def _fields(p: ConnectionPolicy) -> str:
    return (f"max_calls_per_day={p.max_calls_per_day} external_reserved_per_day={p.external_reserved_per_day} "
            f"one_fetch_per_day={p.one_fetch_per_day} external_consumer={p.external_consumer}")


def _day(d: Optional[datetime]) -> str:
    return d.astimezone(timezone.utc).date().isoformat() if d else "-"


async def _own_connection(store: NativeStore, person: str, connection_id: str):
    """The connection, only if it is the person's. Unknown and foreign look the same (no hint about somebody else's ids)."""
    who = (person or "").strip().lower()
    for c in await store.connections():
        if c.id == connection_id and c.person.strip().lower() == who:
            return c
    raise PolicyError("connection_not_found", "no such connection for this person")


async def connection_rows(store: NativeStore, ledger: CallLedger, person: str, now: datetime) -> List[Dict[str, Any]]:
    who = (person or "").strip().lower()
    accounts = [a for a in await store.accounts(who) if a.person.strip().lower() == who]
    day, rows = day_of(now), []
    for c in sorted((c for c in await store.connections() if c.person.strip().lower() == who), key=lambda c: c.id):
        mine = [a for a in accounts if a.connection_id == c.id]
        pol = await ledger.policy(c.id)
        used = [await ledger.used(c.id, a.source_uid, day) for a in mine]
        rows.append({"id": c.id, "institution": c.institution_name, "accounts": len(mine), "state": c.state,
                     "consent_until": _day(c.consent_expires_at), "policy": pol, "allowance": pol.allowance(),
                     "used_today_max": max(used, default=0), "used_today_total": sum(used)})
    return rows


def format_row(r: Dict[str, Any]) -> str:
    return (f"connection {r['id']}: institution={r['institution'] or '-'} accounts={r['accounts']} state={r['state']} "
            f"consent_until={r['consent_until']}\n  {_fields(r['policy'])}\n"
            f"  eri_allowance_per_account={r['allowance']} used_today_max_per_account={r['used_today_max']} "
            f"used_today_total={r['used_today_total']}")


def build_set(old: ConnectionPolicy, max_calls: int, reserved: int, one_fetch: Optional[bool]) -> ConnectionPolicy:
    if not 0 <= reserved <= max_calls <= MAX_CALLS_CEILING:
        raise PolicyError("bad_numbers", f"need 0 <= reserved <= max-calls <= {MAX_CALLS_CEILING} (got max-calls={max_calls}, reserved={reserved})")
    one = old.one_fetch_per_day if one_fetch is None else one_fetch
    if one and max_calls > 1:
        raise PolicyError("one_fetch_limit", "a one-fetch connection allows at most 1 call per day: use --max-calls 1 (or --no-one-fetch)")
    kw: Dict[str, Any] = {"max_calls_per_day": max_calls, "external_reserved_per_day": reserved, "one_fetch_per_day": one}
    if old.one_fetch_per_day and not one:
        kw["endpoints"] = ENDPOINTS                      # leaving the restricted mode gives the normal endpoint list back
    return replace(old, **kw)


async def apply_change(store: NativeStore, ledger: CallLedger, person: str, connection_id: str, new_for: Callable[[ConnectionPolicy], ConnectionPolicy],
                       action: str, apply: bool, actor: str) -> Change:
    await _own_connection(store, person, connection_id)
    old = await ledger.policy(connection_id)
    ch = Change(connection_id, old, new_for(old))
    if apply and not ch.unchanged:
        await ledger.save_policy(connection_id, ch.new)
        await ledger.audit(actor, f"person:{person.strip().lower()}",
                           f"policy.{action} connection={connection_id} max {old.max_calls_per_day}->{ch.new.max_calls_per_day} "
                           f"reserved {old.external_reserved_per_day}->{ch.new.external_reserved_per_day} "
                           f"one_fetch {old.one_fetch_per_day}->{ch.new.one_fetch_per_day} "
                           f"allowance {old.allowance()}->{ch.new.allowance()}")
        ch.applied = True
    return ch


def format_change(ch: Change, apply: bool) -> List[str]:
    out = [f"before: {_fields(ch.old)} eri_allowance_per_account={ch.old.allowance()}",
           f"after:  {_fields(ch.new)} eri_allowance_per_account={ch.new.allowance()}"]
    if ch.unchanged:
        out.append("unchanged: nothing written")
    elif ch.applied:
        out.append("applied: policy saved, audit row written")
    else:
        out.append("dry-run: nothing written (add --apply)")
    return out


async def run_cli(argv: List[str], store: NativeStore, ledger: CallLedger, now: Optional[datetime] = None, actor: str = "",
                  out: Callable[[str], None] = print) -> int:
    ap = argparse.ArgumentParser(prog="python -m finance_agent.native.policy", description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("list", "set", "reset"):
        p = sub.add_parser(name)
        p.add_argument("--person", required=True)
        if name != "list":
            p.add_argument("--connection", required=True, help="connection id as printed by `list`")
            p.add_argument("--apply", action="store_true", help="really write (the default is a dry run)")
        if name == "set":
            p.add_argument("--max-calls", type=int, required=True)
            p.add_argument("--reserved", type=int, required=True, help="calls per account and day kept for the other workflow")
            p.add_argument("--one-fetch", dest="one_fetch", action=argparse.BooleanOptionalAction, default=None)
    a = ap.parse_args(argv)
    now = now or datetime.now(timezone.utc)
    who = actor or "cli:" + getpass.getuser()
    try:
        if a.cmd == "list":
            rows = await connection_rows(store, ledger, a.person, now)
            for r in rows:
                out(format_row(r))
            out(f"connections={len(rows)}")
            return 0
        if a.cmd == "set":
            new_for = lambda old: build_set(old, a.max_calls, a.reserved, a.one_fetch)      # noqa: E731
        else:
            new_for = lambda old: shadow_policy(old.one_fetch_per_day)                       # noqa: E731
        ch = await apply_change(store, ledger, a.person, a.connection, new_for, a.cmd, a.apply, who)
    except PolicyError as e:
        out(f"error: {e.code}: {e}")
        return 2
    except StoreError as e:
        out(f"error: store: {e}")
        return 2
    for line in format_change(ch, a.apply):
        out(line)
    return 0


async def _main(argv: Optional[List[str]] = None) -> int:  # pragma: no cover - thin wiring over run_cli
    from . import enabled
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
    return await run_cli(list(sys.argv[1:] if argv is None else argv), store, ledger)


if __name__ == "__main__":  # pragma: no cover
    sys.exit(asyncio.run(_main()))
