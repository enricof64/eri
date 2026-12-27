# SPDX-License-Identifier: MPL-2.0
"""`GET /v1/people/{id}/card`: what the call screen and the contact page show about one person, from the CRM only (roadmap C6).

One composite, read-only route, because brain-assist (the phone's caller card) cannot sign for eri-pim and the pass-through
(`/v1/pim`) is off by default. It answers, for a person of the caller's own address book:

* `is_self`: this contact is the owner ("This is me"). The card then carries the names and nothing else: nobody needs a summary,
  a last contact or a commitment list about themselves.
* `name`, `first_name`, `last_name`, `nickname`: both are always sent; which one is the main label is the client's setting.
* `summary`: the stored text (`people_summary`), only while `PEOPLE_SUMMARY_ENABLED` is on; `stale` says its inputs changed since.
  The model is NEVER called from here.
* `last`: the most recent interaction, `{date, kind, source, text, counts}`. `text` is its one-line summary, never a message body
  (`counts` is true for a row of the messaging or mail ingest: the text is then "×3 (↓2 ↑1)", not what was said).
* `important`: `birthday` (`{month_day, in_days, age}`), `relations` (how this person is related to the owner, accepted ones
  only), `commitments` (open, never proposed) and `notes` (those the owner marked `#importante`; sensitive and `to_review` notes
  are never in the answer, the CRM service withholds them and this route filters again).

Everything is nullable or empty when its phase is off in eri-pim, so an older client and a half-configured server both work.
Needs `CRM_BACKEND=pim`. Nothing in the answer is logged.
"""
from __future__ import annotations

import asyncio
from datetime import date, datetime
from typing import Any, Dict, List, Optional

from brain_core.auth.deps import require_actor as any_actor
from fastapi import APIRouter, Depends, HTTPException

from . import people_summary as _sum
from . import pim_client as _pim
from .identity import _guard_service
from .people_signals import days_to_birthday

router = APIRouter()

# "X is <code> of Y" read from the other side ("Y is the <inverse> of X"): the card says what the person IS to the owner
_INVERSE = {"parent": "child", "child": "parent", "grandparent": "grandchild", "grandchild": "grandparent",
            "uncle_aunt": "nibling", "nibling": "uncle_aunt", "parent_in_law": "child_in_law", "child_in_law": "parent_in_law"}


def relation_to_me(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The accepted relations that tie THIS person to the owner, as what this person is to the owner (`code`, `side`).
    The tree lists "X is <is> of <this person>"; a row whose scope is `mine` has the owner as X, so this person is the inverse."""
    out: List[Dict[str, Any]] = []
    for r in rows or []:
        if r.get("source") == "proposed" or r.get("scope") != "mine":
            continue
        code = str(r.get("is") or "")
        out.append({"code": _INVERSE.get(code, code), "side": r.get("side") or None, "term_gender": r.get("term_gender") or None})
    return out


def _when(i: Dict[str, Any]) -> str:
    return str(i.get("occurred_at") or i.get("date") or "")


def last_interaction(rows: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """The newest interaction as `{date, kind, source, text, counts}`; None when there is none."""
    if not rows:
        return None
    r = max(rows, key=lambda i: (_when(i), int(i.get("id") or 0)))
    counts = r.get("source") in _sum._COUNT_SOURCES
    return {"date": str(r.get("date") or _when(r))[:10], "kind": str(r.get("kind") or "") or None, "source": r.get("source"),
            "text": _sum._t(r.get("summary"), 160) or None, "counts": counts,
            "machine": r.get("source") in _sum.MACHINE_SOURCES}


def important_notes(notes: List[Dict[str, Any]]) -> List[str]:
    out = []
    for n in notes or []:
        if _sum.note_is_important(n):
            t = _sum.note_text(n)
            if t:
                out.append(t)
    return out[:_sum.MAX_NOTES]


def build(raw: Dict[str, Any], row: Optional[Dict[str, Any]], today: date, summary_on: bool) -> Dict[str, Any]:
    """The card from the raw answers of eri-pim and the stored summary row. Pure."""
    c = (raw.get("contact") or {}).get("contact") or {}
    out: Dict[str, Any] = {
        "person_id": c.get("id"), "is_self": bool(c.get("is_self")),
        "first_name": c.get("first_name") or None, "last_name": c.get("last_name") or None, "nickname": c.get("nickname") or None,
        "name": " ".join(x for x in (c.get("first_name"), c.get("last_name")) if x) or c.get("complete_name") or None,
        "summary": None, "last": None,
        "important": {"birthday": None, "relations": [], "commitments": [], "notes": []},
    }
    if out["is_self"]:
        return out
    bd = (((c.get("information") or {}).get("dates") or {}).get("birthdate") or {})
    if bd.get("date"):
        d = str(bd["date"])[:10]
        out["important"]["birthday"] = {"month_day": d[5:10], "in_days": days_to_birthday(d, today),
                                        "age": None if bd.get("is_year_unknown") else bd.get("age")}
    out["last"] = last_interaction(raw.get("interactions") or [])
    out["important"]["relations"] = relation_to_me((raw.get("tree") or {}).get("relations") or [])
    out["important"]["commitments"] = [
        {"text": _sum._t(m.get("text"), 160), "due": str(m.get("due") or "")[:10] or None, "direction": m.get("direction")}
        for m in raw.get("commitments") or [] if m.get("status") == "open"][:_sum.MAX_COMMITMENTS]
    out["important"]["notes"] = important_notes((raw.get("contact") or {}).get("notes") or [])
    if summary_on and row and row.get("text"):
        stale = False
        if not row.get("pinned"):
            inputs = _sum.clean_inputs(raw.get("contact") or {}, raw.get("tree") or {}, raw.get("interactions") or [], raw.get("commitments") or [])
            stale = _sum.inputs_hash(inputs) != row.get("inputs_hash")
        out["summary"] = {**_sum.public(row), "stale": stale}
    return out


@router.get("/v1/people/{pid}/card")
async def people_card(pid: int, user_id: str = "", today: Optional[str] = None, act=Depends(any_actor)):
    uid = _guard_service(act, user_id)
    if not _pim.on("crm"):
        raise HTTPException(503, "the person card needs the pim backend (CRM_BACKEND=pim)", headers={"X-Error-Code": "people.pim_required"})
    try:
        day = date.fromisoformat(today) if today else datetime.now().date()
    except ValueError:
        raise HTTPException(422, "today must be YYYY-MM-DD") from None
    raw = await _sum.gather(act, uid, pid)
    row = await asyncio.to_thread(_sum._row, uid, pid) if _sum.on() else None
    return build(raw, row, day, _sum.on())
