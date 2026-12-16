# SPDX-License-Identifier: MPL-2.0
"""B1 read side: the data of the Transfers list (linked pairs, the review queue, learned rules, unallocated card settlements) as plain
dicts, each with its basis (SPEC 943.5.8, 943.2 principle 8)."""
from __future__ import annotations

from datetime import date
from typing import Any, Dict, List, Mapping, Sequence

from ..cashflow import Tx
from . import transfer_service as S, transfers as T
from .settings import PlanSetting
from .store_links import LinkStore
from .types import Link, PlanAccount, PlanTx, to_plan_txs


def _m(c: int) -> str:
    return f"{c / 100:.2f}"


def _leg(t: PlanTx, accts: Mapping[str, PlanAccount]) -> Dict[str, Any]:
    a = accts.get(t.account)
    return {"id": t.id, "day": t.day.isoformat(), "amount": _m(t.cents), "account": a.name if a else t.account, "description": t.desc[:80]}


def _pair(p: T.Pair, accts) -> Dict[str, Any]:
    return {"out": _leg(p.out, accts), "in": _leg(p.inn, accts), "score": p.score, "kind": p.kind, "reason": list(p.reason),
            "fee": _m(p.fee_cents) if p.fee_cents else None}


def _link(l: Link, accts) -> Dict[str, Any]:
    return {"id": l.id, "status": l.status, "kind": l.kind, "score": l.score, "decided_by": l.decided_by, "amount": _m(l.amount_cents),
            "out_day": l.out_day.isoformat() if l.out_day else None, "in_day": l.in_day.isoformat() if l.in_day else None,
            "out_account": getattr(accts.get(l.out_account), "name", l.out_account), "in_account": getattr(accts.get(l.in_account), "name", l.in_account) or None,
            "one_sided": l.in_tx is None, "fee": _m(l.fee_cents) if l.fee_cents else None, "reason": list(l.reason)}


async def transfers_view(person: str, txs: Sequence[Tx], accounts: Mapping[str, PlanAccount], store: LinkStore, setting: PlanSetting,
                         today: date, params=None, limit: int = 50) -> Dict[str, Any]:
    res = await S.match(person, txs, accounts, store, setting, today, params, apply=False)
    links = await store.links(person)
    rules = await store.rules(person)
    return {
        "basis": "pairs of movements of your own accounts; both stay as the bank gave them, the link only keeps them out of spending and income",
        "auto_link": setting.transfers_auto,
        "offer_auto_link": not setting.transfers_auto and bool(res.queue),
        "linked": [_link(l, accounts) for l in reversed([l for l in links if l.live])][:limit],
        "recent_undone": [_link(l, accounts) for l in reversed([l for l in links if l.status == "undone"])][:10],
        "queue": [{"why": c.why or "review", "options": [[_pair(p, accounts) for p in opt] for opt in (c.options or (c.pairs,))]}
                  for c in res.queue[:limit]],
        "rules": [{"id": r.id, "from": getattr(accounts.get(r.account_a), "name", r.account_a), "to": getattr(accounts.get(r.account_b), "name", r.account_b),
                   "text": r.text_pattern or None, "amount": _m(r.amount_cents) if r.amount_cents else None, "cadence": r.cadence or None,
                   "kind": r.kind, "review_only": r.review_only} for r in rules],
        "unallocated_card_settlements": [_leg(t, accounts) for t in res.unallocated[:limit]],
        "counts": {"linked": sum(1 for l in links if l.live), "queue": len(res.queue), "rules": len(rules), "stale": res.stale},
    }
