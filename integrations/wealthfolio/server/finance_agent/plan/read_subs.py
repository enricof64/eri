# SPDX-License-Identifier: MPL-2.0
"""Read-side builder of slice B4: items, events, profiles, optimisation flags and yearly totals (SPEC 943.8, 943.10). Read-only."""
from __future__ import annotations

from dataclasses import replace
from datetime import date
from typing import Any, Dict, List, Mapping, Optional, Sequence

from . import subscriptions as S
from .merchants import alias_matches, normalise
from .store_subs import Item, SubsStore
from .types import PlanTx

BASIS = ("Detected from the booked payments of your accounts (transfers between your own accounts left out): same merchant, regular "
         "interval, similar amount. ERI reports facts and options; it never cancels, pauses or contacts a merchant.")


async def detect_for(store: SubsStore, person: str, txs: Sequence[PlanTx], today: date) -> Dict[str, Any]:
    profiles = {p.id: p for p in await store.profiles(person)}
    aliases = await store.aliases(person)
    info: Dict[str, S.MerchantInfo] = {}
    restricted = [a for a in aliases if a.match]
    rest_ids = {a.id: {t.id for t in txs if alias_matches(a, t)} for a in restricted}
    for a in aliases:
        p = profiles.get(a.merchant_id)
        if p is not None and not a.match:
            info[a.key] = S.MerchantInfo(p.id, p.name, p.kind, p.service_group, p.category, p.origin == "person")
    claimed = set().union(*rest_ids.values()) if rest_ids else set()
    streams = S.detect([t for t in txs if t.id not in claimed], today, info)
    for a in restricted:                                   # a narrowed definition applies to ITS payments only
        p = profiles.get(a.merchant_id)
        if p is None:
            continue
        sub = [t for t in txs if t.id in rest_ids[a.id]]
        streams += S.detect(sub, today, {a.key: S.MerchantInfo(p.id, p.name, p.kind, p.service_group, p.category, p.origin == "person")})
    return {"streams": streams, "profiles": profiles, "aliases": aliases}


def _apply_items(streams: Sequence[S.Stream], items: Mapping[str, Item]) -> List[Dict[str, Any]]:
    out = []
    for s in streams:
        it = items.get(s.sid)
        state = it.state if it and it.state != "candidate" else "active"
        out.append({"sid": s.sid, "name": (it.user_label if it and it.user_label else s.display), "merchant": s.display, "kind": s.kind or None,
                    "service_group": s.service_group or None, "category": s.category or None, "cadence": s.cadence, "amount": s.last_amount,
                    "yearly": s.yearly, "direction": s.direction, "first_seen": s.first_seen.isoformat(), "last_seen": s.last_seen.isoformat(),
                    "next_due": s.next_due.isoformat() if s.next_due else None, "state": state, "tier": s.tier, "confidence": s.confidence,
                    "origin": "person" if (it and it.origin == "person") or s.origin == "person" else "detected", "occurrences": s.n,
                    "price_history": [list(p) for p in s.price_history[-6:]], "account_id": s.account})
    return out


async def subscriptions_view(store: SubsStore, person: str, txs: Sequence[PlanTx], today: date, state: str = "", with_flags: bool = True,
                             annual_offers: Optional[Mapping[str, Any]] = None, alternatives: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
    d = await detect_for(store, person, txs, today)
    streams = d["streams"]
    items = {i.sid: i for i in await store.items(person)}
    hidden = {sid for sid, i in items.items() if i.state == "dismissed"}
    shown = [s for s in streams if s.sid not in hidden or state == "dismissed"]
    rows = _apply_items(shown, items)
    if state:
        rows = [r for r in rows if r["state"] == state or (state == "maybe" and r["tier"] == "maybe")]
    outs = [r for r in rows if r["direction"] == "out"]
    live = [s for s in shown if s.sid not in hidden and items.get(s.sid, Item("", "", "", "", "")).state not in ("paused", "ended", "dismissed")]
    ev = [e for e in S.events(live, today)]
    opt = S.optimisation(live, ev, annual_offers, alternatives) if with_flags else None
    return {"as_of": today.isoformat(), "items": [r for r in outs if r["tier"] == "active"], "maybe": [r for r in outs if r["tier"] == "maybe"],
            "income": [r for r in rows if r["direction"] == "in"],
            "events": [{"kind": e.kind, "sid": e.sid, "basis": e.basis, **e.data} for e in ev],
            "profiles": [{"id": p.id, "name": p.name, "kind": p.kind, "what_it_is": p.what_it_is, "service_group": p.service_group or None,
                          "origin": p.origin, "sources": list(p.sources)} for p in d["profiles"].values()],
            "optimisation": opt,
            "yearly_total": round(sum(r["yearly"] for r in outs if r["tier"] == "active" and r["state"] == "active"), 2), "basis": BASIS}
