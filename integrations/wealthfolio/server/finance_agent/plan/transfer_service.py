# SPDX-License-Identifier: MPL-2.0
"""B1 orchestration (SPEC 943.5): from the person's bank-feed rows to links. The engine (`transfers.py`) is pure; this module adds the
stores. The matcher re-runs after every sync/import (`plan.run`) and its review queue is DERIVED on demand: only links, rejections,
undos and rules are stored, never a proposal."""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from ..cashflow import Tx
from . import filters, flags, transfers as T
from .settings import PlanSetting
from .store_links import LinkStore
from .types import Link, PlanAccount, PlanTx, default_role, tx_ids, to_plan_txs

UNDO_WINDOW_DAYS = 30


def build_accounts(conti: Sequence[Any], native_accounts: Sequence[Any] = (), flags_: Mapping[str, Tuple[bool, str]] = {},
                   person_names: Sequence[str] = ()) -> Dict[str, PlanAccount]:
    """PlanAccounts of the person's scope: wrapper `Conto`s (id, name only) enriched by native accounts (kind, mask, currency) and the
    `is_card` / `liquidity_role` columns. Holder names are the person's own, used only for the text signal on this server."""
    nat = {a.id: a for a in native_accounts}
    out: Dict[str, PlanAccount] = {}
    for c in conti:
        n = nat.get(c.id)
        card, role = flags_.get(c.id, (False, ""))
        out[c.id] = PlanAccount(c.id, getattr(c, "nome", "") or c.id, getattr(n, "kind", "bank") if n else "bank",
                                (getattr(n, "mask", "") or "")[-4:] if n else "", getattr(n, "currency", "EUR") if n else "EUR",
                                card, role, tuple(person_names))
    return out


def params_from_env(env: Optional[Mapping[str, str]] = None, rate=None) -> T.Params:
    return T.Params(holidays=flags.holidays(env), rate=rate)


@dataclass
class MatchResult:
    auto_applied: List[Link] = field(default_factory=list)
    queue: List[T.Component] = field(default_factory=list)
    unallocated: List[PlanTx] = field(default_factory=list)
    stale: int = 0
    rules_created: int = 0
    pairs: int = 0
    scores: List[float] = field(default_factory=list)


def _to_link(pr: T.Pair, status: str, decided_by: str) -> Link:
    return Link(0, "", pr.out.id, pr.inn.id, None, pr.kind, status, pr.score,
                tuple(pr.reason) + ((f"rule:{pr.rule_id}",) if pr.rule_id else ()), -pr.out.cents, pr.out.account, pr.inn.account,
                pr.out.day, pr.inn.day, pr.fee_cents, pr.fx_rate, pr.fx_cost_cents, decided_by)


async def match(person: str, txs: Sequence[Tx], accounts: Mapping[str, PlanAccount], store: LinkStore, setting: PlanSetting,
                today: date, params: Optional[T.Params] = None, *, apply: bool = False) -> MatchResult:
    """Run the matcher over `txs` (the feed rows BEFORE the link overlay). With `apply` it stores auto-links (only with the person's
    opt-in), marks stale links and learns rules; without it nothing is written (a dry run / the on-demand queue)."""
    p = params or T.Params()
    txs = [t for t in txs if t.source != "plan:fee"]          # derived fee rows are not movements
    ptx = to_plan_txs(txs)
    links = await store.links(person)
    rules = await store.rules(person)
    live_ids = {x for l in links if l.live for x in (l.out_tx, l.in_tx) if x}
    rejected = {(l.out_tx, l.in_tx) for l in links if l.status in ("rejected", "undone") and l.in_tx}
    confirmed: Dict[Tuple[str, str], int] = {}
    for l in links:
        if l.status == "confirmed":
            confirmed[(l.out_account, l.in_account)] = confirmed.get((l.out_account, l.in_account), 0) + 1
    res = MatchResult()
    if ptx:
        win = (min(t.day for t in ptx), max(t.day for t in ptx))
        stale = T.stale_links(links, {t.id for t in ptx}, win)
        res.stale = len(stale)
        if apply:
            for lid in stale:
                await store.set_status(person, lid, "stale", "engine")
    pairs = T.candidate_pairs(ptx, accounts, today, p, skip=live_ids, rejected=rejected, rules=rules, confirmed=confirmed)
    res.pairs = len(pairs)
    res.scores = [x.score for x in pairs]
    out = T.resolve(pairs, auto_on=setting.transfers_auto)
    res.queue = list(out.review)
    res.unallocated = T.unallocated_card_settlements(ptx, accounts, live_ids)
    if apply:
        for pr in out.auto:
            res.auto_applied.append(await store.save_link(person, _to_link(pr, "auto", "engine")))
        fresh = await store.links(person)
        for r in T.learn_rules(fresh, rules):
            await store.add_rule(person, r)
            res.rules_created += 1
    return res


async def overlay(store: LinkStore, person: str, txs: List[Tx], allocated: Optional[Dict[str, int]] = None) -> List[Tx]:
    """The single filter, fed from the store: what `_load_txs` returns when the transfers feature is on for this person. `allocated` is the books'
    allocation of outflows to securities purchases ({movement id: cents}), applied by the same filter module after the links."""
    links = await store.links(person, ("auto", "confirmed"))
    ids = tx_ids(txs)
    return filters.exclude_invested(filters.exclude_transfers(txs, links, ids), allocated or {}, ids)


async def undo_effects(store: LinkStore, person: str, link: Link, today: date) -> None:
    """After an undo of an AUTO link made by a rule: two undos of that rule in 30 days switch it to «review only» (943.5.6)."""
    rid = next((int(r.split(":")[1]) for r in link.reason if r.startswith("rule:")), None)
    if rid is None or link.decided_by != "engine":
        return
    n = 0
    for l in await store.links(person, ("undone",)):
        if f"rule:{rid}" in l.reason and l.decided_at and (today - date.fromisoformat(l.decided_at[:10])).days <= UNDO_WINDOW_DAYS:
            n += 1
    if n >= 2:
        await store.set_review_only(person, rid, True)
