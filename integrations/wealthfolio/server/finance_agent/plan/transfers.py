# SPDX-License-Identifier: MPL-2.0
"""B1, the pure matcher of transfers between the person's OWN accounts (SPEC 943.5). No I/O, no clock, no model.

Pair rule (hard) -> score (soft, in [0, 1]) -> one-to-one assignment over each connected component -> tiers. Both transactions of a
pair stay untouched: the result is a LINK (an overlay row) that `plan.filters.exclude_transfers` turns into «not spend, not income».
The weights, window, tolerances and word lists are the spec's defaults, tunable through `Params`; the golden vectors lock them."""
from __future__ import annotations

import itertools
import unicodedata
from collections import defaultdict
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from typing import Callable, Dict, FrozenSet, Iterable, List, Mapping, Optional, Sequence, Set, Tuple

from .types import Link, PlanAccount, PlanTx, business_days_between

AUTO_AT, REVIEW_AT = 0.90, 0.60
MAX_COMPONENT = 12                       # per side: beyond it the component goes to review as a whole
TIE_GAP = 0.05
# Generic transfer words per language: a MECHANISM with invented defaults, extendable by the installer (`Params.words`). No bank is named.
WORDS = ("transfer", "own account", "savings", "sweep", "virement", "giroconto", "bonifico interno", "trasferimento", "ahorro")
D_TABLE = {0: 1.0, 1: 0.8, 2: 0.55, 3: 0.3, 4: 0.15, 5: 0.15}
KINDS = ("internal", "card_payment", "sweep", "investment", "external_own")


@dataclass(frozen=True)
class Params:
    weights: Tuple[float, float, float, float, float] = (0.30, 0.15, 0.25, 0.20, 0.10)   # A D T P U
    window: int = 3                                      # business days, from the EARLIER booking
    window_by_pair: Mapping[FrozenSet[str], int] = field(default_factory=dict)            # up to 5
    holidays: FrozenSet[date] = frozenset()
    horizon_days: int = 60
    fee_abs_cents: int = 500
    fee_ratio: float = 0.02
    fx_tol: float = 0.015
    fx_tol_weekend: float = 0.03
    words: Tuple[str, ...] = WORDS
    rate: Optional[Callable[[date, str], Optional[float]]] = None      # base units per 1 `ccy` at a day (ECB reference); None = no FX pairs
    base: str = "EUR"

    def window_for(self, a: str, b: str) -> int:
        return min(5, max(0, self.window_by_pair.get(frozenset((a, b)), self.window)))


@dataclass(frozen=True)
class Rule:
    id: int
    account_a: str                       # the outflow account
    account_b: str                       # the inflow account
    text_pattern: str = ""
    amount_cents: Optional[int] = None
    cadence: str = ""
    kind: str = "internal"
    review_only: bool = False


@dataclass(frozen=True)
class Pair:
    out: PlanTx
    inn: PlanTx
    score: float
    reason: Tuple[str, ...]
    kind: str = "internal"
    fee_cents: int = 0
    fx_rate: Optional[float] = None
    fx_cost_cents: int = 0
    rule_id: Optional[int] = None
    wait_for_booking: bool = False

    @property
    def key(self) -> Tuple[str, str]:
        return (self.out.id, self.inn.id)

    @property
    def distance(self) -> int:
        return abs((self.inn.day - self.out.day).days)


@dataclass(frozen=True)
class Component:
    pairs: Tuple[Pair, ...]              # the chosen assignment (empty when it goes to review undecided)
    options: Tuple[Tuple[Pair, ...], ...] = ()      # the alternatives shown when it goes to review
    why: str = ""                        # '' | 'tie' | 'large'


@dataclass(frozen=True)
class Resolution:
    auto: Tuple[Pair, ...]
    review: Tuple[Component, ...]
    ignored: int = 0


def fold(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "")
    return " ".join("".join(c for c in s if not unicodedata.combining(c)).upper().split())


def _has_word(desc_folded: str, words: Iterable[str]) -> bool:
    return any(fold(w) in desc_folded for w in words if w)


def text_signal(o: PlanTx, i: PlanTx, ao: PlanAccount, ai: PlanAccount, words: Iterable[str]) -> Tuple[float, bool]:
    """(T, mask_match). 1.0: one side names the OTHER account's mask (last four characters, never a full number), or the person's own
    holder name together with a transfer word; 0.6: a transfer word alone; else 0."""
    do, di = fold(o.desc), fold(i.desc)
    mask = lambda a: fold(a.mask)[-4:] if len(fold(a.mask)) >= 4 else ""
    mi, mo = mask(ai), mask(ao)
    if (mi and mi in do) or (mo and mo in di):
        return 1.0, True
    word = _has_word(do, words) or _has_word(di, words)
    holders = [fold(h) for h in (ao.holders + ai.holders) if len(h) >= 3]
    if word and any(h in do or h in di for h in holders):
        return 1.0, False
    return (0.6 if word else 0.0), False


def _rule_prior(o: PlanTx, i: PlanTx, rules: Sequence[Rule]) -> Optional[Rule]:
    for r in rules:
        if r.account_a != o.account or r.account_b != i.account:
            continue
        if r.text_pattern and fold(r.text_pattern) not in fold(o.desc) + " " + fold(i.desc):
            continue
        if r.amount_cents is not None and r.amount_cents != -o.cents:
            continue
        return r
    return None


def _amount_case(o: PlanTx, i: PlanTx, p: Params) -> Optional[Tuple[float, int, Optional[float], int]]:
    """(A, fee_cents, fx_rate, fx_cost_cents) or None when the amounts cannot be the same money."""
    ao, ai = -o.cents, i.cents
    if o.currency == i.currency:
        if ao == ai:
            return 1.0, 0, None, 0
        delta = ao - ai
        if 0 < delta <= min(p.fee_abs_cents, round(p.fee_ratio * ao)):
            return 0.7, delta, None, 0
        return None
    if p.rate is None:
        return None
    ro, ri = p.rate(min(o.day, i.day), o.currency), p.rate(min(o.day, i.day), i.currency)
    if not ro or not ri:
        return None
    bo, bi = ao * ro, ai * ri
    if bo <= 0:
        return None
    first = min(o.day, i.day)
    weekend = any((first + timedelta(days=k)).weekday() >= 5 for k in range(abs((o.day - i.day).days) + 1))   # a Saturday or Sunday inside
    tol = p.fx_tol_weekend if weekend else p.fx_tol
    if abs(bo - bi) / bo > tol:
        return None
    return 0.7, 0, round(ro / ri, 8), int(round(bo - bi))


def candidate_pairs(txs: Sequence[PlanTx], accounts: Mapping[str, PlanAccount], today: date, p: Params = Params(), *,
                    skip: Iterable[str] = (), rejected: Iterable[Tuple[str, str]] = (), rules: Sequence[Rule] = (),
                    confirmed: Mapping[Tuple[str, str], int] = {}) -> List[Pair]:
    """Every pair that satisfies the HARD rule, scored. `skip` = ids already in a live link; `rejected` = remembered (out, in) pairs
    (rejected or undone: never re-proposed); `confirmed` = persons' confirmations per (out account, in account)."""
    skip_s, rej = set(skip), set(rejected)
    pool = [t for t in txs if t.id not in skip_s and not t.pending and not t.manual_spend and t.tipo != "investimento"
            and t.account in accounts and (today - t.day).days <= p.horizon_days and t.cents != 0]
    outs = [t for t in pool if t.cents < 0]
    ins = [t for t in pool if t.cents > 0]
    raw: List[Tuple[PlanTx, PlanTx, float, int, Optional[float], int]] = []
    for o in outs:
        for i in ins:
            if o.account == i.account or (o.id, i.id) in rej:
                continue
            case = _amount_case(o, i, p)
            if case is None:
                continue
            e, l = (o, i) if o.day <= i.day else (i, o)
            if business_days_between(e.day, l.day, p.holidays) > p.window_for(o.account, i.account):
                continue
            raw.append((o, i) + case)
    n_out, n_in = defaultdict(int), defaultdict(int)
    for o, i, *_ in raw:
        n_out[o.id] += 1
        n_in[i.id] += 1
    wa, wd, wt, wp, wu = p.weights
    pairs: List[Pair] = []
    for o, i, a, fee, fxr, fxc in raw:
        bd = business_days_between(min(o.day, i.day), max(o.day, i.day), p.holidays)
        d = D_TABLE.get(bd, 0.15)
        t, mask = text_signal(o, i, accounts[o.account], accounts[i.account], p.words)
        rule = _rule_prior(o, i, rules)
        nconf = confirmed.get((o.account, i.account), 0)
        pr = 1.0 if (rule is not None or nconf >= 3) else (0.5 if nconf >= 1 else 0.0)
        u = 1.0 if (n_out[o.id] == 1 and n_in[i.id] == 1) else (0.5 if (n_out[o.id] == 1 or n_in[i.id] == 1) else 0.0)
        s = wa * a + wd * d + wt * t + wp * pr + wu * u
        why = [f"amount:{'exact' if a == 1.0 else ('fee' if fee else 'fx')}", f"days:{bd}"]
        if t:
            why.append("text:mask" if mask else "text:word")
        if pr:
            why.append("prior")
        if mask and a == 1.0 and bd <= 1 and u == 1.0:
            s = max(s, 0.92)
            why.append("evidence")
        if t == 0 and pr == 0:
            s = min(s, 0.80)
        if rule is not None and rule.review_only:
            s = min(s, AUTO_AT - 0.01)
            why.append("review_only")
        kind = _kind(accounts[o.account], accounts[i.account], rule)
        s = round(min(1.0, s), 3)
        if s >= REVIEW_AT:
            pairs.append(Pair(o, i, s, tuple(why), kind, fee, fxr, fxc, rule.id if rule else None))
    return pairs


def _kind(ao: PlanAccount, ai: PlanAccount, rule: Optional[Rule]) -> str:
    if ao.kind == "investment" or ai.kind == "investment":
        return "investment"
    if ao.is_card or ai.is_card:
        return "card_payment"
    if rule is not None and rule.kind == "sweep":
        return "sweep"
    return "internal"


# ── resolution: one-to-one assignment per component (943.5.4) ───────────────────────────────────────────────────────────

def _components(pairs: Sequence[Pair]) -> List[List[Pair]]:
    parent: Dict[str, str] = {}

    def find(x: str) -> str:
        while parent.setdefault(x, x) != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for pr in pairs:
        parent[find("o:" + pr.out.id)] = find("i:" + pr.inn.id)
    groups: Dict[str, List[Pair]] = defaultdict(list)
    for pr in pairs:
        groups[find("o:" + pr.out.id)].append(pr)
    return sorted(groups.values(), key=lambda g: min(x.out.id for x in g))


def _best_two(pairs: Sequence[Pair]) -> List[Tuple[float, int, Tuple[Pair, ...]]]:
    """The two best distinct assignments of a small component: (total score, total date distance, pairs). Exact DP over the inflows."""
    outs = sorted({p.out.id for p in pairs})
    ins = sorted({p.inn.id for p in pairs})
    ix = {v: k for k, v in enumerate(ins)}
    by_out: Dict[str, List[Pair]] = defaultdict(list)
    for p in pairs:
        by_out[p.out.id].append(p)
    memo: Dict[Tuple[int, int], List[Tuple[float, int, Tuple[Pair, ...]]]] = {}

    def f(k: int, mask: int) -> List[Tuple[float, int, Tuple[Pair, ...]]]:
        if k == len(outs):
            return [(0.0, 0, ())]
        if (k, mask) in memo:
            return memo[(k, mask)]
        cands: List[Tuple[float, int, Tuple[Pair, ...]]] = list(f(k + 1, mask))          # this outflow stays unlinked
        for pr in by_out[outs[k]]:
            b = 1 << ix[pr.inn.id]
            if mask & b:
                continue
            for sc, dist, rest in f(k + 1, mask | b):
                cands.append((sc + pr.score, dist + pr.distance, (pr,) + rest))
        cands.sort(key=lambda c: (-round(c[0], 6), c[1], tuple(sorted(x.key for x in c[2]))))
        out = cands[:2]
        memo[(k, mask)] = out
        return out

    return f(0, 0)


def resolve(pairs: Sequence[Pair], *, auto_on: bool = False) -> Resolution:
    """Tiers: ≥0.90 auto-link (only with the person's opt-in, else review), 0.60..0.90 review, ties and large components review whole."""
    auto: List[Pair] = []
    review: List[Component] = []
    for comp in _components(pairs):
        n_o, n_i = len({p.out.id for p in comp}), len({p.inn.id for p in comp})
        if max(n_o, n_i) > MAX_COMPONENT:
            review.append(Component((), (tuple(sorted(comp, key=lambda p: -p.score)),), "large"))
            continue
        best = _best_two(comp)
        top = best[0]
        if len(best) > 1 and top[0] - best[1][0] < TIE_GAP and best[1][2]:
            review.append(Component((), tuple(b[2] for b in best), "tie"))
            continue
        for pr in top[2]:
            if pr.score >= AUTO_AT and auto_on:
                auto.append(pr)
            else:
                review.append(Component((pr,)))
    return Resolution(tuple(auto), tuple(review))


# ── rules memory (943.5.5, 943.5.6) ─────────────────────────────────────────────────────────────────────────────────────

CADENCE_DAYS = (("weekly", 7, 2), ("monthly", 30, 4), ("bimonthly", 61, 5), ("quarterly", 91, 8), ("semiannual", 182, 12), ("annual", 365, 15))


def cadence_of(days: Sequence[date]) -> str:
    ds = sorted(set(days))
    gaps = [(b - a).days for a, b in zip(ds, ds[1:])]
    if not gaps:
        return ""
    gaps.sort()
    med = gaps[len(gaps) // 2]
    for name, centre, tol in CADENCE_DAYS:
        if abs(med - centre) <= tol:
            ok = sum(1 for g in gaps if abs(g - centre) <= tol)
            return name if ok >= max(1, 0.6 * len(gaps)) else ""
    return ""


def learn_rules(links: Sequence[Link], existing: Sequence[Rule]) -> List[Dict[str, object]]:
    """Rules to CREATE from the person's history: ≥3 live (confirmed or auto) links with the same account pair AND amount at a regular
    cadence -> a `sweep` rule with its cadence; a pair of accounts confirmed by the person at least 3 times -> a plain rule for the
    account pair. Already-known rules are not repeated. Pure: the caller stores them."""
    have = {(r.account_a, r.account_b, r.amount_cents) for r in existing}
    out: List[Dict[str, object]] = []
    live = [l for l in links if l.live and l.in_tx and l.out_day and l.in_day]
    by_amt: Dict[Tuple[str, str, int], List[Link]] = defaultdict(list)
    by_pair: Dict[Tuple[str, str], List[Link]] = defaultdict(list)
    for l in live:
        by_amt[(l.out_account, l.in_account, l.amount_cents)].append(l)
        by_pair[(l.out_account, l.in_account)].append(l)
    for (a, b, amt), ls in sorted(by_amt.items()):
        if len(ls) >= 3 and (a, b, amt) not in have:
            cad = cadence_of([l.out_day for l in ls])
            if cad:
                out.append({"account_a": a, "account_b": b, "amount_cents": amt, "cadence": cad, "kind": "sweep",
                            "confirmed_n": len(ls)})
                have.add((a, b, amt))
    for (a, b), ls in sorted(by_pair.items()):
        if sum(1 for l in ls if l.status == "confirmed") >= 3 and (a, b, None) not in have:
            out.append({"account_a": a, "account_b": b, "amount_cents": None, "cadence": "", "kind": "internal",
                        "confirmed_n": len(ls)})
            have.add((a, b, None))
    return out


def stale_links(links: Sequence[Link], present: Set[str], window: Tuple[date, date]) -> List[int]:
    """Ids of live links with a leg that should be inside the loaded `window` (by its stored day) but is not there any more."""
    lo, hi = window
    out = []
    for l in links:
        if not l.live:
            continue
        for tx, day in ((l.out_tx, l.out_day), (l.in_tx, l.in_day)):
            if tx and day and lo <= day <= hi and tx not in present:
                out.append(l.id)
                break
    return out


# ── unallocated card settlements (943.5.5) ──────────────────────────────────────────────────────────────────────────────

CARD_WORDS = ("card settlement", "deferred debit", "debit differe", "carte differe", "saldo carta", "card balance")


def unallocated_card_settlements(txs: Sequence[PlanTx], accounts: Mapping[str, PlanAccount], linked: Iterable[str],
                                 words: Sequence[str] = CARD_WORDS) -> List[PlanTx]:
    """Outflows that read like a deferred-debit card lump on an account while NO card account of the person is connected: NOT a
    transfer (the safe error is a visible lump), shown with a prompt to connect or import the card account."""
    if any(a.is_card for a in accounts.values()):
        return []
    skip = set(linked)
    return [t for t in txs if t.cents < 0 and t.id not in skip and _has_word(fold(t.desc), words)]
