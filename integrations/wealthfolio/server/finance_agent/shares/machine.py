# SPDX-License-Identifier: MPL-2.0
"""The state machine of a shared item. PURE: it takes a `Bundle` (the rows of ONE item), the actor and today, mutates that bundle and returns what it
created. Both stores load a bundle (Postgres under a row lock), call one of these, and write the bundle back, so the rules live in one place.

Consent (ERI counterparts): proposed -> accepted | declined; accepted -> revoked (by either side). A change of an accepted share is a NEW proposal
that replaces the old row only when accepted: the owner never moves the other person's share alone. External counterparts have no consent: the owner
asserts them (`asserted`) and every report flags that. A holder can always leave (revoke), also on a frozen item.
Errors are the stable codes of `model`; nothing here puts a name, a label, a percentage or an amount in one."""
from __future__ import annotations

import hashlib
from datetime import date
from fractions import Fraction
from typing import Dict, List, Optional, Sequence, Tuple

from . import calc
from .model import (CAPACITY, CONFLICT, COUNTING, FORBIDDEN, FREEZE_REASONS, FROZEN, HOLDING, INVALID, KINDS, FLOW_KINDS, NOT_FOUND, PENDING, REFS,
                    Audit, Bundle, Flow, Item, Rule, Share, ShareError, Value, ValueProposal, key_of, live, new_id, pct)


def _log(b: Bundle, actor: str, action: str, today: date, share_id: str = "") -> None:
    b.audit.append(Audit(b.item.id, actor, action, share_id, today))


def _share(b: Bundle, share_id: str) -> Share:
    s = next((x for x in b.shares if x.id == share_id), None)
    if s is None:
        raise ShareError(NOT_FOUND)
    return s


def _owner_only(b: Bundle, actor: str) -> None:
    if b.item.owner != actor:
        raise ShareError(NOT_FOUND if not any(s.person == actor for s in b.shares) else FORBIDDEN)


def _writable(b: Bundle) -> None:
    if b.item.status != "active":
        raise ShareError(FROZEN)


def is_party(b: Bundle, person: str) -> bool:
    return b.item.owner == person or any(s.person == person for s in b.shares)


# ── capacity: the sum of the shares never goes above 100 at any date ────────

def _effective(b: Bundle, d: date, extra: Optional[Share] = None) -> List[Share]:
    """The rows that reserve room at `d`. A PENDING change and the row it replaces both reserve room only as the LARGER of the two (a reduction frees
    nothing until it is accepted, so a decline can never leave the item above 100); an immediate change (the owner's own, an external holder) replaces it."""
    cands = [s for s in b.shares if s.state in COUNTING and live(s, d) and (extra is None or s.id != extra.id)]
    if extra is not None and extra.state in COUNTING and live(extra, d):
        cands.append(extra)
    drop = set()
    for p in cands:
        q = next((x for x in cands if x.id == p.supersedes), None) if p.supersedes else None
        if q is not None:
            drop.add((q.id if pct(b.item, p) >= pct(b.item, q) else p.id) if p.state == "proposed" else q.id)
    return [s for s in cands if s.id not in drop]


def check_capacity(b: Bundle, cand: Share) -> None:
    """Σ percent <= 100 at the start of the candidate and at every later date a row starts or ends inside its life. Exact (Fractions)."""
    bps = {cand.valid_from} | {s.valid_from for s in b.shares if s.valid_from > cand.valid_from and (cand.valid_to is None or s.valid_from < cand.valid_to)}
    for d in sorted(bps):
        rows = _effective(b, d, cand)
        if not calc.total_ok(pct(b.item, r) for r in rows):
            raise ShareError(CAPACITY)


# ── items ───────────────────────────────────────────────────────────────────

def create_item(owner: str, item_id: str, kind: str, label: str, currency: str, today: date, percent: Optional[Fraction] = None,
                units: Optional[Fraction] = None, units_total: Optional[Fraction] = None) -> Bundle:
    if kind not in KINDS or not label.strip() or (percent is None) == (units is None):
        raise ShareError(INVALID)
    if units is not None and (units_total is None or units > units_total):
        raise ShareError(INVALID)
    if units is None and units_total is not None:
        pass                                              # a denominator without a quota is allowed: others may hold quotas
    b = Bundle(Item(item_id, owner, kind, label.strip(), currency, today, units_total))
    own = Share(item_id + "_s0", item_id, "brain_person", "accepted", today, owner, person=owner, percent=percent, units=units, decided_on=today)
    check_capacity(b, own)
    b.shares.append(own)
    _log(b, owner, "item_create", today, own.id)
    return b


def add_value(b: Bundle, actor: str, on_date: date, cents: int, today: date) -> bool:
    """Append-only, one total per day. The same day with the same amount is a no-op (idempotent); with another amount it is a conflict."""
    _owner_only(b, actor)
    _writable(b)
    if on_date > today:
        raise ShareError(INVALID)
    same = next((v for v in b.values if v.on_date == on_date), None)
    if same is not None:
        if same.cents == cents:
            return False
        raise ShareError(CONFLICT)
    b.values.append(Value(b.item.id, on_date, cents, actor))
    _log(b, actor, "value_add", today)
    return True


# ── shares ──────────────────────────────────────────────────────────────────

def _current(b: Bundle, key: str, d: date) -> Optional[Share]:
    return next((s for s in b.shares if s.state in HOLDING and live(s, d) and key_of(b.shares, s) == key), None)


def propose(b: Bundle, actor: str, today: date, valid_from: date, *, person: Optional[str] = None, holder: str = "", label: Optional[str] = None,
            percent: Optional[Fraction] = None, units: Optional[Fraction] = None, share_id: Optional[str] = None) -> Share:
    """The owner records a share. `person` set: an ERI counterpart (a proposal, `proposed`, until they accept); the owner themselves: immediate;
    `person` empty: an external counterpart (`asserted`, flagged in every report). `holder` names the holder key of an existing external share
    to change (`x:<id>`); an ERI holder is found by `person`. A change closes the old row at `valid_from` (immediately for owner and external,
    when accepted for another person)."""
    _owner_only(b, actor)
    if share_id and any(s.id == share_id for s in b.shares):
        return next(s for s in b.shares if s.id == share_id)          # idempotent: the same frozen id
    _writable(b)
    if (percent is None) == (units is None):
        raise ShareError(INVALID)
    if units is not None and (b.item.units_total is None or units > b.item.units_total):
        raise ShareError(INVALID)
    if person is not None:
        if label:
            raise ShareError(INVALID)
        key = "p:" + person
    else:
        key = holder if holder.startswith("x:") else ""
        if holder and not key:
            raise ShareError(INVALID)
    cur = _current(b, key, valid_from) if key else None
    if person is not None and any(s.state == "proposed" and s.person == person for s in b.shares):
        raise ShareError(PENDING)
    if cur is not None and valid_from <= cur.valid_from:
        raise ShareError(INVALID)
    if person is None and holder and cur is None:
        raise ShareError(NOT_FOUND)
    state = "asserted" if person is None else ("accepted" if person == actor else "proposed")
    new = Share(share_id or new_id("sh"), b.item.id, "brain_person" if person is not None else "external", state, valid_from, actor, person=person,
                label=(label or "").strip()[:80] or None, percent=percent, units=units, supersedes=cur.id if cur is not None else "",
                decided_on=today if state != "proposed" else None)
    if new.state == "asserted" and cur is not None:
        new.label = new.label or cur.label                  # a change keeps the label unless a new one is given
    check_capacity(b, new)
    if new.state in HOLDING and cur is not None:
        cur.valid_to = valid_from
    b.shares.append(new)
    _log(b, actor, "share_" + new.state, today, new.id)
    return new


def respond(b: Bundle, actor: str, share_id: str, accept: bool, today: date) -> Share:
    s = next((x for x in b.shares if x.id == share_id), None)
    if s is None or actor != (b.item.owner if s.proposed_by == s.person else s.person):     # the OTHER side answers: never the proposer
        raise ShareError(NOT_FOUND)
    if s.state in ("accepted", "declined") and s.state == ("accepted" if accept else "declined"):
        return s                                          # idempotent
    if s.state != "proposed":
        raise ShareError(CONFLICT)
    if accept:
        _writable(b)
        old = next((x for x in b.shares if x.id == s.supersedes), None)
        if old is not None and (old.valid_to is None or old.valid_to > s.valid_from):
            old.valid_to = max(old.valid_from, s.valid_from)
        check_capacity(b, s)                              # as a proposal: the old row is already closed
        s.state, s.decided_on = "accepted", today
        _log(b, actor, "share_accepted", today, s.id)
    else:
        s.state, s.decided_on = "declined", today
        _log(b, actor, "share_declined", today, s.id)
    return s


def request_change(b: Bundle, actor: str, today: date, valid_from: date, *, percent: Optional[Fraction] = None, units: Optional[Fraction] = None,
                   share_id: Optional[str] = None) -> Share:
    """A holder proposes a change of THEIR OWN share; the author accepts or declines it (the same machine, the other direction). The accepted share holds until then."""
    if share_id and any(s.id == share_id for s in b.shares):
        return next(s for s in b.shares if s.id == share_id)
    _writable(b)
    cur = next((s for s in b.shares if s.person == actor and s.state == "accepted" and live(s, today)), None)
    if cur is None or actor == b.item.owner:
        raise ShareError(NOT_FOUND if cur is None else FORBIDDEN)
    if (percent is None) == (units is None) or valid_from <= cur.valid_from or (units is not None and (b.item.units_total is None or units > b.item.units_total)):
        raise ShareError(INVALID)
    if any(s.state == "proposed" and s.person == actor for s in b.shares):
        raise ShareError(PENDING)
    new = Share(share_id or new_id("sh"), b.item.id, "brain_person", "proposed", valid_from, actor, person=actor, percent=percent, units=units, supersedes=cur.id)
    check_capacity(b, new)
    b.shares.append(new)
    _log(b, actor, "share_requested", today, new.id)
    return new


def propose_value(b: Bundle, actor: str, on_date: date, cents: int, today: date, proposal_id: Optional[str] = None) -> ValueProposal:
    """A holder proposes a new total; the author accepts or rejects it. Until then the accepted total is the one everybody reads."""
    if proposal_id and any(p.id == proposal_id for p in b.proposals):
        return next(p for p in b.proposals if p.id == proposal_id)
    _writable(b)
    if not any(s.person == actor and s.state == "accepted" and live(s, today) for s in b.shares) or actor == b.item.owner:
        raise ShareError(NOT_FOUND if actor != b.item.owner else FORBIDDEN)
    if on_date > today:
        raise ShareError(INVALID)
    if any(v.on_date == on_date for v in b.values):
        raise ShareError(CONFLICT)
    if any(p.state == "proposed" for p in b.proposals):
        raise ShareError(PENDING)
    p = ValueProposal(proposal_id or new_id("vp"), b.item.id, on_date, cents, actor)
    b.proposals.append(p)
    _log(b, actor, "value_proposed", today)
    return p


def respond_value(b: Bundle, actor: str, proposal_id: str, accept: bool, today: date) -> ValueProposal:
    _owner_only(b, actor)
    p = next((x for x in b.proposals if x.id == proposal_id), None)
    if p is None:
        raise ShareError(NOT_FOUND)
    if p.state != "proposed":
        if p.state == ("accepted" if accept else "rejected"):
            return p
        raise ShareError(CONFLICT)
    if accept:
        _writable(b)
        if any(v.on_date == p.on_date for v in b.values):
            raise ShareError(CONFLICT)
        b.values.append(Value(b.item.id, p.on_date, p.cents, p.proposed_by))
    p.state, p.decided_on = ("accepted" if accept else "rejected"), today
    _log(b, actor, "value_accepted" if accept else "value_rejected", today)
    return p


def revoke(b: Bundle, actor: str, share_id: str, today: date) -> Share:
    """The holder leaves, or the owner ends a share (an ERI counterpart's or an external one). The owner's own row cannot be revoked.
    Never blocked by a freeze: withdrawing consent is not something a dispute can hold hostage."""
    s = _share(b, share_id)
    is_owner = b.item.owner == actor
    if not (is_owner or s.person == actor):
        raise ShareError(NOT_FOUND)
    if s.person == b.item.owner and s.holder_kind == "brain_person":
        raise ShareError(FORBIDDEN)
    if s.state in ("revoked", "declined", "left"):
        return s                                          # idempotent
    s.state = "revoked"
    s.valid_to = max(s.valid_from, min(today, s.valid_to) if s.valid_to else today)
    s.decided_on = today
    for p in b.shares:                                    # a pending proposal that was to replace it dies with it
        if p.state == "proposed" and p.supersedes == s.id:
            p.state, p.decided_on = "revoked", today
    _log(b, actor, "share_revoked", today, s.id)
    return s


def set_visibility(b: Bundle, actor: str, share_id: str, visibility: str, today: date) -> Share:
    _owner_only(b, actor)
    _writable(b)
    s = _share(b, share_id)
    if visibility not in ("own", "all") or s.person is None:
        raise ShareError(INVALID)
    if s.visibility != visibility:
        s.visibility = visibility
        _log(b, actor, "visibility_" + visibility, today, s.id)
    return s


def link_local(b: Bundle, actor: str, share_id: str, ref_kind: str, ref_id: str, today: date, taken: bool = False) -> Share:
    """The HOLDER says which line of their own books carries the whole item, so a net worth can scale it to their share instead of counting it twice."""
    s = next((x for x in b.shares if x.id == share_id and x.person == actor), None)
    if s is None:
        raise ShareError(NOT_FOUND)
    if s.state not in HOLDING:
        raise ShareError(CONFLICT)
    if ref_kind not in REFS + ("",) or (ref_kind == "") != (ref_id == "") or len(ref_id) > 100:
        raise ShareError(INVALID)
    if taken and ref_kind:
        raise ShareError("finance.share_ref_taken")
    s.local_ref_kind, s.local_ref_id = ref_kind, ref_id
    _log(b, actor, "local_ref", today, s.id)
    return s


# ── freeze, departure ───────────────────────────────────────────────────────

def freeze(b: Bundle, actor: str, reason: str, today: date) -> None:
    """Any party (the owner or an accepted holder) freezes the item for a dispute or a death: nothing is written to it until it is unfrozen."""
    if reason not in FREEZE_REASONS[:2]:
        raise ShareError(INVALID)
    if not (b.item.owner == actor or any(s.person == actor and s.state == "accepted" and live(s, today) for s in b.shares)):
        raise ShareError(NOT_FOUND)
    if b.item.status == "frozen":
        return
    b.item.status, b.item.freeze_reason, b.item.frozen_by = "frozen", reason, actor
    _log(b, actor, "freeze_" + reason, today)


def unfreeze(b: Bundle, actor: str, today: date) -> None:
    """By whoever froze it; by the owner when the freezer is no longer a party (revoked or left)."""
    if not is_party(b, actor):
        raise ShareError(NOT_FOUND)
    if b.item.status != "frozen":
        return
    freezer_active = any(s.person == b.item.frozen_by and s.state == "accepted" and live(s, today) for s in b.shares) or b.item.owner == b.item.frozen_by
    if b.item.freeze_reason == "departed" or not (actor == b.item.frozen_by or (actor == b.item.owner and not freezer_active)):
        raise ShareError(FORBIDDEN)
    b.item.status, b.item.freeze_reason, b.item.frozen_by = "active", "", ""
    _log(b, actor, "unfreeze", today)


def person_left(b: Bundle, person: str, today: date) -> bool:
    """The person is removed from the server. Their shares end today and lose their name; an item they owned is frozen (`departed`), the other
    holders keep their own rows. Returns whether the bundle changed."""
    changed = False
    for s in b.shares:
        if s.person == person:
            if s.state in COUNTING:
                s.valid_to = max(s.valid_from, min(today, s.valid_to) if s.valid_to else today)
            s.state, s.person, s.local_ref_kind, s.local_ref_id = "left", None, "", ""
            changed = True
    if b.item.owner == person and b.item.status != "frozen":
        b.item.status, b.item.freeze_reason, b.item.frozen_by = "frozen", "departed", ""
        changed = True
    for p in b.proposals:
        if p.proposed_by == person and p.state == "proposed":
            p.state, p.decided_on, changed = "rejected", today, True
    if changed:
        _log(b, "system", "person_left", today)
    return changed


# ── flows and rules ─────────────────────────────────────────────────────────

def weights_at(b: Bundle, d: date) -> List[Tuple[str, Fraction]]:
    """The holders at `d` with their percent: the dated rule when there is one (sum 100), otherwise the shares that hold (accepted or asserted)."""
    rule = max((r for r in b.rules if r.valid_from <= d), key=lambda r: r.valid_from, default=None)
    if rule is not None:
        return sorted(rule.parts.items())
    return sorted((key_of(b.shares, s), pct(b.item, s)) for s in b.shares if s.state in HOLDING and live(s, d))


def set_rule(b: Bundle, actor: str, valid_from: date, parts: Dict[str, Fraction], today: date) -> Rule:
    """Repayments and costs split in a way that is not the share (60/40 of the instalment, 50/50 of a 70/30 house). Parts name holder keys; sum exactly 100."""
    _owner_only(b, actor)
    _writable(b)
    keys = {key_of(b.shares, s) for s in b.shares if s.state in HOLDING}
    if not parts or any(k not in keys for k in parts) or any(v <= 0 for v in parts.values()) or sum(parts.values(), Fraction(0)) != calc.HUNDRED:
        raise ShareError(INVALID)
    rid = "rl_" + hashlib.sha1(("%s|%s|%s" % (b.item.id, valid_from, sorted((k, str(v)) for k, v in parts.items()))).encode()).hexdigest()[:12]
    if any(r.id == rid for r in b.rules):
        return next(r for r in b.rules if r.id == rid)
    if any(r.valid_from == valid_from for r in b.rules):
        raise ShareError(CONFLICT)
    r = Rule(rid, b.item.id, valid_from, dict(parts), actor)
    b.rules.append(r)
    _log(b, actor, "rule_set", today)
    return r


def add_flow(b: Bundle, actor: str, flow_id: str, on_date: date, kind: str, cents: int, today: date) -> Flow:
    """Record a repayment, an interest, a cost or an income and split it NOW by the rule or the shares of that date. The parts are stored: a later change of
    a share never rewrites an old flow. Idempotent on the id."""
    _owner_only(b, actor)
    _writable(b)
    if kind not in FLOW_KINDS or cents <= 0 or on_date > today:
        raise ShareError(INVALID)
    old = next((f for f in b.flows if f.id == flow_id), None)
    if old is not None:
        if (old.on_date, old.kind, old.cents) == (on_date, kind, cents):
            return old
        raise ShareError(CONFLICT)
    w = weights_at(b, on_date)
    if not w:
        raise ShareError(INVALID)
    f = Flow(flow_id, b.item.id, on_date, kind, cents, calc.allocate(cents, w), actor)
    b.flows.append(f)
    _log(b, actor, "flow_add", today)
    return f


def flow_id_for(item_id: str, on_date: date, kind: str, cents: int, n: str = "") -> str:
    return "fl_" + hashlib.sha1(("%s|%s|%s|%s|%s" % (item_id, on_date, kind, cents, n)).encode()).hexdigest()[:12]
