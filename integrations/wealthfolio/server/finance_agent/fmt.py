# SPDX-License-Identifier: AGPL-3.0-only
"""Italian number formatting and compact tables: tool answers are prompt."""
from __future__ import annotations

from typing import Any, Iterable, List, Optional, Sequence

MAX_CHARS = 3800


def num(x: Any, dec: int = 0) -> str:
    """1234567.891 -> '1.234.568' (dec=0) / '1.234.567,89' (dec=2)."""
    try:
        v = float(x)
    except (TypeError, ValueError):
        return "—"
    s = f"{abs(v):,.{dec}f}".replace(",", "§").replace(".", ",").replace("§", ".")
    return ("-" if v < 0 and round(abs(v), dec) != 0 else "") + s


def qty(x: Any, dec: int = 4) -> str:
    """Quantities and prices without trailing zeros: 10 -> '10', 0.5 -> '0,5'."""
    s = num(x, dec)
    return s.rstrip("0").rstrip(",") if "," in s else s


def eur(x: Any, dec: int = 0, ccy: str = "€") -> str:
    if x is None:
        return "—"
    return f"{num(x, dec)} {ccy}".strip()


def pct(x: Any, dec: int = 1, signed: bool = False) -> str:
    """x is a FRACTION (0.123 -> 12,3%)."""
    try:
        v = float(x) * 100
    except (TypeError, ValueError):
        return "—"
    s = num(v, dec) + "%"
    return ("+" + s) if signed and v > 0 else s


def table(headers: Sequence[str], rows: Iterable[Sequence[Any]]) -> str:
    out = ["| " + " | ".join(headers) + " |", "|" + "|".join("---" for _ in headers) + "|"]
    for r in rows:
        out.append("| " + " | ".join(str(c).replace("|", "/") for c in r) + " |")
    return "\n".join(out)


def clip(s: str, limit: int = MAX_CHARS) -> str:
    s = (s or "").strip()
    if len(s) > limit:
        s = s[: limit - 70].rstrip() + "\n… (tagliato: restringi periodo, conto o limite)"
    return s


def lines(*parts: Optional[str]) -> str:
    return "\n".join(p for p in parts if p)


def short(s: Any, n: int = 40) -> str:
    s = " ".join(str(s or "").split())
    return s if len(s) <= n else s[: n - 1] + "…"


def months_between(a: str, b: str) -> List[str]:
    """'2026-01', '2026-03' -> ['2026-01', '2026-02', '2026-03']."""
    y, m = int(a[:4]), int(a[5:7])
    y2, m2 = int(b[:4]), int(b[5:7])
    out = []
    while (y, m) <= (y2, m2):
        out.append(f"{y:04d}-{m:02d}")
        m += 1
        if m == 13:
            y, m = y + 1, 1
    return out
