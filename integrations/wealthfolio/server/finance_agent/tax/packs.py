# SPDX-License-Identifier: MPL-2.0
"""The parameter packs as the engine wants them: documents in the request (the engine reads no file), plus the override layer (docs 27.2, 28).

* Shipped packs are public law as data (`tax-packs/<CC>/<year>-v<n>.json`), read from `FINANCE_TAX_PACKS_DIR` (the image has them at `/app/tax-packs`).
* A person's **custom set** is a copy of the shipped pack with the person's own numbers written over the rules they changed, `origin: custom`, an OPAQUE owner,
  and every confidence it could claim brought down to `unverified` (the engine refuses a custom set that claims better). It REPLACES the shipped pack for that person
  (`use_custom`): the engine never merges per field, so the merge happens here, visibly, and every change is reported back as applied or not applied.
* A country with no shipped pack is served by a custom flat-tax set, if the person wrote one; otherwise the engine answers `no_pack`. Nothing is ever guessed."""
from __future__ import annotations

import copy
import json
import logging
import os
import re
from datetime import date
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from .model import FLAT_KEY, Override, owner_key

log = logging.getLogger("finance-agent.tax")
_FILE = re.compile(r"^(\d{4})-v(\d{1,4})\.json$")
MAX_PACK_BYTES = 1_000_000


def packs_dir(env: Optional[Mapping[str, str]] = None, here: Optional[Path] = None) -> Optional[Path]:
    """`FINANCE_TAX_PACKS_DIR`, else `/app/tax-packs` (the image), else the checkout's `tax-packs/` (a developer running the tests). None when there is none.
    `here` is this file's path (injectable: in the image it is `/app/finance_agent/tax/packs.py`, which has no fifth parent, and a missing one must not raise)."""
    e = os.environ if env is None else env
    given = (e.get("FINANCE_TAX_PACKS_DIR") or "").strip()
    if given:
        cands = [Path(given)]
    else:
        up = (here or Path(__file__)).resolve().parents
        cands = [Path("/app/tax-packs")] + ([up[5] / "tax-packs"] if len(up) > 5 else [])
    return next((p for p in cands if p.is_dir()), None)


def shipped(country: str, year: int, env: Optional[Mapping[str, str]] = None) -> List[Dict[str, Any]]:
    """Every version of the shipped pack of this country and income year, oldest first. A file that does not read or does not belong is skipped, loudly in the log
    (the engine is the validator: here we only refuse what we could not even parse)."""
    base = packs_dir(env)
    if base is None or not re.fullmatch(r"[A-Z]{2}", country):
        return []
    out: List[Tuple[int, Dict[str, Any]]] = []
    folder = base / country
    if not folder.is_dir():
        return []
    for f in sorted(folder.glob("*.json")):
        m = _FILE.match(f.name)
        if not m or int(m.group(1)) != year:
            continue
        try:
            if f.stat().st_size > MAX_PACK_BYTES:
                raise ValueError("too big")
            doc = json.loads(f.read_text(encoding="utf-8"))
            if doc.get("country") != country or doc.get("tax_year") != year or doc.get("version") != int(m.group(2)):
                raise ValueError("identity")
        except (OSError, ValueError, AttributeError) as e:
            log.warning("a tax pack could not be read (%s)", type(e).__name__)
            continue
        out.append((int(m.group(2)), doc))
    return [d for _, d in sorted(out, key=lambda x: x[0])]


def known_kinds(pack: Mapping[str, Any]) -> List[str]:
    """The `kind`s a declared item can have in this pack: the bases its reliefs read (a base that the estimate computes itself is not one)."""
    computed = {"taxable_income", "reference_income", "gross_tax"}
    kinds = set()
    for r in pack.get("rules", []):
        rule = r.get("rule", {})
        if rule.get("primitive") == "relief" and isinstance(rule.get("base"), str) and rule["base"] not in computed:
            kinds.add(rule["base"])
    return sorted(kinds)


_STEP = re.compile(r"^([a-z0-9_]+)(?:\[(\d+)\]\.([a-z0-9_]+))?$")


def _set(rule: Dict[str, Any], path: str, value: int) -> bool:
    """Writes `value` where `path` (`rate_bp`, `brackets[1].rate_bp`) already holds a whole number. Nothing is created: a field the rule does not have is not applied."""
    m = _STEP.match(path)
    if not m:
        return False
    head, idx, tail = m.groups()
    node: Any = rule
    if idx is None:
        cur = node.get(head)
        if isinstance(cur, bool) or not isinstance(cur, int):
            return False                     # absent, nested or a list of dated periods: not a number to overwrite
        node[head] = value
        return True
    lst = node.get(head)
    if not isinstance(lst, list) or int(idx) >= len(lst) or not isinstance(lst[int(idx)], dict):
        return False
    cur = lst[int(idx)].get(tail)
    if isinstance(cur, bool) or not isinstance(cur, int):
        return False
    lst[int(idx)][tail] = value
    return True


def custom_set(base: Optional[Mapping[str, Any]], overrides: Sequence[Override], flat_currency: str, person: str, country: str, year: int, today: date,
               ) -> Tuple[Optional[Dict[str, Any]], List[Dict[str, Any]]]:
    """`(the person's custom document or None, [{rule, field, applied}])`. With a shipped pack `base`, its rules carry the overrides; without one, the flat-tax
    override rows make a flat-tax set; with neither, None (the engine will say `no_pack`)."""
    rules = [o for o in overrides if o.rule_id != FLAT_KEY]
    flat = {o.field: o for o in overrides if o.rule_id == FLAT_KEY}
    report: List[Dict[str, Any]] = []
    if base is not None:
        doc = copy.deepcopy(dict(base))
        by_id = {r["id"]: r for r in doc.get("rules", [])}
        for o in rules:
            r = by_id.get(o.rule_id)
            ok = bool(r) and _set(r["rule"], o.field, o.value)
            report.append({"rule": o.rule_id, "field": o.field, "applied": ok})
        changed = {o.rule_id for o in rules}
        for r in doc.get("rules", []):
            if r.get("confidence") in ("verified", "secondary") or r["id"] in changed:
                r["confidence"] = "unverified"           # a custom set claims nothing it has not been given a source for; a rule the person set is theirs: the engine skips an `unknown` one
        doc.update({"origin": "custom", "owner": owner_key(person), "as_of": today.isoformat()})
        doc["sources"] = doc.get("sources", [])
        return (doc if rules else None), report
    if "rate_bp" in flat:
        report = [{"rule": FLAT_KEY, "field": f, "applied": True} for f in sorted(flat)]
        return {"schema": "eri.fiscale.pack/1", "country": country, "tax_year": year, "version": 1, "as_of": today.isoformat(), "origin": "custom",
                "owner": owner_key(person), "currency": flat_currency or "XXX", "sources": [], "mode": "flat_tax",
                "flat_tax": {"rate_bp": flat["rate_bp"].value, "allowance_cents": flat["allowance_cents"].value if "allowance_cents" in flat else 0}}, report
    return None, report
