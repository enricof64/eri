# SPDX-License-Identifier: AGPL-3.0-only
"""Beliefs: inferences with a confidence and their evidence, never facts (SPEC 807 M4/M5).

A belief is a memory with `metadata.kind = "belief"`, a `confidence` in [0.1, 0.9], the `evidence_ids` it rests on and
`updated_by = "reflect"`. Rules this module enforces and nothing else may bend:

* it never carries a `fact_key`, so it can never enter fact_key supersession or replace a fact;
* no evidence, no belief (the same rule as insights): a belief whose evidence is gone is deleted;
* a belief about another person is never generated (`about` must be the owner);
* a rejected belief leaves a tombstone (an archived memory tagged `belief-rejected` with the same `belief_key`),
  and the key is never generated again;
* confidence never reaches 1.0: only a person's confirmation turns a belief into a fact, through the proposal path.

Both switches are OFF by default: BRAIN_BELIEFS_ENABLED (recall shows beliefs, the job may write them) and
BRAIN_REFLECT_ENABLED (the nightly reflect step and `reflect: true`). Pure functions, no database, no LLM.
"""
import os
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set

from .insights import normalise_key

KIND = "belief"
UPDATED_BY = "reflect"
TOMBSTONE_TAG = "belief-rejected"
MIN_CONF, MAX_CONF = 0.1, 0.9
MAX_TEXT = 300


def _on(name: str) -> bool:
    return (os.getenv(name) or "0").strip().lower() not in ("", "0", "false", "no", "off")


def enabled() -> bool:
    return _on("BRAIN_BELIEFS_ENABLED")


def reflect_enabled() -> bool:
    return enabled() and _on("BRAIN_REFLECT_ENABLED")


def clamp(conf: Any) -> float:
    try:
        c = float(conf)
    except (TypeError, ValueError):
        c = MIN_CONF
    return round(min(MAX_CONF, max(MIN_CONF, c)), 3)


def initial_confidence(n_evidence: int) -> float:
    """More independent evidence, more confidence; four pieces is the plateau and still far from certain."""
    return clamp(0.3 + 0.15 * min(max(n_evidence, 0), 4))


def update_confidence(conf: Any, support: int = 0, contra: int = 0) -> float:
    """New evidence raises it a little; contradicting evidence lowers it twice as much."""
    return clamp(float(conf) + 0.1 * max(support, 0) - 0.2 * max(contra, 0))


def belief_key(subject: Any) -> str:
    key = normalise_key(subject)
    return key if len(key) >= 3 else ""


def label(meta: Dict[str, Any]) -> str:
    """What recall shows next to a belief: «belief, 3 evidence»."""
    n = len(meta.get("evidence_ids") or [])
    return f"belief, {n} evidence"


def build_belief(subject: Any, text: Any, evidence_ids: Sequence[Any], known_ids: Iterable[str],
                 about: Any = "owner", tombstones: Optional[Set[str]] = None) -> Optional[Dict[str, Any]]:
    """A belief the model proposed, or None when it must not exist (see the rules above)."""
    if str(about or "owner").strip().lower() not in ("owner", "self", "me"):
        return None
    key = belief_key(subject)
    body = " ".join(str(text or "").split())[:MAX_TEXT]
    if not key or not body or key in (tombstones or set()):
        return None
    known = {str(i) for i in known_ids}
    ev = list(dict.fromkeys(str(e) for e in evidence_ids if str(e) in known))
    if not ev:
        return None
    return {"belief_key": key, "text": body, "confidence": initial_confidence(len(ev)), "evidence_ids": ev}


def metadata(b: Dict[str, Any]) -> Dict[str, Any]:
    """The metadata a belief is stored with. Deliberately without `fact_key`."""
    return {"kind": KIND, "belief_key": b["belief_key"], "confidence": clamp(b["confidence"]),
            "evidence_ids": list(b["evidence_ids"]), "updated_by": UPDATED_BY,
            "tags": ["belief", "inferred"], "category": "personal"}


def plan(existing: Sequence[Dict[str, Any]], proposals: Sequence[Dict[str, Any]], live_ids: Iterable[str],
         tombstones: Optional[Set[str]] = None, max_new: int = 5) -> Dict[str, List[Dict[str, Any]]]:
    """What the reflect step does tonight, as data.

    existing:  [{id, belief_key, confidence, evidence_ids}] the beliefs already stored (not tombstones)
    proposals: built beliefs (`build_belief`), optionally with `contra` = how many pieces of evidence contradict it
    live_ids:  ids of the memories that exist now
    Returns {"create": [...], "update": [{id, ...new fields}], "delete": [id, ...]}."""
    live = {str(i) for i in live_ids}
    dead = set(tombstones or ())
    by_key = {e["belief_key"]: e for e in existing}
    out: Dict[str, List[Any]] = {"create": [], "update": [], "delete": []}
    for e in existing:
        if e["belief_key"] in dead or not (set(map(str, e.get("evidence_ids") or [])) & live):
            out["delete"].append(e["id"])             # rejected, or its evidence is gone
    gone = set(out["delete"])
    for p in proposals:
        if p["belief_key"] in dead:
            continue
        cur = by_key.get(p["belief_key"])
        if cur is None:
            if len(out["create"]) < max_new:
                out["create"].append({k: p[k] for k in ("belief_key", "text", "confidence", "evidence_ids")})
        elif cur["id"] not in gone:
            old = set(map(str, cur.get("evidence_ids") or []))
            new = [e for e in p["evidence_ids"] if e not in old]
            contra = int(p.get("contra") or 0)
            conf = update_confidence(cur.get("confidence", MIN_CONF), support=len(new), contra=contra)
            if new or contra or p["text"] != cur.get("text", p["text"]):
                ev = [e for e in dict.fromkeys(list(map(str, cur.get("evidence_ids") or [])) + p["evidence_ids"])
                      if e in live]
                out["update"].append({"id": cur["id"], "belief_key": cur["belief_key"], "text": p["text"],
                                      "confidence": conf, "evidence_ids": ev})
    return out
