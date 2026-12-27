# SPDX-License-Identifier: MPL-2.0
"""Analytics over Wealthfolio data: pure functions, no I/O (tested offline)."""
from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from . import fmt

# Wealthfolio activity types that move money across the account boundary.
FLOW_IN = {"DEPOSIT", "TRANSFER_IN"}
FLOW_OUT = {"WITHDRAWAL", "TRANSFER_OUT"}
INCOME = {"DIVIDEND", "INTEREST"}


def f(x: Any) -> float:
    try:
        return float(x)
    except (TypeError, ValueError):
        return 0.0


def base(v: Any) -> float:
    """Wealthfolio money fields are {local, base} or plain numbers."""
    if isinstance(v, dict):
        return f(v.get("base", v.get("local")))
    return f(v)


def day(s: Any) -> Optional[date]:
    try:
        return datetime.fromisoformat(str(s)[:10]).date()
    except (TypeError, ValueError):
        return None


# ── tax wrapper (contenitore fiscale) ───────────────────────────────────────

WRAPPERS = [("PEA", ("PEA",)), ("Assurance-vie", ("ASSURANCE VIE", "ASSURANCE-VIE", " AV ")),
            ("PER", (" PER ", "PLAN EPARGNE RETRAITE")), ("Livret / libretto", ("LIVRET", "LIBRETTO", "LDDS", "LEP")),
            ("CTO / conto titoli", ("CTO", "TITOLI", "INVESTIMENTI", "COMPTE TITRES", "BROKER")),
            ("LMNP (immobiliare)", ("LMNP",)), ("Fondo pensione", ("FONDO PENSIONE", "PIP"))]


def wrapper(account: Dict[str, Any]) -> str:
    name = " " + str(account.get("name") or "").upper().replace("_", " ") + " "
    for label, keys in WRAPPERS:
        if any(k in name for k in keys):
            return label
    t = str(account.get("accountType") or "").upper()
    return "Conto corrente / liquidità" if t == "CASH" else ("Conto titoli" if t == "SECURITIES" else t.title())


# ── concentration ───────────────────────────────────────────────────────────

def concentration(weights: Sequence[float]) -> Dict[str, float]:
    w = sorted((x for x in weights if x > 0), reverse=True)
    tot = sum(w) or 1.0
    w = [x / tot for x in w]
    hhi = sum(x * x for x in w)
    return {"top1": w[0] if w else 0.0, "top5": sum(w[:5]), "hhi": hhi,
            "effettive": (1 / hhi) if hhi else 0.0, "n": len(w)}


# ── money-weighted return (XIRR) ────────────────────────────────────────────

def xirr(flows: Sequence[Tuple[date, float]]) -> Optional[float]:
    """Annualised internal rate of return. Investor's view: money put IN is
    negative, money taken out (and the final value) positive. None when it
    has no solution (all flows one sign, < 2 flows)."""
    flows = [(d, a) for d, a in flows if a]
    if len(flows) < 2 or all(a > 0 for _, a in flows) or all(a < 0 for _, a in flows):
        return None
    t0 = min(d for d, _ in flows)

    def npv(r: float) -> float:
        return sum(a / (1 + r) ** ((d - t0).days / 365.0) for d, a in flows)

    lo, hi = -0.9999, 10.0
    flo, fhi = npv(lo), npv(hi)
    if flo * fhi > 0:
        return None
    for _ in range(200):
        mid = (lo + hi) / 2
        fm = npv(mid)
        if abs(fm) < 1e-7:
            break
        if flo * fm < 0:
            hi, fhi = mid, fm
        else:
            lo, flo = mid, fm
    return (lo + hi) / 2


def flows_from_activities(acts: Iterable[Dict[str, Any]]) -> List[Tuple[date, float]]:
    out = []
    for a in acts:
        t = str(a.get("activityType") or "").upper()
        d = day(a.get("date"))
        if d is None:
            continue
        amt = abs(f(a.get("amount")) or f(a.get("quantity")) * f(a.get("unitPrice")))
        if t in FLOW_IN:
            out.append((d, -amt))
        elif t in FLOW_OUT:
            out.append((d, amt))
    return out


# ── formatting helpers used by the routes ───────────────────────────────────

def returns_line(perf: Dict[str, Any]) -> Tuple[Optional[float], Optional[float], List[str]]:
    """(TWR, IRR annualised) from /performance/summary + its warnings."""
    r = perf.get("returns") or {}
    twr = r.get("annualizedTwr") if r.get("annualizedTwr") is not None else r.get("twr")
    irr = r.get("annualizedIrr") if r.get("annualizedIrr") is not None else r.get("irr")
    dq = perf.get("dataQuality") or {}
    warn = list(dq.get("warnings") or []) + list(dq.get("notApplicableReasons") or [])
    return (f(twr) if twr is not None else None), (f(irr) if irr is not None else None), warn


def stale_note(asof: Iterable[Any], oggi: date, days: int = 7) -> str:
    ds = [d for d in (day(x) for x in asof) if d]
    if not ds:
        return ""
    oldest = min(ds)
    if (oggi - oldest).days > days:
        return (f"⚠ Prezzi non aggiornati: il più vecchio è del {oldest.isoformat()} "
                f"({(oggi - oldest).days} giorni). I valori di mercato qui sotto sono stantii: "
                "verifica i prezzi correnti (web_search) prima di decidere.")
    return ""


def alloc_rows(tax: Dict[str, Any]) -> List[Tuple[str, float, float]]:
    out = []
    for c in (tax or {}).get("categories") or []:
        out.append((str(c.get("categoryName") or c.get("categoryId")), f(c.get("value")), f(c.get("percentage")) / 100))
    return sorted(out, key=lambda r: -r[1])


def currency_split(holdings: Iterable[Dict[str, Any]], cash_split: Iterable[Dict[str, Any]] = ()) -> Dict[str, float]:
    out: Dict[str, float] = defaultdict(float)
    for h in holdings:
        if str(h.get("holdingType") or "").lower() == "cash":
            continue
        ccy = (h.get("instrument") or {}).get("currency") or h.get("localCurrency") or "?"
        out[str(ccy)] += base(h.get("marketValue"))
    for c in cash_split:
        out[str(c.get("currency") or "?")] += f(c.get("valueBase"))
    return dict(out)


def holding_rows(holdings: Iterable[Dict[str, Any]], names: Dict[str, str]) -> List[Dict[str, Any]]:
    rows = []
    for h in holdings:
        if str(h.get("holdingType") or "").lower() == "cash":
            continue
        ins = h.get("instrument") or {}
        mv, cb = base(h.get("marketValue")), base(h.get("costBasis"))
        rows.append({"simbolo": ins.get("symbol") or "?", "nome": ins.get("name") or "",
                     "conto": names.get(h.get("accountId"), "") if h.get("accountId") else "",
                     "quantita": f(h.get("quantity")), "valore": mv, "costo": cb,
                     "pl": mv - cb if cb else base(h.get("unrealizedGain")),
                     "pl_pct": (mv / cb - 1) if cb else f(h.get("unrealizedGainPct")),
                     "valuta": ins.get("currency") or h.get("localCurrency") or "", "asof": h.get("asOfDate"),
                     "classe": str(ins.get("assetClass") or h.get("assetClass") or ""),
                     "sottoclasse": str(ins.get("assetSubclass") or h.get("assetSubclass") or ins.get("assetKind") or "")})
    return sorted(rows, key=lambda r: -r["valore"])


def goal_line(g: Dict[str, Any]) -> List[str]:
    name = g.get("title") or g.get("name") or "Obiettivo"
    target = f(g.get("targetAmount") or g.get("target") or (g.get("summary") or {}).get("targetAmount"))
    cur = f(g.get("currentAmount") or g.get("currentValue") or (g.get("summary") or {}).get("currentValue")
            or (g.get("summary") or {}).get("currentAmount"))
    prog = (cur / target) if target else f(g.get("progress"))
    when = g.get("targetDate") or g.get("deadline") or g.get("dueDate") or ""
    return [fmt.short(name, 40), fmt.eur(cur), fmt.eur(target) if target else "—", fmt.pct(prog, 0),
            str(when)[:10] or "—", "sì" if g.get("isAchieved") else "no"]
