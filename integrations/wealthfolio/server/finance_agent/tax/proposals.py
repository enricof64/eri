# SPDX-License-Identifier: MPL-2.0
"""The proposal flow of the tax agent (docs/dev/eri-finance-cashflow.md 27.11): from an expense to «this may be deductible: ...» candidates.

Read only. The agent (or the person) says what the expense is in tags; the catalogue of the person's country returns the candidates, each with the rule citation and its
«as of» date, the conditions to check, the evidence needed and whether a document is linked, how sure the research was, and the effect on the estimate (the engine run
with the item counted as a «what if»: never stored). **Nothing is added here.** Adding is the op `tax_item_propose`, which an agent card may do and which counts for
nothing; confirming is the person's own screen. Every answer says «estimate, not tax advice»; nothing is filed or sent to an authority."""
from __future__ import annotations

from datetime import date
from typing import Any, Dict, List, Mapping, Optional

from . import agentpacks, model as M, service
from .store import TaxStore

MAX_EFFECTS = 5                    # engine runs per request: the first modelled candidates, best first


def clean(a: Mapping[str, Any]) -> Dict[str, Any]:
    """The request of `/cashflow/tax/candidates`, validated. A bad value is a `TaxError` that never echoes it."""
    if set(a) - {"tax_year", "tags", "amount_cents", "paid_on", "evidence_ref", "source_ref"}:
        raise M.TaxError("unknown fields")
    year = M.year_of(a.get("tax_year"))
    try:
        tags = agentpacks.clean_tags(a.get("tags"))
    except ValueError as e:
        raise M.TaxError(str(e)) from None
    paid = M._day(a.get("paid_on", f"{year}-12-31"), "paid_on")
    if paid.year != year:
        raise M.TaxError("paid_on is inside the tax year")
    return {"tax_year": year, "tags": tags, "amount_cents": M._int(a.get("amount_cents"), "amount_cents", 1), "paid_on": paid.isoformat(),
            "evidence_ref": M.opaque(a.get("evidence_ref"), "evidence_ref"), "source_ref": M.opaque(a.get("source_ref"), "source_ref")}


def _delta(base: Mapping[str, Any], alt: Mapping[str, Any]) -> Dict[str, Any]:
    b, a = base["balance_cents"]["expected"], alt["balance_cents"]["expected"]
    lb, la = base["liability_cents"]["expected"], alt["liability_cents"]["expected"]
    return {"balance_delta_cents": a - b, "liability_delta_cents": la - lb, "balance_before_cents": b, "balance_after_cents": a,
            "reading": "a lower balance to pay" if a < b else "a higher balance to pay" if a > b else "no change in the estimate"}


async def candidates(store: TaxStore, person: str, req: Mapping[str, Any], today: date, *, env: Optional[Mapping[str, str]] = None, transport: Any = None) -> Dict[str, Any]:
    year = req["tax_year"]
    out: Dict[str, Any] = {"tax_year": year, "estimate": True, "disclaimer": service.ESTIMATE_NOT_ADVICE, "proposals_only": True,
                           "note": "These are possibilities to read, not decisions. Nothing is added, counted or filed until you confirm an item yourself."}
    profile = await store.profile(person)
    if profile is None:
        return {**out, "state": "needs_profile", "candidates": [], "message": "Tell ERI your tax country and household first."}
    doc = agentpacks.load(profile.country, year, env)
    if doc is None:
        return {**out, "state": "no_catalogue", "candidates": [], "message": "ERI has no tax-agent catalogue for this country and year. You can still add an item yourself."}
    ranked = agentpacks.rank(doc, req["tags"])
    existing = {i.id: i for i in await store.items(person, year)}
    base = await service.read(store, person, year, today, env=env, transport=transport)
    cands: List[Dict[str, Any]] = []
    effects = 0
    for e in ranked:
        c = agentpacks.view(doc, e, evidence_linked=bool(req["evidence_ref"]))
        iid = M.item_id(year, e["kind"], req["amount_cents"], req["paid_on"], req["source_ref"])
        if iid in existing:
            c["already_on_list"] = existing[iid].state
        if e["not_modelled"]:
            c["effect_on_estimate"] = None
        elif base.get("state") != "ok":
            c["effect_on_estimate"] = None
            c["effect_state"] = base.get("state")
        elif effects < MAX_EFFECTS:
            effects += 1
            alt = await service.read(store, person, year, today, env=env, transport=transport, hypothetical=[{"kind": e["kind"], "base_cents": req["amount_cents"], "date": req["paid_on"]}])
            c["effect_on_estimate"] = _delta(base, alt) if alt.get("state") == "ok" else None
            if alt.get("state") != "ok":
                c["effect_state"] = alt.get("state")
        else:
            c["effect_on_estimate"] = None
            c["effect_state"] = "not_computed"
        cands.append(c)
    return {**out, "state": "ok", "country": profile.country, "catalogue": {"version": doc["version"], "as_of": doc["as_of"], "notice": doc["notice"]},
            "candidates": cands, "general_pitfalls": agentpacks.general_pitfalls(doc),
            "how_to_add": "An agent card may propose an item (tax_item_propose with the entry as rule_ref); you confirm it on your own screen."}
