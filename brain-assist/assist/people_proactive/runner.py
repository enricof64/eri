# SPDX-License-Identifier: MPL-2.0
"""The job of the proactivity about people (roadmap C3): `POST /v1/internal/jobs/people-proactive`.

For every person who turned it on: outside quiet hours and under the day's ceiling, read the signals of the opted-in contacts
(eri-brain-api, which asks eri-pim), pick what the rules say, write a draft for each pick and deliver it as a notification.
**It never sends a message, a mail or anything else to the contact.** A proposal is a notification with a draft in it; the
person copies it, edits it, sends it themselves, or dismisses / snoozes it (`routes`).
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any, Dict
from zoneinfo import ZoneInfo

from .. import brain, notify, notify_policy
from ..errors import ApiError
from . import draft, prefs, rules, store

log = logging.getLogger(__name__)
DEEP_LINK = "brain://contacts"


def local_now(tz: str | None = None) -> datetime:
    return datetime.now(ZoneInfo(tz or notify_policy.settings({})["tz"]))


async def fetch_signals(uid: str, ids: list, today: str) -> Dict[str, Any]:
    return await brain._req("POST", brain._m("/v1/people/signals"),
                            json={"user_id": uid, "people": [int(i) for i in ids], "today": today}, timeout=90)


def _join(cfg: Dict[str, Any], sig: Dict[str, Any]) -> list:
    out = []
    for p in sig.get("people") or []:
        mine = cfg["people"].get(str(p.get("id")))
        if mine:
            out.append({**p, "cadence_days": mine["cadence_days"], "kinds": mine["kinds"]})
    return out


async def run_user(uid: str, now: datetime, dry_run: bool = False) -> Dict[str, Any]:
    cfg = prefs.get(uid)
    if not cfg["enabled"]:
        return {"status": "off"}
    if not cfg["people"]:
        return {"status": "ok", "people": 0, "sent": 0}
    day = now.date().isoformat()
    sent_today = store.sent_on(uid, day)
    early = rules.plan(now, cfg, [], {}, sent_today)      # quiet hours or the ceiling: no need to read anything
    if early["held"]:
        return {"status": "held", "reason": early["reason"], "sent": 0}
    try:
        sig = await fetch_signals(uid, list(cfg["people"]), day)
    except ApiError as e:
        if getattr(e, "upstream_code", "") == "people.pim_required":
            return {"status": "inert", "reason": "pim_backend_off", "sent": 0}      # the signals need CRM_BACKEND=pim
        raise
    plan = rules.plan(now, cfg, _join(cfg, sig), store.suppressed(uid), sent_today)
    by_id = {int(p["id"]): p for p in sig.get("people") or []}
    out: Dict[str, Any] = {"status": "ok", "picks": len(plan["picks"]), "sent": 0, "undelivered": 0}
    for pick in plan["picks"]:
        person = by_id[pick.person_id]
        ctext = ""
        if pick.kind == "commitment":
            ctext = next((str(c.get("text") or "") for c in person.get("commitments") or []
                          if c.get("id") == pick.ref.get("commitment_id")), "")
        title, body, used_llm = await draft.compose(uid, pick.kind, person, pick.ref, ctext)
        if dry_run:
            out.setdefault("dry_run", []).append({"kind": pick.kind, "person_id": pick.person_id, "llm": used_llm})
            continue
        res = await notify.notify(uid, {"title": title, "body": body, "deep_link": DEEP_LINK}, category="reminder",
                                  source="people:proactive", dedupe_key=f"people:{pick.key}:{day}", immediate=True)
        if not res.delivered:
            out["undelivered"] += 1
            continue
        until = (now.date() + timedelta(days=rules.cooldown_days(
            pick.kind, "sent", int(cfg["people"][str(pick.person_id)]["cadence_days"])))).isoformat()
        store.record(uid, pick.person_id, pick.kind, pick.key, day, until, res.notification_id or "")
        out["sent"] += 1
    return out


async def job(params: Dict[str, Any]) -> Dict[str, Any]:
    """The cron entry. Does nothing for a person who has not turned it on, and not a single request leaves for one who has no
    contact opted in."""
    out: Dict[str, Any] = {"status": "ok", "delivered": 0, "users": {}}
    users = [str(u).strip().lower() for u in params["users"]] if isinstance(params.get("users"), list) else prefs.users()
    now = local_now()
    errors = undelivered = 0
    for uid in users:
        try:
            r = await run_user(uid, now, bool(params.get("dry_run")))
        except ApiError as e:
            errors += 1
            out["users"][uid] = {"error": e.code}
            log.error("people-proactive: signals of %s failed (%s)", uid, e.code)
            continue
        out["users"][uid] = r
        out["delivered"] += int(r.get("sent", 0))
        undelivered += int(r.get("undelivered", 0))
    store.prune()
    if errors:
        out["status"] = "error"
    elif undelivered:
        out["status"] = "undelivered"
    return out
