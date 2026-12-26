# SPDX-License-Identifier: MPL-2.0
"""Annual and irregular recurring costs, and the regularity profile (docs/dev/eri-finance-cashflow.md 5.3-5.8, slice CF2).

The Python reference of the `drift` mode of the match crate's `subscriptions` op (`rust/crates/eri-finance-match/src/annual.rs`); the two are
held to the same cases by `shared/finance-match-golden` (kinds `subs_drift`). It EXTENDS `plan.subscriptions` without touching it: the strict
detector is unchanged and its streams are an input here (a candidate the strict detector also found (same id) carries `in_strict: true`, so the caller can enrich that stream with its range and season).

Everything is INTEGER (cents, basis points, days) so the two languages cannot disagree by a rounding: no float enters a decision.
A candidate is a fact with its reasons. It never moves a number and never creates a reserve until the person accepts it (principle 6)."""
from __future__ import annotations

import calendar
import math
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from .merchants import normalise
from .subscriptions import MerchantInfo, _add_months, sid_of
from .types import PlanTx

MODES = ("strict", "drift")
DEFAULTS = {"history_months": 36, "drift_band_bp": 3500, "anchor_days": 10, "irregular": False}
ANNUAL_TOL = 21                         # gap 365 +- 21, and 182 +- 21 for the semiannual class
MIN_HISTORY_DAYS = 395                  # 13 months
REFUND_DAYS = 45
REFUND_BAND_PCT = 8
DRIFT_CLIP = (-500, 1000)
CAP_BP = 6000                           # confidence cap of a kind that needs the person's confirmation, and of an irregular bucket
TIER_ACTIVE_BP, TIER_MAYBE_BP = 7500, 5000
CV_VARIABLE_BP = 6000                   # a variable-amount stream is at most irregular
IRREGULAR_GAP_CV_BP = 5000
IRREGULAR_MAX_OCC = 12
# The kinds a merchant profile can take today are `store_subs.KINDS`; the others are listed for the day a profile carries a finer kind.
ANNUAL_KINDS = frozenset({"insurance", "finance", "vehicle_tax", "membership", "licence", "license", "property_tax", "local_tax", "tax"})
CONFIRM_KINDS = frozenset({"retail", "food", "transport", "travel", "grocery", "restaurant", "shopping"})
CLASSES = (("annual", 365, 12, 1), ("semiannual", 182, 6, 2))     # name, nominal days, months, per year
_CAD = {"weekly": (7, 0, 52), "monthly": (30, 1, 12), "bimonthly": (61, 2, 6), "quarterly": (91, 3, 4), "semiannual": (182, 6, 2), "annual": (365, 12, 1)}


def clean_params(p: Optional[Mapping[str, Any]]) -> Dict[str, Any]:
    """Validated parameters; a bad value raises ValueError («bad_request» in the crate)."""
    p = dict(p or {})
    mode = p.get("annual_mode", "strict")
    if mode not in MODES:
        raise ValueError("annual_mode is strict or drift")
    out: Dict[str, Any] = {"annual_mode": mode}
    for k, lo, hi in (("history_months", 13, 60), ("drift_band_bp", 501, 10000), ("anchor_days", 0, 30)):
        v = p.get(k, DEFAULTS[k])
        if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
            raise ValueError(f"{k} is a whole number from {lo} to {hi}")
        out[k] = v
    irr = p.get("irregular", False)
    if not isinstance(irr, bool):
        raise ValueError("irregular is true or false")
    out["irregular"] = irr
    return out


# ── integer helpers (the Rust twins are in annual.rs) ─────────────────────────

def _median(v: Sequence[int]) -> int:
    """Median of integers: the middle one, or for an even count the mean of the two truncated toward zero (Rust `/`)."""
    s = sorted(v)
    n = len(s)
    return s[n // 2] if n % 2 else _tdiv(s[n // 2 - 1] + s[n // 2], 2)


def _tdiv(a: int, b: int) -> int:
    """Division truncated toward zero (Rust `/`), b > 0."""
    q = abs(a) // b
    return -q if a < 0 else q


def _half_away(num: int, den: int) -> int:
    """num/den rounded half away from zero, den > 0."""
    q = (2 * abs(num) + den) // (2 * den)
    return -q if num < 0 else q


def _cv_bp(v: Sequence[int]) -> int:
    """Coefficient of variation in basis points: floor(10000 * sqrt((n*sum(v^2) - sum(v)^2) / sum(v)^2)), 0 when there is no mass."""
    n, s = len(v), sum(v)
    if n < 2 or s <= 0:
        return 0
    return math.isqrt(10000 * 10000 * (n * sum(x * x for x in v) - s * s) // (s * s))


def _spread_cd(d: Sequence[int]) -> int:
    """Population standard deviation of integers, in hundredths: floor(100 * sqrt((m*sum(d^2) - sum(d)^2) / m^2))."""
    m, s = len(d), sum(d)
    if m < 2:
        return 0
    return math.isqrt(10000 * (m * sum(x * x for x in d) - s * s) // (m * m))


def _kind(mi: MerchantInfo) -> str:
    """The profile's kind, «» when there is no profile or it says `other` (the Python default is `other`, the crate's is empty)."""
    return "" if mi.kind == "other" or not (mi.id or mi.name) else mi.kind


def _clean_desc(s: str) -> str:
    """The descriptor with its digits removed and ASCII letters upper-cased: the part of a bank line that stays the same year on year."""
    out = "".join(c for c in s if not "0" <= c <= "9")
    return " ".join("".join(chr(ord(c) - 32) if "a" <= c <= "z" else c for c in out).split())


@dataclass(frozen=True)
class _Row:
    day: date
    cents: int                           # absolute
    id: str
    desc: str


def _pair(cad: str, a: date, b: date, anchor_days: int) -> Optional[int]:
    """The offset in days of `b` from the schedule after `a` when the pair fits the class (annual: gap 365+-21 or the same calendar month +-1
    and day +-anchor_days in consecutive years, which counts as the edge, 21), else None."""
    gap = (b - a).days
    nominal = 365 if cad == "annual" else 182
    if abs(gap - nominal) <= ANNUAL_TOL:
        return abs(gap - nominal)
    if cad == "annual" and (b.year * 12 + b.month) - (a.year * 12 + a.month) in (11, 12, 13) and abs(a.day - b.day) <= anchor_days:
        return ANNUAL_TOL
    return None


def _anchor_bp(off: int) -> int:
    return 10000 if off <= 3 else 10000 - (off - 3) * 6000 // 18


def _remove_refunds(by_dir: Mapping[str, List[_Row]]) -> List[_Row]:
    """Outflows of one key and account without the ones a later or earlier inflow of about the same amount (8%) within 45 days gave back."""
    outs = sorted(by_dir.get("out", []), key=lambda r: (r.day, r.id))
    gone: set = set()
    for i in sorted(by_dir.get("in", []), key=lambda r: (r.day, r.id)):
        best = None
        for k, o in enumerate(outs):
            if k in gone or abs((o.day - i.day).days) > REFUND_DAYS or abs(o.cents - i.cents) * 100 > REFUND_BAND_PCT * o.cents:
                continue
            c = (abs((o.day - i.day).days), o.day, k)
            if best is None or c < best:
                best = c
        if best is not None:
            gone.add(best[2])
    return [o for k, o in enumerate(outs) if k not in gone]


def _by_day(rows: Iterable[_Row]) -> List[_Row]:
    acc: Dict[date, _Row] = {}
    for r in rows:
        p = acc.get(r.day)
        acc[r.day] = r if p is None else _Row(p.day, p.cents + r.cents, p.id, p.desc)
    return [acc[d] for d in sorted(acc)]


def _run(cad: str, rows: Sequence[_Row], band_bp: int, anchor_days: int) -> Tuple[List[_Row], List[int], List[int]]:
    """The maximal suffix of `rows` that is one cycle after another: the pair offsets and the signed amount changes (bp), oldest first."""
    run = [rows[-1]]
    offs: List[int] = []
    chg: List[int] = []
    for i in range(len(rows) - 2, -1, -1):
        a, b = rows[i], run[0]
        off = _pair(cad, a.day, b.day, anchor_days)
        if off is None or abs(b.cents - a.cents) * 10000 > band_bp * a.cents:
            break
        run.insert(0, a)
        offs.insert(0, off)
        chg.insert(0, _half_away((b.cents - a.cents) * 10000, a.cents))
    return run, offs, chg


def _hist(rows: Sequence[_Row]) -> List[List[Any]]:
    return [[r.day.isoformat(), r.cents] for r in rows]


def _candidate(key: str, acc: str, ccy: str, disp: str, mi: MerchantInfo, cad: str, run: List[_Row], offs: List[int], chg: List[int],
               today: date, band_bp: int) -> Optional[Dict[str, Any]]:
    cents = [r.cents for r in run]
    if _cv_bp(cents) > CV_VARIABLE_BP:
        return None
    n, last = len(run), run[-1]
    drift = 0 if len(chg) < 2 else max(DRIFT_CLIP[0], min(DRIFT_CLIP[1], _median(chg)))
    if len(chg) < 2:
        expected, low, high = last.cents, (last.cents * 85 + 50) // 100, (last.cents * 115 + 50) // 100
    else:
        expected = (last.cents * (10000 + drift) + 5000) // 10000
        low = (min(cents[-2:]) * 95 + 50) // 100
        high = (max(max(cents[-2:]), expected) * 110 + 50) // 100
    planned = (expected + high + 1) // 2
    anchor = sum(_anchor_bp(o) for o in offs) // len(offs)
    worst = max(abs(c) for c in chg)
    bandf = 10000 if worst <= 500 else max(0, 10000 - (worst - 500) * 10000 // (band_bp - 500))
    kind = _kind(mi)
    annual_kind = kind in ANNUAL_KINDS
    kindf = 10000 if annual_kind else (5000 if (mi.id or mi.name) else 0)
    countf = 5000 if n == 2 else (8500 if n == 3 else 10000)
    descs = [_clean_desc(r.desc) for r in run]
    stab = max(descs.count(x) for x in set(descs)) * 10000 // n
    conf = (30 * anchor + 25 * bandf + 20 * kindf + 15 * countf + 10 * stab) // 100
    reasons = ["calendar_anchor", "amount_within_band", f"occurrences_{n}"]
    confirm = kind in CONFIRM_KINDS
    if annual_kind:
        reasons.append("kind_annual")
    if confirm:
        conf = min(conf, CAP_BP)
        reasons.append("needs_confirmation_kind")
    if drift:
        reasons.append("drifting_amount")
    if mi.person_defined:
        conf = 10000
        reasons.append("person_defined")
    tier = "active" if conf >= TIER_ACTIVE_BP else ("maybe" if conf >= TIER_MAYBE_BP else "")
    if not tier:
        return None
    nominal, months, per_year = _CAD[cad][0], _CAD[cad][1], _CAD[cad][2]
    ended = 2 * (today - last.day).days > 3 * nominal
    nxt = None if ended else _add_months(last.day, months, last.day.day)
    if ended:
        reasons.append("seems_stopped")
    return {"sid": sid_of(key, acc, "out", cad), "key": key, "display": mi.name or disp, "account": acc, "currency": ccy, "cadence": cad, "cadence_days": nominal,
            "n": n, "first_seen": run[0].day.isoformat(), "last_seen": last.day.isoformat(), "last_amount_cents": last.cents, "next_due": nxt.isoformat() if nxt else None,
            "season": {"month": last.day.month, "day": last.day.day, "anchor_bp": anchor, "anchor_confidence": anchor / 10000}, "drift_bp": drift,
            "range": {"low_cents": low, "expected_cents": expected, "high_cents": high}, "planned_cents": planned, "yearly_cents": expected * per_year,
            "confidence_bp": conf, "confidence": conf / 10000, "tier": tier, "state": "ended" if ended else "candidate", "needs_confirmation": confirm,
            "accept_ready": (not ended) and tier == "active" and not confirm, "in_strict": False, "reasons": reasons, "kind": kind, "merchant_id": mi.id, "price_history": _hist(run), "tx_ids": [r.id for r in run]}


def _irregular(key: str, acc: str, ccy: str, disp: str, mi: MerchantInfo, rows: Sequence[_Row], years: int) -> Optional[Dict[str, Any]]:
    n = len(rows)
    if n > IRREGULAR_MAX_OCC or _kind(mi) in CONFIRM_KINDS:
        return None
    signal = bool(_kind(mi)) or bool(mi.service_group and (mi.id or mi.name))
    gaps = [(b.day - a.day).days for a, b in zip(rows, rows[1:])]
    if n >= 3:
        if _cv_bp(gaps) <= IRREGULAR_GAP_CV_BP:
            return None
    elif not (n == 2 and signal):
        return None
    total = sum(r.cents for r in rows)
    annualised = total // years
    conf = min(CAP_BP, 3000 + 500 * n)
    return {"sid": sid_of(key, acc, "out", "irregular"), "key": key, "display": mi.name or disp, "account": acc, "currency": ccy, "cadence": "irregular", "n": n,
            "first_seen": rows[0].day.isoformat(), "last_seen": rows[-1].day.isoformat(), "annualised_cents": annualised, "per_month_cents": -(-annualised // 12),
            "reserve_mode": "smoothed", "confidence_bp": conf, "confidence": conf / 10000, "tier": "maybe", "state": "candidate",
            "accept_ready": False, "reasons": ["irregular_timing" if n >= 3 else "kind_signal", f"occurrences_{n}"], "kind": _kind(mi), "merchant_id": mi.id,
            "price_history": _hist(rows), "tx_ids": [r.id for r in rows]}


# ── regularity (5.8) ──────────────────────────────────────────────────────────

def regularity(sid: str, cadence: str, history: Sequence[Tuple[date, int]], today: date) -> Dict[str, Any]:
    """The profile of one recurring item over its last 12 occurrences. The schedule is the first occurrence plus whole cycles (calendar months on
    the median day of the month; weeks re-centred on their median offset), and an occurrence's offset is its distance from the cycle it belongs
    to, so one late payment counts once. `late_n` and `missing_n` are DERIVED from those offsets and cycle numbers (the occurrence states of
    section 8 arrive with CF3 and will replace them). Thresholds scale with the cycle (`scale` = days / 30, at least 1: 1 monthly, 12 annual).
    Classes, first match wins: stopped, new, at_risk, irregular_timing, drifting, regular; what is none of them is `irregular_timing` when the
    timing is loose and `variable_amount` when only the amount moves (an addition to the five of 5.8, for the case the table leaves open)."""
    nominal, months, _ = _CAD[cadence]
    h = list(history)[-12:]
    n = len(h)
    cents = [c for _, c in h]
    grace, scale = max(3, nominal // 10), max(1, nominal // 30)
    offs: List[int] = []
    ks: List[int] = []
    if n:
        base, anchor = h[0][0], _median([d.day for d, _ in h])
        for d, _c in h:
            k = (2 * (d - base).days + nominal) // (2 * nominal)
            exp = base + timedelta(days=7 * k) if months == 0 else _add_months(base, months * k, anchor)
            offs.append((d - exp).days)
            ks.append(k)
        if months == 0:
            mid = _median(offs)
            offs = [o - mid for o in offs]
    late = sum(1 for o in offs if o > grace)
    missing = sum(max(0, b - a - 1) for a, b in zip(ks, ks[1:]))
    chg = _half_away((cents[-1] - cents[0]) * 10000, cents[0]) if n >= 2 and cents[0] > 0 else 0
    span = (h[-1][0] - h[0][0]).days if n >= 2 else 0
    yoy = _tdiv(chg * 365, span) if span > 0 else 0
    rise = best = 0
    for a, b in zip(cents, cents[1:]):
        rise = rise + 1 if b > a else 0
        best = max(best, rise)
    spread, cv = _spread_cd(offs), _cv_bp(cents)
    since = (today - h[-1][0]).days if h else 0
    if h and 2 * since > 3 * nominal:
        cls = "stopped"
    elif n < 3:
        cls = "new"
    elif missing >= 1 or offs[-1] > grace:
        cls = "at_risk"
    elif spread > 500 * scale or late >= 3:
        cls = "irregular_timing"
    elif abs(yoy) >= 300 or best >= 3:
        cls = "drifting"
    elif spread <= 200 * scale and cv <= 200 and late == 0:
        cls = "regular"
    elif spread > 200 * scale or late >= 1:
        cls = "irregular_timing"
    else:
        cls = "variable_amount"
    return {"sid": sid, "n": n, "date_spread_cd": spread, "date_spread_days": spread / 100, "amount_cv_bp": cv, "amount_cv": cv / 10000, "drift_bp": yoy,
            "rises": best, "late_n": late, "missing_n": missing, "class": cls}


# ── the block of the `subscriptions` op in drift mode ─────────────────────────

def annual_block(txs: Sequence[PlanTx], today: date, info: Optional[Mapping[str, MerchantInfo]] = None, strict_streams: Sequence[Any] = (),
                 params: Optional[Mapping[str, Any]] = None) -> Optional[Dict[str, Any]]:
    """None in strict mode (nothing is added to the answer). Else `{streams, irregular, regularity}`. Outflows only: the annual and irregular tiers
    are costs. `strict_streams` are the streams of `subscriptions.detect` on the same transactions."""
    p = clean_params(params)
    if p["annual_mode"] == "strict":
        return None
    info = info or {}
    valid = [t for t in txs if t.tipo not in ("trasferimento", "investimento") and not t.pending and t.day <= today]
    span = (today - min(t.day for t in valid)).days if valid else 0
    cutoff = today - timedelta(days=p["history_months"] * 365 // 12)
    groups: Dict[Tuple[str, str, str], Dict[str, List[_Row]]] = defaultdict(lambda: defaultdict(list))
    disp: Dict[str, str] = {}
    for t in valid:
        m = normalise(t.desc or t.merchant)
        if not m.key:
            continue
        disp.setdefault(m.key, m.display or m.key)
        groups[(m.key, t.account, t.currency)]["in" if t.cents > 0 else "out"].append(_Row(t.day, abs(t.cents), t.id, t.desc))
    have = {s.sid for s in strict_streams}
    claimed = {(s.key, s.account, d) for s in strict_streams if s.direction == "out" and s.cadence_days < 180 for d, _a in s.price_history}   # 5.3 (3): explained by a shorter class
    seen_keys = {(s.key, s.account) for s in strict_streams if s.direction == "out"}
    cands: List[Dict[str, Any]] = []
    irr: List[Dict[str, Any]] = []
    for (key, acc, ccy), by_dir in groups.items():
        mi = info.get(key, MerchantInfo())
        rows = [r for r in _by_day(_remove_refunds(by_dir)) if r.day >= cutoff and (key, acc, r.day.isoformat()) not in claimed]
        if len(rows) < 2:
            continue
        found = False
        if span >= MIN_HISTORY_DAYS or mi.person_defined:
            for cad, _nom, _m, _py in CLASSES:
                run, offs, chg = _run(cad, rows, p["drift_band_bp"], p["anchor_days"])
                if len(run) < 2:
                    continue
                c = _candidate(key, acc, ccy, disp.get(key, key), mi, cad, run, offs, chg, today, p["drift_band_bp"])
                if c is not None:
                    found = True
                    c["in_strict"] = c["sid"] in have
                    cands.append(c)
                    break
        if p["irregular"] and not found and span >= 2 * 365 and (key, acc) not in seen_keys:
            c = _irregular(key, acc, ccy, disp.get(key, key), mi, rows, max(1, min(p["history_months"] // 12, span // 365)))
            if c is not None:
                irr.append(c)
    cands.sort(key=lambda c: (c["tier"] != "active", c["key"], c["account"], c["currency"], c["cadence"]))
    irr.sort(key=lambda c: (c["key"], c["account"], c["currency"]))
    prof: List[Dict[str, Any]] = []
    for s in strict_streams:
        if s.direction == "out":
            prof.append(regularity(s.sid, s.cadence, [(date.fromisoformat(d), round(a * 100)) for d, a in s.price_history], today))
    done = {r["sid"] for r in prof}
    for c in cands:
        if c["state"] == "candidate" and c["sid"] not in done:
            prof.append(regularity(c["sid"], c["cadence"], [(date.fromisoformat(d), a) for d, a in c["price_history"]], today))
    prof.sort(key=lambda r: r["sid"])
    return {"streams": cands, "irregular": irr, "regularity": prof}
