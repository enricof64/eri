# SPDX-License-Identifier: MPL-2.0
"""Assembles the inputs of `afford()` from data the caller already loaded (SPEC 943.9). No store is touched here: balances, envelopes and
recurring items are passed in, so the affordability path stays read-only by construction."""
from __future__ import annotations

import statistics
from datetime import date
from typing import Dict, List, Optional, Sequence

from . import envelopes as ev
from .afford import AfEnvelope, AffordInputs, DueItem, Feed
from .settings import PlanSetting
from .types import PlanAccount, PlanTx

ESSENTIAL_NOTE = "essential spend = median of the last three full months of essential categories (transport is not essential)"
# Owner decision (SPEC 943 open question 1): housing, utilities, groceries, health, insurance, loans. Transport is NOT essential.
# Matched case-insensitively as a substring of the category label, English and Italian.
ESSENTIAL_CATEGORY_WORDS = ("housing", "rent", "mortgage", "casa", "affitto", "mutuo", "utilit", "bollett", "groceries", "food", "spesa",
                            "aliment", "health", "salute", "farmac", "insurance", "assicuraz", "loan", "rat", "prestit")


def is_essential(category: str) -> bool:
    c = (category or "").lower()
    return any(w in c for w in ESSENTIAL_CATEGORY_WORDS)


def essential_month(txs: Sequence[PlanTx], today: date) -> int:
    """Median monthly outflow (cents) of essential categories over the last three full months. If no transaction matches an essential
    category (uncategorised history) it falls back to all spending, so the buffer is never silently zero."""
    cur = today.strftime("%Y-%m")
    out = [t for t in txs if t.tipo in ("uscita", "") and t.cents < 0]
    ess = [t for t in out if is_essential(t.category)]
    per = ev.spend_by_month(ess or out, None)
    return int(statistics.median([per.get(ev._shift(cur, -k), 0) for k in (1, 2, 3)]))


def build(person_setting: PlanSetting, accounts: Sequence[PlanAccount], balances: Dict[str, Optional[int]],
          last_booked: Dict[str, Optional[date]], txs: Sequence[PlanTx], rows: Sequence[ev.EnvMonth], today: date, amount: int,
          target_date: Optional[date] = None, envelope_id: str = "", with_income: bool = False,
          due: Sequence[DueItem] = (), pending_cards: int = 0, stale_days: int = 3, base_currency: str = "EUR",
          maybe_labels: Sequence[str] = ()) -> AffordInputs:
    missing: List[str] = []
    spendable = [a for a in accounts if a.role == "spendable"]
    reserve_accts = [a for a in accounts if a.role == "reserve"]
    unknown = [a for a in spendable if balances.get(a.id) is None]
    if unknown:
        missing.append(f"{len(unknown)} account(s) have no balance")
    liq = None if (spendable and len(unknown) == len(spendable)) or not spendable else sum(balances[a.id] for a in spendable if balances.get(a.id) is not None)
    reserve = sum(balances.get(a.id) or 0 for a in reserve_accts)
    foreign = sorted({a.currency for a in spendable + reserve_accts if a.currency != base_currency})
    s = person_setting
    buf = int(round(s.buffer_value * 100)) if s.buffer_mode == "amount" else int(round(s.buffer_value * essential_month(txs, today)))
    cur = today.strftime("%Y-%m")
    rate = ev.median_daily
    envs = []
    for r in rows:
        if r.kind == "system":
            continue
        sp = ev.spend_by_month(txs, r.category_ids)
        envs.append(AfEnvelope(r.id, r.name, r.kind, r.protect, r.available, rate(sp, today), r.target))
    if not due:
        missing.append("no recurring payments are known (the subscriptions feature is off or found none)")
    return AffordInputs(today=today, amount=amount, liquidity=liq,
                        feeds=[Feed(a.name or a.id, last_booked.get(a.id)) for a in spendable], reserve=reserve,
                        include_reserve=s.afford_include_reserve, buffer=buf, target_date=target_date, due=due, envelopes=envs,
                        pending_cards=pending_cards, include_variable=s.afford_include_variable, with_income=with_income,
                        envelope_id=envelope_id or None, foreign=foreign, missing=missing, stale_days=stale_days,
                        maybe_labels=maybe_labels)
