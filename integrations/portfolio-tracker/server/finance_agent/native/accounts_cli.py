# SPDX-License-Identifier: MPL-2.0
"""Operator command line for the person's accounts: read the list, set a readable name and the institution.

    python -m finance_agent.native.accounts_cli list --person NAME
    python -m finance_agent.native.accounts_cli set  --person NAME --account ID [--name N] [--institution I] [--apply] [--force-name]
    python -m finance_agent.native.accounts_cli plan   --person NAME --plan-file F.json --revert-file R.json [--apply]
    python -m finance_agent.native.accounts_cli revert --person NAME --revert-file R.json [--apply]
    python -m finance_agent.native.accounts_cli asset|asset-revert --person NAME ...   (properties: see assets_cli.py)
    python -m finance_agent.native.accounts_cli link-detect --person NAME
    python -m finance_agent.native.accounts_cli link --person NAME --primary ID --alias ID --revert-file R.json [--accept-possible] [--confirm-primary ID --confirm-alias ID --apply]
    python -m finance_agent.native.accounts_cli link-revert --person NAME --revert-file R.json [--apply] [--force]
    python -m finance_agent.native.accounts_cli terms  --person NAME --account LOAN_ID --plan-file T.json [--apply]
    python -m finance_agent.native.accounts_cli loan create --person NAME --name N --opening-balance AMOUNT [--currency EUR] [--dry-run]

`set` is a dry run unless `--apply`. It never replaces a name the person chose: a name is changed only while it is still a generic
placeholder (empty, `Account`, `Conto`, `Compte`) unless `--force-name` is given. The institution is only filled while empty unless
`--force-institution`. Nothing else of the account changes (balance, kind, links, movements). The same change is available to the
person in the app (`account_update` with `institution`). `terms` fills the terms of a loan account (`principal_initial`, `rate_annual`, `rate_kind`, `instalment`, `instalment_every`,
`maturity_date`, `next_due`; ISO dates) from a JSON file, ONLY the fields that are still empty, and prints the previous values of
those it changed. `plan` applies a batch from a JSON file `{"accounts": [{"account": ID, "name": N, "institution": I, "tipo": "personale|cointestato",
"titolari": [..], "is_card": bool, "liquidity_role": R}], "rentals": [{"account": ID, "asset": ID}]}` (every key but `account` optional):
a dry run unless `--apply`; it writes the previous values to `--revert-file` (mode 0600) BEFORE the first write and `revert` puts them back.
A chosen name, a known institution, a declared joint account, a set card flag or liquidity role and an existing rental block are never
overwritten. A `rentals` entry marks the asset as a rental with the account as its `rent_account` and links the account to the asset.
`terms` also takes `"insurance": [{"from": "YYYY-MM-DD", "monthly": 12.5}, ...]` (the monthly loan insurance in force from each date until the next step,
apart from the instalment): filled only while the loan has no insurance step yet. `loan create` makes ONE manual loan account for the person (the same checks and the
same id as the app's `account_create` with kind loan; the opening balance is the amount still owed and is stored negative whatever sign is typed). It applies unless
`--dry-run`, is idempotent (the same name and currency again changes nothing), and writes one audit line (operation name and account id, no amount).
`link-detect` lists the pairs of accounts that look like ONE shared account connected by two holders (counts and opaque ids only); `link` makes the pair one
account in the native layer (SPEC 1010.2: the primary becomes joint with both holders, the other copy is archived), a dry run unless `--apply`, with a revert
file written first (new, mode 0600, never over an existing file); `--apply` also needs both ids typed back (`--confirm-primary`,
`--confirm-alias`); `link-revert` puts both accounts back and refuses when either was edited since (`--force` overrides). The raw ledger is never touched.
Output lists ids, kinds and the words typed here; never a balance or an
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


_BEFORE_KEYS = ("name", "institution", "tipo", "titolari")


async def plan_apply(plan: dict, person: str, *, native, security, assets, apply: bool, revert_file: str,
                     out: Callable[[str], None] = print) -> int:
    import json
    import os
    from ..assets import model as M
    mine = {x.id: x for x in await native.accounts(person) if x.person == person}
    flags = await security.account_flags(person)
    arecs = {x.id: x for x in await assets.assets(person)}
    revert = {"person": person, "accounts": {}, "flags": {}, "assets": {}, "links_added": []}
    todo: list = []
    for e in plan.get("accounts", []):
        acc = mine.get(e.get("account", ""))
        if acc is None:
            out("refused: an account of the plan is not yours")
            return 2
        new = plan_set(acc, name=str(e.get("name", "")).strip(), institution=str(e.get("institution", "")).strip())
        if e.get("tipo") == "cointestato" and acc.tipo == "personale" and tuple(acc.titolari) == (person,) and e.get("titolari"):
            new = replace(new, tipo="cointestato", titolari=tuple(str(t).strip().lower() for t in e["titolari"]))
        card, role = flags.get(acc.id, (False, ""))
        want_card = True if (e.get("is_card") and not card) else None
        want_role = e["liquidity_role"] if (e.get("liquidity_role") and not role) else None
        if new != acc or want_card is not None or want_role is not None:
            todo.append(("account", acc, new, want_card, want_role))
            revert["accounts"][acc.id] = {k: (list(getattr(acc, k)) if k == "titolari" else getattr(acc, k)) for k in _BEFORE_KEYS}
            revert["flags"][acc.id] = [card, role]
    for e in plan.get("rentals", []):
        rec, acc = arecs.get(e.get("asset", "")), mine.get(e.get("account", ""))
        if rec is None or acc is None:
            out("refused: a rental of the plan names an asset or an account that is not yours")
            return 2
        links = await assets.links(person, rec.id, "account")
        new_rec = rec
        if rec.subtype in (None, "") and not rec.rental:
            new_rec = replace(rec, subtype="rental", rental={"rent_account": acc.id})
        have = any(l.target_id == acc.id for l in links)
        if new_rec is not rec or not have:
            todo.append(("rental", rec, new_rec, acc.id, have))
            revert["assets"][rec.id] = {"subtype": rec.subtype, "rental": rec.rental}
    out(f"{len(todo)} change(s) planned" + ("" if apply or not todo else " (dry run: add --apply)"))
    if not apply or not todo:
        return 0
    fd = os.open(revert_file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:                       # the way back is on disk BEFORE the first write
        json.dump(revert, fh)
    for t in todo:
        if t[0] == "account":
            _, acc, new, card, role = t
            if new != acc:
                await native.save_account(new)
            if card is not None or role is not None:
                await security.set_flags(person, acc.id, card, role)
        else:
            _, rec, new_rec, account_id, have = t
            if new_rec is not rec:
                await assets.save_asset(person, new_rec)
            if not have:
                l = await assets.add_link(person, M.Link("account", account_id, rec.id, origin="manual", confirmed=True, created_by=person))
                revert["links_added"].append(l.id)
    with open(revert_file, "w", encoding="utf-8") as fh:
        json.dump(revert, fh)
    out("applied")
    return 0


async def revert_apply(person: str, revert_file: str, *, native, security, assets, apply: bool, out: Callable[[str], None] = print) -> int:
    import json
    d = json.load(open(revert_file, encoding="utf-8"))
    if d.get("person") != person:
        out("refused: that revert file is another person's")
        return 2
    mine = {x.id: x for x in await native.accounts(person)}
    n = len(d["accounts"]) + len(d["assets"]) + len(d["links_added"])
    out(f"{n} item(s) to restore" + ("" if apply else " (dry run: add --apply)"))
    if not apply:
        return 0
    for aid, b in d["accounts"].items():
        if aid in mine:
            await native.save_account(replace(mine[aid], name=b["name"], institution=b["institution"], tipo=b["tipo"], titolari=tuple(b["titolari"])))
            card, role = d["flags"].get(aid, [False, ""])
            await security.set_flags(person, aid, bool(card), role or "")
    arecs = {x.id: x for x in await assets.assets(person)}
    for rid, b in d["assets"].items():
        if rid in arecs:
            await assets.save_asset(person, replace(arecs[rid], subtype=b["subtype"], rental=b["rental"]))
    for lid in d["links_added"]:
        await assets.delete_link(person, lid)
    out("restored")
    return 0


async def loan_create(person: str, name: str, opening_balance: str, currency: str, *, store, ledger=None, dry_run: bool = False,
                      out: Callable[[str], None] = print) -> int:
    from ..books import accounts as BA
    from ..plan.opsbase import OpError
    try:
        args = BA._v_create({"name": name, "kind": "loan", "currency": currency or "EUR", "balance": opening_balance})
    except OpError as e:
        out(f"refused: {e}")
        return 2
    acc = BA.new_account(person, args)
    if acc.balance is not None:
        acc = replace(acc, balance=-abs(acc.balance))             # a debt: negative, like every loan account
    if any(x.id == acc.id for x in await store.accounts(person)):
        out(f"{acc.id}: already there, nothing to change")
        return 0
    if dry_run:
        out(f"{acc.id}: would create 1 loan account (dry run)")
        return 0
    await store.save_account(acc)
    if ledger is not None:
        await ledger.audit("operator", f"person:{person}", f"accounts.loan_create account={acc.id}")
    out(f"{acc.id}: created 1 loan account")
    return 0


async def run(argv: Sequence[str], *, store, out: Callable[[str], None] = print, security=None, assets=None, ledger=None) -> int:
    p = argparse.ArgumentParser(prog="accounts_cli")
    p.add_argument("cmd", choices=("list", "set", "plan", "revert", "terms", "loan", "asset", "asset-revert", "link-detect", "link", "link-revert"))
    p.add_argument("sub", nargs="?", default="", choices=("", "create"))
    p.add_argument("--primary", default="")
    p.add_argument("--alias", default="")
    p.add_argument("--accept-possible", action="store_true")
    p.add_argument("--confirm-primary", default="")
    p.add_argument("--confirm-alias", default="")
    p.add_argument("--force", action="store_true")
    p.add_argument("--allow-history-loss", action="store_true")
    p.add_argument("--opening-balance", default="")
    p.add_argument("--currency", default="EUR")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--plan-file", default="")
    p.add_argument("--revert-file", default="")
    p.add_argument("--person", required=True)
    p.add_argument("--account", default="")
    p.add_argument("--name", default="")
    p.add_argument("--institution", default="")
    p.add_argument("--apply", action="store_true")
    p.add_argument("--force-name", action="store_true")
    p.add_argument("--force-institution", action="store_true")
    a = p.parse_args(list(argv))
    person = a.person.strip().lower()
    if a.cmd in ("link-detect", "link", "link-revert"):
        from . import account_link as AL
        if a.cmd == "link-detect":
            return await AL.detect(store, person, ledger=ledger, out=out)
        if not a.revert_file or (a.cmd == "link" and not (a.primary and a.alias)):
            out("refused: link needs --primary, --alias and --revert-file; link-revert needs --revert-file")
            return 2
        if a.cmd == "link":
            return await AL.link(store, person, a.primary, a.alias, apply=a.apply, revert_file=a.revert_file, accept_possible=a.accept_possible,
                                 allow_history_loss=a.allow_history_loss, confirm_primary=a.confirm_primary,
                                 confirm_alias=a.confirm_alias, ledger=ledger, out=out)
        return await AL.revert(store, person, a.revert_file, apply=a.apply, force=a.force, out=out)
    if a.cmd == "loan":
        if a.sub != "create" or not a.name.strip() or a.opening_balance == "":
            out("refused: loan create needs --name and --opening-balance")
            return 2
        return await loan_create(person, a.name.strip(), a.opening_balance, a.currency, store=store, ledger=ledger, dry_run=a.dry_run, out=out)
    if a.cmd == "terms":
        import json
        from datetime import date as _date
        from ..assets import model as M
        if assets is None or not a.plan_file or not a.account:
            out("refused: terms needs --account and --plan-file")
            return 2
        want = json.load(open(a.plan_file, encoding="utf-8"))
        if not any(x.id == a.account and x.kind == "loan" and x.person == person for x in await store.accounts(person)):
            out("refused: not a loan account of yours")
            return 2
        cur = (await assets.terms(person)).get(a.account) or M.Terms(a.account, person)
        changed = []
        new_ins = ()
        if "insurance" in want and not cur.insurance:
            try:
                new_ins = M.clean_insurance(want["insurance"])
            except ValueError as e:
                out(f"refused: {e}")
                return 2
            if new_ins:
                changed.append("insurance")
        for k in ("principal_initial", "rate_annual", "rate_kind", "instalment", "instalment_every", "maturity_date", "next_due"):
            if k in want and getattr(cur, k) in (None, ""):
                v = _date.fromisoformat(want[k]) if k in ("maturity_date", "next_due") else want[k]
                cur = replace(cur, **{k: v})
                changed.append(k)
        out(f"{a.account}: " + (("would fill " + ", ".join(changed)) if changed else "nothing to fill") + ("" if a.apply or not changed else " (dry run: add --apply)"))
        if changed and a.apply:
            await assets.put_terms(person, cur)
            if new_ins:
                await assets.put_insurance(person, a.account, new_ins)
            out("saved (the fields were empty before; revert = clear them)")
        return 0
    if a.cmd in ("asset", "asset-revert"):
        import json
        from . import assets_cli as AC
        if not a.revert_file or (a.cmd == "asset" and not a.plan_file) or assets is None:
            out("refused: asset needs --plan-file and --revert-file, asset-revert needs --revert-file")
            return 2
        if a.cmd == "asset":
            return await AC.asset_plan(json.load(open(a.plan_file, encoding="utf-8")), person, native=store, assets=assets, apply=a.apply,
                                       revert_file=a.revert_file, out=out)
        return await AC.asset_revert(person, a.revert_file, assets=assets, apply=a.apply, out=out)
    if a.cmd in ("plan", "revert"):
        import json
        if not a.revert_file or (a.cmd == "plan" and not a.plan_file) or security is None or assets is None:
            out("refused: plan needs --plan-file and --revert-file, revert needs --revert-file")
            return 2
        if a.cmd == "plan":
            return await plan_apply(json.load(open(a.plan_file, encoding="utf-8")), person, native=store, security=security, assets=assets,
                                    apply=a.apply, revert_file=a.revert_file, out=out)
        return await revert_apply(person, a.revert_file, native=store, security=security, assets=assets, apply=a.apply, out=out)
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
    from .budget import PgLedger
    ledger = PgLedger(dsn)
    from ..assets.store import PgAssets
    from ..books.store_a import PgSecurity
    assets, security = PgAssets(dsn), PgSecurity(dsn)
    await assets.ensure_schema()
    return await run(sys.argv[1:], store=store, security=security, assets=assets, ledger=ledger)


if __name__ == "__main__":  # pragma: no cover
    sys.exit(asyncio.run(_main()))
