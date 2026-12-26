# SPDX-License-Identifier: MPL-2.0
"""Slice A, read side: the person's accounts with their flags, their securities, and the linked purchases with the proposals.
Plain dicts for the screens. Only the caller's own rows; a joint account is marked, never described beyond the caller's view."""
from __future__ import annotations

from typing import Any, Dict, List

from ..native.portfolio.types import ActivityType
from .ctx import BooksCtx
from . import securities as S


async def accounts_view(ctx: BooksCtx, person: str) -> Dict[str, Any]:
    nat, sec = await ctx.get("native"), await ctx.get("security")
    flags = await sec.account_flags(person)
    live_sec = {x for l in await sec.links(person, ("confirmed",)) for x in (l.broker_account, l.out_account)}
    out: List[Dict[str, Any]] = []
    for a in await nat.accounts(person):
        card, role = flags.get(a.id, (False, ""))
        # a holder sees an account that lists them; only the row's owner may edit it
        out.append({"id": a.id, "name": a.name, "kind": a.kind, "currency": a.currency, "mask": (a.mask or "")[-4:],
                    "active": a.active, "manual": a.manual, "joint": a.tipo == "cointestato", "editable": a.person == person and a.tipo != "cointestato",
                    "is_card": card, "liquidity_role": role or None, "in_live_link": a.id in live_sec})
    return {"accounts": out, "basis": "Your own accounts. A joint account is declared by the operator and is not edited here. Archiving keeps the history."}


async def securities_view(ctx: BooksCtx, person: str) -> Dict[str, Any]:
    ps = await S._ps(ctx)
    sec = await ctx.get("security")
    linked_by_inst: Dict[str, int] = {}
    live = {l.activity_id for l in await sec.links(person, ("confirmed",))}
    for acct in await ps.accounts(person):
        acts = await ps.activities(person, [acct.account_id])
        for a in acts:
            if a.type == ActivityType.BUY and a.instrument and S.root_of(acts, a.id) in live and a.id not in {x.supersedes for x in acts if x.supersedes}:
                linked_by_inst[a.instrument] = linked_by_inst.get(a.instrument, 0) + 1
    out = []
    for i in await ps.instruments(person):
        out.append({"id": i.id, "name": i.name, "kind": i.kind, "currency": i.currency, "isin": i.isin or None, "ticker": i.ticker or None,
                    "exchange_mic": i.exchange_mic or None, "aliases": len(await ps.aliases(person, i.id)), "linked_purchases": linked_by_inst.get(i.id, 0)})
    return {"securities": out, "basis": "Your own securities. A security is added once; more identifiers can be attached to it."}


async def links_view(ctx: BooksCtx, person: str) -> Dict[str, Any]:
    sec = await ctx.get("security")
    ps = await S._ps(ctx)
    ls = await sec.links(person)
    live = [l for l in ls if l.live]
    lots = {}
    for acct in {l.broker_account for l in live}:
        for lot in await ps.lots(person, acct):
            lots.setdefault(lot.origin_activity_id, lot.id)
    rows = [{"id": l.id, "activity_id": l.activity_id, "lot_id": lots.get(l.lot_activity_id), "broker_account": l.broker_account, "out_tx": l.out_tx,
             "out_account": l.out_account, "out_day": l.out_day.isoformat() if l.out_day else None, "currency": l.currency,
             "amount_cents": l.amount_cents, "decided_at": l.decided_at} for l in live]
    by_out: Dict[str, Dict[str, Any]] = {}
    for l in live:
        o = by_out.setdefault(l.out_tx, {"out_tx": l.out_tx, "currency": l.currency, "outflow_cents": l.outflow_cents, "allocated_cents": 0})
        o["allocated_cents"] += l.amount_cents
    for o in by_out.values():
        o["unallocated_cents"] = max(0, o["outflow_cents"] - o["allocated_cents"])
    return {"allocations": rows, "outflows": sorted(by_out.values(), key=lambda o: o["out_tx"]), "proposals": await S.proposals(ctx, person),
            "rejected": sum(1 for l in ls if l.state == "rejected"),
            "basis": "An outflow can fund several purchases and a purchase can be funded by several outflows: you allocate an amount, never the whole "
                     "by default. The allocated part counts as invested, the rest stays spending and stays visible. Nothing is allocated automatically "
                     "and the agent can only propose: you confirm each allocation on a sheet that shows its exact effect. Undo restores both sides."}
