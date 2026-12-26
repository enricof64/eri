# SPDX-License-Identifier: MPL-2.0
"""Cash-flow layer, slice CF1 (docs/dev/eri-finance-cashflow.md 3.1, 4, 3.9): the pay period derived from the income account, and the
account-role suggestions. Pure: no I/O, no clock (`today` is an argument), integer cents, integer basis points.

This is the PYTHON REFERENCE of two operations of `eri-finance-match` (`pay_period`, `account_roles`, contract `eri.finance.match/v1`):
`shared/finance-match-golden/gen.py` records what this code answers and the Rust port is held to it. The service uses this code when
`FINANCE_MATCH_URL` is empty. Keep the two in step; the golden file fails CI when they drift.

Method (4.1-4.4). Inflows of the income accounts (transfers, investments, pending and refunds left out) are grouped by merchant key and
account. Of each group the last 12 booked days are fitted, in this order, to the first rule that explains at least 80% of them:
`last_business_day`, `nth_weekday`, `every_n_weeks`, `shifted`, `day_of_month`; none fits: `irregular` (a window from the observed gaps).
The primary stream is the person's pick or the largest typical amount times confidence; only a regular primary of confidence 0.60 or
more defines the period (`schedule`), otherwise the period is the declared fallback. Suggestions never apply themselves."""
from __future__ import annotations

import hashlib
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from .merchants import normalise
from .types import PlanAccount, PlanTx, business_days_between, is_business_day

MIN_CONF_BP = 6000          # 4.4: no stream above 0.6 -> fallback
MAX_LATE_DAYS = 14          # 4.4: a late payday extends the period day by day up to 14 days
FALLBACK_DAYS = 31
EXPLAIN_PCT = 80            # 4.2: the first rule that explains >=80% of the last occurrences
MAX_OCCURRENCES = 12
MIN_OCCURRENCES = 3
REFUND_DAYS = 30            # 4.1: an inflow that mirrors a spend of the same payee within 30 days is a refund
RULES = ("last_business_day", "nth_weekday", "every_n_weeks", "shifted", "day_of_month")
SMALL_DEBIT_CENTS = 20000   # 3.9: «the account with most small debits»
SMALL_DEBIT_DAYS = 90
SMALL_DEBIT_MIN = 5
ROLES = ("income", "spending", "shared_household", "side_activity", "savings", "other")


# ── dates ───────────────────────────────────────────────────────────────────

def _dim(y: int, m: int) -> int:
    return ((date(y + (m == 12), m % 12 + 1, 1)) - date(y, m, 1)).days


def _clamp(y: int, m: int, day: int) -> date:
    return date(y, m, min(day, _dim(y, m)))


def _month_add(y: int, m: int, k: int) -> Tuple[int, int]:
    n = y * 12 + (m - 1) + k
    return n // 12, n % 12 + 1


def _prev_business(d: date, hol: frozenset) -> date:
    while not is_business_day(d, hol):
        d -= timedelta(days=1)
    return d


def _last_business_day(y: int, m: int, hol: frozenset) -> date:
    return _prev_business(date(y, m, _dim(y, m)), hol)


def _nth_weekday(y: int, m: int, wd: int, n: int) -> Optional[date]:
    first = date(y, m, 1)
    d = first + timedelta(days=(wd - first.weekday()) % 7 + 7 * (n - 1))
    return d if d.month == m else None


def _median(v: Sequence[int]) -> int:
    s = sorted(v)
    n = len(s)
    return s[n // 2] if n % 2 else (s[n // 2 - 1] + s[n // 2]) // 2


# ── rules ───────────────────────────────────────────────────────────────────

def expected(rule: str, anchor: Mapping[str, Any], y: int, m: int, hol: frozenset) -> Optional[date]:
    """The date a monthly rule expects in month (y, m)."""
    if rule == "last_business_day":
        return _last_business_day(y, m, hol)
    if rule == "nth_weekday":
        return _nth_weekday(y, m, anchor["weekday"], anchor["n"])
    if rule == "shifted":
        return _prev_business(_clamp(y, m, anchor["day"]), hol)
    if rule == "day_of_month":
        return _clamp(y, m, anchor["day"])
    return None


def _tolerance(rule: str) -> int:
    return 1 if rule == "day_of_month" else 0       # business days


def _shift_hit(anchor: Mapping[str, Any], d: date, hol: frozenset) -> Optional[bool]:
    """`shifted`: did the pay of this month (or, moved back over a weekend or a holiday, of the NEXT month) land on `d`? Returns whether the
    date was really moved off its nominal day, or None when it does not explain `d`."""
    for k in (0, 1):
        y, m = _month_add(d.year, d.month, k)
        nominal = _clamp(y, m, anchor["day"])
        if _prev_business(nominal, hol) == d:
            return nominal != d
    return None


def _explains(rule: str, anchor: Mapping[str, Any], d: date, hol: frozenset) -> bool:
    if rule == "shifted":
        return _shift_hit(anchor, d, hol) is not None
    e = expected(rule, anchor, d.year, d.month, hol)
    if e is None:
        return False
    return business_days_between(d, e, hol) <= _tolerance(rule) if _tolerance(rule) else d == e


def _fit_monthly(rule: str, days: Sequence[date], hol: frozenset) -> Optional[Tuple[Dict[str, Any], int]]:
    """(anchor, explained count) of the best anchor of `rule` for these days; None when the rule has no anchor to try."""
    cands: List[Dict[str, Any]] = []
    if rule == "last_business_day":
        cands = [{}]
    elif rule == "nth_weekday":
        seen = sorted({((d.day - 1) // 7 + 1, d.weekday()) for d in days if (d.day - 1) // 7 + 1 <= 4})
        cands = [{"n": n, "weekday": w} for n, w in seen]
    elif rule == "shifted":
        cands = [{"day": x} for x in sorted({min(31, d.day + k) for d in days for k in (0, 1, 2)})]
    elif rule == "day_of_month":
        cands = [{"day": x} for x in sorted({d.day for d in days})]
    best: Optional[Tuple[Dict[str, Any], int]] = None
    for a in cands:
        hit = sum(1 for d in days if _explains(rule, a, d, hol))
        if rule == "shifted":                                  # a shift must really have moved a date, else it is a plain day_of_month
            moved = any(_shift_hit(a, d, hol) for d in days)
            if not moved:
                continue
        if best is None or hit > best[1]:
            best = (a, hit)
    return best


def _next_monthly(rule: str, anchor: Mapping[str, Any], last: date, hol: frozenset) -> date:
    y, m = last.year, last.month
    for k in range(0, 4):
        yy, mm = _month_add(y, m, k)
        e = expected(rule, anchor, yy, mm, hol)
        if e is not None and e > last:
            return e
    return last + timedelta(days=30)


@dataclass(frozen=True)
class Stream:
    id: str
    key: str
    account: str
    rule: str
    anchor: Dict[str, Any]
    jitter_days: int
    confidence_bp: int
    n: int
    last_date: date
    next_date: date
    median_cents: int
    primary: bool = False

    def window_end(self) -> date:
        return self.next_date + timedelta(days=self.jitter_days)

    def out(self) -> Dict[str, Any]:
        return {"id": self.id, "key": self.key, "account": self.account, "rule": self.rule, "anchor": dict(self.anchor),
                "jitter_days": self.jitter_days, "confidence_bp": self.confidence_bp, "confidence": round(self.confidence_bp / 10000, 4),
                "primary": self.primary, "n": self.n, "last_date": self.last_date.isoformat(), "next_date": self.next_date.isoformat(),
                "median_cents": self.median_cents}


def _sid(key: str, account: str) -> str:
    return hashlib.sha1(f"{key}|{account}|in|pay".encode()).hexdigest()[:12]


def _fit(days: List[date], amounts: List[int], hol: frozenset) -> Tuple[str, Dict[str, Any], int, int, date]:
    """(rule, anchor, jitter_days, share_bp, next date) of the first rule that explains >=80% of the days, else irregular."""
    n = len(days)
    gaps = [(b - a).days for a, b in zip(days, days[1:])]
    for rule in RULES:
        if rule == "every_n_weeks":
            best: Optional[Tuple[int, int]] = None
            for w in (7, 14, 28):
                hit = sum(1 for g in gaps if abs(g - w) <= 1)
                if best is None or hit > best[1]:
                    best = (w, hit)
            if best and best[1] * 100 >= EXPLAIN_PCT * len(gaps):
                return rule, {"days": best[0]}, 1, best[1] * 10000 // len(gaps), days[-1] + timedelta(days=best[0])
            continue
        fit = _fit_monthly(rule, days, hol)
        if fit is None:
            continue
        a, hit = fit
        if hit * 100 >= EXPLAIN_PCT * n:
            return rule, a, _tolerance(rule), hit * 10000 // n, _next_monthly(rule, a, days[-1], hol)
    s = sorted(gaps)
    lo = s[max(0, (10 * len(s) + 99) // 100 - 1)]
    hi = s[max(0, (90 * len(s) + 99) // 100 - 1)]
    mid = _median(gaps)
    return "irregular", {"gap_median": mid, "gap_p10": lo, "gap_p90": hi}, (hi - lo + 1) // 2, 0, days[-1] + timedelta(days=mid)


def _stability_bp(amounts: Sequence[int]) -> int:
    med = _median(amounts)
    if med <= 0:
        return 0
    ok = sum(1 for a in amounts if abs(a - med) * 100 <= 8 * med)
    return ok * 10000 // len(amounts)


def income_accounts(accounts: Sequence[PlanAccount], explicit: Iterable[str] = ()) -> Optional[frozenset]:
    """The accounts whose credits can define a payday: the person's own pick, else every account that is not a card, savings, investment
    or loan. None: no account list was given, so every account counts."""
    pick = frozenset(explicit)
    if pick:
        return pick
    if not accounts:
        return None
    return frozenset(a.id for a in accounts if not a.is_card and a.kind in ("bank", "cash", "other"))


def _inflows(txs: Sequence[PlanTx], today: date, allowed: Optional[frozenset]) -> List[Tuple[PlanTx, str]]:
    spend: Dict[Tuple[str, str], List[date]] = defaultdict(list)
    keyed: List[Tuple[PlanTx, str]] = []
    for t in txs:
        if t.tipo in ("trasferimento", "investimento") or t.pending or t.day > today:
            continue
        key = normalise(t.desc or t.merchant).key
        if t.cents < 0 and key:
            spend[(key, t.account)].append(t.day)
        if t.cents > 0 and (allowed is None or t.account in allowed):
            keyed.append((t, key))
    out = []
    for t, key in keyed:
        refund = any(0 <= (t.day - d).days <= REFUND_DAYS for d in spend.get((key, t.account), ()))
        out.append((t, "" if refund else key))
    return out


def detect_streams(txs: Sequence[PlanTx], today: date, allowed: Optional[frozenset], hol: frozenset = frozenset(),
                   pick: str = "") -> List[Stream]:
    groups: Dict[Tuple[str, str], Dict[date, int]] = defaultdict(dict)
    for t, key in _inflows(txs, today, allowed):
        if key:
            g = groups[(key, t.account)]
            g[t.day] = g.get(t.day, 0) + t.cents                # several credits the same day are one pay
    out: List[Stream] = []
    for (key, acc), by_day in groups.items():
        days = sorted(by_day)[-MAX_OCCURRENCES:]
        if len(days) < MIN_OCCURRENCES:
            continue
        amounts = [by_day[d] for d in days]
        rule, anchor, jitter, share_bp, nxt = _fit(days, amounts, hol)
        count_bp = min(len(days), MAX_OCCURRENCES) * 10000 // MAX_OCCURRENCES
        conf = (5000 * share_bp + 2000 * count_bp + 3000 * _stability_bp(amounts)) // 10000
        out.append(Stream(_sid(key, acc), key, acc, rule, anchor, jitter, conf, len(days), days[-1], nxt, _median(amounts)))
    regular = [s for s in out if s.rule != "irregular" and s.confidence_bp >= MIN_CONF_BP]
    chosen = next((s for s in regular if s.id == pick), None) or (min(regular, key=lambda s: (-s.median_cents * s.confidence_bp, s.id)) if regular else None)
    out = [Stream(**{**s.__dict__, "primary": chosen is not None and s.id == chosen.id}) for s in out]
    return sorted(out, key=lambda s: (not s.primary, -s.median_cents * s.confidence_bp, s.id))


def _following(s: Stream, after: date, hol: frozenset) -> date:
    if s.rule == "every_n_weeks":
        return after + timedelta(days=s.anchor["days"])
    if s.rule == "irregular":
        return after + timedelta(days=s.anchor["gap_median"])
    return _next_monthly(s.rule, s.anchor, after, hol)


def _boundaries(day: Optional[int], today: date) -> Tuple[date, date]:
    """Manual boundaries: the last one on or before today and the next one after it (`day` None: the first of the month)."""
    d = day or 1
    here = _clamp(today.year, today.month, d)
    if here <= today:
        ny, nm = _month_add(today.year, today.month, 1)
        return here, _clamp(ny, nm, d)
    py, pm = _month_add(today.year, today.month, -1)
    return _clamp(py, pm, d), here


def pay_period(txs: Sequence[PlanTx], accounts: Sequence[PlanAccount], today: date, *, holidays: Iterable[date] = (), mode: str = "auto",
               day: Optional[int] = None, primary: str = "", income: Iterable[str] = ()) -> Dict[str, Any]:
    """`{streams[], period{start,end,basis,confidence,confidence_bp,days_total,days_elapsed,days_left,late_days,note}}`."""
    if mode not in ("auto", "manual_day", "calendar_month"):
        raise ValueError("mode is auto, manual_day or calendar_month")
    if mode == "manual_day" and not (day and 1 <= day <= 31):
        raise ValueError("day is 1 to 31")
    hol = frozenset(holidays)
    allowed = income_accounts(accounts, income)
    streams = detect_streams(txs, today, allowed, hol, primary)
    note, late, conf = "", 0, 0
    if mode == "manual_day":
        start, end = _boundaries(day, today)
        basis, conf = "manual", 10000
    elif mode == "calendar_month":
        start, end = _boundaries(1, today)
        basis, conf = "manual", 10000
    else:
        p = next((s for s in streams if s.primary), None)
        credits = [t.day for t, key in _inflows(txs, today, allowed) if key]
        if p is not None:
            start, conf, basis = p.last_date, p.confidence_bp, "schedule"
            wend = p.window_end()
            if today <= wend:
                end = max(p.next_date, today)
            elif (today - wend).days <= MAX_LATE_DAYS:
                end, late, note = today, (today - wend).days, "payday_not_seen"
            else:
                fol = _following(p, p.next_date, hol)
                end = min(fol, today + timedelta(days=FALLBACK_DAYS)) if fol > today else today + timedelta(days=FALLBACK_DAYS)
                basis, note = "fallback", "no_regular_payday"
        else:
            basis, note = "fallback", "no_regular_payday"
            start = max(credits) if credits else today
            irr = [s for s in streams if s.rule == "irregular"]
            best = min(irr, key=lambda s: (-s.median_cents * s.confidence_bp, s.id)) if irr else None
            cap = today + timedelta(days=FALLBACK_DAYS)
            end = min(best.window_end(), cap) if best is not None and best.window_end() > today else cap
    return {"streams": [s.out() for s in streams],
            "period": {"start": start.isoformat(), "end": end.isoformat(), "basis": basis, "confidence_bp": conf, "confidence": round(conf / 10000, 4),
                       "days_total": max(1, (end - start).days), "days_elapsed": max(0, (today - start).days),
                       "days_left": max(1, (end - today).days), "late_days": late, "note": note}}


# ── account roles (3.9): suggestions only ───────────────────────────────────

def account_roles(accounts: Sequence[PlanAccount], txs: Sequence[PlanTx], streams: Sequence[Mapping[str, Any]], today: date, *,
                  flagged: Iterable[str] = (), joint: Iterable[str] = ()) -> List[Dict[str, Any]]:
    """A suggested role per account with the reasons and a confidence in basis points. Nothing is applied: the person confirms."""
    flag, jnt = frozenset(flagged), frozenset(joint)
    since = today - timedelta(days=SMALL_DEBIT_DAYS)
    small: Dict[str, int] = defaultdict(int)
    for t in txs:
        if t.cents < 0 and -t.cents <= SMALL_DEBIT_CENTS and since <= t.day <= today and t.tipo not in ("trasferimento", "investimento") and not t.pending:
            small[t.account] += 1
    inc: Dict[str, Mapping[str, Any]] = {}
    for s in streams:
        if s["rule"] != "irregular" and s["confidence_bp"] >= MIN_CONF_BP:
            cur = inc.get(s["account"])
            if cur is None or s["confidence_bp"] > cur["confidence_bp"]:
                inc[s["account"]] = s
    out: Dict[str, Dict[str, Any]] = {}
    for a in sorted(accounts, key=lambda a: a.id):
        if a.is_card:
            continue
        if a.kind == "savings":
            out[a.id] = _sug(a.id, "savings", 9000, ["a savings account"])
        elif a.id in flag:
            out[a.id] = _sug(a.id, "side_activity", 10000, ["flagged by the person"])
        elif a.id in inc:
            r = ["regular credits on a schedule (" + inc[a.id]["rule"] + ")"]
            if small[a.id] >= SMALL_DEBIT_MIN:
                r.append("also carries everyday spending")
            out[a.id] = _sug(a.id, "income", inc[a.id]["confidence_bp"], r)
        elif a.id in jnt or len(a.holders) > 1:
            out[a.id] = _sug(a.id, "shared_household", 7000, ["more than one holder"])
    rest = [a for a in sorted(accounts, key=lambda a: a.id) if not a.is_card and a.kind in ("bank", "cash") and a.id not in out and small[a.id] >= SMALL_DEBIT_MIN]
    if rest:
        top = min(rest, key=lambda a: (-small[a.id], a.id))
        out[top.id] = _sug(top.id, "spending", min(9000, 5000 + 100 * small[top.id]), [f"most everyday debits ({small[top.id]} in {SMALL_DEBIT_DAYS} days)"])
    for k, v in out.items():                       # CF1b (24.5): an account may carry several tags; `role` stays the primary one, `roles` lists them all
        if v["role"] in ("income", "side_activity") and small[k] >= SMALL_DEBIT_MIN:
            v["roles"].append(_tag("spending", min(9000, 5000 + 100 * small[k]), [f"also carries everyday spending ({small[k]} debits in {SMALL_DEBIT_DAYS} days)"]))
    return [out[k] for k in sorted(out)]


def _tag(role: str, bp: int, reasons: List[str]) -> Dict[str, Any]:
    return {"role": role, "confidence_bp": bp, "confidence": round(bp / 10000, 4), "reasons": reasons}


def _sug(account: str, role: str, bp: int, reasons: List[str]) -> Dict[str, Any]:
    return {"account": account, "role": role, "confidence_bp": bp, "confidence": round(bp / 10000, 4), "reasons": reasons, "roles": [_tag(role, bp, list(reasons))]}


# ── several roles on one account, resolved at read time (3.9, 24.5, 24.5a) ───────────────────────────────

POOL_OF = {"income": "personal", "spending": "personal", "shared_household": "household", "side_activity": "activity", "savings": "savings"}
LIQ_OF = {"income": "spendable", "spending": "spendable", "shared_household": "share", "savings": "reserve", "side_activity": "excluded", "other": "excluded"}
LIQ_ORDER = ("spendable", "reserve", "share", "excluded")      # the most conservative class wins: `excluded` beats `spendable`


def resolve_roles(rows: Iterable[Tuple[str, str, Optional[int]]]) -> Dict[str, Dict[str, Any]]:
    """`rows` are (account, role, activity id or None). Per account: the sorted `roles`, the `pools` (the UNION of the tags' pools), the
    `liquidity` class (the most conservative of the tags') and `activity_bound` (ids of side-activity tags bound to an activity). A bound tag does
    NOT take the account out of the personal pool when the account has another tag: only the transactions assigned to that activity leave it
    (the pool then lists `activity:<id>`). A bound tag alone is a plain side-activity account (excluded). Nothing is written back."""
    by: Dict[str, List[Tuple[str, Optional[int]]]] = defaultdict(list)
    for a, r, act in rows:
        if r in LIQ_OF:
            by[a].append((r, act))
    out: Dict[str, Dict[str, Any]] = {}
    for a in sorted(by):
        tags = sorted(set(by[a]), key=lambda x: (x[0], x[1] or 0))
        bound = [(r, act) for r, act in tags if r == "side_activity" and act is not None]
        plain = [(r, act) for r, act in tags if (r, act) not in bound]
        eff = plain or tags
        pools = sorted({POOL_OF[r] for r, _ in eff if r in POOL_OF} | ({f"activity:{act}" for _, act in bound} if plain else set()))
        liq = max((LIQ_OF[r] for r, _ in eff), key=LIQ_ORDER.index)
        out[a] = {"roles": sorted({r for r, _ in tags}), "pools": pools, "liquidity": liq, "activity_bound": sorted({act for _, act in bound})}
    return out


# ── own-to-own transfers (24.1): the pairing proposal ────────────────────────────────────────────────────────

PAIR_WINDOW_DAYS = 3
PAIR_MAX_WINDOW = 10
PAIR_MAX_OPTIONS = 100
PAIR_SKIP_TIPO = ("trasferimento", "investimento")


def _pairing_class(roles: Mapping[str, Sequence[str]], a: str, b: str) -> str:
    pa = {POOL_OF[r] for r in roles.get(a, ()) if r in POOL_OF}
    pb = {POOL_OF[r] for r in roles.get(b, ()) if r in POOL_OF}
    return "pool_flow" if pa and pb and not (pa & pb) else "internal"


def own_pairs(txs: Sequence[PlanTx], accounts: Sequence[PlanAccount], today: date, *, window_days: int = PAIR_WINDOW_DAYS, own: Iterable[str] = (),
              linked: Iterable[str] = (), rejected: Iterable[Tuple[str, str]] = (), roles: Optional[Mapping[str, Sequence[str]]] = None) -> Dict[str, Any]:
    """Proposals only. A movement out of one of the person's own accounts and a movement into another one are a pair when the amount is the same
    (integer cents, same currency), the signs are opposite and the booking days are at most `window_days` apart. A pair whose two movements have no
    other candidate is `pairs[]` (state `auto`: both legs are neutral, `neutral[]`); any other candidate set is a connected component in `queue[]`
    with every option and NOTHING chosen: the person confirms. Pending movements, movements the feed already calls a transfer or an investment,
    ones the person marked as real spend, ones in `linked` (a live link) and the `rejected` pairs are not considered."""
    if not isinstance(window_days, int) or isinstance(window_days, bool) or not 0 <= window_days <= PAIR_MAX_WINDOW:
        raise ValueError(f"window_days is 0 to {PAIR_MAX_WINDOW}")
    mine = frozenset(own) or frozenset(a.id for a in accounts) or None      # no list at all: every account in the request is the person's own
    skip, rej, rl = frozenset(linked), frozenset((o, i) for o, i in rejected), dict(roles or {})
    el = [t for t in txs if (mine is None or t.account in mine) and not t.pending and t.day <= today and t.tipo not in PAIR_SKIP_TIPO and not t.manual_spend
          and t.id not in skip and t.cents != 0]
    ins: Dict[Tuple[str, int], List[PlanTx]] = defaultdict(list)
    for t in el:
        if t.cents > 0:
            ins[(t.currency, t.cents)].append(t)
    byid = {t.id: t for t in el}
    edges: List[Tuple[str, str]] = []
    for o in sorted((t for t in el if t.cents < 0), key=lambda t: t.id):
        for i in sorted(ins.get((o.currency, -o.cents), ()), key=lambda t: t.id):
            if i.account != o.account and abs((i.day - o.day).days) <= window_days and (o.id, i.id) not in rej:
                edges.append((o.id, i.id))
    parent: Dict[str, str] = {}

    def find(x: str) -> str:
        parent.setdefault(x, x)
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for o, i in edges:
        parent[find(o)] = find(i)
    comps: Dict[str, List[Tuple[str, str]]] = defaultdict(list)
    for e in edges:
        comps[find(e[0])].append(e)
    pairs: List[Dict[str, Any]] = []
    queue: List[Dict[str, Any]] = []
    for es in comps.values():
        outs, inn = sorted({e[0] for e in es}), sorted({e[1] for e in es})
        if len(outs) == 1 and len(inn) == 1:
            o, i = byid[outs[0]], byid[inn[0]]
            days = abs((i.day - o.day).days)
            sweep = "side_activity" in rl.get(o.account, ()) and "side_activity" not in rl.get(i.account, ())
            pairs.append({"out": o.id, "in": i.id, "amount_cents": -o.cents, "out_account": o.account, "in_account": i.account, "out_day": o.day.isoformat(),
                          "in_day": i.day.isoformat(), "days": days, "class": _pairing_class(rl, o.account, i.account), "kind": "sweep" if sweep else "internal",
                          "state": "auto", "reasons": ["same amount, opposite sign", "both your own accounts", f"{days} day(s) apart"]})
        else:
            opts = [{"out": o, "in": i, "days": abs((byid[i].day - byid[o].day).days)} for o, i in sorted(es)]
            queue.append({"outs": outs, "ins": inn, "amount_cents": -byid[outs[0]].cents, "options": opts[:PAIR_MAX_OPTIONS], "truncated": len(opts) > PAIR_MAX_OPTIONS})
    pairs.sort(key=lambda p: (p["out"], p["in"]))
    queue.sort(key=lambda q: (q["outs"][0], q["ins"][0]))
    return {"pairs": pairs, "queue": queue, "neutral": sorted({x for p in pairs for x in (p["out"], p["in"])}), "window_days": window_days}
