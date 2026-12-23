# SPDX-License-Identifier: MPL-2.0
"""The selection of proposals (roadmap C3): pure functions, no I/O, no clock, no model.

Input: the people the owner opted in, each with the three signals the service knows about them; the moment (local time); the
settings; what is suppressed and how many proposals went out today. Output: at most `max_per_day - sent_today` picks, in a fixed
priority, at most one per person, and nothing at all during quiet hours (the signals are still there at 08:00).

The golden cases in `shared/people-proactive-golden/cases.json` hold these functions to their word; a change of a rule is a change
of that file.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional

from .. import notify_policy

KINDS = ("birthday", "commitment", "silence")
PRIORITY = {"birthday": 0, "commitment": 1, "silence": 2}
HARD_MAX_PER_DAY = 2          # a ceiling no setting can raise
COMMITMENT_SOON_DAYS = 2      # a commitment due within this many days (or overdue) is worth a nudge
# After a proposal went out / was dismissed: how long the same key stays quiet. A birthday key carries its year, so it is
# naturally once a year.
COOLDOWN_SENT = {"birthday": 400, "commitment": 7, "silence": None}      # None: the person's cadence
COOLDOWN_DISMISSED = {"birthday": 400, "commitment": 30, "silence": None}  # None: twice the cadence


@dataclass(frozen=True)
class Pick:
    kind: str
    person_id: int
    key: str
    ref: Dict[str, Any] = field(default_factory=dict)
    order: tuple = ()


def in_quiet(now: datetime, start: str, end: str) -> bool:
    """Quiet hours in the local clock of `now`; a window that wraps midnight (21:00-08:00) is the usual case."""
    return notify_policy.in_quiet(now.hour * 60 + now.minute, [start, end])


def _iso(d: Any) -> Optional[date]:
    try:
        return date.fromisoformat(str(d)[:10])
    except ValueError:
        return None


def candidates(people: List[Dict[str, Any]], today: date, birthday_lead: int) -> List[Pick]:
    """Every proposal the signals call for, before suppression and the ceiling. A person who did not opt in is not in `people`."""
    out: List[Pick] = []
    for p in people:
        try:
            pid = int(p["id"])
        except (KeyError, TypeError, ValueError):
            continue
        kinds = [k for k in (p.get("kinds") or KINDS) if k in KINDS]
        cadence = int(p.get("cadence_days") or 0)
        bd = p.get("birthday_in")
        if "birthday" in kinds and isinstance(bd, int) and not isinstance(bd, bool) and 1 <= bd <= birthday_lead:
            # the day itself belongs to the birthday job (`job_compleanni`); this is the heads-up before it
            year = (today + timedelta(days=bd)).year
            out.append(Pick("birthday", pid, f"b:{pid}:{year}", {"in_days": bd}, (bd,)))
        if "commitment" in kinds:
            for c in p.get("commitments") or []:
                try:
                    cid = int(c["id"])
                except (KeyError, TypeError, ValueError):
                    continue
                due = _iso(c.get("due")) if c.get("due") else None
                if c.get("due") and due is None:
                    continue
                if due is not None and due > today + timedelta(days=COMMITMENT_SOON_DAYS):
                    continue
                out.append(Pick("commitment", pid, f"c:{cid}",
                                {"commitment_id": cid, "due": due.isoformat() if due else None,
                                 "overdue_days": (today - due).days if due and due < today else 0},
                                (due.toordinal() if due else 10 ** 7, cid)))
        ds = p.get("days_since")
        if "silence" in kinds and cadence > 0 and isinstance(ds, int) and not isinstance(ds, bool) and ds >= cadence:
            out.append(Pick("silence", pid, f"s:{pid}", {"days_since": ds, "cadence_days": cadence},
                            (-round(ds / cadence, 4),)))
    return out


def cooldown_days(kind: str, action: str, cadence: int) -> int:
    """Days a key stays quiet after `action` (`sent` | `dismissed`)."""
    table = COOLDOWN_SENT if action == "sent" else COOLDOWN_DISMISSED
    v = table[kind]
    if v is not None:
        return v
    return max(1, cadence) * (1 if action == "sent" else 2)


def plan(now: datetime, cfg: Dict[str, Any], people: List[Dict[str, Any]], suppressed: Dict[str, str],
         sent_today: int) -> Dict[str, Any]:
    """`{held, reason, picks, room}`. `suppressed` maps a key to the first day it may come back (ISO date)."""
    if not cfg.get("enabled"):
        return {"held": False, "reason": "off", "picks": [], "room": 0}
    room = max(0, min(int(cfg.get("max_per_day") or 0), HARD_MAX_PER_DAY) - max(0, int(sent_today)))
    if in_quiet(now, cfg["quiet_start"], cfg["quiet_end"]):
        return {"held": True, "reason": "quiet", "picks": [], "room": room}
    if room == 0:
        return {"held": True, "reason": "ceiling", "picks": [], "room": 0}
    today = now.date()
    pool = []
    for c in candidates(people, today, int(cfg.get("birthday_lead_days") or 0)):
        until = _iso(suppressed.get(c.key)) if suppressed.get(c.key) else None
        if until is not None and today < until:
            continue
        pool.append(c)
    pool.sort(key=lambda c: (PRIORITY[c.kind], c.order, c.person_id, c.key))
    picks: List[Pick] = []
    seen = set()
    for c in pool:
        if c.person_id in seen:
            continue
        seen.add(c.person_id)
        picks.append(c)
        if len(picks) == room:
            break
    return {"held": False, "reason": "", "picks": picks, "room": room}
