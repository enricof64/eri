# SPDX-License-Identifier: MPL-2.0
"""Sync-time transfer linking: after the bank rows of a person are imported, turn the movements between the person's OWN accounts into stored
`finance.transfer_link` rows, so they are neither spending nor income in every aggregate (the one filter, `plan.filters.exclude_transfers`).

Nothing here touches a transaction: both legs are always imported as the bank gave them (the import never skips a row that looks like a transfer; the
`transfer_suspect` reason of `history purge-duplicates` only stops a DELETE). A link is an overlay row and `transfer_unlink` undoes it.

* UNAMBIGUOUS mirrored pair (the `own_pairs` rule of the cash-flow layer: same currency, equal and opposite amount to the cent, booked a few days
  apart, two different own accounts, and NOTHING else could be either leg) -> a stored `auto` link, reason `sync:mirror`.
* ONE-SIDED transfer (the other leg is in an account that is not synced): the description names one of the person's own accounts, by a hint from
  `FINANCE_OWN_ACCOUNT_HINTS` or by the label of a marked external own account, and exactly ONE account matches -> a stored `auto` one-sided link
  (`external_own`, `counterpart_account = ext:<id>`), reason `sync:own_hint`.
* AMBIGUOUS (several candidate legs, 2 against 3 legs such as a transfer plus a fee, or a description naming several own accounts) -> NOTHING is
  linked and nothing is dropped: the rows stay as imported and are counted as `review_*`; they are listed in the transfers queue
  (`finance_transfer_write`) where the person confirms or refuses.

Idempotent: a movement already in a live link, a remembered rejection or undo, and a one-sided decision are never proposed again, so a repeated pass
(derive or direct, the movement ids are the same content hash) writes nothing. Counts only in every output; never a description or an amount."""
from __future__ import annotations

import logging
import os
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Dict, List, Mapping, Optional, Sequence, Set, Tuple

from ..cashflow import Tx
from ..native.store import StoreError
from . import cashflow_match, cashflow_pairs
from .store_links import LinkStore
from .types import Link, PlanAccount, PlanTx, to_plan_txs

log = logging.getLogger("finance-agent.plan.sync_link")

ENV_SWITCH = "FINANCE_SYNC_LINK_TRANSFERS"          # default on; "0" / "off" keeps the old behaviour (nothing is linked at sync time)
ENV_HINTS = "FINANCE_OWN_ACCOUNT_HINTS"             # `Label=hint|hint;Other label=hint`, optionally `person/Label=...`
MIN_HINT = 4                                        # characters, letters and digits only (an IBAN suffix of 6 or more is recommended)
ACTOR = "sync"
PAIR_TAG, HINT_TAG = "sync:mirror", "sync:own_hint"


def enabled(env: Optional[Mapping[str, str]] = None) -> bool:
    e = os.environ if env is None else env
    return (e.get(ENV_SWITCH) or "on").strip().lower() not in ("0", "off", "false", "no")


def _norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "")
    return re.sub(r"[^A-Z0-9]", "", "".join(c for c in s if not unicodedata.combining(c)).upper())


def parse_hints(person: str, env: Optional[Mapping[str, str]] = None, externals: Sequence[Mapping[str, Any]] = ()) -> Dict[str, Tuple[str, ...]]:
    """{label: normalised hints} for one person: the env entries (`person/Label=` ones only for that person) plus the label of every marked external own
    account as a name hint. Hints shorter than `MIN_HINT` characters are dropped (too many false matches)."""
    e = os.environ if env is None else env
    out: Dict[str, Set[str]] = {}
    for part in (e.get(ENV_HINTS) or "").split(";"):
        if "=" not in part:
            continue
        label, hints = part.split("=", 1)
        label = label.strip()
        if "/" in label:
            who, label = (x.strip() for x in label.split("/", 1))
            if who != person:
                continue
        if not label:
            continue
        for h in hints.split("|"):
            if len(_norm(h)) >= MIN_HINT:
                out.setdefault(label, set()).add(_norm(h))
    for x in externals:
        lab = str(x.get("label") or "").strip()
        if lab and len(_norm(lab)) >= MIN_HINT:
            out.setdefault(lab, set()).add(_norm(lab))
    return {k: tuple(sorted(v)) for k, v in sorted(out.items())}


def one_sided(txs: Sequence[PlanTx], hints: Mapping[str, Tuple[str, ...]], skip: Set[str]) -> Tuple[List[Tuple[PlanTx, str]], List[Tuple[PlanTx, Tuple[str, ...]]]]:
    """(unique, ambiguous): movements whose description names exactly ONE own account / several. Pure."""
    uniq: List[Tuple[PlanTx, str]] = []
    amb: List[Tuple[PlanTx, Tuple[str, ...]]] = []
    for t in sorted(txs, key=lambda x: x.id):
        if t.id in skip or t.pending or t.cents == 0 or t.manual_spend or t.tipo in ("trasferimento", "investimento"):
            continue
        d = _norm(t.desc)
        hit = tuple(sorted(lab for lab, hs in hints.items() if any(h in d for h in hs)))
        if len(hit) == 1:
            uniq.append((t, hit[0]))
        elif len(hit) > 1:
            amb.append((t, hit))
    return uniq, amb


@dataclass
class LinkReport:
    person: str = ""
    pairs_linked: int = 0
    one_sided_linked: int = 0
    review_pairs: int = 0                  # ambiguous candidate sets: nothing linked, listed in the transfers queue
    review_one_sided: int = 0
    conflicts: int = 0                     # a leg was taken by another live link between the read and the write: left alone
    review_ids: List[str] = field(default_factory=list)      # movement ids of the one-sided ambiguous rows (ids only)

    def line(self) -> str:
        return (f"pairs_linked={self.pairs_linked} one_sided_linked={self.one_sided_linked} "
                f"review_pairs={self.review_pairs} review_one_sided={self.review_one_sided} conflicts={self.conflicts}")


class _NoRoles:
    async def roles(self, person: str):
        return []


async def link_person(person: str, txs: Sequence[Tx], accounts: Mapping[str, PlanAccount], links: LinkStore, today: date, *, roles_store: Any = None,
                      settings_store: Any = None, env: Optional[Mapping[str, str]] = None, window_days: int = cashflow_match.CP.PAIR_WINDOW_DAYS,
                      apply: bool = True, transport: Any = None) -> LinkReport:
    """Link the person's rows (`cashflow.Tx`, BEFORE the link overlay). With `apply=False` nothing is written (a dry run reports the same counts)."""
    rep = LinkReport(person)
    if not txs or not accounts:
        return rep
    res = await cashflow_pairs.propose(links, roles_store or _NoRoles(), person, txs, accounts, today, window_days=window_days, env=env, transport=transport)
    stored = await links.links(person)
    for p in res.get("pairs", ()):
        rep.pairs_linked += 1
        if apply:
            try:
                await links.save_link(person, Link(0, person, p["out"], p["in"], None, p["kind"], "auto", 1.0, (PAIR_TAG,), p["amount_cents"], p["out_account"],
                                                   p["in_account"], date.fromisoformat(p["out_day"]), date.fromisoformat(p["in_day"]), 0, None, 0, "engine"))
            except StoreError:
                rep.pairs_linked -= 1
                rep.conflicts += 1
    rep.review_pairs = len(res.get("queue", ()))
    # one-sided: legs that are in no pair and in no queue entry, not already decided (any one-sided row of any status except `stale` is remembered)
    busy = set(res.get("neutral", ())) | {x for q in res.get("queue", ()) for x in list(q["outs"]) + list(q["ins"])}
    busy |= {x for l in stored if l.live for x in (l.out_tx, l.in_tx) if x}
    busy |= {l.out_tx for l in stored if l.in_tx is None and l.status != "stale"}
    ptx = [t for t, raw in zip(to_plan_txs(txs), txs) if t.account in accounts and raw.source != "plan:fee"]
    externals = await links.externals(person)
    hints = parse_hints(person, env, externals)
    if hints and ptx:
        uniq, amb = one_sided(ptx, hints, busy)
        rep.review_one_sided = len(amb)
        rep.review_ids = [t.id for t, _ in amb]
        ext_ids = {str(e["label"]): int(e["id"]) for e in externals}
        for t, label in uniq:
            rep.one_sided_linked += 1
            if not apply:
                continue
            try:
                eid = ext_ids.get(label) or await links.add_external(person, label, "other")
                ext_ids[label] = eid
                await links.save_link(person, Link(0, person, t.id, None, f"ext:{eid}", "external_own", "auto", 0.9, (HINT_TAG,), abs(t.cents), t.account, "",
                                                   t.day, None, 0, None, 0, "engine"))
            except StoreError:
                rep.one_sided_linked -= 1
                rep.conflicts += 1
    if apply and settings_store is not None and (rep.pairs_linked or rep.one_sided_linked or rep.review_pairs or rep.review_one_sided):
        try:
            await settings_store.audit(ACTOR, person, f"sync_transfers {rep.line()}")
        except StoreError as e:      # the audit row is best effort: the links themselves carry who/when/why
            log.warning("sync_transfers audit not written (%s)", type(e).__name__)
    return rep
