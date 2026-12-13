# SPDX-License-Identifier: AGPL-3.0-only
"""Shared expenses, split rules and settle-up for a household (SPEC §920).

Privacy (owner decision D4 of 2026-12-12, kept in D5 of 2026-12-13): nothing here reads a person's accounts, movements, categories or
merchants. The household sees ONLY what a payer explicitly shared: for each shared expense the day, the amount, the **bucket** (a
word from the household's own list, not the payer's personal category) and an optional short note the payer typed. The income that the
proportional rule needs is declared by each person; it is never shown, only the resulting weights are.

Pure functions over one JSON document per household (`State`): no store, no network. Money is kept in cents.
"""
from __future__ import annotations

import hashlib
import re
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

KINDS = ("equal", "income-proportional", "by-category")
CADENCES = ("weekly", "monthly", "quarterly")
DEFAULT_BUCKETS = ("groceries", "home", "utilities", "transport", "leisure", "other")
MAX_BUCKETS = 20
MAX_CENTS = 10_000_000_00
BUCKET_RX = re.compile(r"^[a-z0-9][a-z0-9 _-]{0,29}$")
REF_RX = re.compile(r"^[A-Za-z0-9_.:\-]{1,100}$")
UNDO_DAYS = 14


class SplitError(ValueError):
    """A refusal with a message safe to show."""


def new_state() -> Dict[str, Any]:
    return {"settings": None, "incomes": {}, "expenses": [], "settlements": [], "next_id": 1}


def default_settings() -> Dict[str, Any]:
    return {"kind": "equal", "cadence": "monthly", "buckets": list(DEFAULT_BUCKETS), "shares": {}, "agreed_by": [],
            "updated_by": "", "rev": 0, "default": True}


def settings_of(st: Dict[str, Any]) -> Dict[str, Any]:
    return st.get("settings") or default_settings()


def _clean(s: Any, n: int) -> str:
    return re.sub(r"[\x00-\x1f\x7f]", " ", str(s or "")).strip()[:n]


def _stamp(today: date) -> str:
    """The service's own «today» (FINANCE_TODAY in tests), noon UTC: ordering inside a day is the id's."""
    return datetime.combine(today, time(12), tzinfo=timezone.utc).isoformat()


def cents(x: Any) -> int:
    try:
        v = round(float(x) * 100)
    except (TypeError, ValueError, OverflowError):
        raise SplitError("the amount is not a number")
    return int(v)


# ── settings: proposed by one adult, in force for the others only once they agree ─────────────────────────────

def propose(st: Dict[str, Any], who: str, members: Sequence[str], body: Dict[str, Any]) -> None:
    kind, cadence = body.get("kind"), body.get("cadence")
    if kind not in KINDS:
        raise SplitError("kind: " + " | ".join(KINDS))
    if cadence not in CADENCES:
        raise SplitError("cadence: " + " | ".join(CADENCES))
    buckets = [_clean(b, 30).lower() for b in (body.get("buckets") or DEFAULT_BUCKETS)]
    if not buckets or len(buckets) > MAX_BUCKETS or len(set(buckets)) != len(buckets) or any(not BUCKET_RX.match(b) for b in buckets):
        raise SplitError(f"buckets: 1 to {MAX_BUCKETS} different short words")
    shares: Dict[str, Dict[str, float]] = {}
    raw = body.get("shares") or {}
    if kind != "by-category" and raw:
        raise SplitError("shares apply only to the by-category rule")
    for b, per in raw.items():
        if b not in buckets or not isinstance(per, dict) or set(per) != set(members):
            raise SplitError("shares: every listed bucket needs a percentage for each adult of the household")
        vals = {p: float(v) for p, v in per.items()}
        if any(v < 0 or v > 100 for v in vals.values()) or abs(sum(vals.values()) - 100.0) > 0.01:
            raise SplitError("shares: the percentages of a bucket add up to 100")
        shares[b] = {p: round(v, 2) for p, v in sorted(vals.items())}
    cur = st.get("settings") or default_settings()
    for e in st["expenses"]:                                            # a bucket in use cannot disappear
        if not e.get("settlement") and e["bucket"] not in buckets:
            raise SplitError(f"the bucket «{e['bucket']}» still has open expenses")
    st["settings"] = {"kind": kind, "cadence": cadence, "buckets": buckets, "shares": shares, "agreed_by": [who],
                      "updated_by": who, "rev": int(cur.get("rev", 0)) + 1, "default": False}


def agree(st: Dict[str, Any], who: str, rev: int) -> None:
    s = st.get("settings")
    if s is None or int(rev) != int(s["rev"]):
        raise SplitError("the rule changed: read it again")
    if who not in s["agreed_by"]:
        s["agreed_by"] = sorted(set(s["agreed_by"]) | {who})


def agreed(st: Dict[str, Any], members: Sequence[str]) -> Tuple[bool, List[str]]:
    """A default (never edited) rule needs no agreement; an edited one is in force when every adult agreed to THIS revision."""
    s = st.get("settings")
    if s is None:
        return True, []
    waiting = [m for m in members if m not in s["agreed_by"]]
    return not waiting, waiting


def set_income(st: Dict[str, Any], who: str, monthly: Optional[float]) -> None:
    if monthly is None:
        st["incomes"].pop(who, None)
        return
    c = cents(monthly)
    if c <= 0 or c > MAX_CENTS:
        raise SplitError("the income must be a positive monthly amount")
    st["incomes"][who] = c / 100.0


# ── shared expenses ───────────────────────────────────────────────────────────

def add_expense(st: Dict[str, Any], who: str, day: date, amount: float, bucket: str, note: str, ref: str, today: date) -> Dict[str, Any]:
    c = cents(amount)
    if c <= 0 or c > MAX_CENTS:
        raise SplitError("the amount must be positive")
    if day > today + timedelta(days=1) or day < today - timedelta(days=366):
        raise SplitError("the day is too far from today")
    b = _clean(bucket, 30).lower()
    if b not in settings_of(st)["buckets"]:
        raise SplitError("bucket: " + " | ".join(settings_of(st)["buckets"]))
    if ref and not REF_RX.match(ref):
        raise SplitError("ref: invalid")
    if ref:
        for e in st["expenses"]:
            if e["paid_by"] == who and e.get("ref") == ref:
                return e                                              # sharing the same movement twice is one expense
    e = {"id": st["next_id"], "paid_by": who, "day": day.isoformat(), "cents": c, "bucket": b, "note": _clean(note, 80),
         "ref": ref, "created": _stamp(today), "settlement": None}
    st["next_id"] += 1
    st["expenses"].append(e)
    return e


def remove_expense(st: Dict[str, Any], who: str, eid: int) -> None:
    for i, e in enumerate(st["expenses"]):
        if e["id"] == eid and e["paid_by"] == who:                    # somebody else's expense is just as unknown
            if e.get("settlement"):
                raise SplitError("this expense is already settled")
            del st["expenses"][i]
            return
    raise SplitError("unknown expense")


# ── the arithmetic ──────────────────────────────────────────────────────────

def weights(st: Dict[str, Any], members: Sequence[str], bucket: str) -> Tuple[Optional[Dict[str, float]], List[str]]:
    """Fraction of a `bucket` cost each adult bears (they add up to 1), or `(None, [adults whose income is missing])`."""
    s = settings_of(st)
    n = len(members)
    equal = {m: 1.0 / n for m in members}
    if s["kind"] == "equal":
        return equal, []
    if s["kind"] == "by-category":
        per = s["shares"].get(bucket)
        return ({m: per[m] / 100.0 for m in members} if per else equal), []
    inc = {m: float(st["incomes"].get(m) or 0) for m in members}
    missing = [m for m in members if inc[m] <= 0]
    if missing:
        return None, missing
    tot = sum(inc.values())
    return {m: inc[m] / tot for m in members}, []


def split_cents(total: int, w: Dict[str, float]) -> Dict[str, int]:
    """Largest-remainder rounding: the parts are whole cents and add up to `total`, always the same way."""
    raw = {m: total * f for m, f in w.items()}
    out = {m: int(v) for m, v in raw.items()}
    left = total - sum(out.values())
    for m in sorted(raw, key=lambda m: (-(raw[m] - out[m]), m))[:left]:
        out[m] += 1
    return out


def transfers(net: Dict[str, int]) -> List[Tuple[str, str, int]]:
    """Who pays whom to bring everybody to zero: debtors to creditors, largest first (two adults: one transfer)."""
    debt = sorted(((-v, m) for m, v in net.items() if v < 0), reverse=True)
    cred = sorted(((v, m) for m, v in net.items() if v > 0), reverse=True)
    out: List[Tuple[str, str, int]] = []
    i = j = 0
    d = [list(x) for x in debt]
    c = [list(x) for x in cred]
    while i < len(d) and j < len(c):
        pay = min(d[i][0], c[j][0])
        if pay > 0:
            out.append((d[i][1], c[j][1], pay))
        d[i][0] -= pay
        c[j][0] -= pay
        if d[i][0] == 0:
            i += 1
        if c[j][0] == 0:
            j += 1
    return out


def period_of(cadence: str, day: date) -> Tuple[date, date]:
    if cadence == "weekly":
        s = day - timedelta(days=day.weekday())
        return s, s + timedelta(days=6)
    if cadence == "quarterly":
        m = 3 * ((day.month - 1) // 3) + 1
        s = date(day.year, m, 1)
        e = date(day.year + (m == 10), (m + 3 - 1) % 12 + 1, 1) - timedelta(days=1)
        return s, e
    s = day.replace(day=1)
    e = (s + timedelta(days=32)).replace(day=1) - timedelta(days=1)
    return s, e


def open_expenses(st: Dict[str, Any]) -> List[Dict[str, Any]]:
    return sorted((e for e in st["expenses"] if not e.get("settlement")), key=lambda e: (e["day"], e["id"]))


def balance_id(st: Dict[str, Any]) -> str:
    """Names what is being settled: the open expenses and the rule they were computed with. A settle-up that carries another id is refused."""
    s = settings_of(st)
    raw = f"{s['rev']}|{s['kind']}|{sorted(s['shares'].items())}|{sorted(st['incomes'].items())}|" + ",".join(
        f"{e['id']}:{e['cents']}" for e in open_expenses(st))
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


def compute(st: Dict[str, Any], members: Sequence[str], today: date) -> Dict[str, Any]:
    """The balance of the open expenses. `computed=False` (with the reason) when the rule cannot be applied yet."""
    s = settings_of(st)
    op = open_expenses(st)
    ps, pe = period_of(s["cadence"], today)
    ok_rule, waiting = agreed(st, members)
    out: Dict[str, Any] = {"computed": True, "reason": "", "members": [], "transfers": [], "rule_agreed": ok_rule,
                           "waiting_for": waiting, "period_start": ps, "period_end": pe,
                           "due": any(date.fromisoformat(e["day"]) < ps for e in op), "open": len(op), "id": balance_id(st)}
    paid = {m: 0 for m in members}
    owed = {m: 0 for m in members}
    for e in op:
        if e["paid_by"] in paid:
            paid[e["paid_by"]] += e["cents"]
        w, missing = weights(st, members, e["bucket"])
        if w is None:
            out.update(computed=False, reason="income_missing", waiting_for=missing)
            owed = {}
            break
        for m, c in split_cents(e["cents"], w).items():
            owed[m] += c
    if not out["computed"]:
        out["members"] = [{"person": m, "paid": paid[m] / 100.0, "owed": None, "net": None} for m in members]
        return out
    net = {m: paid[m] - owed[m] for m in members}
    out["members"] = [{"person": m, "paid": paid[m] / 100.0, "owed": owed[m] / 100.0, "net": net[m] / 100.0} for m in members]
    out["transfers"] = [{"from": a, "to": b, "amount": c / 100.0} for a, b, c in transfers(net)]
    return out


def settle(st: Dict[str, Any], who: str, members: Sequence[str], bid: str, today: date) -> Dict[str, Any]:
    if who not in members:
        raise SplitError("not a member")
    if not open_expenses(st):
        raise SplitError("nothing to settle")
    if bid != balance_id(st):
        raise SplitError("the balance changed: read it again")
    ok_rule, waiting = agreed(st, members)
    if not ok_rule:
        raise SplitError("the rule is not agreed yet: waiting for " + ", ".join(waiting))
    bal = compute(st, members, today)
    if not bal["computed"]:
        raise SplitError("the rule cannot be applied yet: " + bal["reason"])
    ids = [e["id"] for e in open_expenses(st)]
    sid = st["next_id"]
    st["next_id"] += 1
    ts = bal["transfers"]
    row = {"id": sid, "created_by": who, "created": _stamp(today),
           "period": f"{bal['period_start'].isoformat()}/{bal['period_end'].isoformat()}",
           "transfers": ts, "expense_ids": ids, "count": len(ids)}
    st["settlements"].append(row)
    for e in st["expenses"]:
        if e["id"] in ids:
            e["settlement"] = sid
    return row


def reopen(st: Dict[str, Any], who: str, members: Sequence[str], sid: int, today: date) -> None:
    if who not in members:
        raise SplitError("not a member")
    for i, r in enumerate(st["settlements"]):
        if r["id"] == sid:
            if (today - datetime.fromisoformat(r["created"]).date()).days > UNDO_DAYS:
                raise SplitError(f"a settlement can be reopened for {UNDO_DAYS} days")
            if i != len(st["settlements"]) - 1:
                raise SplitError("only the last settlement can be reopened")
            for e in st["expenses"]:
                if e.get("settlement") == sid:
                    e["settlement"] = None
            del st["settlements"][i]
            return
    raise SplitError("unknown settlement")
