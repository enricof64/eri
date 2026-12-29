# SPDX-License-Identifier: MPL-2.0
"""Operator command line for the person's accounts: read the list, set a readable name and the institution.

    python -m finance_agent.native.accounts_cli list --person NAME
    python -m finance_agent.native.accounts_cli set  --person NAME --account ID [--name N] [--institution I] [--apply] [--force-name]

`set` is a dry run unless `--apply`. It never replaces a name the person chose: a name is changed only while it is still a generic
placeholder (empty, `Account`, `Conto`, `Compte`) unless `--force-name` is given. The institution is only filled while empty unless
`--force-institution`. Nothing else of the account changes (balance, kind, links, movements). The same change is available to the
person in the app (`account_update` with `institution`). Output lists ids, kinds and the words typed here; never a balance or an
identifier of a bank account.
"""
from __future__ import annotations

import argparse
import asyncio
import sys
from dataclasses import replace
from typing import Callable, List, Optional, Sequence

from .model import StoredAccount

GENERIC_NAMES = {"", "account", "conto", "compte", "cuenta"}
MAX_TEXT = 60


def is_generic(name: str) -> bool:
    return (name or "").strip().lower() in GENERIC_NAMES


def plan_set(a: StoredAccount, *, name: str = "", institution: str = "", force_name: bool = False, force_institution: bool = False) -> StoredAccount:
    """The account as it would be stored; a chosen name and a known institution are kept unless forced."""
    new = a
    if name and (is_generic(a.name) or force_name):
        new = replace(new, name=name)
    if institution and (not a.institution or force_institution):
        new = replace(new, institution=institution)
    return new


async def run(argv: Sequence[str], *, store, out: Callable[[str], None] = print) -> int:
    p = argparse.ArgumentParser(prog="accounts_cli")
    p.add_argument("cmd", choices=("list", "set"))
    p.add_argument("--person", required=True)
    p.add_argument("--account", default="")
    p.add_argument("--name", default="")
    p.add_argument("--institution", default="")
    p.add_argument("--apply", action="store_true")
    p.add_argument("--force-name", action="store_true")
    p.add_argument("--force-institution", action="store_true")
    a = p.parse_args(list(argv))
    person = a.person.strip().lower()
    mine = [x for x in await store.accounts(person) if x.person == person]
    if a.cmd == "list":
        for x in sorted(mine, key=lambda x: (x.institution, x.kind, x.id)):
            out(f"{x.id} kind={x.kind} active={x.active} institution={'set' if x.institution else '-'} generic_name={is_generic(x.name)}")
        out(f"{len(mine)} account(s)")
        return 0
    acc = next((x for x in mine if x.id == a.account), None)
    if acc is None:
        out("refused: unknown account")
        return 2
    if len(a.name) > MAX_TEXT or len(a.institution) > MAX_TEXT or any(ord(c) < 32 for c in a.name + a.institution):
        out(f"refused: a name is a short text (up to {MAX_TEXT} characters)")
        return 2
    new = plan_set(acc, name=a.name.strip(), institution=a.institution.strip(), force_name=a.force_name, force_institution=a.force_institution)
    changes = [k for k in ("name", "institution") if getattr(new, k) != getattr(acc, k)]
    out(f"{acc.id}: {'would change ' + ', '.join(changes) if changes else 'nothing to change'}" + ("" if a.apply or not changes else " (dry run: add --apply)"))
    if changes and a.apply:
        await store.save_account(new)
        out("saved")
    return 0


async def _main() -> int:  # pragma: no cover - thin wiring
    from . import enabled
    from .store import PgStore, dsn_from_env
    if not enabled():
        print("FINANCE_NATIVE_ENABLED is off: nothing to do")
        return 0
    dsn = dsn_from_env()
    if not dsn:
        print("error: the native store is not configured")
        return 2
    store = PgStore(dsn)
    await store.ensure_schema()
    return await run(sys.argv[1:], store=store)


if __name__ == "__main__":  # pragma: no cover
    sys.exit(asyncio.run(_main()))
