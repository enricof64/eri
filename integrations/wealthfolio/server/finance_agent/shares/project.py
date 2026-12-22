# SPDX-License-Identifier: MPL-2.0
"""What each party may read: the ONE place that decides visibility. Pure. The store hands a party the rows of an item; this module turns them into
the body that party is allowed to see, or `None` (the route answers 404, never 403, so existence is not revealed).

Access levels, from the person's own rows:
  owner       everything: every row (an external label is flagged `third_party`), the totals, every flow with all its parts, the audit.
  full        an accepted holder the owner granted `visibility = all`: the holders and their percentages, the totals, their own flow parts.
  own         an accepted holder: the item's name, kind, currency, status, the published totals, THEIR share (all its versions), the sum of the others as one
              number, and only THEIR part of each flow. No name, no label, no other percentage.
  invitation  a proposal not answered yet: the name, the kind, the currency, who proposed it and the proposed share. No total, no other holder, no flow.
  ended       they left or the owner ended their share: their own rows and, up to the day it ended, the totals and their flow parts.
  (none)      a stranger, a declined proposal, a person who left the server: nothing.
Money leaves as floats of whole cents; a share as a float percent (the exact fraction stays inside)."""
from __future__ import annotations

from datetime import date
from fractions import Fraction
from typing import Any, Dict, List, Optional, Sequence

from . import calc
from .machine import weights_at
from .model import HOLDING, Bundle, Share, key_of, live, pct


def access(b: Bundle, person: str, today: date) -> Optional[str]:
    if b.item.owner == person:
        return "owner"
    mine = [s for s in b.shares if s.person == person]
    held = [s for s in mine if s.state == "accepted" and (s.valid_to is None or today < s.valid_to)]
    if held:
        return "full" if any(s.visibility == "all" and live(s, today) for s in held) else "own"
    if any(s.state == "proposed" for s in mine):
        return "invitation"
    if any(s.state in ("accepted", "revoked") for s in mine):
        return "ended"
    return None


def _end(b: Bundle, person: str) -> Optional[date]:
    """The day the person's last row ended, when they have none open."""
    mine = [s for s in b.shares if s.person == person and s.state in ("accepted", "revoked")]
    if not mine or any(s.state == "accepted" and s.valid_to is None for s in mine):
        return None
    return max(s.valid_to or s.valid_from for s in mine)


def _row(b: Bundle, s: Share, third_party_label: bool = True) -> Dict[str, Any]:
    d: Dict[str, Any] = {"id": s.id, "holder": "eri_person" if s.holder_kind == "brain_person" else "external", "state": s.state,
                         "percent": calc.pct_float(pct(b.item, s)), "valid_from": s.valid_from.isoformat(),
                         "valid_to": s.valid_to.isoformat() if s.valid_to else None, "visibility": s.visibility}
    if s.units is not None:
        d["units"] = float(s.units)
    if s.holder_kind == "brain_person":
        d["person"] = s.person or "former member"
    else:
        d["label"] = s.label or ""
        d["third_party"] = True                       # owner-asserted: the person is not on this server and never agreed
    return d


def latest_total(b: Bundle, today: date, until: Optional[date] = None) -> Optional[Any]:
    vs = [v for v in b.values if v.on_date <= today and (until is None or v.on_date < until)]
    return max(vs, key=lambda v: v.on_date) if vs else None


def part_of(b: Bundle, person: str, today: date) -> Optional[Dict[str, Any]]:
    """The person's share of the latest published total, by the exact split of the WHOLE item (the parts always add up to the total)."""
    v = latest_total(b, today)
    key = "p:" + person
    w = weights_at_shares(b, today)
    if v is None or key not in dict(w):
        return None
    got = calc.allocate(v.cents, w)
    return {"amount": calc.money(got[key]), "as_of": v.on_date.isoformat(), "percent": calc.pct_float(dict(w)[key])}


def weights_at_shares(b: Bundle, d: date) -> List:
    """The SHARES (never the flow rule) that hold at `d`: what an item is worth to each holder."""
    return sorted((key_of(b.shares, s), pct(b.item, s)) for s in b.shares if s.state in HOLDING and live(s, d))


def project(b: Bundle, person: str, today: date) -> Optional[Dict[str, Any]]:
    lvl = access(b, person, today)
    if lvl is None:
        return None
    it = b.item
    mine = sorted((s for s in b.shares if s.person == person), key=lambda s: (s.valid_from, s.id))
    out: Dict[str, Any] = {"id": it.id, "label": it.label, "kind": it.kind, "currency": it.currency, "status": it.status,
                           "freeze_reason": it.freeze_reason, "access": lvl, "role": "owner" if lvl == "owner" else "holder"}
    if lvl == "invitation":
        out.update({"proposed_by": it.owner, "my_shares": [_row(b, s) for s in mine if s.state == "proposed"], "total": None, "flows": []})
        out["status"], out["freeze_reason"] = "", ""             # a pending invitation shows the name and the share, not the item's life
        return out
    until = _end(b, person) if lvl == "ended" else None
    tot = latest_total(b, today, until)
    out["total"] = {"amount": calc.money(tot.cents), "as_of": tot.on_date.isoformat()} if tot else None
    out["series"] = [{"on_date": v.on_date.isoformat(), "amount": calc.money(v.cents)} for v in sorted(b.values, key=lambda v: v.on_date)
                     if v.on_date <= today and (until is None or v.on_date < until)]
    if lvl == "owner":
        rows = sorted(b.shares, key=lambda s: (s.valid_from, s.id))
        out["shares"] = [_row(b, s) for s in rows]
        live_pct = [pct(it, s) for s in b.shares if s.state in HOLDING and live(s, today)]
        out["unlisted_percent"] = calc.pct_float(calc.unlisted(live_pct))
        out["flags"] = {"has_external": any(s.holder_kind == "external" and s.state in HOLDING and live(s, today) for s in b.shares),
                        "counterpart_left": any(s.state == "revoked" and s.person not in (None, it.owner) for s in b.shares),
                        "pending": sum(1 for s in b.shares if s.state == "proposed"),
                        "owner_left": it.freeze_reason == "departed"}
        out["rules"] = [{"valid_from": r.valid_from.isoformat(), "parts": {k: calc.pct_float(v) for k, v in sorted(r.parts.items())}} for r in sorted(b.rules, key=lambda r: r.valid_from)]
        out["flows"] = [{"id": f.id, "on_date": f.on_date.isoformat(), "kind": f.kind, "amount": calc.money(f.cents),
                         "parts": {k: calc.money(v) for k, v in sorted(f.parts.items())}} for f in sorted(b.flows, key=lambda f: (f.on_date, f.id))]
        out["audit"] = [{"actor": a.actor, "action": a.action, "on": a.on.isoformat() if a.on else None} for a in b.audit]
        out["my_value"] = part_of(b, person, today)
        return out
    out["proposed_by"] = it.owner
    out["my_shares"] = [_row(b, s) for s in mine if s.state in ("accepted", "revoked", "proposed")]
    out["pending"] = any(s.state == "proposed" for s in mine)
    if lvl == "ended":
        out["my_value"] = None
    else:
        out["my_value"] = part_of(b, person, today)
    mykey = "p:" + person
    others = [pct(it, s) for s in b.shares if s.state in HOLDING and live(s, today) and key_of(b.shares, s) != mykey]
    if lvl in ("own", "full"):
        out["others_percent"] = calc.pct_float(sum(others, Fraction(0)))
    if lvl == "full":
        out["shares"] = [_row(b, s) for s in sorted(b.shares, key=lambda s: (s.valid_from, s.id)) if s.state in HOLDING]
    mine_keys = mykey
    cut = until
    out["flows"] = [{"id": f.id, "on_date": f.on_date.isoformat(), "kind": f.kind, "my_part": calc.money(f.parts[mine_keys])}
                    for f in sorted(b.flows, key=lambda f: (f.on_date, f.id)) if mine_keys in f.parts and (cut is None or f.on_date < cut)]
    return out


def summary(person: str, bundles: Sequence[Bundle], today: date) -> Dict[str, Any]:
    """The person's own figures from every item they hold. Per currency, never summed across currencies. An item whose line is already in
    the person's own books (`local_ref`) is NOT added: it is reported as an adjustment (keep `percent` of that line), so nothing counts twice.
    An item with no published total is named under `missing`, never counted as zero. Frozen items still count and say so."""
    lines: List[Dict[str, Any]] = []
    adjustments: List[Dict[str, Any]] = []
    missing: List[str] = []
    totals: Dict[str, Dict[str, int]] = {}
    for b in bundles:
        mykey = "p:" + person
        mine = next((s for s in b.shares if s.person == person and s.state == "accepted" and live(s, today)), None)
        if mine is None:
            continue
        frozen = b.item.status == "frozen"
        if mine.local_ref_kind:
            adjustments.append({"item_id": b.item.id, "ref_kind": mine.local_ref_kind, "ref_id": mine.local_ref_id,
                                "keep_percent": calc.pct_float(pct(b.item, mine)), "frozen": frozen})
            continue
        v = latest_total(b, today)
        if v is None:
            missing.append(b.item.id)
            continue
        part = calc.allocate(v.cents, weights_at_shares(b, today))[mykey]
        side = "liability" if b.item.kind == "liability" else "asset"
        lines.append({"item_id": b.item.id, "label": b.item.label, "kind": b.item.kind, "currency": b.item.currency, "side": side,
                      "amount": calc.money(part), "as_of": v.on_date.isoformat(), "percent": calc.pct_float(pct(b.item, mine)), "frozen": frozen})
        t = totals.setdefault(b.item.currency, {"asset": 0, "liability": 0})
        t[side] += part
    return {"lines": sorted(lines, key=lambda l: l["item_id"]), "adjustments": sorted(adjustments, key=lambda a: a["item_id"]), "missing": sorted(missing),
            "totals": [{"currency": c, "assets": calc.money(t["asset"]), "liabilities": calc.money(t["liability"]), "net": calc.money(t["asset"] - t["liability"])}
                       for c, t in sorted(totals.items())]}


def family(members: Sequence[str], consented: Sequence[str], per_person: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    """The household's block for shared items: TOTALS only. A member who did not consent has NO figure (`totals` is None, not zero) and is named under
    `excludes`; a consenting member contributes only their own share of each item, so an item split between two members adds up to the item once, never twice.
    No label, no item id, no counterpart is part of the body."""
    rows, per_cur = [], {}
    for m in members:
        ok = m in consented
        t = per_person.get(m, {}).get("totals", []) if ok else None
        rows.append({"person": m, "shared": ok, "totals": t})
        for x in t or []:
            c = per_cur.setdefault(x["currency"], {"assets": 0.0, "liabilities": 0.0})
            c["assets"] = round(c["assets"] + x["assets"], 2)
            c["liabilities"] = round(c["liabilities"] + x["liabilities"], 2)
    return {"members": rows, "totals": [{"currency": c, "assets": v["assets"], "liabilities": v["liabilities"], "net": round(v["assets"] - v["liabilities"], 2)}
                                        for c, v in sorted(per_cur.items())],
            "excludes": [m for m in members if m not in consented]}
