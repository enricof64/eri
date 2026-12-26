# SPDX-License-Identifier: MPL-2.0
"""The shared-assets block of the household (SPEC 922.3). A co-owned asset is counted ONCE: the sum of the shares of the owners who agreed
(`FINANCE_ASSETS_HOUSEHOLD_RULE=any`, the default) or, with `all`, only when every owner agreed. An owner who did not agree appears as
«not shared» with no figure. Names, category and the share-weighted value only: no note, document, movement or profitability.
The linked loan needs no rule of its own: a loan is an account of its holder and already follows that holder's consent in their totals."""
from __future__ import annotations

import os
from typing import Any, Dict, List, Optional, Sequence, Set

from ..view import contract as C


def rule(env: Optional[Dict[str, str]] = None) -> str:
    v = ((os.environ if env is None else env).get("FINANCE_ASSETS_HOUSEHOLD_RULE") or "any").strip().lower()
    return "all" if v == "all" else "any"


def block(rows: Sequence[Dict[str, Any]], agreed: Set[str], the_rule: str = "any") -> List[C.HouseholdAsset]:
    out = []
    for a in rows:
        total = a.get("value_total")
        owners, counted = [], 0.0
        everyone = all(p in agreed for p, _ in a["owners"])
        for person, share in a["owners"]:
            ok = person in agreed
            val = round(total * share / 100.0, 2) if ok and total is not None else None
            if val is not None and (the_rule == "any" or everyone):
                counted += val
            owners.append(C.HouseholdAssetOwner(person=person, share_percent=share if ok else None, shared=ok, value=val if (the_rule == "any" or everyone) else None))
        if not any(o.shared for o in owners):
            continue                                            # nobody agreed: the household learns nothing, not even that it exists
        out.append(C.HouseholdAsset(id=a["id"], name=a["name"], category=a["category"], currency=a["currency"], as_of=a.get("as_of"), owners=owners,
                                    counted=round(counted, 2) if total is not None and (the_rule == "any" or everyone) and counted else None))
    return out
