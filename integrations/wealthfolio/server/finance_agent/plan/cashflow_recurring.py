# SPDX-License-Identifier: MPL-2.0
"""The review queue of the annual and irregular detector (docs/dev/eri-finance-cashflow.md 5.7, slice CF2): what the detector found, minus what
the person already ignored, with what they accepted marked. Read only. A candidate is a fact with its reasons: it never moves a number and
never creates a reserve (principle 6); accepting writes through `recurring_set` (`ops_cashflow`), an approved op."""
from __future__ import annotations

from datetime import date
from typing import Any, Dict, List, Mapping, Optional, Sequence

from . import cashflow_match, cashflow_occurrence
from .merchants import alias_matches
from .store_subs import Item, SubsStore
from .subscriptions import MerchantInfo, detect
from .types import PlanTx

HISTORY_DAYS = 1100          # 36 months: the detector needs more than the 400 days of the pay period
MATERIAL_BP = 1500           # an ignored candidate comes back when its amount moved by more than this ...
MONTH_SHIFT = 1              # ... or its month by more than this


async def merchant_info(store: SubsStore, person: str, txs: Sequence[PlanTx]) -> Dict[str, MerchantInfo]:
    """What the person told ERI about each merchant key (the same rule as `read_subs.detect_for`, without the narrowed definitions)."""
    profiles = {p.id: p for p in await store.profiles(person)}
    out: Dict[str, MerchantInfo] = {}
    for a in await store.aliases(person):
        p = profiles.get(a.merchant_id)
        if p is not None and not a.match:
            out[a.key] = MerchantInfo(p.id, p.name, p.kind, p.service_group, p.category, p.origin == "person")
    return out


def _month_gap(a: int, b: int) -> int:
    d = abs(a - b)
    return min(d, 12 - d)


def ignored_still(item: Item, c: Mapping[str, Any]) -> bool:
    """An ignored candidate (the `cf_ignored` flag; the item's state is not touched) stays hidden unless its amount or its month moved materially (5.6)."""
    f = (item.flags or {}).get("cf_ignored") or {}
    was, month = f.get("amount_cents"), f.get("month")
    if not isinstance(was, int) or not isinstance(month, int) or was <= 0:
        return True
    cents = c.get("last_amount_cents", c.get("annualised_cents", 0))
    moved = abs(cents - was) * 10000 > MATERIAL_BP * was
    season = (c.get("season") or {}).get("month")
    return not (moved or (season is not None and _month_gap(season, month) > MONTH_SHIFT))


async def queue(store: SubsStore, person: str, txs: Sequence[PlanTx], today: date, *, params: Optional[Mapping[str, Any]] = None,
                env: Optional[Mapping[str, str]] = None, transport: Any = None, occurrences: Optional[Sequence[Mapping[str, Any]]] = None) -> Dict[str, Any]:
    """`occurrences` (CF3, the rows of `cashflow_occurrence.read`) adds what the dates cannot see to the regularity profiles (`states` and the counts);
    without it the answer is exactly the CF2 one."""
    info = await merchant_info(store, person, txs)
    res = await cashflow_match.recurring(txs, today, info, {"irregular": True, **dict(params or {})}, env=env, transport=transport)
    items = {i.sid: i for i in await store.items(person)}
    reg = {r["sid"]: r for r in res["regularity"]}
    if occurrences is not None:
        cad = {i.sid: i.cadence for i in items.values()}
        cad.update({c["sid"]: c["cadence"] for c in res["streams"]})
        for sid_, r in list(reg.items()):
            if cad.get(sid_) in cashflow_occurrence._CAD and any(o["sid"] == sid_ for o in occurrences):
                reg[sid_] = cashflow_occurrence.states_into_regularity(r, cad[sid_], [o for o in occurrences if o["sid"] == sid_])

    # A regularity profile also covers the strict (weekly/monthly/...) streams, which are in neither `candidates` nor `irregular`: give every profile its own name, or the
    # screen can only say «one entry» for most of them.
    names = {s.sid: s.display for s in detect(txs, today, info) if s.direction == "out" and s.display}
    names.update({c["sid"]: c["display"] for c in res["streams"] + res["irregular"] if c.get("display")})
    names.update({sid_: it.user_label for sid_, it in items.items() if it.user_label})
    reg = {sid_: ({**r, "label": names[sid_]} if names.get(sid_) else r) for sid_, r in reg.items()}

    def row(c: Dict[str, Any]) -> Dict[str, Any]:
        it = items.get(c["sid"])
        d = {k: v for k, v in c.items() if k not in ("tx_ids", "price_history")}
        d["occurrences"] = [{"date": x[0], "amount": round(x[1] / 100, 2)} for x in c["price_history"]]
        d["accepted"] = bool(it and it.state == "active" and (it.flags or {}).get("drift"))
        if c["sid"] in reg:
            d["regularity"] = reg[c["sid"]]
        return d

    def hidden(c: Dict[str, Any]) -> bool:
        it = items.get(c["sid"])
        return bool(it and (it.flags or {}).get("cf_ignored") and ignored_still(it, c))

    cands = [row(c) for c in res["streams"] if not hidden(c)]
    irr = [row(c) for c in res["irregular"] if not hidden(c)]
    return {"as_of": today.isoformat(), "engine": res["engine"], "candidates": cands, "irregular": irr,
            "regularity": [reg[r["sid"]] for r in res["regularity"]],
            "basis": "Detected from the booked payments of your accounts over the last 36 months. A candidate is listed, never counted: nothing is reserved "
                     "or subtracted until you accept it."}
