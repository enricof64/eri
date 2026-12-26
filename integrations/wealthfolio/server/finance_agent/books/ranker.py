# SPDX-License-Identifier: MPL-2.0
"""Candidate outflows for a securities purchase, ranked (docs/dev/eri-finance-settings.md section 3.2).

A protocol with one Python implementation. `eri-finance-match` (docs/dev/eri-finance-match.md, contract v1) has no allocation-ranking op yet;
when it gets one only this module changes. The ranking never decides anything: it orders what the person is shown, and the person chooses.

Score in [0, 1] = 0.40 date + 0.35 amount + 0.25 hints.
* date: 1.0 the same day, falling to 0 at 10 days apart (an outflow before the purchase and one after count alike);
* amount, on the REMAINING amounts (what the outflow has left, what the purchase still needs): 1.0 when they match within the tolerance; a
  partial fit (the outflow has less than the purchase needs) scores 0.4 + 0.4 x (outflow left / needed); an outflow with more than needed scores 0.7
  (it can be split across other purchases);
* hints in the movement's text: the ISIN (0.5), the ticker (0.3), a word of the security's name (0.2), a word of the broker account's name (0.2)."""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from typing import List, Protocol, Sequence, Tuple


@dataclass(frozen=True)
class Purchase:
    day: date
    needed_cents: int                 # what the purchase still needs (cost minus what is already allocated), > 0
    tolerance_cents: int
    isin: str = ""
    ticker: str = ""
    name: str = ""
    broker_name: str = ""


@dataclass(frozen=True)
class Outflow:
    tx_id: str
    day: date
    left_cents: int                   # what the outflow has left to allocate, > 0
    text: str = ""                    # the movement's description (read here, never stored or returned)


@dataclass(frozen=True)
class Ranked:
    tx_id: str
    score: float
    suggested_cents: int              # min(outflow left, needed): a proposal, never applied
    reasons: Tuple[str, ...]


class Ranker(Protocol):
    def rank(self, p: Purchase, outflows: Sequence[Outflow]) -> List[Ranked]: ...


def _words(s: str) -> List[str]:
    return [w for w in re.split(r"[^A-Za-z0-9]+", (s or "").upper()) if len(w) >= 4]


class PythonRanker:
    def rank(self, p: Purchase, outflows: Sequence[Outflow]) -> List[Ranked]:
        out: List[Ranked] = []
        for o in outflows:
            if o.left_cents <= 0 or p.needed_cents <= 0:
                continue
            days = abs((o.day - p.day).days)
            d = max(0.0, 1.0 - days / 10.0)
            if abs(o.left_cents - p.needed_cents) <= p.tolerance_cents:
                a, why_a = 1.0, "the amount matches what the purchase needs"
            elif o.left_cents < p.needed_cents:
                a, why_a = 0.4 + 0.4 * (o.left_cents / p.needed_cents), "it covers part of what the purchase needs"
            else:
                a, why_a = 0.7, "it has more than the purchase needs (the rest can go to another purchase)"
            text = (o.text or "").upper()
            h, why_h = 0.0, []
            if p.isin and p.isin.upper() in text:
                h += 0.5
                why_h.append("the ISIN is in its text")
            if p.ticker and re.search(r"\b" + re.escape(p.ticker.upper()) + r"\b", text):
                h += 0.3
                why_h.append("the ticker is in its text")
            if any(w in text for w in _words(p.name)):
                h += 0.2
                why_h.append("a word of the security's name is in its text")
            if any(w in text for w in _words(p.broker_name)):
                h += 0.2
                why_h.append("the broker's name is in its text")
            reasons = (f"{days} days apart" if days else "the same day", why_a, *why_h)
            out.append(Ranked(o.tx_id, round(0.40 * d + 0.35 * a + 0.25 * min(1.0, h), 4), min(o.left_cents, p.needed_cents), reasons))
        return sorted(out, key=lambda r: (-r.score, r.tx_id))
