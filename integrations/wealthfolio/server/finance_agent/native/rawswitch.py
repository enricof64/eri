# SPDX-License-Identifier: MPL-2.0
"""ERI Finance raw ledger: switching the bank-data provider of an account without a duplicate and without losing history
(SPEC §925.2 rule 6, phase P1).

The identity of a transaction never depends on the provider: `dedup.fingerprint` hashes the ledger account, the day, the signed
amount, the currency and the normalised description, identical twins are counted (`occurrence`), and a provider's own ids are
aliases kept on the sightings. A switch therefore is: (1) say which ledger account the new provider's account is (a confirmed
`account_ref_map` row, many provider accounts to one ref), (2) download an OVERLAP window with the new provider, (3) plan it
against the ledger first (read-only) and write only what the plan says: what is already there gains a sighting, what is not is a new
record, what cannot be told (a similar description, a day apart) waits for the person, (4) keep the merge report.

Nothing here updates or deletes a ledger row, and a report carries counts, opaque account labels and tier names only: never an
amount, a description, an account number or a provider id.
"""
from __future__ import annotations

import dataclasses
import hashlib
import json
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Dict, List, Optional, Sequence

from . import dedup
from .rawledger import BatchSpec, ImportPlan, RawInput, RawSink

TIERS = ("known", "id", "pending_link", "decision", "fingerprint", "fuzzy", "surplus", "new")


@dataclass(frozen=True)
class Tolerance:
    """How far two descriptions of the same movement may drift apart. `fuzzy_days` is the booking/value date drift the fuzzy tier
    accepts (default 3, the engine's own); the description thresholds are the engine's (`AUTO_SCORE` 0.90 matches, `ASK_SCORE` 0.60
    asks the person, below that is a new record) and are the same for every provider on purpose."""
    fuzzy_days: int = dedup.FUZZY_DAYS


@dataclass
class AccountSwitch:
    provider_account_uid: str
    inputs: List[RawInput]
    account_ref: Optional[str] = None            # the ledger account the person confirmed; None = the mapping already stored
    institution: str = ""


@dataclass
class AccountMerge:
    label: str                                   # first characters of a hash of the ref: opaque, only to tell accounts apart
    state: str                                   # ok | waiting | dry_run | refused
    rows: int
    present: int = 0                             # already in the ledger (a sighting is added or nothing at all)
    new: int = 0
    doubtful: int = 0
    needs_review: int = 0                        # matched by id but day, amount or currency differ: never silent
    tiers: Dict[str, int] = field(default_factory=dict)
    written: Dict[str, int] = field(default_factory=dict)
    reason: str = ""

    def as_dict(self) -> Dict[str, Any]:
        return {"account": self.label, "state": self.state, "rows": self.rows, "present": self.present, "new": self.new,
                "doubtful": self.doubtful, "needs_review": self.needs_review, "tiers": dict(sorted(self.tiers.items())),
                "written": dict(sorted(self.written.items())), "reason": self.reason}


@dataclass
class MergeReport:
    person_label: str
    provider: str
    window: Dict[str, str]
    dry_run: bool
    accounts: List[AccountMerge]

    @property
    def complete(self) -> bool:
        """True when every account is settled: nothing waits for the person and nothing was refused."""
        return all(a.state in ("ok", "dry_run") and a.doubtful == 0 for a in self.accounts)

    def as_dict(self) -> Dict[str, Any]:
        body = {"provider": self.provider, "window": self.window, "dry_run": self.dry_run,
                "accounts": [a.as_dict() for a in self.accounts]}
        digest = hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()
        return {**body, "complete": self.complete, "digest": digest}


def label(ref: str) -> str:
    return hashlib.sha256(ref.encode()).hexdigest()[:8]


def merge_of(ip: ImportPlan, rows: int, ref: str) -> AccountMerge:
    """The merge report of one account from a plan (read-only)."""
    tiers: Dict[str, int] = {}
    review = 0
    for it in ip.plan.items:
        tiers[it.tier] = tiers.get(it.tier, 0) + 1
        review += 1 if it.needs_review else 0
    c = ip.counts
    return AccountMerge(label(ref), "ok", rows, c["present"], c["new"], c["doubtful"], review, tiers)


async def switch_provider(sink: RawSink, person: str, provider: str, accounts: Sequence[AccountSwitch], *, since: date,
                          until: date, actor: str = "", dry_run: bool = True, tolerance: Tolerance = Tolerance(),
                          connection_id: Optional[str] = None) -> MergeReport:
    """Brings the rows `provider` lists for an overlap window into the accounts the person named. `dry_run` (the default)
    plans and reports and writes nothing at all (no mapping, no batch, no key)."""
    out: List[AccountMerge] = []
    for acc in accounts:
        uid = acc.provider_account_uid
        existing = await sink.mapped_ref(person, provider, uid)
        ref = acc.account_ref or existing
        if not ref:
            out.append(AccountMerge(label(uid), "refused", len(acc.inputs), reason="no_mapping"))
            continue
        if existing and acc.account_ref and existing != acc.account_ref:
            out.append(AccountMerge(label(ref), "refused", len(acc.inputs), reason="mapping_conflict"))
            continue
        inputs = [dataclasses.replace(i, row=dataclasses.replace(i.row, account_ref=ref)) for i in acc.inputs]
        ip = await sink.preview(person, inputs, fuzzy_days=tolerance.fuzzy_days, feed_coverage=False)
        m = merge_of(ip, len(inputs), ref)
        if dry_run:
            m.state = "dry_run"
            out.append(m)
            continue
        if await sink.map_account(person, provider, uid, ref, actor or person) == "conflict":
            m.state, m.reason = "refused", "mapping_conflict"
            out.append(m)
            continue
        res = await sink.append(person, BatchSpec(provider, "backfill", connection_id, since, until), inputs,
                                fuzzy_days=tolerance.fuzzy_days)
        m.written = dict(res.stats)
        if res.counts != ip.counts:                       # the ledger moved between the plan and the write: say so
            m.reason = "plan_drift"
            m.present, m.new, m.doubtful = res.counts["present"], res.counts["new"], res.counts["doubtful"]
        if m.doubtful:
            m.state = "waiting"
        out.append(m)
    report = MergeReport(label(person), provider, {"from": since.isoformat(), "to": until.isoformat()}, dry_run, out)
    if not dry_run:
        d = report.as_dict()
        async with sink.store.session(person) as s:
            await s.audit(actor or person, "finance.raw.switch", f"switch provider={provider} accounts={len(out)} "
                          f"complete={d['complete']} digest={d['digest'][:16]}")
    return report


async def overlap_report(sink: RawSink, person: str, provider_a: str, provider_b: str, lo: date, hi: date) -> List[Dict[str, Any]]:
    """The auditable merge picture, read from the ledger afterwards: per account, how many records only `a` saw, only `b` saw,
    and both (the merged ones). Counts and opaque labels only; run it any time, it writes nothing."""
    return [{"account": label(ref), "only_a": a, "only_b": b, "both": both}
            for ref, a, b, both in await sink.overlap(person, provider_a, provider_b, lo, hi)]


# -- command line: the account map and the merge picture (the download itself is the normal sync job) --------------------------

def main(argv: Optional[Sequence[str]] = None) -> int:  # pragma: no cover - thin wrapper, parts tested separately
    import argparse
    import asyncio
    import sys

    ap = argparse.ArgumentParser(prog="python -m finance_agent.native.rawswitch", description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("map", help="confirm that a provider account is an account the ledger already has")
    m.add_argument("--person", required=True)
    m.add_argument("--provider", required=True)
    m.add_argument("--uid", required=True, help="the provider's account id")
    m.add_argument("--account-ref", required=True, help="the ledger account (ar1_...) from `maps`")
    ls = sub.add_parser("maps", help="the confirmed mappings, and the ledger accounts")
    ls.add_argument("--person", required=True)
    o = sub.add_parser("overlap", help="merge picture: records seen by one provider, the other, or both")
    o.add_argument("--person", required=True)
    o.add_argument("--from-provider", required=True)
    o.add_argument("--to-provider", required=True)
    o.add_argument("--since", required=True)
    o.add_argument("--until")
    ns = ap.parse_args(argv)

    async def amain() -> int:
        from . import enabled
        from .rawcrypto import RawLedgerUnavailable, raw_enabled
        from .rawledger import PgRawStore
        from .store import StoreError, dsn_from_env
        if not (enabled() and raw_enabled()):
            print("FINANCE_NATIVE_ENABLED and FINANCE_RAW_ENABLED must be on")
            return 2
        sink = RawSink(PgRawStore(dsn_from_env()))
        try:
            if ns.cmd == "maps":
                for ref in await sink.account_refs(ns.person):
                    print(f"account\t{ref}")
                for p, u, r in await sink.mappings(ns.person):
                    print(f"map\t{p}\t{u}\t{r}")
                return 0
            if ns.cmd == "map":
                if ns.account_ref not in await sink.account_refs(ns.person):
                    print("refused: that ledger account has no record yet (list them with `maps`)")
                    return 2
                out = await sink.map_account(ns.person, ns.provider, ns.uid, ns.account_ref, "operator")
                print(out)
                return 0 if out != "conflict" else 1
            rep = await overlap_report(sink, ns.person, ns.from_provider, ns.to_provider, date.fromisoformat(ns.since),
                                       date.fromisoformat(ns.until) if ns.until else date.today())
            print(json.dumps(rep, indent=2))
            return 0
        except (RawLedgerUnavailable, StoreError, ValueError) as e:
            print(f"refused: {getattr(e, 'code', type(e).__name__)}")
            return 2

    return asyncio.run(amain())


if __name__ == "__main__":  # pragma: no cover
    import sys
    sys.exit(main())
