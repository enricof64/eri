# SPDX-License-Identifier: MPL-2.0
"""Recurring payment and subscription detection, events and optimisation hints (SPEC 943.8.2, 943.8.3, 943.8.6). Pure: the clock is
the `today` argument. ERI only reports facts with their basis: it never says «cancel», never assumes a payment is cancelled."""
from __future__ import annotations

import calendar
import hashlib
import statistics
from collections import defaultdict
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from .merchants import normalise
from .types import PlanTx

# name, nominal days, tolerance, payments per year
CADENCES = (("weekly", 7, 2, 52), ("monthly", 30, 4, 12), ("bimonthly", 61, 5, 6), ("quarterly", 91, 8, 4),
            ("semiannual", 182, 12, 2), ("annual", 365, 15, 1))
_C = {c[0]: c for c in CADENCES}
ANCHOR_TOL = 3
CLUSTER_BAND = 0.08
TIER_ACTIVE, TIER_MAYBE = 0.75, 0.5
TRIAL_MAX_CENTS = 100
TRIAL_WINDOW = (7, 35)
RENEWAL_DAYS = 14


@dataclass(frozen=True)
class Stream:
    sid: str
    key: str
    display: str
    account: str
    currency: str
    direction: str                       # out | in
    cadence: str
    cadence_days: int
    n: int
    first_seen: date
    last_seen: date
    last_amount: float
    median_amount: float
    next_due: Optional[date]
    confidence: float
    tier: str                            # active | maybe
    origin: str = "detected"             # detected | person
    price_history: Tuple[Tuple[str, float], ...] = ()
    yearly: float = 0.0
    kind: str = ""
    service_group: str = ""
    merchant_id: int = 0
    category: str = ""
    trial_from: Optional[date] = None


@dataclass(frozen=True)
class MerchantInfo:
    """What the detector may know about a merchant key (from the person's profiles): signal strength and labels."""
    id: int = 0
    name: str = ""
    kind: str = "other"
    service_group: str = ""
    category: str = ""
    person_defined: bool = False


def sid_of(key: str, account: str, direction: str, cadence: str) -> str:
    return hashlib.sha1(f"{key}|{account}|{direction}|{cadence}".encode()).hexdigest()[:12]


def _add_months(d: date, n: int, anchor_day: int) -> date:
    y, m = d.year + (d.month - 1 + n) // 12, (d.month - 1 + n) % 12 + 1
    return date(y, m, min(anchor_day, calendar.monthrange(y, m)[1]))


_MONTHS = {"monthly": 1, "bimonthly": 2, "quarterly": 3, "semiannual": 6, "annual": 12}


def roll_due(next_due: Optional[date], last_seen: Optional[date], cadence: str, cadence_days: int, today: date) -> Tuple[Optional[date], Optional[date]]:
    """(due, expected_on) for the «next payments» list (SPEC 1010.3), after detection and without touching it. A due date already in the PAST is moved
    forward by whole periods of its own cadence until it is today or later; `expected_on` is then the date the payment was expected and not seen
    (None when nothing was rolled). The detector's own `next_due` is left alone: it feeds `late` events and the golden vectors."""
    if next_due is None or next_due >= today:
        return next_due, None
    anchor = max(next_due.day, last_seen.day if last_seen else 0)
    cur, k = next_due, 0
    months = _MONTHS.get(cadence)
    while cur < today and k < 1000:
        k += 1
        cur = _add_months(next_due, months * k, anchor) if months else cur + timedelta(days=max(1, cadence_days))
    return cur, next_due


def cluster_amounts(rows: Sequence[Tuple[date, int, str]]) -> List[List[Tuple[date, int, str]]]:
    """1-D clusters: a payment joins the cluster when it lies within 8% of the cluster median. Clusters whose date ranges do NOT overlap
    (a price step: all of B after all of A) are merged into one stream; interleaved clusters stay separate (one processor, two services)."""
    cl: List[List[Tuple[date, int, str]]] = []
    for r in sorted(rows, key=lambda r: abs(r[1])):
        for c in cl:
            med = statistics.median(abs(x[1]) for x in c)
            if abs(abs(r[1]) - med) <= CLUSTER_BAND * med:
                c.append(r)
                break
        else:
            cl.append([r])
    changed = True
    while changed and len(cl) > 1:
        changed = False
        for i in range(len(cl)):
            for j in range(i + 1, len(cl)):
                a, b = cl[i], cl[j]
                if max(x[0] for x in a) < min(x[0] for x in b) or max(x[0] for x in b) < min(x[0] for x in a):
                    cl[i] = a + b
                    del cl[j]
                    changed = True
                    break
            if changed:
                break
    return cl


def _classify(days: List[date]) -> Tuple[Optional[Tuple], float, Optional[int]]:
    """(cadence, regularity, anchor_day) for sorted distinct days."""
    gaps = [(b - a).days for a, b in zip(days, days[1:])]
    if not gaps:
        return None, 0.0, None
    med = statistics.median(gaps)
    cad = next((c for c in CADENCES if abs(med - c[1]) <= c[2]), None)
    if cad is None:
        return None, 0.0, None
    reg = sum(1 for g in gaps if abs(g - cad[1]) <= cad[2]) / len(gaps)
    anchor = None
    if cad[0] == "monthly":
        dom = int(statistics.median(d.day for d in days))
        ok = sum(1 for d in days if abs(min(dom, calendar.monthrange(d.year, d.month)[1]) - d.day) <= ANCHOR_TOL) / len(days)
        if ok > reg:
            reg, anchor = ok, dom
        elif ok >= 0.6:
            anchor = dom
    return cad, reg, anchor


def _drop_trials(rows: List[PlanTx]) -> Tuple[List[PlanTx], Optional[PlanTx]]:
    """First payment <= 1.00 (or zero) followed 7-35 days later by a full charge: a trial. Returns the rows without it."""
    rows = sorted(rows, key=lambda t: t.day)
    if len(rows) >= 2 and abs(rows[0].cents) <= TRIAL_MAX_CENTS:
        nxt = next((t for t in rows[1:] if abs(t.cents) > TRIAL_MAX_CENTS), None)
        if nxt is not None and TRIAL_WINDOW[0] <= (nxt.day - rows[0].day).days <= TRIAL_WINDOW[1]:
            return rows[1:], rows[0]
    return rows, None


def detect(txs: Sequence[PlanTx], today: date, info: Optional[Mapping[str, MerchantInfo]] = None,
           key_of=None) -> List[Stream]:
    """Streams (active and maybe) for outflows AND inflows. `info` maps merchant KEY -> MerchantInfo. Transfers/investments (tipo) and
    person-to-person transfers (no merchant key) are skipped; pass transactions already filtered by `exclude_transfers`."""
    info = info or {}
    groups: Dict[Tuple[str, str, str, str], List[PlanTx]] = defaultdict(list)
    disp: Dict[str, str] = {}
    for t in txs:
        if t.tipo in ("trasferimento", "investimento") or t.pending:
            continue
        m = normalise(t.desc or t.merchant)
        key = (key_of(t) if key_of else m.key) or ""
        if not key:
            continue
        disp.setdefault(key, m.display or key)
        groups[(key, t.account, t.currency, "in" if t.cents > 0 else "out")].append(t)
    out: List[Stream] = []
    for (key, acc, ccy, direction), rows in groups.items():
        rows, trial = _drop_trials(rows)
        by_day: Dict[date, Tuple[date, int, str]] = {}
        for t in rows:                                           # several debits the same day are ONE charge
            d = by_day.get(t.day)
            by_day[t.day] = (t.day, (d[1] if d else 0) + t.cents, t.id)
        for c in cluster_amounts(list(by_day.values())):
            c = sorted(c, key=lambda r: r[0])
            days = [r[0] for r in c]
            amounts = [abs(r[1]) / 100.0 for r in c]
            mi = info.get(key, MerchantInfo())
            cad, reg, anchor = _classify(days)
            person = mi.person_defined
            if cad is None or reg < 0.6:
                continue
            need = 2 if cad[0] in ("semiannual", "annual") else (2 if person else 3)
            if len(days) < need:
                continue
            if cad[0] in ("semiannual", "annual") and (max(amounts) - min(amounts)) > 0.08 * statistics.median(amounts) and not person:
                continue                                          # two payments only count when the amount is the same
            med = statistics.median(amounts)
            stab = max(0.0, 1 - ((max(amounts) - min(amounts)) / med / 0.16)) if med else 0.0
            signal = 1.0 if mi.kind == "subscription" else (0.5 if (mi.id or mi.name) else 0.0)
            conf = round(0.35 * reg + 0.25 * stab + 0.20 * min(1.0, len(days) / 6) + 0.20 * signal, 3)
            if person:
                conf = 1.0
            tier = "active" if conf >= TIER_ACTIVE else ("maybe" if conf >= TIER_MAYBE else "")
            if not tier:
                continue
            last = days[-1]
            if cad[0] == "monthly" and anchor:
                nxt = _add_months(last, 1, anchor)
            else:
                nxt = last + timedelta(days=int(round(statistics.median([(b - a).days for a, b in zip(days, days[1:])]))))
            ph = tuple((d.isoformat(), a) for d, a in zip(days, amounts))
            out.append(Stream(sid_of(key, acc, direction, cad[0]), key, mi.name or disp.get(key, key), acc, ccy, direction, cad[0], cad[1],
                              len(days), days[0], last, amounts[-1], round(med, 2), nxt, conf, tier, "person" if person else "detected",
                              ph, round(amounts[-1] * cad[3], 2), mi.kind, mi.service_group, mi.id, mi.category,
                              trial.day if trial is not None else None))
    return sorted(out, key=lambda s: (s.direction, s.tier != "active", -s.yearly, s.key))


# ── events (SPEC 943.8.3) ───────────────────────────────────────────────────

@dataclass(frozen=True)
class Event:
    kind: str                            # price_up | price_down | late | ended_candidate | overlap | trial_to_paid | renewal
    sid: str
    key: str
    basis: str                           # one plain sentence; numbers appear in `data`, never the account
    data: Dict[str, Any] = field(default_factory=dict)


def events(streams: Sequence[Stream], today: date) -> List[Event]:
    ev: List[Event] = []
    subs = [s for s in streams if s.direction == "out"]
    for s in subs:
        amounts = [a for _, a in s.price_history]
        if len(amounts) >= 3 or (len(amounts) == 2 and s.cadence in ("semiannual", "annual")):
            prev = statistics.median(amounts[-4:-1])
            last = amounts[-1]
            ch = last - prev
            if prev and abs(ch) >= 0.5 and abs(ch) / prev >= 0.02:
                per_year = round(ch * _C[s.cadence][3], 2)
                ev.append(Event("price_up" if ch > 0 else "price_down", s.sid, s.key,
                                f"{s.display}: last charge differs from the median of the previous ones",
                                {"from": round(prev, 2), "to": round(last, 2), "pct": round(ch / prev * 100, 1), "per_year": per_year}))
        since = (today - s.last_seen).days
        if since > 1.6 * s.cadence_days:
            ev.append(Event("ended_candidate", s.sid, s.key, f"{s.display}: seems stopped (no charge for {since} days). ERI does not assume it is cancelled: confirm",
                            {"days_since": since}))
        elif s.next_due and (today - s.next_due).days > max(3, int(0.1 * s.cadence_days)):
            ev.append(Event("late", s.sid, s.key, f"{s.display}: expected on {s.next_due.isoformat()}, not seen", {"expected": s.next_due.isoformat()}))
        if s.tier == "active" and s.cadence in ("annual", "semiannual") and s.next_due:
            left = (s.next_due - today).days
            if 0 < left <= RENEWAL_DAYS:
                ev.append(Event("renewal", s.sid, s.key, f"{s.display}: renewal in {left} days", {"days_left": left, "due": s.next_due.isoformat()}))
        if s.trial_from is not None:
            ev.append(Event("trial_to_paid", s.sid, s.key, f"{s.display}: a trial seems to have turned into a paid subscription (from {s.first_seen.isoformat()})",
                            {"trial_on": s.trial_from.isoformat(), "paid_from": s.first_seen.isoformat()}))
    act = [s for s in subs if s.tier == "active"]
    by_group: Dict[str, List[Stream]] = defaultdict(list)
    for s in act:
        if s.service_group:
            by_group[s.service_group.lower()].append(s)
    for g, ss in by_group.items():
        if len(ss) >= 2:
            ev.append(Event("overlap", ss[0].sid, ss[0].key, f"{len(ss)} active payments are in the same service group «{g}»",
                            {"group": g, "yearly_total": round(sum(x.yearly for x in ss), 2), "members": [x.display for x in ss]}))
    by_key: Dict[str, List[Stream]] = defaultdict(list)
    for s in act:
        by_key[s.key].append(s)
    for k, ss in by_key.items():
        if len({x.account for x in ss}) >= 2:
            ev.append(Event("overlap", ss[0].sid, k, f"{ss[0].display} is billed from {len({x.account for x in ss})} accounts",
                            {"group": ss[0].display, "yearly_total": round(sum(x.yearly for x in ss), 2), "members": [x.display for x in ss]}))
    return ev


def renewal_notice(display: str, days: int) -> str:
    """The text of a notification: the name and the days, NEVER an amount or an account (SPEC 943.12)."""
    return f"{display}: renewal in {days} days"


# ── optimisation (SPEC 943.8.6): hints, never actions ───────────────────────

def optimisation(streams: Sequence[Stream], ev: Sequence[Event], annual_offers: Optional[Mapping[str, Mapping[str, Any]]] = None,
                 alternatives: Optional[Mapping[str, Sequence[Mapping[str, Any]]]] = None) -> Dict[str, Any]:
    """Active subscriptions ranked by yearly cost with the total. Flags only with their basis. `annual_cheaper` needs a CITED annual
    price (`annual_offers[key] = {"price": 99.0, "source": {"title","url","fetched_at"}}`); an alternative without a source is
    dropped. There is no «unused» flag: ERI has no usage data."""
    annual_offers = annual_offers or {}
    alternatives = alternatives or {}
    act = sorted((s for s in streams if s.direction == "out" and s.tier == "active"), key=lambda s: -s.yearly)
    by_sid: Dict[str, List[Event]] = defaultdict(list)
    for e in ev:
        by_sid[e.sid].append(e)
    rows = []
    for s in act:
        flags = []
        for e in by_sid.get(s.sid, []):
            if e.kind in ("price_up", "overlap", "trial_to_paid"):
                flags.append({"flag": e.kind, "basis": e.basis, **e.data})
        off = annual_offers.get(s.key)
        if off and (off.get("source") or {}).get("url") and s.cadence == "monthly":
            saving = round(s.yearly - float(off["price"]), 2)
            if saving > 0:
                flags.append({"flag": "annual_cheaper", "basis": f"annual plan {float(off['price']):.2f} per year against {s.yearly:.2f} "
                              f"({s.last_amount:.2f} x 12), saving {saving:.2f}", "source": dict(off["source"]), "saving": saving})
        alts = [dict(a) for a in alternatives.get(s.key, ()) if (a.get("source") or {}).get("url")]
        rows.append({"sid": s.sid, "name": s.display, "yearly": s.yearly, "flags": flags, "options_to_look_at": alts})
    return {"ranking": rows, "yearly_total": round(sum(s.yearly for s in act), 2),
            "note": "ERI never cancels, pauses or contacts a merchant. Options are from cited sources, not recommendations."}
