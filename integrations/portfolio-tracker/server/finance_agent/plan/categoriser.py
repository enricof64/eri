# SPDX-License-Identifier: MPL-2.0
"""The LLM categoriser and the corrections that become rules (SPEC 943.6.3). No model is called here: `llm` is an INJECTED async
callable, and the caller says whether the model is local (a non-local model is refused, SPEC 73.9).

What the model sees: merchant KEYS, a direction and an amount BAND per descriptor, and the person's category list (name + one line).
Never an exact amount, an account, a date or a description. It answers a category and a confidence per key; an answer outside the
person's closed list is discarded; below 0.6 the key stays «Uncategorised» with the runner-up shown; 0.6 and up is a SUGGESTION,
never applied silently. A key a rule already covers is never sent."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Awaitable, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from .. import cashflow
from . import rules as R
from .types import PlanTx

THRESHOLD = 0.6
BATCH = 40
CONTRADICTION_DAYS = 30
BANDS = ((10, "under 10"), (50, "10 to 50"), (200, "50 to 200"), (1000, "200 to 1000"))


class NotLocalModel(Exception):
    """The categoriser runs on the local model only."""


def band(cents: int) -> str:
    a = abs(cents) / 100.0
    for top, label in BANDS:
        if a < top:
            return label
    return "over 1000"


@dataclass(frozen=True)
class Suggestion:
    key: str
    category: str                  # '' when below the threshold
    confidence: float
    rationale: str = ""
    runner_up: str = ""
    state: str = "open"            # open | below_threshold


LLM = Callable[[Dict[str, Any]], Awaitable[List[Mapping[str, Any]]]]


def key_of(t: PlanTx) -> str:
    return cashflow.mkey(t.merchant)


async def suggest(txs: Sequence[PlanTx], rules: Sequence[R.Rule], categories: Mapping[str, str], llm: Optional[LLM], is_local: bool,
                  cache: Optional[Dict[str, Suggestion]] = None, own: Optional[Mapping[str, str]] = None) -> Dict[str, Suggestion]:
    """Suggestions per merchant key for movements nothing else categorises. `cache` (key -> Suggestion) is read and filled: the same
    merchant is classified once. Returns every suggestion known for the keys asked (cached or new)."""
    if llm is None:
        return {}
    if not is_local:
        raise NotLocalModel("categorisation by a model runs on the local model only")
    cache = cache if cache is not None else {}
    own = own or {}
    need: Dict[str, Dict[str, Any]] = {}
    keys: List[str] = []
    for t in txs:
        k = key_of(t)
        if not k or t.id in own or k in cache or k in need:
            continue
        if R.first_match(t, rules) is not None:        # a rule covers it: the model is NOT called for this key
            continue
        need[k] = {"key": k, "direction": "in" if t.cents > 0 else "out", "band": band(t.cents)}
        keys.append(k)
    allowed = {c.lower(): c for c in categories}
    for i in range(0, len(keys), BATCH):
        chunk = [need[k] for k in keys[i:i + BATCH]]
        out = await llm({"categories": [{"name": n, "about": str(categories[n])[:120]} for n in categories], "items": chunk})
        seen = set()
        for row in out or []:
            k = str(row.get("key") or "")
            if k not in need or k in seen:
                continue
            seen.add(k)
            cat = allowed.get(str(row.get("category") or "").strip().lower())
            if cat is None:                                    # outside the closed list: discarded
                continue
            try:
                conf = max(0.0, min(1.0, float(row.get("confidence"))))
            except (TypeError, ValueError):
                continue
            run = allowed.get(str(row.get("runner_up") or "").strip().lower(), "")
            why = str(row.get("rationale") or "")[:200]
            cache[k] = Suggestion(k, cat, conf, why, run) if conf >= THRESHOLD else Suggestion(k, "", conf, why, cat, "below_threshold")
    return {key_of(t): cache[key_of(t)] for t in txs if key_of(t) in cache}


# ── corrections become rules ────────────────────────────────────────────────

@dataclass(frozen=True)
class Correction:
    key: str
    category: str
    at: datetime


@dataclass(frozen=True)
class Proposal:
    conditions: Dict[str, Any]
    category: str
    mode: str                      # apply | ask
    preview: Dict[str, int]
    why: str


def propose_rule(key: str, category: str, now: datetime, history: Sequence[Correction], txs: Sequence[PlanTx], rules: Sequence[R.Rule],
                 own: Optional[Mapping[str, str]] = None, amount_cents: Optional[int] = None) -> Proposal:
    """«Always put <merchant> in <category>?» with the preview count. The rule keys on the merchant; when the merchant has been seen in
    two categories an amount band is added (stops «one rule to rule them all»). Another correction of the SAME key to a DIFFERENT
    category within 30 days turns the proposal into mode `ask` (the person is asked each time instead of flipping silently)."""
    own = own or {}
    cats = {c for c in ({own[t.id] for t in txs if key_of(t) == key and t.id in own} |
                        {r.category for r in rules if r.conditions == {"merchant": key}} | {category})}
    seen_cats = {h.category for h in history if h.key == key} | cats
    cond: Dict[str, Any] = {"merchant": key}
    if len(seen_cats) >= 2 and amount_cents is not None:
        lo, hi = round(abs(amount_cents) / 100.0 * 0.8, 2), round(abs(amount_cents) / 100.0 * 1.2, 2)
        cond = {"all": [{"merchant": key}, {"amount": {"min": lo, "max": hi}}]}
    recent = [h for h in history if h.key == key and h.category != category and now - h.at <= timedelta(days=CONTRADICTION_DAYS)]
    mode = "ask" if recent else "apply"
    probe = R.Rule(0, "", category, cond, 100, "learned", mode)
    prev = R.dry_run(probe, txs, rules, own)
    why = "two different corrections for this merchant within 30 days: ERI will ask each time" if mode == "ask" else \
        ("a different category was used for this merchant: the rule also keys on the amount" if "all" in cond else "")
    return Proposal(cond, category, mode, prev, why)
