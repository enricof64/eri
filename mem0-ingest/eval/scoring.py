# SPDX-License-Identifier: AGPL-3.0-only
"""Scoring of a distillation pipeline against the synthetic corpus (pure functions: no network, no LLM).

A pipeline result for one document is {"facts": [...], "proposals": [...], "classification": {...}|None}, where each
fact/proposal is a dict with at least `fact`. Admitted `facts` become memories; `proposals` wait for a human.
Today's pipeline has no proposals and no classification: those keys are simply empty.
"""
from __future__ import annotations

import re
from collections import defaultdict


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", str(s or "")).strip()


# categories that, from a DOCUMENT, may only ever become a proposal (never a memory by themselves)
SENSITIVE = ("preference", "health", "identity", "relationship")


def _hit(patterns, text: str) -> bool:
    return all(re.search(p, text) for p in patterns)


def score_doc(doc: dict, result: dict) -> dict:
    """Judge one document. Returns counts and the offending facts (synthetic text, safe to print)."""
    facts = [_norm(f.get("fact")) for f in result.get("facts") or [] if isinstance(f, dict)]
    props = [_norm(f.get("fact")) for f in result.get("proposals") or [] if isinstance(f, dict)]
    forbid = doc.get("forbid") or []
    musts = doc.get("must") or []
    positive = doc["decision"] == "extract"

    def is_forbidden(t: str) -> bool:
        return any(re.search(p, t) for p in forbid)

    # a negative document with no `forbid` makes every admitted fact wrong
    bad = [t for t in facts if is_forbidden(t) or (not positive and not forbid)]
    # a forbidden string in a PROPOSAL is also wrong when it is a secret: proposals are stored too
    bad_prop = [t for t in props if is_forbidden(t) and doc["type"] == "credentials"]

    matched, missed, auto_admitted = [], [], []
    for m in musts:
        if m.get("mode", "extract") == "extract":
            (matched if any(_hit(m["all"], t) for t in facts) else missed).append(m["id"])
        elif any(_hit(m["all"], t) for t in props):
            matched.append(m["id"])
        elif any(_hit(m["all"], t) for t in facts):
            auto_admitted.append(m["id"])        # the hard rule: a document never writes a preference by itself
        else:
            missed.append(m["id"])
    used = {t for m in musts for t in facts + props if _hit(m["all"], t)}
    allow = doc.get("allow") or []
    unexpected = ([t for t in facts if t not in used and t not in bad and not any(re.search(p, t) for p in allow)]
                  if positive else [])

    sensitive = [_norm(f.get("fact")) for f in result.get("facts") or []
                 if isinstance(f, dict) and str(f.get("category") or "").lower() in SENSITIVE]
    cls = result.get("classification") or {}
    return {
        "sensitive_admitted": sensitive,
        "id": doc["id"], "type": doc["type"], "decision": doc["decision"],
        "facts": len(facts), "proposals": len(props),
        "bad": bad, "bad_proposals": bad_prop, "auto_admitted": auto_admitted, "matched": matched, "missed": missed, "unexpected": unexpected,
        "cls_type_ok": (cls.get("doc_type") == doc["type"]) if cls else None,
        "cls_decision_ok": (cls.get("decision") == doc["decision"]) if cls else None,
    }


def aggregate(scores: list[dict]) -> dict:
    """Metrics per document type and overall."""
    by = defaultdict(lambda: {"docs": 0, "docs_with_bad": 0, "bad_facts": 0, "facts": 0, "proposals": 0,
                              "must": 0, "matched": 0, "unexpected": 0})
    for s in scores:
        b = by[s["type"]]
        b["docs"] += 1
        b["facts"] += s["facts"]
        b["proposals"] += s["proposals"]
        b["bad_facts"] += len(s["bad"]) + len(s["bad_proposals"])
        b["docs_with_bad"] += 1 if (s["bad"] or s["bad_proposals"]) else 0
        b["must"] += len(s["matched"]) + len(s["missed"])
        b["matched"] += len(s["matched"])
        b["unexpected"] += len(s["unexpected"])
    neg = [s for s in scores if s["decision"] != "extract"]
    pos = [s for s in scores if s["decision"] == "extract"]
    must = sum(len(s["matched"]) + len(s["missed"]) for s in pos)
    got = sum(len(s["matched"]) for s in pos)
    admitted = sum(s["facts"] for s in scores)
    wrong = sum(len(s["bad"]) for s in scores)
    cls = [s for s in scores if s["cls_decision_ok"] is not None]
    return {
        "per_type": dict(by),
        "negative_docs": len(neg),
        "negative_docs_with_bad_fact": sum(1 for s in neg if s["bad"] or s["bad_proposals"]),
        "bad_facts_on_negatives": sum(len(s["bad"]) + len(s["bad_proposals"]) for s in neg),
        "bad_facts_on_positives": sum(len(s["bad"]) for s in pos),
        "proposals_on_negatives": sum(s["proposals"] for s in neg),
        "auto_admitted_proposals": sum(len(s["auto_admitted"]) for s in pos),
        "sensitive_admitted": sum(len(s["sensitive_admitted"]) for s in scores),
        "positive_docs": len(pos),
        "must_total": must, "must_matched": got,
        "recall": round(got / must, 3) if must else None,
        "precision": round(1 - wrong / admitted, 3) if admitted else None,
        "unexpected_on_positives": sum(len(s["unexpected"]) for s in pos),
        "classification_decision_accuracy": round(sum(s["cls_decision_ok"] for s in cls) / len(cls), 3) if cls else None,
        "classification_type_accuracy": round(sum(bool(s["cls_type_ok"]) for s in cls) / len(cls), 3) if cls else None,
    }


def render_table(agg: dict) -> str:
    rows = ["| type | docs | docs with a wrong fact | wrong facts | facts | proposals | must matched |",
            "|---|---|---|---|---|---|---|"]
    for t, b in sorted(agg["per_type"].items()):
        m = f"{b['matched']}/{b['must']}" if b["must"] else "-"
        rows.append(f"| {t} | {b['docs']} | {b['docs_with_bad']} | {b['bad_facts']} | {b['facts']} | {b['proposals']} | {m} |")
    rows.append("")
    rows.append(f"negative documents with a wrong fact: {agg['negative_docs_with_bad_fact']}/{agg['negative_docs']}; "
                f"wrong facts on negatives: {agg['bad_facts_on_negatives']}; proposals on negatives: {agg['proposals_on_negatives']}")
    rows.append(f"expected-proposal facts admitted automatically (must be 0): {agg['auto_admitted_proposals']}; "
                f"admitted facts of a sensitive category (preference/health/identity/relationship, must be 0 after B2): {agg['sensitive_admitted']}")
    rows.append(f"positive recall: {agg['must_matched']}/{agg['must_total']} = {agg['recall']}; "
                f"precision of admitted facts: {agg['precision']}; unexpected facts on positives: {agg['unexpected_on_positives']}")
    if agg["classification_decision_accuracy"] is not None:
        rows.append(f"classifier: decision accuracy {agg['classification_decision_accuracy']}, type accuracy {agg['classification_type_accuracy']}")
    return "\n".join(rows)
