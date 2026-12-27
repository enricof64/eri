# SPDX-License-Identifier: MPL-2.0
"""The estimate for one person and one income year: the stored inputs, the pack (shipped or the person's custom set), the call to the engine and the shaping of the
answer for `/cashflow/tax` (docs/dev/eri-finance-cashflow.md 27.4, 27.5).

Read only and informational: it computes through the engine, writes nothing and files nothing. `incomes`, when given (the income model of 25, CF16), replaces the stored incomes of the year in THIS answer only. `hypothetical` items are counted in THIS answer only («what would this
change?»): they are sent to the engine and never stored. Items that are not `confirmed` are sent as proposals and come back as
`proposals_ignored`: they never move a number. With no engine there is no figure (`state: unavailable`)."""
from __future__ import annotations

from datetime import date
from typing import Any, Dict, List, Mapping, Optional, Sequence

from . import engine, packs
from .model import FLAT_KEY, Item, owner_key
from .store import TaxStore

ESTIMATE_NOT_ADVICE = "estimate, not tax advice"
CUSTOM_LABEL = "custom, unverified"


def _item_view(i: Item, kinds: List[str]) -> Dict[str, Any]:
    warnings = []
    if not i.evidence_ref:
        warnings.append("no_evidence")                    # a missing evidence link is shown as a warning (27.3)
    if kinds and i.kind not in kinds:
        warnings.append("kind_not_in_pack")               # it would count for nothing: the pack has no rule that reads this kind
    return {"id": i.id, "tax_year": i.tax_year, "kind": i.kind, "base_cents": i.base_cents, "paid_on": i.paid_on.isoformat(), "state": i.state,
            "proposed_by": i.proposed_by, "rule_ref": i.rule_ref, "pack_version": i.pack_version, "pack_as_of": i.pack_as_of,
            "has_evidence": bool(i.evidence_ref), "confirmed_on": i.confirmed_on.isoformat() if i.confirmed_on else None, "warnings": warnings}


def _income_rows(rows: Sequence[Any]) -> List[Dict[str, Any]]:
    return [{k: v for k, v in (("kind", i.kind), ("gross_cents", i.gross_cents), ("gross_low_cents", i.gross_low_cents), ("gross_high_cents", i.gross_high_cents),
                               ("costs_cents", i.costs_cents), ("withheld_cents", i.withheld_cents), ("regime", i.regime or None)) if v is not None} for i in rows]


async def read(store: TaxStore, person: str, year: int, today: date, *, env: Optional[Mapping[str, str]] = None, transport: Any = None,
               hypothetical: Sequence[Mapping[str, Any]] = (),
               incomes: Optional[Sequence[Mapping[str, Any]]] = None) -> Dict[str, Any]:
    """`{state, estimate, disclaimer, ...}`. `state` is one of `needs_profile`, `ok`, `no_pack`, `refused`, `unavailable`. The answer carries no name and no document text."""
    base: Dict[str, Any] = {"tax_year": year, "estimate": True, "disclaimer": ESTIMATE_NOT_ADVICE, "informational": True}
    profile = await store.profile(person)
    if profile is None:
        return {**base, "state": "needs_profile", "message": "Tell ERI your tax country and household first: nothing can be estimated without them."}
    # Joint filing is an OPT-IN of both partners (default: separate filings, own income only). One joint return covers the incomes of the whole household, and a household
    # divisor applied to ONE income would give a wrong figure, so with joint on the estimate needs the partner's incomes, which are read only when the partner's own profile
    # names this person back (the partner's consent). Otherwise there is no number.
    joint = profile.filing_mode == "joint" and profile.situation == "couple"
    partner_incomes: List[Dict[str, Any]] = []
    if joint:
        theirs = await store.profile(profile.partner) if profile.partner else None
        if theirs is None or not (theirs.filing_mode == "joint" and theirs.partner == person):
            return {**base, "state": "needs_partner_consent", "filing_mode": profile.filing_mode, "situation": profile.situation, "members": profile.members,
                    "message": "Joint filing needs your partner's own agreement: they set the same on their side, naming you. No figure is shown until both have, and the other income is never read before."}
        partner_incomes = _income_rows(await store.incomes(profile.partner, year))
    items = await store.items(person, year)
    shipped = packs.shipped(profile.country, year, env)
    kinds = packs.known_kinds(shipped[-1]) if shipped else []
    ovs = await store.overrides(person, profile.country, year)
    currency = next((o.text for o in ovs if o.rule_id == FLAT_KEY and o.text), "")
    custom, report = packs.custom_set(shipped[-1] if shipped else None, ovs, currency, person, profile.country, year, today)
    ctx = {"profile": {"country": profile.country, "filing_mode": profile.filing_mode, "situation": profile.situation, "members": profile.members},
           "items": [_item_view(i, kinds) for i in items if i.state != "dismissed"], "dismissed": sum(1 for i in items if i.state == "dismissed"),
           "known_kinds": kinds, "overrides": report, "custom": {"used": custom is not None, "label": CUSTOM_LABEL if custom is not None else None}}
    params: Dict[str, Any] = {
        "packs": shipped + ([custom] if custom is not None else []), "country": profile.country, "tax_year": year, "today": today.isoformat(),
        "household": {"situation": profile.situation, "members": profile.members},
        "residence": {k: v for k, v in (("region", profile.region), ("municipality", profile.municipality), ("zone", profile.zone)) if v},
        "incomes": _income_rows(await store.incomes(person, year)) if incomes is None else [dict(i) for i in incomes],
        "declared": [{"kind": i.kind, "base_cents": i.base_cents, "date": i.paid_on.isoformat(), "state": i.state} for i in items if i.state != "dismissed"],
        "payments": [{"date": p.paid_on.isoformat(), "kind": p.kind, "cents": p.cents} for p in await store.payments(person, year)]}
    if joint:
        params["incomes"] += partner_incomes       # one return, one pool: the household divisor then applies to the SUM of the members' incomes
        ctx["joint"] = {"members_incomes_used": len(params["incomes"]), "note": "joint filing: the estimate covers the whole household; payments and items are this person's own, verify with an official source how a joint balance is shared"}
    params["declared"] += [{"kind": h["kind"], "base_cents": h["base_cents"], "date": h["date"], "state": "confirmed"} for h in hypothetical]     # «what if»: sent to the engine only, never stored
    if custom is not None:
        params.update({"use_custom": True, "custom_owner": owner_key(person)})
    elif not shipped:
        params["custom_owner"] = owner_key(person)
    ans = await engine.tax_estimate(params, env=env, transport=transport)
    if ans.state == "unavailable":
        return {**base, **ctx, "state": "unavailable", "reason": ans.code,
                "message": "The tax estimate is not available: the calculation engine does not answer. No figure is shown, and nothing is guessed."}
    if ans.state == "no_pack":
        return {**base, **ctx, "state": "no_pack",
                "message": "ERI has no tax parameters for this country and year. Write your own (a flat rate and an allowance), labelled custom, unverified."}
    if ans.state == "refused":
        return {**base, **ctx, "state": "refused", "reason": ans.code, "path": ans.path, "message": "The engine refused these inputs: check the incomes and the items."}
    r = ans.result or {}
    keep = ("pack", "currency", "liability_cents", "balance_cents", "advance_vs_due", "reserve", "breakdown", "deductions_applied", "credits", "regimes", "schedule",
            "carry_forward", "lowest_confidence", "at_risk_rules", "skipped_unknown", "not_modelled", "proposals_ignored", "warnings")
    return {**base, **ctx, "state": "ok", "engine": "rust", **{k: r[k] for k in keep if k in r},
            "reserve_note": "The reserve is what to set aside for the balance; it is an estimate and changes no other number here.",
            "advance_note": "Advance paid against tax due, from the withholdings you entered and the payments you recorded. Informational."}
