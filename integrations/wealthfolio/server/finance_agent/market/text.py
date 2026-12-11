# SPDX-License-Identifier: AGPL-3.0-only
"""English plain-text helpers for the market tools (their output is prompt)."""
from __future__ import annotations

from typing import Any, Iterable, Optional, Sequence

MAX_CHARS = 3800


def num(x: Any, dec: int = 2) -> str:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return "n/a"
    return f"{v:,.{dec}f}"


def pct(frac: Any, dec: int = 1, signed: bool = False) -> str:
    """`frac` is a FRACTION (0.123 -> 12.3%)."""
    try:
        v = float(frac) * 100
    except (TypeError, ValueError):
        return "n/a"
    return (f"{v:+,.{dec}f}%" if signed else f"{v:,.{dec}f}%")


def pp(x: Any, dec: int = 2) -> str:
    """Already in percent (0.2 -> 0.20%)."""
    try:
        return f"{float(x):,.{dec}f}%"
    except (TypeError, ValueError):
        return "n/a"


def table(headers: Sequence[str], rows: Iterable[Sequence[Any]]) -> str:
    out = ["| " + " | ".join(headers) + " |", "|" + "|".join("---" for _ in headers) + "|"]
    for r in rows:
        out.append("| " + " | ".join(str(c).replace("|", "/") for c in r) + " |")
    return "\n".join(out)


def clip(s: str, limit: int = MAX_CHARS) -> str:
    s = (s or "").strip()
    if len(s) > limit:
        s = s[: limit - 80].rstrip() + "\n… (clipped: ask for fewer instruments, a shorter period or one section)"
    return s


def lines(*parts: Optional[str]) -> str:
    return "\n".join(p for p in parts if p)
