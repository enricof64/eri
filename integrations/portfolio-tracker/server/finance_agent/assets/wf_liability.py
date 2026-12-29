# SPDX-License-Identifier: MPL-2.0
"""One-time move of the wrapper's liabilities (mortgages, loans) into the native store (SPEC 922.3, native mode).

    python -m finance_agent.assets.wf_liability {preview|commit|verify|revert} --person NAME [options]

Companion of `wf_migrate` (the manually valued assets). A native liability is an ACCOUNT of kind `loan` plus a row of terms
(`finance.liability_terms`). The wrapper stores a liability as an asset whose latest quote is the residual principal, so that is
the only fact carried over: residual, its day and the currency. Rate, instalment, maturity and the link to a property are NOT in the
wrapper: they stay empty for the owner to type (never guessed).

Same shape as the other importers:

* **Read only on the wrapper** (the `AssetSource` of `wf_migrate`).
* **Preview is the default and writes nothing.** `commit` refuses unless `--expect-liabilities` is the preview's number.
* **Idempotent and never overwriting.** The native id is `ln_` + 12 hex of a hash of (tag, wrapper id); an account that exists is left
  as it is (a later manual edit survives). Resumable.
* **Provenance.** `source_uid = migration:<TAG>:<hash>` on the account, `manual = true`; the wrapper id itself is never stored.
* **Revert list.** `commit` writes the ids it created (mode 0600) BEFORE the first write. `revert` (dry run unless `--apply`) switches a
  migrated account off (`active = false`): the store has no account delete, and a switched-off loan leaves net worth. A full rollback is
  the dump taken before the run.
* **Verify.** Equality checks, MATCH or MISMATCH, counts only.
* The balance is stored negative (a debt); every reader takes its absolute value.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from ..native.model import StoredAccount
from ..native.store import NativeStore, StoreError
from . import model as M
from .store import AssetStore
from .wf_migrate import (LIABILITY, TAG, AssetSource, MigrateError, RestAssetSource, _h, _read_revert, _write_private, _day, cents, enabled)

PREFIX = "migration:" + TAG + ":"


def parse_history(rows: Sequence[Mapping[str, Any]]) -> Dict[date, Tuple[int, str]]:
    """{day: (cents of the ABSOLUTE value, currency)}: a wrapper may store a debt as a negative quote; the last row of a day wins."""
    out: Dict[date, Tuple[int, str]] = {}
    for q in rows or []:
        d = _day(q.get("timestamp") or q.get("date") or q.get("day"))
        c = cents(q.get("close"))
        if d is None or c is None:
            continue
        out[d] = (abs(c), str(q.get("currency") or "").strip().upper())
    return out


def native_id(wrapper_id: str) -> str:
    return "ln_" + _h(TAG, "loan", wrapper_id)[:12]


@dataclass
class PlannedLoan:
    wrapper_id: str
    native_id: str
    name: str
    currency: str
    residual_cents: int
    as_of: date
    active: bool
    is_new: bool


@dataclass
class Plan:
    loans: List[PlannedLoan] = field(default_factory=list)
    skipped_no_value: int = 0
    skipped_no_currency: int = 0
    other_currency_quotes: int = 0

    @property
    def new(self) -> int:
        return sum(1 for x in self.loans if x.is_new)

    @property
    def present(self) -> int:
        return sum(1 for x in self.loans if not x.is_new)

    def as_dict(self) -> Dict[str, Any]:
        return {"liabilities_new": self.new, "liabilities_present": self.present, "skipped_no_value": self.skipped_no_value,
                "skipped_no_currency": self.skipped_no_currency, "quotes_in_another_currency_ignored": self.other_currency_quotes}


async def build_plan(source: AssetSource, native: NativeStore, person: str) -> Plan:
    plan = Plan()
    have = {a.id for a in await native.accounts(person)}
    for a in sorted(await source.assets(), key=lambda r: str(r.get("id"))):
        wid = str(a.get("id") or "")
        if not wid or str(a.get("kind") or "").upper() != LIABILITY:
            continue
        hist = parse_history(await source.quote_history(wid))
        if not hist:
            plan.skipped_no_value += 1
            continue
        ccy = str(a.get("quoteCcy") or "").strip().upper() or sorted(hist.items())[-1][1][1]
        if not M.CCY.match(ccy):
            plan.skipped_no_currency += 1
            continue
        usable = {d: c for d, (c, qc) in hist.items() if qc in ("", ccy)}
        plan.other_currency_quotes += len(hist) - len(usable)
        if not usable:
            plan.skipped_no_value += 1
            continue
        day = max(usable)
        nid = native_id(wid)
        plan.loans.append(PlannedLoan(wrapper_id=wid, native_id=nid, name=str(a.get("name") or a.get("displayCode") or "Loan")[:200], currency=ccy,
                                      residual_cents=usable[day], as_of=day, active=a.get("isActive", True) is not False, is_new=nid not in have))
    return plan


async def commit(native: NativeStore, assets: AssetStore, person: str, plan: Plan, expect: int, revert_file: str) -> Dict[str, int]:
    if plan.new != expect:
        raise MigrateError(f"the plan changed since the preview (liabilities {plan.new}): preview again")
    prior = _read_revert(revert_file)
    todo = [x for x in plan.loans if x.is_new]
    ids = sorted(set(prior.get("assets", [])) | {x.native_id for x in todo})
    _write_private(revert_file, json.dumps({"tag": TAG, "person": person, "assets": ids}, indent=2))        # BEFORE the first write
    made = 0
    for x in todo:
        amount = x.residual_cents / 100
        await native.save_account(StoredAccount(
            id=x.native_id, person=person, name=x.name, kind="loan", currency=x.currency, tipo="personale", titolari=(person,),
            source_uid=PREFIX + _h("ref", x.wrapper_id)[:16], balance=-amount, balance_at=x.as_of, manual=True, active=x.active))
        await assets.put_terms(person, M.Terms(account_id=x.native_id, person=person, principal_residual=amount, residual_as_of=x.as_of, source="manual"))
        made += 1
    return {"liabilities_added": made}


async def verify(source: AssetSource, native: NativeStore, assets: AssetStore, person: str) -> Dict[str, Any]:
    plan = await build_plan(source, native, person)
    mine = {a.id: a for a in await native.accounts(person)}
    terms = await assets.terms(person)
    missing = bad_balance = bad_terms = bad_kind = 0
    tot_w: Dict[str, int] = {}
    tot_n: Dict[str, int] = {}
    for x in plan.loans:
        a = mine.get(x.native_id)
        if a is None:
            missing += 1
            continue
        if a.kind != "loan" or a.currency != x.currency:
            bad_kind += 1
        got = cents(abs(a.balance)) if a.balance is not None else None
        tot_w[x.currency] = tot_w.get(x.currency, 0) + x.residual_cents
        tot_n[x.currency] = tot_n.get(x.currency, 0) + (got or 0)
        if got != x.residual_cents or a.balance_at != x.as_of:
            bad_balance += 1
        t = terms.get(x.native_id)
        if t is None or cents(t.principal_residual) != x.residual_cents or t.residual_as_of != x.as_of:
            bad_terms += 1
    res = {"liabilities": "MATCH" if not missing else "MISMATCH", "liabilities_missing_in_native": missing,
           "kind_and_currency": "MATCH" if not bad_kind else "MISMATCH", "residual_and_day": "MATCH" if not bad_balance else "MISMATCH",
           "terms": "MATCH" if not bad_terms else "MISMATCH", "sum_per_currency": "MATCH" if tot_w == tot_n else "MISMATCH",
           "liabilities_checked": len(plan.loans) - missing}
    res["ok"] = all(res[k] == "MATCH" for k in ("liabilities", "kind_and_currency", "residual_and_day", "terms", "sum_per_currency"))
    return res


async def revert(native: NativeStore, person: str, revert_file: str, apply: bool) -> Dict[str, int]:
    d = _read_revert(revert_file)
    out: Dict[str, int] = {}
    mine = {a.id: a for a in await native.accounts(person)}

    def bump(k: str) -> None:
        out[k] = out.get(k, 0) + 1
    for aid in d.get("assets", []):
        a = mine.get(aid)
        if a is None:
            bump("already_gone")
        elif not a.source_uid.startswith(PREFIX):
            bump("not_ours_kept")
        elif not a.active:
            bump("already_off")
        else:
            if apply:
                a.active = False
                await native.save_account(a)
            bump("switched_off" if apply else "would_switch_off")
    return out


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="finance_agent.assets.wf_liability", description="Move the wrapper's liabilities into the native store.")
    p.add_argument("cmd", choices=("preview", "commit", "verify", "revert"))
    p.add_argument("--person", required=True)
    p.add_argument("--expect-liabilities", type=int, default=-1)
    p.add_argument("--revert-file", default="")
    p.add_argument("--apply", action="store_true", help="revert: really switch off (default is a dry run)")
    p.add_argument("--json", action="store_true")
    return p


async def run(argv: Sequence[str], *, source: Optional[AssetSource] = None, native: Optional[NativeStore] = None, assets: Optional[AssetStore] = None,
              env: Optional[Mapping[str, str]] = None, out: Callable[[str], None] = print) -> int:
    a = _parser().parse_args(list(argv))
    if not enabled(env):
        out("refused: the native assets are off (FINANCE_ASSETS_ENABLED and FINANCE_NATIVE_ENABLED)")
        return 2
    close = None
    try:
        if native is None or assets is None:
            from ..native.store import PgStore, dsn_from_env
            from .store import PgAssets
            dsn = dsn_from_env(dict(env) if env is not None else None)
            if not dsn:
                out("refused: no native database configured (FINANCE_NATIVE_PG_DSN)")
                return 2
            native, assets = native or PgStore(dsn), assets or PgAssets(dsn)
        await native.ensure_schema()
        await assets.ensure_schema()
        if a.cmd == "revert":
            if not a.revert_file:
                out("refused: revert needs --revert-file")
                return 2
            out(json.dumps(await revert(native, a.person, a.revert_file, a.apply), sort_keys=True))
            return 0
        if source is None:
            source = RestAssetSource.from_env(env)
            close = source.aclose                                    # type: ignore[attr-defined]
        if a.cmd == "verify":
            res = await verify(source, native, assets, a.person)
            out(json.dumps(res, sort_keys=True) if a.json else "\n".join(f"{k}: {v}" for k, v in res.items() if k != "ok"))
            return 0 if res["ok"] else 1
        plan = await build_plan(source, native, a.person)
        if a.cmd == "preview":
            out(json.dumps(plan.as_dict(), indent=2, sort_keys=True) if a.json else " ".join(f"{k}={v}" for k, v in plan.as_dict().items()))
            return 0
        if not a.revert_file or a.expect_liabilities < 0:
            out("refused: commit needs --expect-liabilities (the preview's number) and --revert-file")
            return 2
        out(json.dumps(await commit(native, assets, a.person, plan, a.expect_liabilities, a.revert_file), sort_keys=True))
        return 0
    except (MigrateError, StoreError, OSError, ValueError) as e:
        out(f"refused: {e}" if not isinstance(e, OSError) else "refused: cannot read or write a file")
        return 2
    finally:
        if close is not None:
            await close()


def main(argv: Optional[Sequence[str]] = None) -> int:  # pragma: no cover - thin wrapper
    return asyncio.run(run(list(sys.argv[1:] if argv is None else argv)))


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
