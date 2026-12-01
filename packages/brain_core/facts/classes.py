# SPDX-License-Identifier: AGPL-3.0-only
"""The ONE registry of fact classes: what a `fact_key` means and when a new value may retire an old one.

Every class has exactly one SUPERSESSION POLICY:

  single         one value at a time; a newer value replaces the old one (home address, employer, date of birth,
                 the general monthly salary). The key is the bare class name.
  per_period     one value per period; the key carries the period (`payslip_net:2026-09`). The same period from a
                 newer document corrects the old one, different periods coexist.
  per_entity     every object lives on its own; the key carries a stable discriminator (`bank_account:h3f9a...`). A
                 newer value of the SAME entity replaces its older one, different entities coexist; a new account
                 ADDS and never retires the others. Identifiers (IBAN, plate, mandate id) are NEVER written to the
                 key: they are replaced by a salted hash, and only when the same identifier is visible in the text.
  explicit_only  retired only by an explicit statement (account closed, pet gone), never by a newer value or by a
                 document that does not mention it (absence is not closure).

A key whose class is not in this file is `unknown`: the SAFE policy, it never retires anything, whatever the document.

This module is data plus pure text rendering. The same registry feeds the server (`policy.py`), the distillation
prompt of mem0-ingest (`render_prompt_*`) and the report labels, so vocabulary and rules cannot drift (a test checks
both directions). Pure: no I/O.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional, Tuple

SINGLE, PER_PERIOD, PER_ENTITY, EXPLICIT_ONLY, UNKNOWN = "single", "per_period", "per_entity", "explicit_only", "unknown"
POLICIES = (SINGLE, PER_PERIOD, PER_ENTITY, EXPLICIT_ONLY)
COMPETING = frozenset({SINGLE, PER_PERIOD, PER_ENTITY})      # policies where a newer value may retire an older one

AREAS = ("identity", "contact", "work", "finance", "housing", "utilities", "health", "vehicle", "education", "preference")
_AREA = re.compile(r"^(identity|contact|work|finance|housing|utilities|health|education)_")


@dataclass(frozen=True)
class FactClass:
    name: str
    policy: str
    area: str
    hint: str = ""                      # one line for the prompt
    aliases: Tuple[str, ...] = ()       # legacy / alternative spellings of the bare name
    disc: str = ""                      # "" | "period" | "entity" | "iban" (identifier read from the text) | "id" (verified in text)
    split_by_document: bool = False     # legacy salary keys: single without a document, per_period with one


def _c(name, policy, area, hint="", aliases=(), disc="", split=False) -> FactClass:
    return FactClass(name, policy, area, hint, tuple(aliases), disc, split)


_E = "entity"
CLASSES: Tuple[FactClass, ...] = (
    # identity
    _c("date_of_birth", SINGLE, "identity"), _c("place_of_birth", SINGLE, "identity"), _c("nationality", SINGLE, "identity"),
    _c("social_security_number", SINGLE, "identity"), _c("tax_id", SINGLE, "identity"),
    _c("id_card_number", SINGLE, "identity"), _c("passport_number", SINGLE, "identity"),
    _c("driving_licence_number", SINGLE, "identity"), _c("marital_status", SINGLE, "identity"),
    # contact
    _c("home_address", SINGLE, "contact", "where they live now"), _c("billing_address", SINGLE, "contact"),
    _c("work_address", SINGLE, "contact", aliases=("workplace_address",)),
    _c("phone_mobile", SINGLE, "contact"), _c("phone_landline", SINGLE, "contact"), _c("email_primary", SINGLE, "contact"),
    # work
    _c("employer", SINGLE, "work"), _c("job_title", SINGLE, "work"), _c("contract_type", SINGLE, "work"),
    _c("collective_agreement", SINGLE, "work"), _c("annual_leave_days", SINGLE, "work"),
    _c("salary_net_monthly", SINGLE, "work", "the GENERAL reference net monthly salary (what they earn per month, in general)", split=True),
    _c("salary_gross_monthly", SINGLE, "work", "the GENERAL reference gross monthly salary", split=True),
    _c("salary_gross_annual", SINGLE, "work", "the GENERAL reference gross annual salary", split=True),
    _c("payslip_net", PER_PERIOD, "work", "net pay of ONE payslip, key `payslip_net:<YYYY-MM>` (the month it covers)", disc="period"),
    _c("payslip_gross", PER_PERIOD, "work", "gross pay of ONE payslip, key `payslip_gross:<YYYY-MM>`", disc="period"),
    _c("expenses", PER_PERIOD, "work", "a recurring periodic total, key `expenses:<YYYY-MM>`", disc="period"),
    # finance
    _c("bank_primary", SINGLE, "finance"),
    _c("bank_account", PER_ENTITY, "finance", "ONE bank account, key `bank_account:<full IBAN as written in the document>` "
       "(the server replaces it with a hash; if the IBAN is not in the fact text, do not use this key)",
       aliases=("bank_iban", "iban"), disc="iban"),
    _c("payment_day_of_month", PER_ENTITY, "finance", disc=_E), _c("credit_card_issuer", PER_ENTITY, "finance", disc=_E),
    _c("mortgage_lender", PER_ENTITY, "finance", disc=_E), _c("mortgage_monthly_payment", PER_ENTITY, "finance", disc=_E),
    _c("rent_monthly", SINGLE, "finance"),
    _c("direct_debit_mandate", PER_ENTITY, "finance", "ONE mandate, key `direct_debit_mandate:<mandate id as written>`",
       aliases=("direct_debit_mandate_reference", "mandate_reference"), disc="id"),
    # housing
    _c("residence_type", SINGLE, "housing"), _c("landlord", SINGLE, "housing"), _c("property_manager", SINGLE, "housing"),
    _c("apartment_number", SINGLE, "housing"), _c("surface_sqm", SINGLE, "housing"), _c("move_in_date", SINGLE, "housing"),
    # utilities
    _c("electricity_provider", SINGLE, "utilities"), _c("electricity_power_kva", SINGLE, "utilities"),
    _c("electricity_pdl_number", PER_ENTITY, "utilities", "ONE meter, key `electricity_pdl_number:<meter id as written>`", disc="id"),
    _c("gas_provider", SINGLE, "utilities"), _c("internet_provider", SINGLE, "utilities"), _c("water_provider", SINGLE, "utilities"),
    # health
    _c("health_insurer", SINGLE, "health"), _c("health_insurance_number", SINGLE, "health"), _c("blood_type", SINGLE, "health"),
    _c("general_practitioner", SINGLE, "health"),
    _c("known_allergy", EXPLICIT_ONLY, "health", "one allergy, key `known_allergy:<name>`; removed only when the person says so", disc=_E),
    # vehicle (the plate, or the policy number, is the entity)
    _c("vehicle_plate", PER_ENTITY, "vehicle", "ONE vehicle, key `vehicle_plate:<plate as written>`", disc="id"),
    _c("vehicle_model", PER_ENTITY, "vehicle", "key `vehicle_model:<plate as written>`", disc="id"),
    _c("vehicle_insurer", PER_ENTITY, "vehicle", "key `vehicle_insurer:<plate as written>`", disc="id"),
    _c("vehicle_insurance_policy", PER_ENTITY, "vehicle", "key `vehicle_insurance_policy:<policy number as written>`", disc="id"),
    # others
    _c("pet", EXPLICIT_ONLY, "health", "ONE pet, key `pet:<name>`; removed only when the person says so", aliases=("pet_name",), disc=_E),
    # education
    _c("school_current", SINGLE, "education"), _c("study_programme", SINGLE, "education"), _c("student_number", SINGLE, "education"),
    _c("degree_obtained", PER_ENTITY, "education", "ONE degree, key `degree_obtained:<short name>`", disc=_E),
)

# `favorite_<thing>` and `preferred_<thing>`: one current preference each
PREFIX_SINGLE = ("favorite_", "preferred_")

_BY_NAME: Dict[str, FactClass] = {}
for _k in CLASSES:
    for _n in (_k.name, *_k.aliases):
        assert _n not in _BY_NAME, _n
        _BY_NAME[_n] = _k


def lookup(base: str) -> Optional[FactClass]:
    """The class of a bare key (no discriminator), area prefix ignored: `contact_home_address` is `home_address`."""
    b = (base or "").strip().lower()
    return _BY_NAME.get(b) or _BY_NAME.get(_AREA.sub("", b, count=1))


def is_preference(base: str) -> bool:
    return (base or "").startswith(PREFIX_SINGLE)


def spellings(cls: FactClass) -> List[str]:
    """Every bare spelling a stored row of this class may carry (name, aliases, area-prefixed)."""
    names = [cls.name, *cls.aliases]
    out = list(names)
    for n in names:
        out += [f"{a}_{n}" for a in ("identity", "contact", "work", "finance", "housing", "utilities", "health", "education")]
    return out


def class_names_only(keys: Iterable[str]) -> List[str]:
    """`bank_account:h12ab` and `payslip_net:2026-09` -> the class name, deduplicated, order kept.

    The prompt lists the keys already in use and asks the model to reuse them character for character: a discriminator
    in that list would be copied onto a different account or month and the two would share a bucket."""
    seen: Dict[str, None] = {}
    for k in keys:
        b = (k or "").split(":", 1)[0].strip()
        if b:
            seen.setdefault(b, None)
    return list(seen)


def class_label(fact_key: str) -> str:
    """Name for reports: the class when it is in the registry, otherwise `other_<hash>`. Never a discriminator."""
    import hashlib
    base = (fact_key or "").strip().lower().split(":", 1)[0]
    c = lookup(base)
    if c is not None:
        return c.name
    if is_preference(base):
        return "preference"
    return "other_" + hashlib.sha256(base.encode()).hexdigest()[:6]


def vocabulary() -> frozenset:
    """Every bare name the prompt may show."""
    return frozenset(_BY_NAME)


# ── prompt generation ────────────────────────────────────────────────────────────────────────────────────────────

_POLICY_TEXT = {
    SINGLE: "ONE value at a time: a newer value replaces the old one. The key is the bare name.",
    PER_PERIOD: "ONE value per period: the key carries the period, `<name>:<YYYY-MM>`. The same period from a newer document corrects "
                "the old one; different periods all stay.",
    PER_ENTITY: "EACH OBJECT lives on its own: the key carries the object, `<name>:<identifier as written in the document, or a short name>`. A new "
                "object is ADDED, it never replaces the others; a document that does not list an object does not remove it.",
    EXPLICIT_ONLY: "Removed ONLY when the person says so (closed, sold, gone). A newer value or a document that does not mention it "
                   "never removes it.",
}


def render_prompt_rules() -> str:
    """The paragraph that explains the four policies, generated from the registry."""
    lines = ["Every fact_key belongs to a class with exactly one supersession policy:"]
    for p in POLICIES:
        names = [c.name for c in CLASSES if c.policy == p]
        lines.append(f"- {p}: {_POLICY_TEXT[p]} Classes: {len(names)} (listed below).")
    lines.append("A key that is not in the list below never replaces anything. If unsure, return null.")
    return "\n".join(lines)


def render_prompt_vocabulary() -> str:
    """The `<area>: key, key` listing for the prompt, with the policy of every class and the shape of the key."""
    out: List[str] = []
    for area in AREAS:
        items = []
        for c in CLASSES:
            if c.area != area:
                continue
            ent = "<identifier as written>" if c.disc in ("iban", "id") else "<short name>"
            tag = {SINGLE: "", PER_PERIOD: f" [per_period, `{c.name}:<YYYY-MM>`]", PER_ENTITY: f" [per_entity, `{c.name}:{ent}`]",
                   EXPLICIT_ONLY: f" [explicit_only, `{c.name}:{ent}`]"}[c.policy]
            items.append(c.name + tag + (f" ({c.hint})" if c.hint and c.policy == SINGLE else ""))
        if area == "preference":
            items.append("favorite_<thing>, preferred_<thing>")
        if items:
            out.append(f"- {area}: " + "; ".join(items))
    out.append("Class hints: " + " ".join(f"`{c.name}` = {c.hint}." for c in CLASSES if c.hint and c.policy != SINGLE))
    return "\n".join(out)
