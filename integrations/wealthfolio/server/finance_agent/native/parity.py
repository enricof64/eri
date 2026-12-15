# SPDX-License-Identifier: MPL-2.0
"""Parity of the native store against the host workflow's table (SPEC §934): a READ-ONLY, repeatable comparison.

Pure functions: no database, no clock, no I/O. The report holds counts, dates and amounts only. It never carries a
description, a counterparty, a provider's raw id or a payload; a difference gets a short opaque id (a hash) the owner can
look up locally, and can sign off with `--signoff`.

Matching of one movement seen by both sides, per account (the descriptions differ between the two systems by design, so
the text is never compared). Tiers, in this order, one-to-one:
  A. same bank entry reference (when BOTH sides carry one) and same amount: matched, even across days (flagged date_shift
     when the days differ);
  B. same day and same amount to the cent, as a multiset: n identical coffees on one day match n, never more;
  C. same amount within `tolerance_days` and a single candidate in both directions: matched but REPORTED as a
     `date_shift` difference (booking date versus value date) that needs a sign-off. Several candidates: not matched.
What stays unmatched is `missing` (legacy has it, native does not) or `extra` (native has it, legacy does not).
False-match risk: tiers B and C ignore the text, so two DIFFERENT payments of the same amount on the same day (or within
the tolerance) are interchangeable; counts and sums stay right, the pairing may be wrong, which is harmless for parity and
is why C is reported rather than silently accepted. Amount is never fuzzy.
"""
from __future__ import annotations

import hashlib
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from .boundary import Boundary

TOLERANCE_DAYS = 3


@dataclass(frozen=True)
class SideRow:
    day: date
    cents: int
    ident: str = ""             # the source's own id (hashed in the report, never printed)
    entry_ref: str = ""
    origin: str = ""            # native side only: 'legacy' (an import) or 'feed' (bank feed / statement)


def cents_of(amount: Any) -> int:
    from .rawdb import to_cents
    return to_cents(amount)


def native_side(rows: Iterable[Mapping[str, Any]]) -> List[SideRow]:
    """Rows of `NativeStore.transactions` (provider = the store's `source`)."""
    out = []
    for r in rows:
        src = str(r.get("provider") or "")
        out.append(SideRow(day=r["date"], cents=cents_of(r["amount"]), ident=str(r.get("transaction_id") or ""),
                           entry_ref=str(r.get("entry_ref") or ""), origin="legacy" if src.startswith("legacy:") else "feed"))
    return out


def _h(*parts: Any) -> str:
    return hashlib.sha256("|".join(str(p) for p in parts).encode("utf-8")).hexdigest()[:10]


def _money(cents: int) -> str:
    sign = "-" if cents < 0 else ""
    return f"{sign}{abs(cents) // 100}.{abs(cents) % 100:02d}"


@dataclass
class Difference:
    id: str
    account: str
    kind: str                   # missing | extra | date_shift | boundary_violation
    day: str
    amount: str
    peer_day: str = ""
    signed_off: bool = False
    note: str = ""

    def as_dict(self) -> Dict[str, Any]:
        return self.__dict__.copy()


@dataclass
class AccountParity:
    account: str
    legacy_rows: int = 0
    native_rows: int = 0
    legacy_sum: int = 0
    native_sum: int = 0
    legacy_range: Tuple[str, str] = ("", "")
    native_range: Tuple[str, str] = ("", "")
    matched: int = 0
    days: List[Dict[str, Any]] = field(default_factory=list)
    months: List[Dict[str, Any]] = field(default_factory=list)
    differences: List[Difference] = field(default_factory=list)


@dataclass
class Report:
    boundary: str
    window: Tuple[str, str]
    accounts: List[AccountParity]
    unmapped_legacy: List[str]
    stale_signoffs: int = 0

    @property
    def open_differences(self) -> int:
        return sum(1 for a in self.accounts for d in a.differences if not d.signed_off)

    @property
    def passed(self) -> bool:
        return self.open_differences == 0

    def as_dict(self, full: bool = True) -> Dict[str, Any]:
        def acct(a: AccountParity) -> Dict[str, Any]:
            d = {"account": a.account, "legacy": {"rows": a.legacy_rows, "sum": _money(a.legacy_sum), "range": list(a.legacy_range)},
                 "native": {"rows": a.native_rows, "sum": _money(a.native_sum), "range": list(a.native_range)},
                 "sums_equal": a.legacy_sum == a.native_sum, "matched": a.matched,
                 "months": a.months, "differences": [x.as_dict() for x in a.differences]}
            d["days"] = a.days if full else [x for x in a.days if x["differs"]]
            return d
        return {"verdict": "pass" if self.passed else "fail", "boundary": self.boundary, "window": list(self.window),
                "open_differences": self.open_differences, "unmapped_legacy_accounts": self.unmapped_legacy,
                "stale_signoffs": self.stale_signoffs, "accounts": [acct(a) for a in self.accounts]}


def _match(legacy: List[SideRow], native: List[SideRow], tol: int):
    """Returns (pairs[(L, N, shifted)], missing[L], extra[N])."""
    pairs: List[Tuple[SideRow, SideRow, bool]] = []
    L, N = list(legacy), list(native)
    # A: entry reference
    by_ref: Dict[Tuple[str, int], List[SideRow]] = defaultdict(list)
    for n in N:
        if n.entry_ref:
            by_ref[(n.entry_ref, n.cents)].append(n)
    restL = []
    used = set()
    for l in L:
        cand = by_ref.get((l.entry_ref, l.cents)) if l.entry_ref else None
        if cand:
            n = cand.pop(0)
            used.add(id(n))
            pairs.append((l, n, l.day != n.day))
        else:
            restL.append(l)
    N = [n for n in N if id(n) not in used]
    # B: same day, same amount, one-to-one
    pool: Dict[Tuple[date, int], List[SideRow]] = defaultdict(list)
    for n in N:
        pool[(n.day, n.cents)].append(n)
    restL2 = []
    for l in restL:
        cand = pool.get((l.day, l.cents))
        if cand:
            n = cand.pop(0)
            pairs.append((l, n, False))
        else:
            restL2.append(l)
    restN = [n for v in pool.values() for n in v]
    # C: same amount within tolerance, a single candidate each way
    def near(a: SideRow, b: SideRow) -> bool:
        return a.cents == b.cents and abs((a.day - b.day).days) <= tol
    cand_l = {id(l): [n for n in restN if near(l, n)] for l in restL2}
    cand_n = {id(n): [l for l in restL2 if near(l, n)] for n in restN}
    matchedL, matchedN = set(), set()
    for l in restL2:
        c = cand_l[id(l)]
        if len(c) == 1 and len(cand_n[id(c[0])]) == 1:
            pairs.append((l, c[0], True))
            matchedL.add(id(l))
            matchedN.add(id(c[0]))
    missing = [l for l in restL2 if id(l) not in matchedL]
    extra = [n for n in restN if id(n) not in matchedN]
    return pairs, missing, extra


def compare_account(account: str, legacy: Sequence[SideRow], native: Sequence[SideRow], boundary: Boundary,
                    tolerance_days: int = TOLERANCE_DAYS, signoff: Optional[Mapping[str, str]] = None) -> AccountParity:
    signoff = signoff or {}
    p = AccountParity(account=account)
    p.legacy_rows, p.native_rows = len(legacy), len(native)
    p.legacy_sum, p.native_sum = sum(r.cents for r in legacy), sum(r.cents for r in native)
    if legacy:
        p.legacy_range = (min(r.day for r in legacy).isoformat(), max(r.day for r in legacy).isoformat())
    if native:
        p.native_range = (min(r.day for r in native).isoformat(), max(r.day for r in native).isoformat())
    day_l: Dict[date, List[int]] = defaultdict(lambda: [0, 0])
    day_n: Dict[date, List[int]] = defaultdict(lambda: [0, 0])
    for r in legacy:
        day_l[r.day][0] += 1
        day_l[r.day][1] += r.cents
    for r in native:
        day_n[r.day][0] += 1
        day_n[r.day][1] += r.cents
    for d in sorted(set(day_l) | set(day_n)):
        a, b = day_l.get(d, [0, 0]), day_n.get(d, [0, 0])
        p.days.append({"day": d.isoformat(), "legacy_rows": a[0], "legacy_sum": _money(a[1]), "native_rows": b[0],
                       "native_sum": _money(b[1]), "differs": a != b})
    pairs, missing, extra = _match(list(legacy), list(native), tolerance_days)
    p.matched = len(pairs)
    seen: Dict[str, int] = defaultdict(int)

    def add(kind: str, row: SideRow, peer: Optional[SideRow] = None, note: str = "") -> None:
        base = _h(account, kind, row.day, row.cents, row.ident)
        seen[base] += 1                                                     # identical rows keep distinct ids
        did = base if seen[base] == 1 else f"{base}.{seen[base]}"
        p.differences.append(Difference(did, account, kind, row.day.isoformat(), _money(row.cents),
                                        peer.day.isoformat() if peer else "", did in signoff, note or signoff.get(did, "")))
    for l, n, shifted in pairs:
        if shifted:
            add("date_shift", l, n)
    for l in missing:
        add("missing", l)
    for n in extra:
        add("extra", n)
    for n in native:                    # a feed row before the boundary, or an imported row from it on, would be on both sides
        if (n.origin == "feed" and boundary.is_history(n.day)) or (n.origin == "legacy" and boundary.is_native(n.day)):
            add("boundary_violation", n)
    m_l: Dict[str, int] = defaultdict(int)
    m_n: Dict[str, int] = defaultdict(int)
    for r in legacy:
        m_l[r.day.strftime("%Y-%m")] += r.cents
    for r in native:
        m_n[r.day.strftime("%Y-%m")] += r.cents
    for m in sorted(set(m_l) | set(m_n)):
        p.months.append({"month": m, "legacy_sum": _money(m_l.get(m, 0)), "native_sum": _money(m_n.get(m, 0)),
                         "equal": m_l.get(m, 0) == m_n.get(m, 0)})
    p.differences.sort(key=lambda d: (d.day, d.kind, d.id))
    return p


def build_report(boundary: Boundary, window: Tuple[date, date], legacy_by_account: Mapping[str, Sequence[SideRow]],
                 native_by_account: Mapping[str, Sequence[SideRow]], unmapped: Sequence[str] = (),
                 tolerance_days: int = TOLERANCE_DAYS, signoff: Optional[Mapping[str, str]] = None) -> Report:
    accounts = [compare_account(a, legacy_by_account.get(a, ()), native_by_account.get(a, ()), boundary, tolerance_days, signoff)
                for a in sorted(set(legacy_by_account) | set(native_by_account))]
    ids = {d.id for a in accounts for d in a.differences}
    stale = len([k for k in (signoff or {}) if k not in ids])
    return Report(boundary.day.isoformat(), (window[0].isoformat(), window[1].isoformat()), accounts, sorted(unmapped), stale)


def render_text(rep: Report) -> str:
    """A short human summary: counts, sums, dates and the differences. No text of any movement."""
    d = rep.as_dict(full=False)
    out = [f"parity {d['verdict'].upper()}  boundary {rep.boundary}  window {rep.window[0]}..{rep.window[1]}  "
           f"open differences {rep.open_differences}"]
    for a in d["accounts"]:
        out.append(f"- {a['account']}: legacy {a['legacy']['rows']} rows / {a['legacy']['sum']}, native {a['native']['rows']} rows / "
                   f"{a['native']['sum']}, matched {a['matched']}, sums {'equal' if a['sums_equal'] else 'DIFFER'}")
        for x in a["differences"]:
            out.append(f"    {x['id']} {x['kind']} {x['day']} {x['amount']}{' <-> ' + x['peer_day'] if x['peer_day'] else ''}"
                       f"{' [signed off]' if x['signed_off'] else ''}")
    if rep.unmapped_legacy:
        out.append(f"unmapped legacy accounts (not compared): {', '.join(rep.unmapped_legacy)}")
    return "\n".join(out)
