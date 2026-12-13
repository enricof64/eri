# SPDX-License-Identifier: AGPL-3.0-only
"""The household view, read only (SPEC §917): what each adult agreed to share, and nothing else.

Privacy rules (owner decisions of 2026-12-12, D1/D4), enforced by construction:
- sharing is OPT-IN PER PERSON and off by default; turning it off deletes the figures;
- what is shared is TOTALS (assets, liabilities, financial assets) and the joint accounts. A person's spending,
  categories, merchants and movements are never part of the share, so no screen can show them to the other adult;
- who belongs to a household is operator configuration (`households` in the scope file), never self-service;
- a joint account is counted ONCE, and only when every holder in the household agreed.

Pure functions: no store, no network. The routes call them.
"""
from __future__ import annotations

from datetime import date
from typing import Dict, List, Optional, Sequence

from ..native.model import HouseholdShare
from ..scopes import Scopes
from .contract import (Household, HouseholdJoint, HouseholdMember, Meta, NetWorth, Accounts, Source, TotalBasis,
                       TotalLine)

STALE_DAYS = 7


def _total(nw: NetWorth, view: str) -> float:
    return next((t.value for t in nw.totals if t.view == view), 0.0)


def snapshot(person: str, nw: NetWorth, accounts: Accounts, sc: Scopes, currency: str = "EUR") -> HouseholdShare:
    """The person's shareable figures from their OWN reads: personal totals (joint accounts taken out, so they are not
    counted once per holder) and the list of joint accounts they hold."""
    me = (person or "").lower()
    joint: List[Dict] = []
    j_assets = j_liab = j_fin = 0.0
    for a in accounts.accounts:
        c = sc.conti.get(a.id)
        if not a.active or c is None or not c.cointestato or me not in c.titolari:
            continue
        value = abs(a.value)
        joint.append({"id": a.id, "name": a.name, "kind": a.kind, "value": round(value, 2), "holders": list(c.titolari)})
        if a.kind == "loan":
            j_liab += value
        else:
            j_assets += value
            if a.kind == "investment":
                j_fin += value
    total, net, fin = _total(nw, "total"), _total(nw, "net"), _total(nw, "financial")
    liabilities = max(0.0, total - net)
    return HouseholdShare(person=me, include=True, as_of=nw.meta.as_of, currency=currency,
                          assets=round(total - j_assets, 2), liabilities=round(liabilities - j_liab, 2),
                          financial=round(fin - j_fin, 2), joint=joint)


def build(meta: Meta, hid: str, members: Sequence[str], me: str, shares: Dict[str, HouseholdShare],
          today: date) -> Household:
    me = me.lower()
    rows: List[HouseholdMember] = []
    live: Dict[str, HouseholdShare] = {}
    for m in members:
        s = shares.get(m)
        shared = bool(s and s.include)
        row = HouseholdMember(person=m, is_me=(m == me), shared=shared)
        if shared and s.as_of is not None:
            row.total = round(s.assets, 2)
            row.net = round(s.assets - s.liabilities, 2)
            row.financial = round(s.financial, 2)
            row.as_of = s.as_of
            row.stale_days = max(0, (today - s.as_of).days)
            live[m] = s
        elif shared:
            row.waiting = True
        rows.append(row)
    joint_by_id: Dict[str, Dict] = {}
    stamp: Dict[str, date] = {}
    for m, s in live.items():
        for j in s.joint:
            if j["id"] not in joint_by_id or (s.as_of or date.min) > stamp[j["id"]]:
                joint_by_id[j["id"]] = j
                stamp[j["id"]] = s.as_of or date.min
    joints: List[HouseholdJoint] = []
    a = l = f = 0.0
    for jid, j in sorted(joint_by_id.items()):
        holders = [h for h in j["holders"] if h in members]
        agreed = bool(holders) and all(h in live for h in holders)
        joints.append(HouseholdJoint(id=jid, name=j["name"], kind=j["kind"], value=j["value"], holders=holders,
                                     counted=agreed, reason="" if agreed else "not_all_holders_shared"))
        if agreed:
            if j["kind"] == "loan":
                l += j["value"]
            else:
                a += j["value"]
                f += j["value"] if j["kind"] == "investment" else 0.0
    assets = sum(s.assets for s in live.values()) + a
    liab = sum(s.liabilities for s in live.values()) + l
    fin = sum(s.financial for s in live.values()) + f
    inc = [m for m in members if m in live]
    exc = [m for m in members if m not in live]
    note = ("Joint accounts are counted once, only when every holder shares. "
            "Each person's own total is as of the last time they opened ERI Finance.")
    src = "Shared totals of the household"
    day = max((s.as_of for s in live.values() if s.as_of), default=None)

    def line(view: str, v: float, extra: List[str]) -> TotalLine:
        return TotalLine(view=view, value=round(v, 2), basis=TotalBasis(
            includes=inc + [j.name for j in joints if j.counted], excludes=exc + extra, source=src, as_of=day, note=note))
    left = [j.name for j in joints if not j.counted]
    warns = [f"{m.person}: figures are {m.stale_days} days old" for m in rows if m.stale_days and m.stale_days >= STALE_DAYS]
    meta = Meta(provider="eri-household", as_of=today, currency=meta.currency,
                sources=[Source(id="household", label=src, kind="computed", as_of=day)], warnings=warns,
                assumptions=["Only totals are shared; nobody sees another adult's accounts, spending or categories."],
                capabilities={"household": True})
    return Household(meta=meta, household_id=hid, my_sharing=bool(shares.get(me) and shares[me].include), members=rows,
                     totals=[line("total", assets, left), line("net", assets - liab, left),
                             line("financial", fin, left)], joint=joints)
