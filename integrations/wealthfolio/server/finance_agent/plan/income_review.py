# SPDX-License-Identifier: MPL-2.0
"""Which credits count as income (the cash-flow report). Pure, integer cents, no store and no clock.

A credit that no rule explains used to be income. A one-off large credit (a loan paid out, the price of something sold, money
moved from an account ERI does not see) then became «income», made that month the «best month» and inflated the savings rate. So:

* a credit the person marked is what they said: `income` counts, `loan`, `sale_proceeds` and `own_money` never do;
* a credit whose words say it is a loan paid out or the proceeds of a sale is never income, marked or not (unless the person marks it income);
* a refund nets against spending: it is not income;
* a LARGE credit (at least the threshold, in the account currency) that matches no confirmed income schedule and is not an own-transfer
  (the pairing already took those out) waits in a «to review» list and is NOT counted until the person decides;
* everything else is income, as before.

The threshold defaults to 5,000 whole units of the account currency and is configurable with `FINANCE_PLAN_INCOME_REVIEW_THRESHOLD`.
Descriptions never leave this module: the hints are computed from the words and only their class is kept."""
from __future__ import annotations

import os
import re
from typing import Any, Dict, Mapping, Optional

LABELS = ("income", "loan", "sale_proceeds", "own_money")
DEFAULT_THRESHOLD_UNITS = 5000
MAX_THRESHOLD_UNITS = 10 ** 9
REFUND_CATEGORIES = frozenset({"Rimborsi carta", "Rimborsi sanitari"})
MAX_LIST = 50

# Generic wording, English, French and Italian. Folded (upper case, no accents) text is searched.
_LOAN = re.compile(r"\b(?:LOAN\s+(?:DISBURSEMENT|PROCEEDS|DRAWDOWN|PAYOUT)|(?:MORTGAGE|LOAN)\s+(?:ADVANCE|FUNDING|DISBURSEMENT)"
                   r"|DEBLOCAGE\s+(?:DE\s+)?(?:FONDS|PRET)|VERSEMENT\s+(?:DU\s+)?PRET|MISE\s+A\s+DISPOSITION\s+(?:DU\s+)?(?:PRET|CREDIT)"
                   r"|EROGAZIONE\s+(?:DEL\s+)?(?:MUTUO|FINANZIAMENTO|PRESTITO)|ACCREDITO\s+(?:DEL\s+)?(?:MUTUO|FINANZIAMENTO))\b")
_SALE = re.compile(r"\b(?:SALE\s+PROCEEDS|PROCEEDS\s+(?:OF|FROM)\s+(?:THE\s+)?SALE|(?:VENTE|CESSION)\s+(?:DE\s+)?(?:IMMEUBLE|BIEN|VEHICULE|APPARTEMENT|MAISON|TITRES)"
                   r"|PRODUIT\s+(?:DE\s+LA\s+)?VENTE|RICAVO\s+(?:DELLA\s+)?VENDITA|VENDITA\s+(?:DI\s+)?(?:IMMOBILE|CASA|AUTO|TITOLI|AZIONI)|LIQUIDAZIONE\s+VENDITA)\b")
_REFUND = re.compile(r"\b(?:REFUND|REIMBURSEMENT|REMBOURSEMENT|REMBOURST|RIMBORSO|STORNO|CHARGEBACK)\b")


def threshold_cents(env: Optional[Mapping[str, str]] = None) -> int:
    """The large-credit threshold in cents. A bad or non-positive value falls back to the default (the guard is never silently off)."""
    e = os.environ if env is None else env
    raw = (e.get("FINANCE_PLAN_INCOME_REVIEW_THRESHOLD") or "").strip()
    try:
        units = int(raw) if raw else DEFAULT_THRESHOLD_UNITS
    except ValueError:
        units = DEFAULT_THRESHOLD_UNITS
    if units < 1 or units > MAX_THRESHOLD_UNITS:
        units = DEFAULT_THRESHOLD_UNITS
    return units * 100


def hint(folded_description: str) -> str:
    """`loan`, `sale`, `refund` or '' from the words of a credit (the text must already be folded: upper case, no accents)."""
    d = folded_description or ""
    if _LOAN.search(d):
        return "loan"
    if _SALE.search(d):
        return "sale"
    if _REFUND.search(d):
        return "refund"
    return ""


def classify(cents: int, *, key_hint: str = "", category: str = "", marked: str = "", on_schedule: bool = False, threshold: int) -> str:
    """One credit (cents > 0, not a transfer, not pending) -> `income` | `refund` | `excluded` | `review`.
    Order: what the person marked, then loan/sale words, then refunds, then a confirmed schedule, then size."""
    if marked == "income":
        return "income"
    if marked in ("loan", "sale_proceeds", "own_money"):
        return "excluded"
    if key_hint in ("loan", "sale"):
        return "excluded"
    if key_hint == "refund" or category in REFUND_CATEGORIES:
        return "refund"
    if on_schedule:
        return "income"
    return "review" if cents >= threshold else "income"


def as_config(threshold: int, marks: Mapping[str, str], streams: Any) -> Dict[str, Any]:
    return {"threshold_cents": int(threshold), "marks": {str(k): str(v) for k, v in marks.items() if v in LABELS},
            "confirmed_streams": sorted({str(s) for s in streams})}
