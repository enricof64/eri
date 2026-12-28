# SPDX-License-Identifier: MPL-2.0
"""What the tax module stores about a person, and how it is validated (docs/dev/eri-finance-cashflow.md 27.3).

Everything is GENERIC: a country is two letters, a household is a situation and a count, a declared item is a kind from the pack's own vocabulary and a base amount
in cents. No field holds a name, an address, an employer or a document's text; a document or an expense is an OPAQUE reference. Money is whole cents. A value that
fails validation is refused with a sentence that never echoes it."""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Dict, Optional, Tuple

COUNTRY = re.compile(r"^[A-Z]{2}$")
CURRENCY = re.compile(r"^[A-Z]{3}$")
IDENT = re.compile(r"^[a-z][a-z0-9_]{0,63}$")             # the engine's own rule for a kind, a regime, a rule id
OPAQUE = re.compile(r"^[A-Za-z0-9_.:\-]{1,64}$")          # an id of a document or an expense: never a name, never a path
ZONE = re.compile(r"^[A-Za-z0-9_\-]{1,32}$")
FIELD_PATH = re.compile(r"^[a-z][a-z0-9_]{0,40}(\[\d{1,2}\]\.[a-z][a-z0-9_]{0,40})?$")
FILING_MODES = ("individual", "joint")
SITUATIONS = ("single", "couple")
PAYMENT_KINDS = ("instalment", "balance", "refund")        # the withholding comes from the incomes (the payslips), never twice
ITEM_STATES = ("proposed", "confirmed", "dismissed")
MAX_CENTS = 10 ** 13
FLAT_KEY = "*flat_tax"                                     # the pseudo-rule that carries a custom flat-tax set in the override table


class TaxError(ValueError):
    """A safe sentence for the person: it never repeats a value they typed."""


def owner_key(person: str) -> str:
    """The opaque owner of a custom set: a digest of the person key, never the key and never a name."""
    return "p-" + hashlib.sha256(("eri.fiscale|" + person).encode("utf-8")).hexdigest()[:20]


def _int(v: Any, name: str, lo: int = 0, hi: int = MAX_CENTS) -> int:
    if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
        raise TaxError(f"{name} is a whole number between {lo} and {hi}")
    return v


def _day(v: Any, name: str) -> date:
    try:
        d = date.fromisoformat(str(v))
    except ValueError:
        raise TaxError(f"{name} is a date, YYYY-MM-DD") from None
    if not 2000 <= d.year <= 2100:
        raise TaxError(f"{name} is between the years 2000 and 2100")
    return d


def year_of(v: Any) -> int:
    return _int(v, "tax_year", 2000, 2100)


def country_of(v: Any) -> str:
    if not isinstance(v, str) or not COUNTRY.match(v):
        raise TaxError("country is two upper-case letters")
    return v


def ident(v: Any, name: str) -> str:
    if not isinstance(v, str) or not IDENT.match(v):
        raise TaxError(f"{name} is lower-case letters, digits and underscores")
    return v


def opaque(v: Any, name: str, required: bool = False) -> str:
    if v in (None, ""):
        if required:
            raise TaxError(f"{name} is required")
        return ""
    if not isinstance(v, str) or not OPAQUE.match(v):
        raise TaxError(f"{name} is an opaque id")
    return v


@dataclass(frozen=True)
class Profile:
    person: str
    country: str
    filing_mode: str = "individual"
    situation: str = "single"
    members: int = 1
    region: str = ""
    municipality: str = ""
    zone: str = ""
    partner: str = ""        # the other person of a joint return, as an opaque person key; joint counts only when the partner's own profile names this person back


def clean_profile(a: Dict[str, Any]) -> Dict[str, Any]:
    allowed = {"country", "filing_mode", "situation", "members", "region", "municipality", "zone", "partner"}
    if set(a) - allowed:
        raise TaxError("unknown fields")
    mode, sit = a.get("filing_mode", "individual"), a.get("situation", "single")
    if mode not in FILING_MODES:
        raise TaxError("filing_mode is " + " or ".join(FILING_MODES))
    if sit not in SITUATIONS:
        raise TaxError("situation is " + " or ".join(SITUATIONS))
    out = {"country": country_of(a.get("country")), "filing_mode": mode, "situation": sit,
           "members": _int(a.get("members", 2 if sit == "couple" else 1), "members", 1, 20)}
    out["partner"] = opaque(a.get("partner"), "partner")
    if mode == "joint" and (not out["partner"] or sit != "couple"):
        raise TaxError("joint filing needs a couple and the partner who files with you")
    if mode != "joint":
        out["partner"] = ""                               # separate filings (the default): nobody else's income is ever read
    for k in ("region", "municipality", "zone"):
        v = a.get(k) or ""
        if v and (not isinstance(v, str) or not ZONE.match(v)):
            raise TaxError(f"{k} is a short code")
        out[k] = v
    return out


@dataclass(frozen=True)
class Income:
    id: str
    tax_year: int
    kind: str
    gross_cents: int
    gross_low_cents: Optional[int] = None
    gross_high_cents: Optional[int] = None
    costs_cents: int = 0
    withheld_cents: int = 0
    regime: str = ""


def clean_income(a: Dict[str, Any]) -> Dict[str, Any]:
    allowed = {"id", "tax_year", "kind", "gross_cents", "gross_low_cents", "gross_high_cents", "costs_cents", "withheld_cents", "regime"}
    if set(a) - allowed:
        raise TaxError("unknown fields")
    out: Dict[str, Any] = {"id": opaque(a.get("id") or "", "id") or "", "tax_year": year_of(a.get("tax_year")), "kind": ident(a.get("kind"), "kind"),
                           "gross_cents": _int(a.get("gross_cents"), "gross_cents"), "costs_cents": _int(a.get("costs_cents", 0), "costs_cents"),
                           "withheld_cents": _int(a.get("withheld_cents", 0), "withheld_cents"), "regime": ""}
    for k in ("gross_low_cents", "gross_high_cents"):
        out[k] = None if a.get(k) is None else _int(a[k], k)
    lo, hi = out["gross_low_cents"], out["gross_high_cents"]
    if (lo is None) != (hi is None) or (lo is not None and not lo <= out["gross_cents"] <= hi):
        raise TaxError("a range needs both ends, with the gross amount inside it")
    if a.get("regime"):
        out["regime"] = ident(a["regime"], "regime")
    if not out["id"]:
        out["id"] = "in_" + hashlib.sha1(f"{out['tax_year']}|{out['kind']}|{out['regime']}".encode()).hexdigest()[:12]      # one line per kind and regime and year
    return out


@dataclass(frozen=True)
class Payment:
    id: str
    tax_year: int
    paid_on: date
    kind: str
    cents: int


def clean_payment(a: Dict[str, Any]) -> Dict[str, Any]:
    if set(a) - {"id", "tax_year", "paid_on", "kind", "cents"}:
        raise TaxError("unknown fields")
    if a.get("kind") not in PAYMENT_KINDS:
        raise TaxError("kind is " + ", ".join(PAYMENT_KINDS) + " (the tax withheld at source is entered with the income)")
    out = {"tax_year": year_of(a.get("tax_year")), "paid_on": _day(a.get("paid_on"), "paid_on").isoformat(), "kind": a["kind"], "cents": _int(a.get("cents"), "cents", 1)}
    out["id"] = opaque(a.get("id") or "", "id") or "pm_" + hashlib.sha1(f"{out['tax_year']}|{out['paid_on']}|{out['kind']}|{out['cents']}".encode()).hexdigest()[:12]
    return out


@dataclass(frozen=True)
class Item:
    """A declared deduction or credit. `proposed` and `dismissed` count for NOTHING: only a person moves an item to `confirmed`."""
    id: str
    tax_year: int
    kind: str
    base_cents: int
    paid_on: date
    state: str = "proposed"
    proposed_by: str = "person"          # `person`, or `agent` for a proposal made through an agent card
    rule_ref: str = ""                   # the rule that justifies it, as the proposal cited it (an id of the pack's rules or of an agent pack)
    pack_version: Optional[int] = None
    pack_as_of: str = ""
    evidence_ref: str = ""               # an opaque id of a document in the protected folder: a missing one is shown as a warning
    source_ref: str = ""                 # an opaque id of the expense the proposal came from
    confirmed_by: str = ""
    confirmed_on: Optional[date] = None

    def __post_init__(self) -> None:
        if self.state not in ITEM_STATES:
            raise TaxError("state is proposed, confirmed or dismissed")
        if (self.state == "confirmed") != bool(self.confirmed_by):
            raise TaxError("an item is confirmed by a person, and only then")       # the same rule as the CHECK of the table


def item_id(year: int, kind: str, base: int, paid_on: str, source_ref: str) -> str:
    return "ti_" + hashlib.sha1(f"{year}|{kind}|{base}|{paid_on}|{source_ref}".encode()).hexdigest()[:12]


def clean_item(a: Dict[str, Any]) -> Dict[str, Any]:
    allowed = {"tax_year", "kind", "base_cents", "paid_on", "rule_ref", "pack_version", "pack_as_of", "evidence_ref", "source_ref"}
    if set(a) - allowed:
        raise TaxError("unknown fields")
    year = year_of(a.get("tax_year"))
    out: Dict[str, Any] = {"tax_year": year, "kind": ident(a.get("kind"), "kind"), "base_cents": _int(a.get("base_cents"), "base_cents", 1),
                           "paid_on": _day(a.get("paid_on", f"{year}-12-31"), "paid_on").isoformat(), "evidence_ref": opaque(a.get("evidence_ref"), "evidence_ref"),
                           "source_ref": opaque(a.get("source_ref"), "source_ref"), "rule_ref": ""}
    if out["paid_on"][:4] != str(year):
        raise TaxError("paid_on is inside the tax year")
    if a.get("rule_ref"):
        if not isinstance(a["rule_ref"], str) or not re.match(r"^[A-Za-z0-9_.:/\- ]{1,120}$", a["rule_ref"]):
            raise TaxError("rule_ref is a short rule reference")
        out["rule_ref"] = a["rule_ref"]
    out["pack_version"] = None if a.get("pack_version") is None else _int(a["pack_version"], "pack_version", 1, 10_000)
    out["pack_as_of"] = "" if not a.get("pack_as_of") else _day(a["pack_as_of"], "pack_as_of").isoformat()
    out["id"] = item_id(year, out["kind"], out["base_cents"], out["paid_on"], out["source_ref"])
    return out


@dataclass(frozen=True)
class Override:
    country: str
    tax_year: int
    rule_id: str                         # a rule of the pack, or FLAT_KEY for a custom flat-tax set
    field: str                           # `rate_bp`, `ceiling_cents`, `brackets[1].rate_bp`...
    value: int
    text: str = ""                       # the currency of a custom flat-tax set; empty otherwise


def clean_override(a: Dict[str, Any]) -> Dict[str, Any]:
    if set(a) - {"country", "tax_year", "rule", "field", "value"}:
        raise TaxError("unknown fields")
    f = a.get("field")
    if not isinstance(f, str) or not FIELD_PATH.match(f):
        raise TaxError("field is the name of a number of the rule, such as rate_bp or brackets[1].rate_bp")
    return {"country": country_of(a.get("country")), "tax_year": year_of(a.get("tax_year")), "rule": ident(a.get("rule"), "rule"), "field": f,
            "value": _int(a.get("value"), "value", 0, MAX_CENTS)}


def clean_flat(a: Dict[str, Any]) -> Dict[str, Any]:
    if set(a) - {"country", "tax_year", "rate_bp", "allowance_cents", "currency"}:
        raise TaxError("unknown fields")
    cur = a.get("currency")
    if not isinstance(cur, str) or not CURRENCY.match(cur):
        raise TaxError("currency is three upper-case letters")
    return {"country": country_of(a.get("country")), "tax_year": year_of(a.get("tax_year")), "rate_bp": _int(a.get("rate_bp"), "rate_bp", 0, 10_000),
            "allowance_cents": _int(a.get("allowance_cents", 0), "allowance_cents"), "currency": cur}
