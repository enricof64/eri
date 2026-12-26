# SPDX-License-Identifier: MPL-2.0
"""The tax agents' catalogues (`tax-packs/agents/<CC>/<year>-v<n>.json`, docs/dev/eri-finance-cashflow.md 27.10-27.11) and the candidates they give for an expense.

A catalogue is public law as data: which expense categories may give a deduction or a credit, with the rule reference, the conditions, the evidence checklist, how sure
the research was and its source. This module only READS it and ranks the entries that match an expense's tags. It decides nothing: a candidate is a proposal for a person
to read, it counts for nothing in any number, and nothing here writes."""
from __future__ import annotations

import json
import logging
import re
from typing import Any, Dict, List, Mapping, Optional, Sequence

from . import packs

log = logging.getLogger("finance-agent.tax")
_FILE = re.compile(r"^(\d{4})-v(\d{1,4})\.json$")
RANK = {"unknown": 0, "unverified": 1, "secondary": 2, "verified": 3}
MAX_TAGS = 12


def load(country: str, year: int, env: Optional[Mapping[str, str]] = None) -> Optional[Dict[str, Any]]:
    """The latest version of the catalogue of this country and income year, or None (no folder, no file, or a file that does not read)."""
    base = packs.packs_dir(env)
    if base is None or not re.fullmatch(r"[A-Z]{2}", country):
        return None
    folder = base / "agents" / country
    best = None
    for f in sorted(folder.glob("*.json")) if folder.is_dir() else []:
        m = _FILE.match(f.name)
        if not m or int(m.group(1)) != year:
            continue
        try:
            doc = json.loads(f.read_text(encoding="utf-8"))
            if doc.get("country") != country or doc.get("tax_year") != year or doc.get("version") != int(m.group(2)) or not isinstance(doc.get("catalogue"), list):
                raise ValueError("identity")
        except (OSError, ValueError, AttributeError) as e:
            log.warning("a tax agent catalogue could not be read (%s)", type(e).__name__)
            continue
        if best is None or doc["version"] > best["version"]:
            best = doc
    return best


def entry(doc: Mapping[str, Any], entry_id: str) -> Optional[Dict[str, Any]]:
    return next((e for e in doc.get("catalogue", []) if e.get("id") == entry_id), None)


def clean_tags(tags: Any) -> List[str]:
    if not isinstance(tags, list) or not 1 <= len(tags) <= MAX_TAGS or any(not isinstance(t, str) or not re.fullmatch(r"[a-z][a-z0-9_]{0,63}", t) for t in tags):
        raise ValueError("tags is a short list of expense tags")
    return sorted(set(tags))


def rank(doc: Mapping[str, Any], tags: Sequence[str]) -> List[Dict[str, Any]]:
    """The entries whose `matches` meet the tags, best first: more tags in common, then the surer, then by id (so the order is the same every time)."""
    want = set(tags)
    hits = [(len(want & set(e["matches"])), e) for e in doc.get("catalogue", [])]
    return [e for n, e in sorted(((n, e) for n, e in hits if n), key=lambda x: (-x[0], -RANK.get(x[1]["confidence"], 0), x[1]["id"]))]


def view(doc: Mapping[str, Any], e: Mapping[str, Any], *, evidence_linked: bool) -> Dict[str, Any]:
    """One candidate as the card shows it: the rule and its date, what to check, what evidence is needed, how sure, and whether the estimate can count it."""
    pits = {p["id"]: p for p in doc.get("pitfalls", [])}
    out: Dict[str, Any] = {
        "entry": e["id"], "label": e["label"], "kind": e["kind"], "effect": e["effect"], "confidence": e["confidence"], "source": e["source"],
        "citation": {**e["citation"], "as_of": doc["as_of"], "catalogue_version": doc["version"]},
        "rate": e["rate"], "ceiling": e["ceiling"], "conditions": list(e["conditions"]), "payment": e["payment"],
        "evidence_checklist": list(e["evidence"]), "evidence_linked": bool(evidence_linked), "declaration_ref": e["declaration_ref"], "timing": e["timing"],
        "counts_in_estimate": not e["not_modelled"],
        "pitfalls": [pits[i]["text"] for i in e.get("pitfalls", []) if i in pits]}
    for k in ("pending_law", "alternative_to", "pack_gap"):
        if k in e:
            out[k] = e[k]
    if e["not_modelled"]:
        out["note"] = "The estimate cannot compute this one: if you accept it, it is recorded for your declaration and counts for nothing in the estimate."
    return out


def general_pitfalls(doc: Mapping[str, Any]) -> List[str]:
    return [p["text"] for p in doc.get("pitfalls", []) if p.get("general")]
