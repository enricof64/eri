# SPDX-License-Identifier: MPL-2.0
"""Cash-flow layer, slice CF1b (docs/dev/eri-finance-cashflow.md 24.1, 24.6): transfers between the person's OWN accounts, paired and kept out of
income, spending, spendable, budget, flows and reserves. The matcher is the `own_pairs` op (`cashflow_match`, Rust or the Python reference); this module
feeds it from the stores and turns its answer into LINKS for the one filter (`filters.exclude_transfers`), reusing `finance.transfer_link`:

* an UNAMBIGUOUS pair (nothing else could be its other leg) is a virtual `auto` link, computed at read time and never stored: nothing to undo, nothing
  to migrate, and it follows the data;
* an AMBIGUOUS candidate set is a queue entry with every option and none chosen: the person confirms one (`pair_confirm`, approved write) and only then
  does a stored `confirmed` link exist;
* `pair_clear` undoes a stored pair or refuses a proposed one (a stored `rejected` link the matcher never proposes again).

Nothing here writes a transaction or `finance.account`; with the cash-flow layer off the stores are not even opened."""
from __future__ import annotations

import logging
from datetime import date
from typing import Any, Dict, List, Mapping, Sequence

from ..cashflow import Tx
from . import cashflow_match, filters
from .types import Link, PlanAccount, tx_ids, to_plan_txs

log = logging.getLogger("finance-agent.plan.cashflow")

HISTORY_DAYS = 400
FEE_SOURCE = "plan:fee"


def roles_by_account(rows) -> Dict[str, List[str]]:
    out: Dict[str, List[str]] = {}
    for r in rows:
        out.setdefault(r.account_id, []).append(r.role)
    return {k: sorted(v) for k, v in out.items()}


async def propose(links_store, roles_store, person: str, txs: Sequence[Tx], accounts: Mapping[str, PlanAccount], today: date, *,
                  window_days: int = cashflow_match.CP.PAIR_WINDOW_DAYS, env=None, transport=None) -> Dict[str, Any]:
    """The matcher's answer for the person's rows (`cashflow.Tx`, as the screens read them). Live links (stored) and refused pairs are passed in, so a
    pair already decided is never proposed again."""
    ids = tx_ids(txs)
    skip = {i for t, i in zip(txs, ids) if t.source == FEE_SOURCE}                  # a derived fee row is not a movement
    links = await links_store.links(person)
    linked = {x for l in links if l.live for x in (l.out_tx, l.in_tx) if x} | skip
    rejected = [(l.out_tx, l.in_tx) for l in links if l.status in ("rejected", "undone") and l.in_tx]
    roles = roles_by_account(await roles_store.roles(person))
    return await cashflow_match.own_pairs(to_plan_txs(txs), list(accounts.values()), today, window_days=window_days, own=accounts, linked=linked,
                                          rejected=rejected, roles=roles, env=env, transport=transport)


def virtual_links(person: str, res: Mapping[str, Any]) -> List[Link]:
    """The unambiguous pairs as `auto` links with id 0 (never stored): what the one filter reads."""
    return [Link(0, person, p["out"], p["in"], None, p["kind"], "auto", 1.0, ("cashflow_pair",), p["amount_cents"], p["out_account"], p["in_account"],
                 date.fromisoformat(p["out_day"]), date.fromisoformat(p["in_day"]), 0, None, 0, "engine") for p in res.get("pairs", ())]


async def overlay(links_store, roles_store, person: str, txs: List[Tx], accounts: Mapping[str, PlanAccount], today: date, *, wide=None, **kw) -> List[Tx]:
    """`txs` with the unambiguous own-to-own pairs retagged «transfer» by the one filter. Ambiguous candidates stay as they are until confirmed.
    `wide` is the same person's raw rows over a LARGER range than `txs` (a pair can straddle the edge of the window shown); the pairs are proposed on it
    and applied to `txs` by id, which is stable across windows."""
    if not accounts or not txs:
        return list(txs)
    res = await propose(links_store, roles_store, person, txs if wide is None else wide, accounts, today, **kw)
    links = virtual_links(person, res)
    return filters.exclude_transfers(txs, links, tx_ids(txs)) if links else list(txs)


def named(res: Mapping[str, Any], accounts: Mapping[str, PlanAccount]) -> Dict[str, Any]:
    """The matcher's answer with the account names added, for the screens: ids and amounts only, never a description."""
    name = lambda a: accounts[a].name if a in accounts else ""   # noqa: E731
    pairs = [{**p, "out_name": name(p["out_account"]), "in_name": name(p["in_account"]), "amount": round(p["amount_cents"] / 100, 2)} for p in res.get("pairs", ())]
    queue = [{**q, "amount": round(q["amount_cents"] / 100, 2)} for q in res.get("queue", ())]
    return {"pairs": pairs, "queue": queue, "neutral": list(res.get("neutral", ())), "window_days": res.get("window_days"), "engine": res.get("engine")}
