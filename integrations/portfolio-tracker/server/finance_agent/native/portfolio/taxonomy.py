# SPDX-License-Identifier: MPL-2.0
"""Instrument taxonomy: the allowed `kind` and `asset_class` values and the DETERMINISTIC rules that propose them. PURE.

Two independent axes:

* `kind` is the WRAPPER of the holding: `equity` (a single share), `bond`, `etf`, `fund` (an investment fund), `cash_equivalent`
  (a money-market fund), `crypto`, `metal`, `manual` (priced by hand). These are the values the `finance.instrument` CHECK allows.
* `asset_class` is what it is exposed to: `equity`, `bond`, `cash`, `commodity`, `crypto`, `real_estate`, `mixed`, `other`.

`infer` proposes both from the name, the ISIN and an optional provider hint (the quote type a provider states). It is plain text
matching, no model: the same input always gives the same answer and it reports WHICH rule fired. A proposal is never final:
a value the person set (`class_source == "manual"`) is never touched by a rule, an import or a reclassify run.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional, Tuple

KINDS = ("equity", "bond", "etf", "fund", "cash_equivalent", "crypto", "metal", "manual")
ASSET_CLASSES = ("equity", "bond", "cash", "commodity", "crypto", "real_estate", "mixed", "other")
SOURCE_AUTO = ""              # never classified on purpose: a rule may (re)propose
SOURCE_RULE = "auto"          # proposed by `infer` and stored
SOURCE_MANUAL = "manual"      # chosen by the person: sacred
SOURCES = (SOURCE_AUTO, SOURCE_RULE, SOURCE_MANUAL)

# the asset class a kind implies when nothing more specific is known
KIND_CLASS = {"equity": "equity", "bond": "bond", "etf": "equity", "fund": "equity", "cash_equivalent": "cash", "crypto": "crypto",
              "metal": "commodity", "manual": "other"}

_W = r"(?<![a-z0-9])"
_E = r"(?![a-z0-9])"


def _rx(*words: str) -> "re.Pattern[str]":
    return re.compile(_W + "(?:" + "|".join(words) + ")" + _E, re.I)


# a coupon and a maturity date in the name: `0.75 05/03/27`, `0 01/31/27`, `2.5% 15/06/2030`
_MATURITY = re.compile(r"(?<![0-9.,])\d{1,2}(?:[.,]\d+)?\s*%?\s+\d{1,2}[/.-]\d{1,2}[/.-](?:\d{2}|\d{4})(?![0-9])")
_ETF = _rx(r"etfs?", r"etn", r"etc", r"ucits\s+etf", r"trackers?", r"index\s+fund\s+etf")
_FUND = _rx(r"funds?", r"sicav", r"fcp", r"opcvm", r"oicvm", r"oeic", r"fonds", r"fondo", r"fonds\s+commun")
_MONEY = _rx(r"cash\s+fund", r"money\s+market", r"mon[eé]taire", r"liquidity\s+fund", r"liquidit[aà]", r"tr[eé]sorerie", r"cash\s+plus",
             r"ultra[\s-]?short", r"euro\s+cash", r"usd\s+cash")
_BOND = _rx(r"bonds?", r"obligations?", r"obblig\w*", r"bonos", r"govt", r"gov't", r"government", r"treasury", r"treasuries", r"btp", r"bund",
            r"bunds", r"oat", r"gilts?", r"emtn", r"notes?", r"debentures?", r"fixed\s+income", r"corporate\s+debt", r"high\s+yield",
            r"aggregate", r"sovereigns?", r"efsf", r"esm")
_CRYPTO = _rx(r"bitcoin", r"ethereum", r"crypto\w*", r"btc", r"eth", r"solana")
_METAL = _rx(r"gold", r"silver", r"platinum", r"palladium", r"precious\s+metals?", r"or\s+physique", r"physical\s+gold")
_COMMODITY = _rx(r"commodit\w+", r"oil", r"brent", r"copper", r"wheat", r"agricultur\w+")
_REAL_ESTATE = _rx(r"reit", r"reits", r"real\s+estate", r"immobili\w+", r"pierre", r"scpi", r"opci", r"property")
_MIXED = _rx(r"multi[\s-]?asset", r"balanced", r"allocation", r"diversified", r"flexible", r"patrimoine")
# provider quote types: Yahoo style (`ETF`, `MUTUALFUND`, `EQUITY`, `CRYPTOCURRENCY`, `BOND` ...)
_HINT_KIND = {"etf": "etf", "etn": "etf", "etc": "etf", "mutualfund": "fund", "fund": "fund", "equity": "equity", "stock": "equity",
              "bond": "bond", "fixedincome": "bond", "debt": "bond", "cryptocurrency": "crypto", "crypto": "crypto", "moneymarket": "cash_equivalent", "mutualfund": "fund"}


@dataclass(frozen=True)
class Proposal:
    kind: str
    asset_class: str
    rule: str                                # which rule fired (stable text, safe to print)


def is_kind(v: str) -> bool:
    return v in KINDS


def is_asset_class(v: str) -> bool:
    return v in ASSET_CLASSES


def default_class(kind: str) -> str:
    return KIND_CLASS.get(kind, "")


def _exposure(name: str) -> Tuple[str, str]:
    """The asset class named by the text of a fund or an ETF (`equity` when it names nothing else)."""
    if _MONEY.search(name):
        return "cash", "name:money-market"
    if _METAL.search(name) or _COMMODITY.search(name):
        return "commodity", "name:commodity"
    if _CRYPTO.search(name):
        return "crypto", "name:crypto"
    if _BOND.search(name) and not re.search(r"\bequity\b", name, re.I):
        return "bond", "name:bond"
    if _REAL_ESTATE.search(name):
        return "real_estate", "name:real-estate"
    if _MIXED.search(name):
        return "mixed", "name:multi-asset"
    return "equity", "default:equity"


def infer(name: str = "", isin: str = "", hint: str = "") -> Proposal:
    """Propose (kind, asset_class) for an instrument. Order: provider hint, money-market fund, dated coupon (a bond), ETF wording,
    fund wording, crypto, precious metal, then a single share. `isin` is only used to refuse a guess for an empty name."""
    n = " ".join((name or "").replace("_", " ").split())
    h = (hint or "").strip().lower().replace(" ", "")
    hk = _HINT_KIND.get(h)
    if hk in ("etf", "fund"):
        return Proposal(hk, _exposure(n)[0], f"hint:{h}")
    if hk in ("bond", "crypto", "cash_equivalent"):
        return Proposal(hk, KIND_CLASS[hk], f"hint:{h}")
    if _MONEY.search(n) and not _ETF.search(n):
        return Proposal("cash_equivalent", "cash", "name:money-market")
    if _ETF.search(n):
        return Proposal("etf", _exposure(n)[0], "name:etf")
    if _MATURITY.search(n):
        return Proposal("bond", "bond", "name:coupon-maturity")
    if _FUND.search(n) or re.search(r"\bucits\b", n, re.I):
        cls, why = _exposure(n)
        return Proposal("fund", cls, "name:fund" if why.startswith("default") else why)
    if _CRYPTO.search(n):
        return Proposal("crypto", "crypto", "name:crypto")
    if _METAL.search(n):
        return Proposal("metal", "commodity", "name:metal")
    if _BOND.search(n) and re.search(r"\b(?:govt|gov't|government|treasury|obblig\w*|bonos|btp|bund|oat|gilts?|emtn|efsf)\b", n, re.I):
        return Proposal("bond", "bond", "name:government-or-note")
    if hk == "equity":
        return Proposal("equity", "equity", f"hint:{h}")
    if not n and not isin:
        return Proposal("equity", "equity", "default:empty")
    return Proposal("equity", "equity", "default:equity")


def label(kind: str) -> str:
    """The plain word a screen shows for a kind (the screens translate it)."""
    return {"equity": "Stocks", "bond": "Bonds", "etf": "ETFs", "fund": "Funds", "cash_equivalent": "Money market", "crypto": "Crypto",
            "metal": "Precious metals", "manual": "Other", "cash": "Cash and money market"}.get(kind, kind or "Unclassified")


def resolve(kind: str, asset_class: str, source: str, name: str, isin: str = "") -> Tuple[str, str]:
    """What an instrument counts as: a stored choice (`auto`/`manual`) is used as it is, an unclassified one (source empty) is
    proposed by `infer` while a stored `equity` default is replaced; an empty asset class follows the kind."""
    if source in (SOURCE_RULE, SOURCE_MANUAL):
        return kind, asset_class or default_class(kind)
    p = infer(name, isin)
    k = kind if kind not in ("", "equity") else p.kind
    return k, asset_class or (p.asset_class if k == p.kind else default_class(k))


__all__ = ["KINDS", "ASSET_CLASSES", "SOURCES", "SOURCE_AUTO", "SOURCE_RULE", "SOURCE_MANUAL", "KIND_CLASS", "Proposal", "infer",
           "resolve", "default_class", "is_kind", "is_asset_class", "label"]
