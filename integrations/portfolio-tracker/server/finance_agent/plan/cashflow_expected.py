# SPDX-License-Identifier: MPL-2.0
"""Expected occurrences against the booked payments (docs/dev/eri-finance-cashflow.md 8.2-8.3, slice CF3): the Python reference of the `expected_match`
op of `eri-finance-match` (`expected.rs`), held to it by `shared/finance-match-golden` (kind `expected_match`). Pure: no I/O, no clock (`today` is an
input), integer cents and basis points only, so the two languages cannot disagree by a rounding.

An occurrence is `{id, item, direction, from, to, due, low_cents, expected_cents, high_cents, key, account, cadence_days, decided, decided_on,
confirmed_tx, rejected[]}`; a booked movement is a `PlanTx`. Score (basis points) = (40 key + 30 amount + 20 date + 10 account) / 100 with each factor in
0..10000. At 8500 or more the movement is the payment: `paid` (inside the range), `changed` (outside it), `early` (before the window), `duplicate` (a
second movement also fits); with `auto` off it is only a `suggested` payment, the person confirms. From 6000 to 8499 it is `review`. An occurrence
nothing matched is `expected`, `late` (past the window and its grace) or `missing` (past due + 1.6 cadences, annual: due + 45 days). The assignment is the
exact one-to-one maximum of the score (the Hungarian algorithm of the crate, ported verbatim so even a tie resolves the same way)."""
from __future__ import annotations

from datetime import date, timedelta
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from .merchants import normalise
from .types import PlanTx

SCORE_AUTO = 8500
SCORE_REVIEW = 6000
EARLY_DAYS = 3
MANUAL_EXTRA_DAYS = 7
ANNUAL_MISSING_DAYS = 45
MAX_OCCURRENCES = 5000
RANK_SCALE = 1_000_000
SKIP_TIPO = ("trasferimento", "investimento")
DIRECTIONS = ("out", "in")
DECIDED = ("", "skipped", "manual_paid")


def _grace(o: Mapping[str, Any], p: Mapping[str, Any]) -> int:
    g = p.get("grace_days")
    return g if g is not None else max(3, o["cadence_days"] // 10)


def _missing_after(cadence_days: int) -> int:
    return ANNUAL_MISSING_DAYS if cadence_days >= 300 else cadence_days * 16 // 10


def clean(request: Mapping[str, Any]) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """The validated occurrences (dates parsed) and parameters; a bad value raises ValueError (`bad_request` in the crate)."""
    p = dict(request.get("params") or {})
    g = p.get("grace_days")
    if g is not None and (isinstance(g, bool) or not isinstance(g, int) or not 0 <= g <= 60):
        raise ValueError("grace_days is a whole number from 0 to 60")
    auto = p.get("auto", False)
    if not isinstance(auto, bool):
        raise ValueError("auto is true or false")
    linked = sorted(set(p.get("linked") or ()))
    raw = list(request.get("occurrences") or ())
    if len(raw) > MAX_OCCURRENCES:
        raise ValueError(f"at most {MAX_OCCURRENCES} occurrences")
    seen = set()
    out: List[Dict[str, Any]] = []
    for r in raw:
        o = dict(r)
        if not o.get("id") or o["id"] in seen:
            raise ValueError("every occurrence has its own id")
        seen.add(o["id"])
        o["direction"] = o.get("direction") or "out"
        o["key"] = o.get("key") or ""
        o["account"] = o.get("account") or ""
        o["decided"] = o.get("decided") or ""
        o["confirmed_tx"] = o.get("confirmed_tx") or ""
        o["rejected"] = sorted(set(o.get("rejected") or ()))
        o["cadence_days"] = o.get("cadence_days", 30)
        if o["direction"] not in DIRECTIONS or o["decided"] not in DECIDED:
            raise ValueError("bad direction or decision")
        if isinstance(o["cadence_days"], bool) or not isinstance(o["cadence_days"], int) or not 1 <= o["cadence_days"] <= 400:
            raise ValueError("cadence_days is 1 to 400")
        for k in ("from", "to", "due"):
            o[k] = date.fromisoformat(o[k])
        o["decided_on"] = date.fromisoformat(o["decided_on"]) if o.get("decided_on") else None
        if o["from"] > o["to"]:
            raise ValueError("a window ends before it starts")
        for k in ("low_cents", "expected_cents", "high_cents"):
            if isinstance(o.get(k), bool) or not isinstance(o.get(k), int):
                raise ValueError(f"{k} is a whole number of cents")
        if not 0 < o["low_cents"] <= o["expected_cents"] <= o["high_cents"]:
            raise ValueError("amounts need 0 < low <= expected <= high")
        out.append(o)
    return sorted(out, key=lambda o: o["id"]), {"grace_days": g, "auto": auto, "linked": linked}


# ── the one-to-one maximum (a verbatim port of `hungarian::max_assignment`) ───────────────────────────────

def max_assignment(value: Sequence[Sequence[int]]) -> List[Optional[int]]:
    rows = len(value)
    cols = len(value[0]) if rows else 0
    n = max(rows, cols)
    if n == 0:
        return []
    inf = (2 ** 63 - 1) // 4

    def cost(r: int, c: int) -> int:
        return -value[r][c] if r < rows and c < cols else 0

    u, v, p, way = [0] * (n + 1), [0] * (n + 1), [0] * (n + 1), [0] * (n + 1)
    for i in range(1, n + 1):
        p[0] = i
        j0 = 0
        minv = [inf] * (n + 1)
        used = [False] * (n + 1)
        while True:
            used[j0] = True
            i0 = p[j0]
            delta, j1 = inf, 0
            for j in range(1, n + 1):
                if not used[j]:
                    cur = cost(i0 - 1, j - 1) - u[i0] - v[j]
                    if cur < minv[j]:
                        minv[j] = cur
                        way[j] = j0
                    if minv[j] < delta:
                        delta = minv[j]
                        j1 = j
            for j in range(n + 1):
                if used[j]:
                    u[p[j]] += delta
                    v[j] -= delta
                else:
                    minv[j] -= delta
            j0 = j1
            if p[j0] == 0:
                break
        while True:
            j1 = way[j0]
            p[j0] = p[j1]
            j0 = j1
            if j0 == 0:
                break
    res: List[Optional[int]] = [None] * rows
    for j in range(1, n + 1):
        r = p[j] - 1
        if r < rows and j - 1 < cols and value[r][j - 1] > 0:
            res[r] = j - 1
    return res


# ── scoring ─────────────────────────────────────────────────────────────────────────────────────────────

def amount_factor(amt: int, low: int, exp: int, high: int) -> int:
    if low <= amt <= high:
        return 10000 if amt == exp else 8500
    bound, dist = (low, low - amt) if amt < low else (high, amt - high)
    return max(0, 8500 - dist * 17000 // bound)


def date_factor(d: date, frm: date, to: date, grace: int) -> int:
    if d < frm:
        o, m = (frm - d).days, EARLY_DAYS
    elif d > to:
        o, m = (d - to).days, grace
    else:
        return 10000
    return 10000 - o * 10000 // (m + 1)


def score(o: Mapping[str, Any], t: PlanTx, tkey: str, grace: int) -> int:
    """The score in basis points, or -1 when the movement cannot be this occurrence (key or account, sign, date margin)."""
    if o["key"]:
        if tkey != o["key"]:
            return -1
    elif not o["account"] or t.account != o["account"]:
        return -1
    if (t.cents < 0) != (o["direction"] == "out") or t.cents == 0:
        return -1
    if t.day < o["from"] - timedelta(days=EARLY_DAYS) or t.day > o["to"] + timedelta(days=grace):
        return -1
    a = amount_factor(abs(t.cents), o["low_cents"], o["expected_cents"], o["high_cents"])
    d = date_factor(t.day, o["from"], o["to"], grace)
    ac = 10000 if t.account == o["account"] else 0
    return (40 * 10000 + 30 * a + 20 * d + 10 * ac) // 100


def _find(parent: Dict[str, str], x: str) -> str:
    parent.setdefault(x, x)
    while parent[x] != x:
        parent[x] = parent[parent[x]]
        x = parent[x]
    return x


def expected_match(request: Mapping[str, Any]) -> Dict[str, Any]:
    """`{matches[], unmatched_occurrences[], unmatched_txs[], grace_days}`; `request` is the op's body (`today`, `occurrences`, `txs` as `PlanTx`, `params`)."""
    occs, p = clean(request)
    today: date = request["today"]
    linked = set(p["linked"])
    txs = sorted((t for t in request.get("txs") or () if not t.pending and t.day <= today and t.tipo not in SKIP_TIPO and not t.manual_spend
                  and t.id not in linked and t.cents != 0), key=lambda t: t.id)
    byid = {t.id: t for t in txs}
    keys = {t.id: normalise(t.desc or t.merchant).key for t in txs}
    live = [o for o in occs if o["decided"] != "skipped"]
    edges: Dict[Tuple[str, str], int] = {}
    for o in live:
        g = _grace(o, p)
        rej = set(o["rejected"])
        for t in txs:
            if t.id in rej:
                continue
            s = score(o, t, keys[t.id], g)
            if s >= SCORE_REVIEW:
                edges[(o["id"], t.id)] = s
    forced: Dict[str, str] = {}
    for o in live:
        c = o["confirmed_tx"]
        if c and c in byid and c not in forced.values() and score(o, byid[c], keys[c], _grace(o, p)) >= 0:
            forced[o["id"]] = c
    taken = set(forced.values())
    for (oid, tid) in list(edges):
        if oid in forced or tid in taken:
            del edges[(oid, tid)]
    parent: Dict[str, str] = {}
    for oid, tid in edges:
        parent[_find(parent, "o:" + oid)] = _find(parent, "t:" + tid)
    comps: Dict[str, List[Tuple[str, str]]] = {}
    for e in sorted(edges):
        comps.setdefault(_find(parent, "o:" + e[0]), []).append(e)
    assigned: Dict[str, Tuple[str, int, bool]] = {}
    for oid, tid in forced.items():
        o = next(x for x in occs if x["id"] == oid)
        assigned[oid] = (tid, max(0, score(o, byid[tid], keys[tid], _grace(o, p))), True)
    for es in comps.values():
        rows = sorted({e[0] for e in es})
        cols = sorted({e[1] for e in es})
        m = [[0] * len(cols) for _ in rows]
        for oid, tid in es:
            r, c = rows.index(oid), cols.index(tid)
            m[r][c] = edges[(oid, tid)] * RANK_SCALE - (r * len(cols) + c)
        for r, c in enumerate(max_assignment(m)):
            if c is not None:
                assigned[rows[r]] = (cols[c], edges[(rows[r], cols[c])], False)
    used = {v[0] for v in assigned.values()}
    matches: List[Dict[str, Any]] = []
    for o in occs:
        if o["id"] not in assigned:
            continue
        tid, sc, forced_one = assigned[o["id"]]
        t = byid[tid]
        amt = abs(t.cents)
        if sc >= SCORE_AUTO or forced_one:
            base = "changed" if not o["low_cents"] <= amt <= o["high_cents"] else ("early" if t.day < o["from"] else "paid")
            extra = sorted(x for (oid, x), s in edges.items() if oid == o["id"] and x not in used and s >= SCORE_AUTO)
            if extra:
                base = "duplicate"
            auto = p["auto"] or forced_one
            m = {"occ": o["id"], "item": o.get("item", ""), "tx": tid, "score_bp": sc, "state": base if auto else "suggested", "auto": auto,
                 "delta_cents": amt - o["expected_cents"], "days_late": max(0, (t.day - o["to"]).days), "extra_txs": extra}
            if not auto:
                m["would_be"] = base
        else:
            m = {"occ": o["id"], "item": o.get("item", ""), "tx": tid, "score_bp": sc, "state": "review", "auto": False,
                 "delta_cents": amt - o["expected_cents"], "days_late": max(0, (t.day - o["to"]).days), "extra_txs": []}
        matches.append(m)
    gone = {x for m in matches for x in m["extra_txs"]}
    left = sorted({tid for (oid, tid) in edges if tid not in used and tid not in gone})
    un: List[Dict[str, Any]] = []
    for o in occs:
        if o["id"] in assigned:
            continue
        g = _grace(o, p)
        if o["decided"] == "skipped":
            st = "skipped"
        elif o["decided"] == "manual_paid" and o["decided_on"] is not None and today <= o["decided_on"] + timedelta(days=g + MANUAL_EXTRA_DAYS):
            st = "manual_paid"
        elif today > o["due"] + timedelta(days=_missing_after(o["cadence_days"])):
            st = "missing"
        elif today > o["to"] + timedelta(days=g):
            st = "late"
        else:
            st = "expected"
        un.append({"occ": o["id"], "item": o.get("item", ""), "state": st})
    return {"matches": matches, "unmatched_occurrences": un, "unmatched_txs": left, "grace_days": p["grace_days"]}
